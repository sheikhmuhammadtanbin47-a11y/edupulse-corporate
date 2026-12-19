import hmac
import json
import os
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from .ai import answer_question, daily_summary_text
from .alerts import generate_alerts
from .automation import (auto_complete_sessions, notify,
                         refresh_employee_progress)
from .models import (Alert, Attendance, Branch, Company, Course, Document,
                     Fee, RosterEntry, Session, Task)

User = get_user_model()
R = User.Role


# ---------- scoping helpers (isolation) ----------
def scoped_companies(user):
    if user.is_super:
        return Company.objects.all()
    return Company.objects.filter(id=user.company_id)


def scope(qs, user, branch_field="branch"):
    """Filter a queryset to what this user may see."""
    if user.is_super:
        return qs
    qs = qs.filter(company_id=user.company_id)
    if user.role == R.BRANCH_MANAGER and user.branch_id:
        qs = qs.filter(**{branch_field + "_id": user.branch_id})
    return qs


def visible_sessions(user):
    qs = Session.objects.select_related("company", "branch", "course", "trainer")
    qs = scope(qs, user)
    if user.role == R.TRAINER:
        qs = qs.filter(trainer=user)
    elif user.role == R.EMPLOYEE:
        qs = qs.filter(students=user)
    elif user.role == R.TEAM_LEAD:
        qs = qs.filter(students=user.linked_student)
    return qs.distinct()


def visible_people(user):
    qs = User.objects.select_related("company", "branch")
    if user.is_super:
        return qs
    qs = qs.filter(company_id=user.company_id)
    if user.role == R.BRANCH_MANAGER and user.branch_id:
        qs = qs.filter(branch_id=user.branch_id)
    elif user.role == R.EMPLOYEE:
        qs = qs.filter(id=user.id)
    elif user.role == R.TEAM_LEAD:
        qs = qs.filter(id__in=[user.id, user.linked_student_id])
    elif user.role == R.TRAINER:
        qs = qs.filter(enrolled_sessions__trainer=user).distinct()
    return qs


def visible_fees(user):
    qs = Fee.objects.select_related("company", "branch", "student")
    qs = scope(qs, user)
    if user.role == R.EMPLOYEE:
        qs = qs.filter(student=user)
    elif user.role == R.TEAM_LEAD:
        qs = qs.filter(student=user.linked_student)
    elif user.role == R.TRAINER:
        qs = qs.none()
    return qs


def can_manage(user):
    return user.is_super or user.role in (R.COMPANY_ADMIN, R.BRANCH_MANAGER)


def visible_alerts(user):
    """Managers see company alerts; others only their notifications."""
    qs = Alert.objects.select_related("branch", "recipient")
    if user.is_super:
        return qs
    if can_manage(user):
        return scope(qs, user).filter(
            Q(recipient__isnull=True) | Q(recipient=user))
    ids = [user.id]
    if user.role == R.TEAM_LEAD and user.linked_student_id:
        ids.append(user.linked_student_id)
    return qs.filter(company_id=user.company_id, recipient_id__in=ids)


def visible_tasks(user):
    qs = Task.objects.select_related("company", "branch", "employee",
                                     "assigned_by")
    qs = scope(qs, user)
    if user.role == R.EMPLOYEE:
        qs = qs.filter(employee=user)
    elif user.role == R.TEAM_LEAD:
        qs = qs.filter(employee_id__in=[user.id, user.linked_student_id])
    elif user.role == R.TRAINER:
        qs = qs.filter(employee__enrolled_sessions__trainer=user).distinct()
    return qs


def can_assign_tasks(user):
    return can_manage(user) or user.role == R.TRAINER


def run_automation(user):
    auto_complete_sessions(None if user.is_super else user.company)


