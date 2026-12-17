"""EduPulse Corporate models.

Isolation rule: every data row belongs to a Company (and usually a
Branch). Views filter by the logged-in user's company/branch/role, so
however many companies or branches exist, data never mixes.
"""
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class SubscriptionPlan(models.Model):
    name = models.CharField(max_length=50, unique=True)
    price_bdt = models.PositiveIntegerField(default=0)
    max_branches = models.PositiveIntegerField(default=1)
    max_users = models.PositiveIntegerField(default=20)

    def __str__(self):
        return self.name


class Company(models.Model):
    name = models.CharField(max_length=200)
    plan = models.ForeignKey(SubscriptionPlan, null=True, blank=True,
                             on_delete=models.SET_NULL, related_name="companies")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Branch(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name="branches")
    name = models.CharField(max_length=200)
    location = models.CharField(max_length=200, blank=True)

    class Meta:
        unique_together = ("company", "name")

    def __str__(self):
        return f"{self.company.name} / {self.name}"


class User(AbstractUser):
    class Role(models.TextChoices):
        SUPER_ADMIN = "super_admin", "Super Admin"
        COMPANY_ADMIN = "company_admin", "Company Admin"
        BRANCH_MANAGER = "branch_manager", "Branch Manager"
        TRAINER = "trainer", "Trainer"
        EMPLOYEE = "employee", "Employee"
        TEAM_LEAD = "team_lead", "Team Lead"

    role = models.CharField(max_length=20, choices=Role.choices,
                            default=Role.EMPLOYEE)
    company = models.ForeignKey(Company, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="users")
    branch = models.ForeignKey(Branch, null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="users")
    person_id = models.CharField(max_length=50, blank=True,
                                 help_text="Employee ID from the roster")
    progress_percent = models.PositiveIntegerField(default=0)
    # Animated AI chatbot avatar: the user's own uploaded photo.
    # FileField (not ImageField) keeps dependencies minimal; the
    # upload view validates type/size/magic bytes itself.
    avatar = models.FileField(upload_to="avatars/", null=True, blank=True)
    avatar_consent_at = models.DateTimeField(null=True, blank=True)
    # Team Lead -> the team member they may view
    linked_student = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="team_leads",
        verbose_name="linked team member")

    @property
    def is_super(self):
        return self.role == self.Role.SUPER_ADMIN or self.is_superuser

    def attendance_percent(self):
        records = self.attendance_records.all()
        total = records.count()
        if not total:
            return None
        present = records.filter(present=True).count()
        return round(present * 100 / total)

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


class RosterEntry(models.Model):
    """Admin-approved IDs. Registration only works if the ID is here."""
    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name="roster")
    branch = models.ForeignKey(Branch, null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="roster")
    person_id = models.CharField(max_length=50)
    full_name = models.CharField(max_length=200)
    role = models.CharField(max_length=20, choices=User.Role.choices,
                            default=User.Role.EMPLOYEE)
    claimed = models.BooleanField(default=False)

    class Meta:
        unique_together = ("company", "person_id")

    def __str__(self):
        return f"{self.person_id} - {self.full_name}"


class Course(models.Model):
    """A company training program."""
    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name="courses")
    branch = models.ForeignKey(Branch, null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="courses")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)

    class Meta:
        verbose_name = "training program"
        verbose_name_plural = "training programs"

    def __str__(self):
        return self.title


class Session(models.Model):
    """A training session. Live = start <= now <= end."""
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name="sessions")
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE,
                               related_name="sessions")
    course = models.ForeignKey(Course, on_delete=models.CASCADE,
                               related_name="sessions",
                               verbose_name="training program")
    trainer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True,
                                blank=True, on_delete=models.SET_NULL,
                                related_name="training_sessions")
    room_or_link = models.CharField(max_length=300, blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status.choices,
                              default=Status.SCHEDULED)
    students = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True,
                                      related_name="enrolled_sessions",
                                      verbose_name="employees")

    class Meta:
        ordering = ["starts_at"]
        verbose_name = "training session"
        verbose_name_plural = "training sessions"

    @property
    def is_live(self):
        now = timezone.now()
        return (self.status == self.Status.SCHEDULED
                and self.starts_at <= now <= self.ends_at)

    def __str__(self):
        return f"{self.course.title} @ {self.branch.name} {self.starts_at:%Y-%m-%d %H:%M}"


class Attendance(models.Model):
    session = models.ForeignKey(Session, on_delete=models.CASCADE,
                                related_name="attendance")
    student = models.ForeignKey(settings.AUTH_USER_MODEL,
                                on_delete=models.CASCADE,
                                related_name="attendance_records",
                                verbose_name="employee")
    present = models.BooleanField(default=False)
    marked_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("session", "student")


class Fee(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name="fees")
    branch = models.ForeignKey(Branch, null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="fees")
    student = models.ForeignKey(settings.AUTH_USER_MODEL,
                                on_delete=models.CASCADE, related_name="fees",
                                verbose_name="employee")
    title = models.CharField(max_length=200, default="Monthly training billing")
    amount_bdt = models.PositiveIntegerField()
    due_date = models.DateField()
    paid = models.BooleanField(default=False)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["due_date"]
        verbose_name = "training billing"
        verbose_name_plural = "training billing"

    @property
    def is_overdue(self):
        return not self.paid and self.due_date < timezone.localdate()

    def __str__(self):
        return f"{self.student.username} {self.title} {self.amount_bdt}"


class Document(models.Model):
    """Company document text used by the AI bot (RAG-lite)."""
    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name="documents")
    title = models.CharField(max_length=200)
    text = models.TextField()
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True,
                                    blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class Alert(models.Model):
    class Kind(models.TextChoices):
        ABSENT = "absent", "Absent"
        OVERDUE_FEE = "overdue_fee", "Overdue training billing"
        SESSION_SOON = "session_soon", "Training session starting soon"
        NO_SESSION = "no_session", "No training session today"
        INFO = "info", "Info"

    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name="alerts")
    branch = models.ForeignKey(Branch, null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="alerts")
    kind = models.CharField(max_length=20, choices=Kind.choices,
                            default=Kind.INFO)
    message = models.CharField(max_length=500)
    dedupe_key = models.CharField(max_length=200, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.message
