"""Create demo data. Safe to run more than once (get_or_create)."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import (Attendance, Branch, Company, Course, Document, Fee,
                         RosterEntry, Session, SubscriptionPlan)

User = get_user_model()
R = User.Role
PASSWORD = "demo12345"


class Command(BaseCommand):
    help = "Create demo company, branches, users, sessions, fees, document"

    def handle(self, *args, **options):
        for name, price, branches, users in [
                ("Free", 0, 1, 20), ("Basic", 1500, 3, 100),
                ("Pro", 3000, 10, 500)]:
            SubscriptionPlan.objects.get_or_create(
                name=name, defaults={"price_bdt": price,
                                     "max_branches": branches,
                                     "max_users": users})
        pro = SubscriptionPlan.objects.get(name="Pro")
        company, _ = Company.objects.get_or_create(
            name="EduPulse Demo Institute", defaults={"plan": pro})
        other, _ = Company.objects.get_or_create(
            name="Other Demo Company",
            defaults={"plan": SubscriptionPlan.objects.get(name="Basic")})
        main, _ = Branch.objects.get_or_create(
            company=company, name="Main Branch", defaults={"location": "Dhaka"})
        north, _ = Branch.objects.get_or_create(
            company=company, name="North Branch", defaults={"location": "Uttara"})
        Branch.objects.get_or_create(company=other, name="Other Branch")

        def make_user(username, role, comp=company, branch=None,
                      person_id="", progress=0, linked=None, superuser=False):
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"role": role, "company": comp, "branch": branch,
                          "person_id": person_id,
                          "progress_percent": progress,
                          "linked_student": linked,
                          "first_name": username.replace("_", " ").title(),
                          "is_staff": superuser, "is_superuser": superuser})
            if created:
                user.set_password(PASSWORD)
                user.save()
            return user

        make_user("superadmin", R.SUPER_ADMIN, comp=None, superuser=True)
        make_user("company_admin", R.COMPANY_ADMIN)
        make_user("branch_manager", R.BRANCH_MANAGER, branch=main)
        trainer = make_user("trainer", R.TRAINER, branch=main, person_id="T-001")
        student1 = make_user("student1", R.STUDENT, branch=main,
                             person_id="S-001", progress=72)
        student2 = make_user("student2", R.STUDENT, branch=main,
                             person_id="S-002", progress=45)
        student3 = make_user("student3", R.STUDENT, branch=north,
                             person_id="S-003", progress=88)
        make_user("guardian", R.GUARDIAN, branch=main, linked=student1)
        make_user("other_admin", R.COMPANY_ADMIN, comp=other)

        RosterEntry.objects.get_or_create(
            company=company, person_id="S-100",
            defaults={"branch": main, "full_name": "New Demo Student",
                      "role": R.STUDENT})

        python_course, _ = Course.objects.get_or_create(
            company=company, title="Python for Beginners",
            defaults={"branch": main,
                      "description": "Python, Pandas and data basics."})
        django_course, _ = Course.objects.get_or_create(
            company=company, title="Django Web Development",
            defaults={"branch": north,
                      "description": "Build and deploy Django SaaS apps."})

        now = timezone.now()
        live, _ = Session.objects.get_or_create(
            company=company, branch=main, course=python_course,
            starts_at=now.replace(minute=0, second=0, microsecond=0)
            - timedelta(minutes=30),
            defaults={"trainer": trainer, "room_or_link": "Room 101",
                      "ends_at": now + timedelta(minutes=60)})
        live.students.set([student1, student2])
        Attendance.objects.get_or_create(
            session=live, student=student1, defaults={"present": True})
        Attendance.objects.get_or_create(
            session=live, student=student2, defaults={"present": False})

        later, _ = Session.objects.get_or_create(
            company=company, branch=north, course=django_course,
            starts_at=now.replace(minute=0, second=0, microsecond=0)
            + timedelta(hours=3),
            defaults={"trainer": trainer,
                      "room_or_link": "https://meet.example.com/django",
                      "ends_at": now + timedelta(hours=5)})
        later.students.set([student3])

        today = timezone.localdate()
        Fee.objects.get_or_create(
            company=company, student=student1, title="Monthly fee",
            due_date=today - timedelta(days=5),
            defaults={"branch": main, "amount_bdt": 3000, "paid": False})
        Fee.objects.get_or_create(
            company=company, student=student2, title="Monthly fee",
            due_date=today + timedelta(days=7),
            defaults={"branch": main, "amount_bdt": 3000, "paid": False})
        Fee.objects.get_or_create(
            company=company, student=student3, title="Monthly fee",
            due_date=today,
            defaults={"branch": north, "amount_bdt": 4500, "paid": True,
                      "paid_at": now})

        Document.objects.get_or_create(
            company=company, title="Institute Rules and Refund Policy",
            defaults={"text": (
                "EduPulse Demo Institute rules. Classes run Saturday to "
                "Thursday. Students must arrive 10 minutes before the "
                "session starts. Attendance below 75 percent may block "
                "the final certificate. The monthly fee is due by the "
                "10th of each month. Refund policy: a full refund is "
                "available within the first 7 days of a course, a 50 "
                "percent refund within the first 14 days, and no refund "
                "after 14 days. To request a refund, contact the branch "
                "manager with your student ID. Certificates are issued "
                "after course completion and full fee payment.")})

        self.stdout.write(self.style.SUCCESS(
            "Demo data ready. Logins (password for all: demo12345): "
            "superadmin, company_admin, branch_manager, trainer, "
            "student1, student2, student3, guardian. "
            "Roster ID S-100 is free to register."))