# ---------- auth ----------
def register(request):
    error = ""
    if request.method == "POST":
        person_id = request.POST.get("person_id", "").strip()
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        entry = RosterEntry.objects.filter(
            person_id=person_id, claimed=False).select_related(
            "company", "branch").first()
        if not entry:
            error = ("This ID is not on the approved roster, or it was "
                     "already used. Please contact your admin.")
        elif User.objects.filter(username=username).exists():
            error = "That username is already taken."
        elif len(password) < 6:
            error = "Password must be at least 6 characters."
        else:
            user = User.objects.create_user(
                username=username, password=password,
                first_name=entry.full_name, role=entry.role,
                company=entry.company, branch=entry.branch,
                person_id=entry.person_id)
            entry.claimed = True
            entry.save(update_fields=["claimed"])
            login(request, user)
            return redirect("dashboard")
    return render(request, "register.html", {"error": error})


# ---------- pages ----------
@login_required
def dashboard(request):
    user = request.user
    run_automation(user)
    now = timezone.now()
    today = timezone.localdate()
    sessions = visible_sessions(user)
    today_sessions = sessions.filter(starts_at__date=today)
    live = [s for s in today_sessions if s.is_live]
    fees = visible_fees(user)
    overdue = [f for f in fees.filter(paid=False) if f.is_overdue]
    alerts_qs = visible_alerts(user)
    people = visible_people(user).filter(role=R.EMPLOYEE)
    branch_rows = []
    branches = Branch.objects.all()
    if not user.is_super:
        branches = branches.filter(company_id=user.company_id)
    if user.role == R.BRANCH_MANAGER and user.branch_id:
        branches = branches.filter(id=user.branch_id)
    for b in branches.select_related("company"):
        b_sessions = today_sessions.filter(branch=b)
        branch_rows.append({
            "branch": b,
            "sessions_today": b_sessions.count(),
            "live_now": sum(1 for s in b_sessions if s.is_live),
            "employees": people.filter(branch=b).count(),
        })
    live_rows = []
    for s in live:
        checked = list(s.attendance.filter(present=True)
                       .select_related("student"))
        live_rows.append({"session": s, "checked_in": checked,
                          "enrolled": s.students.count()})
    tasks_qs = visible_tasks(user)
    open_tasks = [t for t in tasks_qs.exclude(status=Task.Status.DONE)]
    overdue_tasks = [t for t in open_tasks if t.is_overdue]
    pending_payments = (fees.filter(paid=False,
                                    payment_submitted_at__isnull=False)
                        if can_manage(user) else fees.none())
    summary = ""
    if request.method == "POST" and request.POST.get("action") == "summary":
        att = Attendance.objects.filter(session__in=today_sessions)
        stats = {
            "company": (user.company.name if user.company else "All companies"),
            "date": today.isoformat(),
            "sessions_today": today_sessions.count(),
            "live_now": len(live),
            "done": today_sessions.filter(status=Session.Status.DONE).count(),
            "present": att.filter(present=True).count(),
            "absent": att.filter(present=False).count(),
            "collected_today": fees.filter(
                paid=True, paid_at__date=today).aggregate(
                t=Sum("amount_bdt"))["t"] or 0,
            "overdue_count": len(overdue),
            "overdue_amount": sum(f.amount_bdt for f in overdue),
            "alerts": alerts_qs.filter(is_read=False).count(),
        }
        summary = daily_summary_text(stats, build_company_context(user))
    return render(request, "dashboard.html", {
        "today_sessions": today_sessions, "live": live,
        "live_rows": live_rows, "pending_payments": pending_payments,
        "open_tasks": open_tasks[:10], "overdue_tasks": overdue_tasks,
        "open_task_count": len(open_tasks),
        "overdue": overdue,
        "alerts": alerts_qs[:10], "branch_rows": branch_rows, "summary": summary,
        "employee_count": people.count(),
        "now": now,
    })


