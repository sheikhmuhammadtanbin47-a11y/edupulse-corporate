from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("login/", auth_views.LoginView.as_view(
        template_name="login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("register/", views.register, name="register"),
    path("training-sessions/", views.sessions_page, name="sessions"),
    path("training-sessions/<int:session_id>/", views.session_detail,
         name="session_detail"),
    path("employees/", views.employees_page, name="people"),
    path("training-sessions/<int:session_id>/check-in/", views.check_in,
         name="check_in"),
    path("training-billing/", views.billing_page, name="billing"),
    path("payments/webhook/", views.payment_webhook,
         name="payment_webhook"),
    path("tasks/", views.tasks_page, name="tasks"),
    path("alerts/", views.alerts_page, name="alerts"),
    path("documents/", views.documents_page, name="documents"),
    path("ai/", views.ai_bot, name="ai_bot"),
    path("ai/avatar/", views.avatar_upload, name="avatar_upload"),
    path("ai/avatar/remove/", views.avatar_remove, name="avatar_remove"),
    path("company/", views.company_page, name="company"),
    path("roster/", views.roster_page, name="roster"),
]
