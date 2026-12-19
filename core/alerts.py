"""Automation: generate alerts, optionally post to Slack webhook."""
import json
import os
import urllib.request
from datetime import timedelta

from django.utils import timezone

from .automation import auto_complete_sessions
from .models import Alert, Branch, Fee, Session, Task


def _slack_post(text):
    url = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
    if not url:
        return False
    try:
        req = urllib.request.Request(
            url, data=json.dumps({"text": text}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status == 200
    except Exception:
        return False


def generate_alerts(company=None):
    """Create today's alerts (deduped). Returns list of new alerts."""
    auto_complete_sessions(company)
    now = timezone.now()
    today = timezone.localdate()
    new_alerts = []

    def add(comp, branch, kind, message, key):
        alert, created = Alert.objects.get_or_create(
            dedupe_key=key,
            defaults={"company": comp, "branch": branch, "kind": kind,
                      "message": message})
        if created:
            new_alerts.append(alert)

    fees = Fee.objects.filter(paid=False, due_date__lt=today)
    sessions = Session.objects.filter(status=Session.Status.SCHEDULED)
    branches = Branch.objects.all()
    if company is not None:
        fees = fees.filter(company=company)
        sessions = sessions.filter(company=company)
        branches = branches.filter(company=company)

    for fee in fees.select_related("company", "branch", "student"):
        add(fee.company, fee.branch, Alert.Kind.OVERDUE_FEE,
            f"Overdue training billing: {fee.student.get_full_name() or fee.student.username} "
            f"owes BDT {fee.amount_bdt} for {fee.title} "
            f"(due {fee.due_date}).",
            f"fee:{fee.id}:{today}")

    soon = sessions.filter(starts_at__gt=now,
                           starts_at__lte=now + timedelta(hours=1))
    for s in soon.select_related("company", "branch", "course", "trainer"):
        trainer = (s.trainer.get_full_name() or s.trainer.username
                   if s.trainer else "no trainer")
        add(s.company, s.branch, Alert.Kind.SESSION_SOON,
            f"Training session starting soon: {s.course.title} at {s.branch.name} "
            f"({s.starts_at:%H:%M}, trainer {trainer}).",
            f"soon:{s.id}")

    for branch in branches.select_related("company"):
        has_today = Session.objects.filter(
            branch=branch, starts_at__date=today).exists()
        if not has_today:
            add(branch.company, branch, Alert.Kind.NO_SESSION,
                f"No training session scheduled today at {branch.name} branch.",
                f"nosession:{branch.id}:{today}")

    # Absent in today's finished/live sessions
    todays = Session.objects.filter(starts_at__date=today)
    if company is not None:
        todays = todays.filter(company=company)
    for s in todays.select_related("company", "branch", "course"):
        for rec in s.attendance.filter(present=False).select_related("student"):
            add(s.company, s.branch, Alert.Kind.ABSENT,
                f"Absent: {rec.student.get_full_name() or rec.student.username} "
                f"missed {s.course.title} at {s.branch.name} today.",
                f"absent:{rec.id}")

    overdue_tasks = Task.objects.filter(
        deadline__lt=now).exclude(status=Task.Status.DONE)
    if company is not None:
        overdue_tasks = overdue_tasks.filter(company=company)
    for task in overdue_tasks.select_related("company", "branch",
                                             "employee"):
        add(task.company, task.branch, Alert.Kind.TASK,
            f"Overdue task: {task.employee.get_full_name() or task.employee.username} "
            f"has not finished '{task.title}' "
            f"(deadline {timezone.localtime(task.deadline):%d %b %H:%M}).",
            f"taskoverdue:{task.id}:{today}")

    if new_alerts:
        _slack_post("EduPulse alerts:\n" + "\n".join(
            "- " + a.message for a in new_alerts[:20]))
    return new_alerts