@login_required
def sessions_page(request):
    user = request.user
    run_automation(user)
    if request.method == "POST" and (
            can_manage(user) or user.role == R.TRAINER):
        course = get_object_or_404(
            scope(Course.objects.all(), user),
            id=request.POST.get("course"))
        branch = get_object_or_404(
            Branch.objects.filter(company=course.company),
            id=request.POST.get("branch"))
        starts = timezone.datetime.fromisoformat(request.POST["starts_at"])
        ends = timezone.datetime.fromisoformat(request.POST["ends_at"])
        if timezone.is_naive(starts):
            starts = timezone.make_aware(starts)
        if timezone.is_naive(ends):
            ends = timezone.make_aware(ends)
        session = Session.objects.create(
            company=course.company, branch=branch, course=course,
            trainer=user if user.role == R.TRAINER else None,
            room_or_link=request.POST.get("room_or_link", ""),
            starts_at=starts, ends_at=ends)
        employee_ids = request.POST.getlist("employees")
        session.students.set(User.objects.filter(
            id__in=employee_ids, company=course.company, role=R.EMPLOYEE))
        messages.success(request, "Training session created.")
        return redirect("sessions")
    courses = scope(Course.objects.all(), user)
    branches = Branch.objects.all()
    if not user.is_super:
        branches = branches.filter(company_id=user.company_id)
    session_rows = []
    my_records = {}
    if user.role == R.EMPLOYEE:
        my_records = {a.session_id: a for a in
                      Attendance.objects.filter(student=user)}
    for s in visible_sessions(user).order_by("-starts_at")[:100]:
        record = my_records.get(s.id)
        session_rows.append({
            "session": s, "record": record,
            "can_check_in": (user.role == R.EMPLOYEE and s.check_in_open
                             and not (record and record.present)),
            "checked_in": bool(record and record.present
                               and record.checked_in_at),
        })
    return render(request, "sessions.html", {
        "session_rows": session_rows,
        "courses": courses, "branches": branches,
        "employees": visible_people(user).filter(role=R.EMPLOYEE),
        "can_create": can_manage(user) or user.role == R.TRAINER,
    })


@login_required
def session_detail(request, session_id):
    user = request.user
    run_automation(user)
    session = get_object_or_404(visible_sessions(user), id=session_id)
    if request.method == "POST" and (
            can_manage(user) or session.trainer_id == user.id):
        for employee in session.students.all():
            present = request.POST.get(f"present_{employee.id}") == "on"
            record, _ = Attendance.objects.get_or_create(
                session=session, student=employee)
            record.present = present
            if present and not record.checked_in_at:
                record.checked_in_at = timezone.now()
                record.self_check_in = False
            record.save()
            refresh_employee_progress(employee)
        if request.POST.get("mark_done"):
            session.status = Session.Status.DONE
            session.save(update_fields=["status"])
        messages.success(request, "Attendance saved.")
        return redirect("session_detail", session_id=session.id)
    records = {a.student_id: a for a in session.attendance.all()}
    rows = [{"employee": s,
             "present": bool(records.get(s.id) and records[s.id].present),
             "record": records.get(s.id)}
            for s in session.students.all()]
    my_record = records.get(user.id) if user.role == R.EMPLOYEE else None
    return render(request, "session_detail.html",
                  {"session": session, "rows": rows, "my_record": my_record,
                   "can_check_in": (user.role == R.EMPLOYEE
                                    and session.check_in_open
                                    and not (my_record and my_record.present)),
                   "can_mark": can_manage(user) or session.trainer_id == user.id})


@login_required
def check_in(request, session_id):
    """Employee self check-in: tap when they arrive, no trainer tick."""
    user = request.user
    if request.method != "POST":
        return redirect("sessions")
    session = get_object_or_404(visible_sessions(user), id=session_id)
    if user.role != R.EMPLOYEE or not session.students.filter(
            id=user.id).exists():
        messages.error(request, "Only enrolled employees can check in.")
        return redirect("session_detail", session_id=session.id)
    record = Attendance.objects.filter(session=session, student=user).first()
    if record and record.present and record.checked_in_at:
        messages.info(request, "You are already checked in for this "
                               "training session.")
        return redirect("session_detail", session_id=session.id)
    if not session.check_in_open:
        messages.error(request, "Check-in is open from 30 minutes before "
                                "the training session starts until it ends.")
        return redirect("session_detail", session_id=session.id)
    now = timezone.now()
    record, _ = Attendance.objects.update_or_create(
        session=session, student=user,
        defaults={"present": True, "checked_in_at": now,
                  "self_check_in": True})
    name = user.get_full_name() or user.username
    notify(session.company, session.branch, Alert.Kind.CHECK_IN,
           f"{name} checked in to {session.course.title} at "
           f"{timezone.localtime(now):%H:%M}.",
           f"checkin:{record.id}", recipient=session.trainer)
    messages.success(request, "Checked in. Your trainer can see you "
                              "have arrived.")
    return redirect("session_detail", session_id=session.id)


