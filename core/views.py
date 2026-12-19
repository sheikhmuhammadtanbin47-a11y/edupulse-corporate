from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .ai import answer_question, daily_summary_text
from .alerts import generate_alerts
from .models import (Alert, Attendance, Branch, Company, Course, Document,
                     Fee, RosterEntry, Session)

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
    now = timezone.now()
    today = timezone.localdate()
    sessions = visible_sessions(user)
    today_sessions = sessions.filter(starts_at__date=today)
    live = [s for s in today_sessions if s.is_live]
    fees = visible_fees(user)
    overdue = [f for f in fees.filter(paid=False) if f.is_overdue]
    alerts_qs = scope(Alert.objects.select_related("branch"), user)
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
        "today_sessions": today_sessions, "live": live, "overdue": overdue,
        "alerts": alerts_qs[:10], "branch_rows": branch_rows, "summary": summary,
        "employee_count": people.count(),
        "now": now,
    })


@login_required
def sessions_page(request):
    user = request.user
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
    return render(request, "sessions.html", {
        "sessions": visible_sessions(user).order_by("-starts_at")[:100],
        "courses": courses, "branches": branches,
        "employees": visible_people(user).filter(role=R.EMPLOYEE),
        "can_create": can_manage(user) or user.role == R.TRAINER,
    })


@login_required
def session_detail(request, session_id):
    user = request.user
    session = get_object_or_404(visible_sessions(user), id=session_id)
    if request.method == "POST" and (
            can_manage(user) or session.trainer_id == user.id):
        for employee in session.students.all():
            Attendance.objects.update_or_create(
                session=session, student=employee,
                defaults={"present": request.POST.get(
                    f"present_{employee.id}") == "on"})
        if request.POST.get("mark_done"):
            session.status = Session.Status.DONE
            session.save(update_fields=["status"])
        messages.success(request, "Attendance saved.")
        return redirect("session_detail", session_id=session.id)
    records = {a.student_id: a.present for a in session.attendance.all()}
    rows = [{"employee": s, "present": records.get(s.id, False)}
            for s in session.students.all()]
    return render(request, "session_detail.html",
                  {"session": session, "rows": rows,
                   "can_mark": can_manage(user) or session.trainer_id == user.id})


@login_required
def employees_page(request):
    people = visible_people(request.user).order_by("role", "username")
    rows = []
    for p in people:
        fees = p.fees.all()
        rows.append({"person": p,
                     "attendance": p.attendance_percent(),
                     "overdue": sum(1 for f in fees if f.is_overdue)})
    return render(request, "people.html", {"rows": rows})


@login_required
def billing_page(request):
    user = request.user
    if request.method == "POST" and can_manage(user):
        fee = get_object_or_404(visible_fees(user),
                                id=request.POST.get("fee_id"))
        fee.paid = True
        fee.paid_at = timezone.now()
        fee.save(update_fields=["paid", "paid_at"])
        messages.success(request, "Training billing marked as paid.")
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
    })


@login_required
def alerts_page(request):
    user = request.user
    if request.method == "POST":
        generate_alerts(None if user.is_super else user.company)
        messages.success(request, "Alerts refreshed.")
        return redirect("alerts")
    return render(request, "alerts.html",
                  {"alerts": scope(Alert.objects.select_related("branch"),
                                   user)[:100]})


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
    employees = visible_people(user).filter(role=R.EMPLOYEE)
    if employees.exists():
        progress = ", ".join(
            f"{e.username} {e.progress_percent}%"
            for e in employees.order_by("progress_percent")[:15])
        lines.append(f"Employees in scope: {employees.count()}. "
                     f"Training progress (lowest first): {progress}")
    alerts = scope(Alert.objects.select_related("branch"), user)\
        .filter(is_read=False)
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
