"""Create/refresh company-based demo data.

Safe to run more than once. Also upgrades the old demo data in place:
student1..3 -> employee1..3, guardian -> team_lead, and the old demo
institute/company/document/billing wording becomes company wording,
so a redeploy with seed_demo in the build command refreshes the
live demo without losing rows.

Demo password: set the DEMO_PASSWORD environment variable (Render
dashboard only, never in code/GitHub/chat) and every seed run
creates/updates all demo users with that password, so changing it
on Render and redeploying rotates the demo logins. Without
DEMO_PASSWORD, new demo users get the local-dev default and a
warning is logged; existing passwords are left untouched.
"""
import logging
import os
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import (Alert, Attendance, Branch, Company, Course, Document,
                         Fee, RosterEntry, Session, SubscriptionPlan)

logger = logging.getLogger(__name__)
User = get_user_model()
R = User.Role
# Local-dev default only, used when DEMO_PASSWORD is not set. On
# Render, DEMO_PASSWORD must be set so demo logins are not public.
DEFAULT_PASSWORD = "demo12345"

LEGACY_USERNAMES = {
    "student1": "employee1",
    "student2": "employee2",
    "student3": "employee3",
    "guardian": "team_lead",
}


class Command(BaseCommand):
    help = ("Create/refresh demo company, branches, employees, training "
            "sessions, training billing and company policy document")

    def handle(self, *args, **options):
        demo_password = os.environ.get("DEMO_PASSWORD", "").strip()
        if demo_password:
            password = demo_password
        else:
            password = DEFAULT_PASSWORD
            warning = (
                "DEMO_PASSWORD env var is not set: new demo users get "
                "the public local-dev default password and existing "
                "demo passwords are left unchanged. Set DEMO_PASSWORD "
                "in the Render Environment (never in code/GitHub/chat) "
                "before using this anywhere public.")
            logger.warning(warning)
            self.stdout.write(self.style.WARNING(warning))
        for name, price, branches, users in [
                ("Free", 0, 1, 20), ("Basic", 1500, 3, 100),
                ("Pro", 3000, 10, 500)]:
            SubscriptionPlan.objects.get_or_create(
                name=name, defaults={"price_bdt": price,
                                     "max_branches": branches,
                                     "max_users": users})
        pro = SubscriptionPlan.objects.get(name="Pro")

        # Rename the old demo company in place if it exists.
        if not Company.objects.filter(
                name="EduPulse Demo Company").exists():
            Company.objects.filter(name="EduPulse Demo Institute").update(
                name="EduPulse Demo Company")
        company = Company.objects.filter(
            name="EduPulse Demo Company").order_by("id").first()
        if company is None:
            company = Company.objects.create(
                name="EduPulse Demo Company", plan=pro)
        if company.plan_id != pro.id:
            company.plan = pro
            company.save(update_fields=["plan"])
        other, _ = Company.objects.get_or_create(
            name="Other Demo Company",
            defaults={"plan": SubscriptionPlan.objects.get(name="Basic")})
        # Rename old demo branches in place (keeps users/sessions).
        for old_name, new_name in [
                ("Main Branch", "Head Office — Sales"),
                ("North Branch", "North Branch — Support & Engineering")]:
            old_branch = Branch.objects.filter(
                company=company, name=old_name).first()
            if old_branch and not Branch.objects.filter(
                    company=company, name=new_name).exists():
                old_branch.name = new_name
                old_branch.save(update_fields=["name"])
        main, _ = Branch.objects.get_or_create(
            company=company, name="Head Office — Sales",
            defaults={"location": "Dhaka"})
        north, _ = Branch.objects.get_or_create(
            company=company, name="North Branch — Support & Engineering",
            defaults={"location": "Uttara"})
        Branch.objects.get_or_create(company=other, name="Other Branch")

        # Rename legacy demo usernames in place (keeps their data).
        for old, new in LEGACY_USERNAMES.items():
            legacy = User.objects.filter(username=old).first()
            if legacy and not User.objects.filter(username=new).exists():
                legacy.username = new
                legacy.save(update_fields=["username"])

        def make_user(username, role, comp=company, branch=None,
                      person_id="", progress=0, linked=None,
                      superuser=False, first_name=""):
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"role": role, "company": comp, "branch": branch,
                          "person_id": person_id,
                          "progress_percent": progress,
                          "linked_student": linked,
                          "first_name": first_name or username.replace(
                              "_", " ").title(),
                          "is_staff": superuser,
                          "is_superuser": superuser})
            # Refresh demo fields on every run so old demo rows pick up
            # the new company-based labels/roles.
            user.role = role
            user.company = comp
            user.branch = branch
            user.person_id = person_id
            user.progress_percent = progress
            user.linked_student = linked
            if first_name:
                user.first_name = first_name
            user.is_staff = superuser
            user.is_superuser = superuser
            if created or demo_password:
                # With DEMO_PASSWORD set, every seed run rotates all
                # demo users to it; without it, existing passwords
                # stay as they are.
                user.set_password(password)
            user.save()
            return user

        make_user("superadmin", R.SUPER_ADMIN, comp=None, superuser=True,
                  first_name="Super Admin")
        make_user("company_admin", R.COMPANY_ADMIN,
                  first_name="Company Admin")
        make_user("branch_manager", R.BRANCH_MANAGER, branch=main,
                  first_name="Branch Manager")
        trainer = make_user("trainer", R.TRAINER, branch=main,
                            person_id="T-001", first_name="Lead Trainer")
        employee1 = make_user("employee1", R.EMPLOYEE, branch=main,
                              person_id="E-001", progress=72,
                              first_name="Arif Rahman (Sales)")
        employee2 = make_user("employee2", R.EMPLOYEE, branch=main,
                              person_id="E-002", progress=45,
                              first_name="Nusrat Jahan (Support)")
        employee3 = make_user("employee3", R.EMPLOYEE, branch=north,
                              person_id="E-003", progress=88,
                              first_name="Tanvir Hasan (Engineering)")
        make_user("team_lead", R.TEAM_LEAD, branch=main, linked=employee1,
                  first_name="Sales Team Lead")
        make_user("other_admin", R.COMPANY_ADMIN, comp=other,
                  first_name="Other Company Admin")

        # Roster: rename the old free demo ID, then ensure E-100 exists.
        RosterEntry.objects.filter(
            company=company, person_id="S-100").update(
                person_id="E-100", full_name="New Demo Employee",
                role=R.EMPLOYEE)
        RosterEntry.objects.get_or_create(
            company=company, person_id="E-100",
            defaults={"branch": main, "full_name": "New Demo Employee",
                      "role": R.EMPLOYEE})

        # Training programs (rename old course titles in place).
        Course.objects.filter(
            company=company, title="Python for Beginners").update(
                title="Sales Data Skills with Python")
        Course.objects.filter(
            company=company, title="Django Web Development").update(
                title="Engineering Onboarding: Django Systems")
        sales_program, _ = Course.objects.get_or_create(
            company=company, title="Sales Data Skills with Python",
            defaults={"branch": main,
                      "description": "Python, Pandas and sales reporting "
                                     "for the Sales department."})
        eng_program, _ = Course.objects.get_or_create(
            company=company, title="Engineering Onboarding: Django Systems",
            defaults={"branch": north,
                      "description": "Build and deploy company Django "
                                     "systems (Engineering department)."})

        now = timezone.now()
        live, _ = Session.objects.get_or_create(
            company=company, branch=main, course=sales_program,
            starts_at=now.replace(minute=0, second=0, microsecond=0)
            - timedelta(minutes=30),
            defaults={"trainer": trainer, "room_or_link": "Training Room 1",
                      "ends_at": now + timedelta(minutes=60)})
        if live.ends_at < now:  # keep the demo session live on re-seed
            live.starts_at = now - timedelta(minutes=30)
            live.ends_at = now + timedelta(minutes=60)
            live.status = Session.Status.SCHEDULED
            live.save(update_fields=["starts_at", "ends_at", "status"])
        live.students.set([employee1, employee2])
        Attendance.objects.get_or_create(
            session=live, student=employee1, defaults={"present": True})
        Attendance.objects.get_or_create(
            session=live, student=employee2, defaults={"present": False})

        later, _ = Session.objects.get_or_create(
            company=company, branch=north, course=eng_program,
            starts_at=now.replace(minute=0, second=0, microsecond=0)
            + timedelta(hours=3),
            defaults={"trainer": trainer,
                      "room_or_link": "https://meet.example.com/engineering",
                      "ends_at": now + timedelta(hours=5)})
        later.students.set([employee3])

        # Training billing (rename old fee titles in place).
        Fee.objects.filter(company=company, title="Monthly fee").update(
            title="Monthly training billing")
        today = timezone.localdate()
        Fee.objects.get_or_create(
            company=company, student=employee1,
            title="Monthly training billing",
            due_date=today - timedelta(days=5),
            defaults={"branch": main, "amount_bdt": 3000, "paid": False})
        Fee.objects.get_or_create(
            company=company, student=employee2,
            title="Monthly training billing",
            due_date=today + timedelta(days=7),
            defaults={"branch": main, "amount_bdt": 3000, "paid": False})
        Fee.objects.get_or_create(
            company=company, student=employee3,
            title="Monthly training billing",
            due_date=today,
            defaults={"branch": north, "amount_bdt": 4500, "paid": True,
                      "paid_at": now})

        policy_text = (
            "EduPulse Demo Company training policy. Training sessions "
            "run Saturday to Thursday for the Sales, Support and "
            "Engineering departments. Employees must join 10 minutes "
            "before the session starts. Attendance below 75 percent "
            "may block the training completion certificate. Monthly "
            "training billing is due by the 10th of each month. "
            "Refund policy: a full refund is available within the "
            "first 7 days of a training program, a 50 percent refund "
            "within the first 14 days, and no refund after 14 days. "
            "To request a refund, contact your branch manager with "
            "your employee ID. Certificates are issued after program "
            "completion and full training billing payment.")
        Document.objects.filter(
            company=company,
            title="Institute Rules and Refund Policy").update(
                title="Company Training Policy and Refund Rules",
                text=policy_text)
        if not Document.objects.filter(
                company=company,
                title="Company Training Policy and Refund Rules").exists():
            Document.objects.create(
                company=company,
                title="Company Training Policy and Refund Rules",
                text=policy_text)

        # Refresh wording in any alerts generated from the old demo.
        for alert in Alert.objects.filter(company=company):
            message = (alert.message
                       .replace("Overdue fee:", "Overdue training billing:")
                       .replace("Monthly fee", "Monthly training billing")
                       .replace("student1", "employee1")
                       .replace("student2", "employee2")
                       .replace("student3", "employee3")
                       .replace("No session scheduled",
                                "No training session scheduled")
                       .replace("Session starting soon:",
                                "Training session starting soon:"))
            if message != alert.message:
                alert.message = message
                alert.save(update_fields=["message"])

        source = ("from DEMO_PASSWORD env var" if demo_password
                  else "local-dev default (DEMO_PASSWORD not set)")
        self.stdout.write(self.style.SUCCESS(
            f"Demo data ready. Logins (password {source}, never "
            "printed): superadmin, company_admin, branch_manager, "
            "trainer, employee1, employee2, employee3, team_lead. "
            "Roster ID E-100 is free to register."))