@login_required
def employees_page(request):
    run_automation(request.user)
    people = visible_people(request.user).order_by("role", "username")
    rows = []
    tasks_by_employee = {}
    for t in visible_tasks(request.user).exclude(status=Task.Status.DONE):
        tasks_by_employee.setdefault(t.employee_id, []).append(t)
    for p in people:
        fees = p.fees.all()
        person_tasks = tasks_by_employee.get(p.id, [])
        rows.append({"person": p,
                     "attendance": p.attendance_percent(),
                     "overdue": sum(1 for f in fees if f.is_overdue),
                     "open_tasks": person_tasks,
                     "overdue_tasks": sum(1 for t in person_tasks
                                          if t.is_overdue)})
    return render(request, "people.html", {"rows": rows})


@login_required
def billing_page(request):
    user = request.user
    if request.method == "POST":
        action = request.POST.get("action", "mark_paid")
        fee = get_object_or_404(visible_fees(user),
                                id=request.POST.get("fee_id"))
        if action == "submit_payment" and user.role == R.EMPLOYEE \
                and fee.student_id == user.id and not fee.paid:
            method = request.POST.get("payment_method", "").strip()
            txn = request.POST.get("transaction_id", "").strip()
            if method not in ("bkash", "nagad", "bank", "cash") or not txn:
                messages.error(request, "Choose how you paid and enter "
                                        "the transaction ID.")
            elif fee.is_pending_verification:
                messages.info(request, "Your payment is already pending "
                                       "verification.")
            else:
                fee.payment_method = method
                fee.transaction_id = txn[:100]
                fee.payment_submitted_at = timezone.now()
                fee.save(update_fields=["payment_method", "transaction_id",
                                        "payment_submitted_at"])
                name = user.get_full_name() or user.username
                notify(fee.company, fee.branch, Alert.Kind.PAYMENT,
                       f"Payment submitted: {name} paid BDT "
                       f"{fee.amount_bdt} for {fee.title} via "
                       f"{fee.get_payment_method_display()} "
                       f"(transaction {fee.transaction_id}). "
                       f"Pending verification.",
                       f"paysubmit:{fee.id}:{fee.transaction_id}")
                messages.success(request, "Payment submitted. Status: "
                                          "Pending verification.")
            return redirect("billing")
        if can_manage(user) and action in ("verify_payment", "mark_paid") \
                and not fee.paid:
            fee.paid = True
            fee.paid_at = timezone.now()
            fee.save(update_fields=["paid", "paid_at"])
            notify(fee.company, fee.branch, Alert.Kind.PAYMENT,
                   f"Payment confirmed: BDT {fee.amount_bdt} for "
                   f"{fee.title} is now Paid. Thank you!",
                   f"payverified:{fee.id}:{fee.transaction_id or 'manual'}",
                   recipient=fee.student)
            messages.success(request, "Payment verified. It now shows "
                                      "as Paid everywhere.")
            return redirect("billing")
        if can_manage(user) and action == "reject_payment" \
                and fee.is_pending_verification:
            fee.payment_method = ""
            fee.transaction_id = ""
            fee.payment_submitted_at = None
            fee.save(update_fields=["payment_method", "transaction_id",
                                    "payment_submitted_at"])
            notify(fee.company, fee.branch, Alert.Kind.PAYMENT,
                   f"Your payment for {fee.title} could not be verified. "
                   f"Please check the transaction ID and submit again.",
                   f"payrejected:{fee.id}:{timezone.now():%Y%m%d%H%M%S}",
                   recipient=fee.student)
            messages.success(request, "Payment sent back to the employee "
                                      "to check and resubmit.")
            return redirect("billing")
        messages.error(request, "That action is not available.")
        return redirect("billing")
    fees = visible_fees(user)
    today = timezone.localdate()
    month_start = today.replace(day=1)
    return render(request, "fees.html", {
        "fees": fees[:200],
        "overdue": [f for f in fees.filter(paid=False) if f.is_overdue],
        "collected_today": fees.filter(paid=True, paid_at__date=today)
        .aggregate(t=Sum("amount_bdt"))["t"] or 0,
        "collected_month": fees.filter(paid=True, paid_at__date__gte=month_start)
        .aggregate(t=Sum("amount_bdt"))["t"] or 0,
        "can_manage": can_manage(user),
        "is_employee": user.role == R.EMPLOYEE,
    })


