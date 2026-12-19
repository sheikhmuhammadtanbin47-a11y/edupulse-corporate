"""Automation: self check-in helpers, auto session completion,
auto employee progress, and personal notifications.

Everything here is computed from real records — when a session's end
time passes it completes itself, and progress follows attended /
completed sessions. No manual completion step.
"""
from django.contrib.auth import get_user_model
from django.utils import timezone

from .models import Alert, Attendance, Session

User = get_user_model()


def notify(company, branch, kind, message, dedupe_key, recipient=None):
    alert, created = Alert.objects.get_or_create(
        dedupe_key=dedupe_key,
        defaults={"company": company, "branch": branch, "kind": kind,
                  "message": message, "recipient": recipient})
    return alert, created


def refresh_employee_progress(employee):
    """Progress % = attended / completed enrolled sessions.

    Only recomputed once the employee has completed sessions, so a
    manually seeded starting value is not wiped before any training.
    """
    completed = employee.enrolled_sessions.filter(
        status=Session.Status.DONE).distinct()
    total = completed.count()
    if not total:
        return employee.progress_percent
    attended = Attendance.objects.filter(
        student=employee, session__in=completed, present=True).count()
    percent = round(attended * 100 / total)
    if percent != employee.progress_percent:
        employee.progress_percent = percent
        employee.save(update_fields=["progress_percent"])
    return percent


def auto_complete_sessions(company=None):
    """Mark past-end scheduled sessions Done; refresh progress.

    Called from dashboard/session/employee views and run_alerts, so
    completion shows up by itself as soon as anyone opens the site
    after a session ends. Returns how many sessions completed.
    """
    qs = Session.objects.filter(
        status=Session.Status.SCHEDULED, ends_at__lt=timezone.now())
    if company is not None:
        qs = qs.filter(company=company)
    sessions = list(qs.prefetch_related("students"))
    if not sessions:
        return 0
    Session.objects.filter(id__in=[s.id for s in sessions]).update(
        status=Session.Status.DONE)
    employee_ids = {e.id for s in sessions for e in s.students.all()}
    for employee in User.objects.filter(id__in=employee_ids):
        refresh_employee_progress(employee)
    return len(sessions)
