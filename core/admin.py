from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (Alert, Attendance, Branch, Company, Course, Document,
                     Fee, RosterEntry, Session, SubscriptionPlan, User)


@admin.register(User)
class EduUserAdmin(UserAdmin):
    list_display = ("username", "role", "company", "branch", "person_id")
    fieldsets = UserAdmin.fieldsets + (
        ("EduPulse", {"fields": ("role", "company", "branch", "person_id",
                                 "progress_percent", "linked_student", "avatar",
                                 "avatar_consent_at")}),)


for model in (SubscriptionPlan, Company, Branch, RosterEntry, Course,
              Session, Attendance, Fee, Document, Alert):
    admin.site.register(model)