@csrf_exempt
def payment_webhook(request):
    """Optional future gateway hook: secret-protected, marks paid.

    Not needed for the simple submit/verify flow. If a real gateway
    is connected later, it can POST {"fee_id": .., "transaction_id": ..}
    with header X-Payment-Secret matching PAYMENT_WEBHOOK_SECRET.
    """
    secret = os.environ.get("PAYMENT_WEBHOOK_SECRET", "").strip()
    if not secret:
        return JsonResponse({"error": "webhook not configured"}, status=503)
    given = request.headers.get("X-Payment-Secret", "")
    if not hmac.compare_digest(given, secret):
        return JsonResponse({"error": "bad secret"}, status=403)
    if request.method != "POST":
        return JsonResponse({"error": "POST only"}, status=405)
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        data = request.POST
    fee = None
    if data.get("fee_id"):
        fee = Fee.objects.filter(id=data["fee_id"]).first()
    elif data.get("transaction_id"):
        fee = Fee.objects.filter(
            transaction_id=data["transaction_id"]).first()
    if fee is None:
        return JsonResponse({"error": "payment not found"}, status=404)
    if data.get("amount_bdt") and int(data["amount_bdt"]) != fee.amount_bdt:
        return JsonResponse({"error": "amount mismatch"}, status=400)
    if not fee.paid:
        fee.paid = True
        fee.paid_at = timezone.now()
        fee.payment_method = fee.payment_method or "gateway"
        fee.transaction_id = (data.get("transaction_id")
                              or fee.transaction_id)
        fee.save(update_fields=["paid", "paid_at", "payment_method",
                                "transaction_id"])
        notify(fee.company, fee.branch, Alert.Kind.PAYMENT,
               f"Payment confirmed: BDT {fee.amount_bdt} for {fee.title} "
               f"is now Paid. Thank you!",
               f"payverified:{fee.id}:{fee.transaction_id or 'gateway'}",
               recipient=fee.student)
    return JsonResponse({"ok": True, "fee_id": fee.id, "status": "Paid"})


@login_required
def tasks_page(request):
    user = request.user
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "create" and can_assign_tasks(user):
            employee = get_object_or_404(
                visible_people(user).filter(role=R.EMPLOYEE),
                id=request.POST.get("employee"))
            title = request.POST.get("title", "").strip()
            if not title:
                messages.error(request, "Task title is required.")
                return redirect("tasks")
            deadline = None
            if request.POST.get("deadline"):
                deadline = timezone.datetime.fromisoformat(
                    request.POST["deadline"])
                if timezone.is_naive(deadline):
                    deadline = timezone.make_aware(deadline)
            priority = request.POST.get("priority", Task.Priority.NORMAL)
            if priority not in Task.Priority.values:
                priority = Task.Priority.NORMAL
            task = Task.objects.create(
                company=employee.company, branch=employee.branch,
                employee=employee, assigned_by=user, title=title,
                description=request.POST.get("description", "").strip(),
                deadline=deadline, priority=priority)
            notify(task.company, task.branch, Alert.Kind.TASK,
                   f"New task for you: {task.title}"
                   + (f" (deadline "
                      f"{timezone.localtime(deadline):%d %b %H:%M})"
                      if deadline else "") + ".",
                   f"tasknew:{task.id}", recipient=employee)
            messages.success(request, f"Task assigned to "
                                      f"{employee.username}.")
            return redirect("tasks")
        if action == "status":
            task = get_object_or_404(visible_tasks(user),
                                     id=request.POST.get("task_id"))
            new_status = request.POST.get("status", "")
            may_update = (task.employee_id == user.id
                          or can_manage(user)
                          or task.assigned_by_id == user.id)
            if not may_update or new_status not in Task.Status.values:
                messages.error(request, "That update is not available.")
                return redirect("tasks")
            task.status = new_status
            task.completed_at = (timezone.now()
                                 if new_status == Task.Status.DONE else None)
            task.save(update_fields=["status", "completed_at", "updated_at"])
            if task.assigned_by_id and task.assigned_by_id != user.id:
                notify(task.company, task.branch, Alert.Kind.TASK,
                       f"{user.username} marked task '{task.title}' as "
                       f"{task.get_status_display()}.",
                       f"taskstatus:{task.id}:{new_status}:"
                       f"{timezone.now():%Y%m%d%H%M%S}",
                       recipient=task.assigned_by)
            messages.success(request, f"Task marked "
                                      f"{task.get_status_display()}.")
            return redirect("tasks")
        messages.error(request, "That action is not available.")
        return redirect("tasks")
    tasks = list(visible_tasks(user)[:200])
    return render(request, "tasks.html", {
        "tasks": tasks,
        "my_tasks": [t for t in tasks if t.employee_id == user.id],
        "overdue_tasks": [t for t in tasks if t.is_overdue],
        "can_assign": can_assign_tasks(user),
        "employees": visible_people(user).filter(role=R.EMPLOYEE),
        "is_employee": user.role == R.EMPLOYEE,
    })


@login_required
def alerts_page(request):
    user = request.user
    if request.method == "POST":
        generate_alerts(None if user.is_super else user.company)
        messages.success(request, "Alerts refreshed.")
        return redirect("alerts")
    return render(request, "alerts.html",
                  {"alerts": visible_alerts(user)[:100]})


@login_required
def documents_page(request):
    user = request.user
    if request.method == "POST" and can_manage(user):
        company = user.company
        if user.is_super:
            company = get_object_or_404(
                Company, id=request.POST.get("company"))
        Document.objects.create(
            company=company, title=request.POST.get("title", "Document"),
            text=request.POST.get("text", ""), uploaded_by=user)
        messages.success(request, "Document saved for the AI bot.")
        return redirect("documents")
    docs = Document.objects.all()
    if not user.is_super:
        docs = docs.filter(company_id=user.company_id)
    return render(request, "documents.html",
                  {"documents": docs, "can_manage": can_manage(user),
                   "companies": scoped_companies(user)})


def build_company_context(user):
    """Compact live-data block for the AI bot, strictly role-scoped.

    Uses the same visible_* helpers as the pages, so a branch manager
    only gets their branch, an employee only their own records, etc.
    """
    run_automation(user)
    today = timezone.localdate()
    now = timezone.localtime()
    lines = []
    company_name = user.company.name if user.company else "All companies"
    lines.append(f"Company scope: {company_name}; user role: "
                 f"{user.get_role_display()}; date: {today.isoformat()}; "
                 f"time now: {now:%H:%M}")
    sessions = visible_sessions(user).filter(starts_at__date=today)\
        .order_by("starts_at")
    live, upcoming, done = [], [], []
    for s in sessions:
        label = (f"{s.course.title} at {s.branch.name}, "
                 f"{timezone.localtime(s.starts_at):%H:%M}-"
                 f"{timezone.localtime(s.ends_at):%H:%M}"
                 + (f", trainer {s.trainer.username}" if s.trainer else "")
                 + (f", {s.room_or_link}" if s.room_or_link else ""))
        if s.is_live:
            live.append(label)
        elif s.status == Session.Status.DONE:
            done.append(label)
        elif s.starts_at > timezone.now():
            upcoming.append(label)
    lines.append("Training sessions LIVE NOW: "
                 + ("; ".join(live) if live else "none"))
    lines.append("Training sessions upcoming today: "
                 + ("; ".join(upcoming) if upcoming else "none"))
    lines.append(f"Training sessions done today: {len(done)}")
    att = Attendance.objects.filter(
        session__in=sessions).select_related("student", "session__course")
    absent = [f"{a.student.username} ({a.session.course.title})"
              for a in att if not a.present]
    present_count = sum(1 for a in att if a.present)
    lines.append(f"Attendance today: {present_count} present, "
                 f"{len(absent)} absent"
                 + (". Absent employees: " + ", ".join(absent)
                    if absent else ""))
    fees = visible_fees(user)
    overdue = [f for f in fees.filter(paid=False) if f.is_overdue]
    if overdue:
        items = ", ".join(
            f"{f.student.username} BDT {f.amount_bdt} "
            f"(due {f.due_date.isoformat()}, {f.title})" for f in overdue)
        lines.append(f"Overdue training billing: {len(overdue)} item(s), "
                     f"total BDT {sum(f.amount_bdt for f in overdue)}. "
                     f"Who owes: {items}")
    else:
        lines.append("Overdue training billing: none")
    pending = fees.filter(paid=False, payment_submitted_at__isnull=False)
    if pending.exists():
        lines.append("Payments pending verification: " + ", ".join(
            f"{f.student.username} BDT {f.amount_bdt} via "
            f"{f.get_payment_method_display()} ({f.transaction_id})"
            for f in pending[:10]))
    open_tasks = [t for t in visible_tasks(user)
                  .exclude(status=Task.Status.DONE)]
    if open_tasks:
        lines.append("Open tasks: " + "; ".join(
            f"{t.employee.username}: {t.title} "
            f"({t.get_status_display()}, {t.get_priority_display()}"
            + (f", deadline {timezone.localtime(t.deadline):%d %b %H:%M}"
               if t.deadline else "")
            + (", OVERDUE" if t.is_overdue else "") + ")"
            for t in open_tasks[:15]))
    else:
        lines.append("Open tasks: none")
    employees = visible_people(user).filter(role=R.EMPLOYEE)
    if employees.exists():
        progress = ", ".join(
            f"{e.username} {e.progress_percent}%"
            for e in employees.order_by("progress_percent")[:15])
        lines.append(f"Employees in scope: {employees.count()}. "
                     f"Training progress (lowest first): {progress}")
    alerts = visible_alerts(user).filter(is_read=False)
    lines.append(f"Open alerts: {alerts.count()}"
                 + (". Latest: " + "; ".join(a.message for a in alerts[:5])
                    if alerts.exists() else ""))
    return "\n".join(lines)


@login_required
def ai_bot(request):
    user = request.user
    answer = ""
    question = ""
    if request.method == "POST":
        if request.POST.get("action") == "clear":
            request.session.pop("ai_history", None)
            return redirect("ai_bot")
        question = request.POST.get("question", "").strip()
        docs = Document.objects.all()
        if not user.is_super:
            docs = docs.filter(company_id=user.company_id)
        if question:
            history = request.session.get("ai_history", [])
            answer = answer_question(
                question, list(docs),
                company_context=build_company_context(user),
                history=history,
                show_diagnostics=(user.is_super
                                  or user.role == R.COMPANY_ADMIN))
            history = (history + [
                {"role": "user", "text": question},
                {"role": "assistant", "text": answer}])[-12:]
            request.session["ai_history"] = history
    return render(request, "ai_bot.html",
                  {"answer": answer, "question": question,
                   "history": request.session.get("ai_history", [])})


@login_required
def company_page(request):
    user = request.user
    companies = []
    for c in scoped_companies(user).select_related("plan"):
        companies.append({
            "company": c,
            "branches": c.branches.count(),
            "users": c.users.count(),
            "employees": c.users.filter(role=R.EMPLOYEE).count(),
        })
    return render(request, "company.html", {"companies": companies})


@login_required
def roster_page(request):
    user = request.user
    if not can_manage(user):
        messages.error(request, "Only admins can manage the roster.")
        return redirect("dashboard")
    if request.method == "POST":
        company = user.company
        if user.is_super:
            company = get_object_or_404(Company, id=request.POST.get("company"))
        branch = None
        if request.POST.get("branch"):
            branch = get_object_or_404(
                Branch.objects.filter(company=company),
                id=request.POST["branch"])
        RosterEntry.objects.get_or_create(
            company=company, person_id=request.POST["person_id"].strip(),
            defaults={"branch": branch,
                      "full_name": request.POST["full_name"].strip(),
                      "role": request.POST.get("role", R.EMPLOYEE)})
        messages.success(request, "Roster entry added.")
        return redirect("roster")
    entries = RosterEntry.objects.select_related("company", "branch")
    if not user.is_super:
        entries = entries.filter(company_id=user.company_id)
    branches = Branch.objects.all()
    if not user.is_super:
        branches = branches.filter(company_id=user.company_id)
    return render(request, "roster.html", {
        "entries": entries[:200], "branches": branches,
        "companies": scoped_companies(user), "roles": R.choices})


# ---------- animated AI avatar ----------
# The avatar is the user's OWN uploaded photo, animated in the
# browser (float/bob + speaking wave). No face recognition and no
# face-swap: we never identify or alter a person's face, and the
# consent checkbox is required before any photo is stored.
AVATAR_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
AVATAR_MAGIC = (
    b"\xff\xd8\xff",          # JPEG
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"GIF87a", b"GIF89a",       # GIF
)


def _looks_like_image(upload):
    name = (upload.name or "").lower()
    if not any(name.endswith(ext) for ext in AVATAR_EXTENSIONS):
        return False
    if not (upload.content_type or "").startswith("image/"):
        return False
    head = upload.read(16)
    upload.seek(0)
    if head.startswith(AVATAR_MAGIC):
        return True
    # WEBP: RIFF....WEBP
    return head[:4] == b"RIFF" and head[8:12] == b"WEBP"


@login_required
def avatar_upload(request):
    if request.method != "POST":
        return redirect("ai_bot")
    upload = request.FILES.get("avatar")
    if request.POST.get("consent") != "on":
        messages.error(
            request,
            "Please tick the consent box: this is my photo or I have "
            "permission to use it.")
        return redirect("ai_bot")
    if not upload:
        messages.error(request, "Please choose a photo first.")
        return redirect("ai_bot")
    if upload.size > settings.AVATAR_MAX_BYTES:
        messages.error(request, "Photo is too large. Maximum size is 2 MB.")
        return redirect("ai_bot")
    if not _looks_like_image(upload):
        messages.error(
            request, "That file is not a JPG, PNG, WEBP or GIF image.")
        return redirect("ai_bot")
    user = request.user
    if user.avatar:
        user.avatar.delete(save=False)
    user.avatar = upload
    user.avatar_consent_at = timezone.now()
    user.save(update_fields=["avatar", "avatar_consent_at"])
    messages.success(request, "Avatar updated. Your AI bot now uses "
                              "this photo.")
    return redirect("ai_bot")


@login_required
def avatar_remove(request):
    if request.method == "POST":
        user = request.user
        if user.avatar:
            user.avatar.delete(save=False)
        user.avatar = None
        user.avatar_consent_at = None
        user.save(update_fields=["avatar", "avatar_consent_at"])
        messages.success(request, "Avatar removed.")
    return redirect("ai_bot")
