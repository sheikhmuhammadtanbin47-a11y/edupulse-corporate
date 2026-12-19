import io
import json
import os
import shutil
import tempfile
import urllib.error
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .ai import answer_question, retrieve
from .alerts import generate_alerts
from .models import (Alert, Attendance, Branch, Company, Course, Document,
                     Fee, RosterEntry, Session)

User = get_user_model()
R = User.Role


class EduPulseTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Alpha Company")
        self.other = Company.objects.create(name="Beta Company")
        self.main = Branch.objects.create(company=self.company, name="Main")
        self.north = Branch.objects.create(company=self.company, name="North")
        self.other_branch = Branch.objects.create(
            company=self.other, name="Beta Branch")

        def make(username, role, company=self.company, branch=None, **kw):
            return User.objects.create_user(
                username=username, password="test12345", role=role,
                company=company, branch=branch, **kw)

        self.super_admin = make("root", R.SUPER_ADMIN, company=None)
        self.admin = make("alpha_admin", R.COMPANY_ADMIN)
        self.manager = make("main_manager", R.BRANCH_MANAGER, branch=self.main)
        self.trainer = make("trainer1", R.TRAINER, branch=self.main)
        self.employee = make("employee_a", R.EMPLOYEE, branch=self.main,
                            person_id="E-1")
        self.employee2 = make("employee_b", R.EMPLOYEE, branch=self.north,
                             person_id="E-2")
        self.team_lead = make("team_lead_a", R.TEAM_LEAD, branch=self.main,
                             linked_student=self.employee)
        self.other_employee = make("beta_employee", R.EMPLOYEE,
                                  company=self.other,
                                  branch=self.other_branch, person_id="B-1")

        self.course = Course.objects.create(
            company=self.company, branch=self.main, title="Python Basics")
        now = timezone.now()
        self.live_session = Session.objects.create(
            company=self.company, branch=self.main, course=self.course,
            trainer=self.trainer, room_or_link="Room 1",
            starts_at=now - timedelta(minutes=30),
            ends_at=now + timedelta(minutes=30))
        self.live_session.students.set([self.employee])
        self.future_session = Session.objects.create(
            company=self.company, branch=self.north, course=self.course,
            trainer=self.trainer,
            starts_at=now + timedelta(days=1),
            ends_at=now + timedelta(days=1, hours=2))
        self.future_session.students.set([self.employee2])

    # 1. company isolation
    def test_company_isolation_people(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("people"))
        self.assertContains(response, "employee_a")
        self.assertNotContains(response, "beta_employee")

    def test_super_admin_sees_all_companies(self):
        self.client.force_login(self.super_admin)
        response = self.client.get(reverse("people"))
        self.assertContains(response, "employee_a")
        self.assertContains(response, "beta_employee")

    # 2. role access
    def test_branch_manager_only_own_branch(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("people"))
        self.assertContains(response, "employee_a")
        self.assertNotContains(response, "employee_b")

    def test_employee_only_own_billing(self):
        Fee.objects.create(company=self.company, branch=self.main,
                           student=self.employee, amount_bdt=1000,
                           due_date=timezone.localdate())
        Fee.objects.create(company=self.company, branch=self.north,
                           student=self.employee2, amount_bdt=2000,
                           due_date=timezone.localdate())
        self.client.force_login(self.employee)
        response = self.client.get(reverse("billing"))
        self.assertContains(response, "BDT 1000")
        self.assertNotContains(response, "BDT 2000")

    def test_team_lead_only_linked_member(self):
        self.client.force_login(self.team_lead)
        response = self.client.get(reverse("people"))
        self.assertContains(response, "employee_a")
        self.assertNotContains(response, "employee_b")
        self.assertNotContains(response, "beta_employee")

    def test_trainer_cannot_see_other_company_session(self):
        other_course = Course.objects.create(
            company=self.other, title="Beta Secret Program")
        beta_session = Session.objects.create(
            company=self.other, branch=self.other_branch,
            course=other_course, starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(hours=1))
        self.client.force_login(self.trainer)
        response = self.client.get(
            reverse("session_detail", args=[beta_session.id]))
        self.assertEqual(response.status_code, 404)

    # 3. roster registration
    def test_roster_registration_works(self):
        RosterEntry.objects.create(
            company=self.company, branch=self.main, person_id="E-99",
            full_name="New Employee", role=R.EMPLOYEE)
        response = self.client.post(reverse("register"), {
            "person_id": "E-99", "username": "new_employee",
            "password": "secret123"})
        self.assertRedirects(response, reverse("dashboard"))
        user = User.objects.get(username="new_employee")
        self.assertEqual(user.company, self.company)
        self.assertEqual(user.role, R.EMPLOYEE)
        self.assertTrue(RosterEntry.objects.get(person_id="E-99").claimed)

    def test_registration_rejected_without_roster(self):
        response = self.client.post(reverse("register"), {
            "person_id": "NOPE-1", "username": "intruder",
            "password": "secret123"})
        self.assertContains(response, "not on the approved roster")
        self.assertFalse(User.objects.filter(username="intruder").exists())

    # 4. attendance
    def test_attendance_marking(self):
        self.client.force_login(self.trainer)
        response = self.client.post(
            reverse("session_detail", args=[self.live_session.id]),
            {f"present_{self.employee.id}": "on"})
        self.assertEqual(response.status_code, 302)
        record = Attendance.objects.get(session=self.live_session,
                                        student=self.employee)
        self.assertTrue(record.present)
        self.assertEqual(self.employee.attendance_percent(), 100)

    # 5. overdue training billing alert
    def test_overdue_billing_alert_generated_once(self):
        Fee.objects.create(
            company=self.company, branch=self.main, student=self.employee,
            title="Monthly training billing", amount_bdt=3000,
            due_date=timezone.localdate() - timedelta(days=3))
        first = generate_alerts(self.company)
        second = generate_alerts(self.company)
        overdue = Alert.objects.filter(kind=Alert.Kind.OVERDUE_FEE)
        self.assertEqual(overdue.count(), 1)
        self.assertTrue(any(a.kind == Alert.Kind.OVERDUE_FEE for a in first))
        self.assertFalse(any(a.kind == Alert.Kind.OVERDUE_FEE for a in second))

    # 6. document retrieval without API key
    def test_document_retrieval_answer_without_key(self):
        doc = Document.objects.create(
            company=self.company, title="Refund Policy",
            text=("Refund policy: a full refund is available within the "
                  "first 7 days of a training program. After 14 days there is no "
                  "refund. Contact the branch manager to request one."))
        hits = retrieve("What is the refund policy?", [doc])
        self.assertTrue(hits)
        with mock.patch.dict(os.environ, {}, clear=True):
            answer = answer_question("What is the refund policy?", [doc])
        self.assertIn("refund", answer.lower())
        self.assertIn("7 days", answer)

    def test_ai_bot_page_scoped_to_company(self):
        Document.objects.create(
            company=self.other, title="Beta Secret",
            text="Beta company secret refund rule is 99 days.")
        self.client.force_login(self.employee)
        with mock.patch.dict(os.environ, {}, clear=True):
            response = self.client.post(reverse("ai_bot"), {
                "question": "What is the refund rule?"})
        self.assertNotContains(response, "99 days")

    # 7. live session detection
    def test_live_session_detection(self):
        self.assertTrue(self.live_session.is_live)
        self.assertFalse(self.future_session.is_live)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "LIVE")
        self.assertContains(response, "Python Basics")

    def test_dashboard_summary_and_ai_page_load(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("ai_bot")).status_code, 200)
        with mock.patch.dict(os.environ, {}, clear=True):
            response = self.client.post(reverse("dashboard"),
                                        {"action": "summary"})
        self.assertContains(response, "Daily summary")

    # company-based wording: no student/institute language in UI
    def test_company_based_wording_no_student_language(self):
        self.assertEqual(R.EMPLOYEE.label, "Employee")
        self.assertEqual(R.TEAM_LEAD.label, "Team Lead")
        for name in ("login", "register"):
            html = self.client.get(reverse(name)).content.decode().lower()
            self.assertNotIn("student", html)
            self.assertNotIn("institute", html)
            self.assertNotIn("guardian", html)
        self.client.force_login(self.admin)
        for name in ("dashboard", "people", "billing", "sessions",
                     "alerts", "ai_bot", "company", "roster"):
            html = self.client.get(reverse(name)).content.decode().lower()
            self.assertNotIn("student", html, name)
            self.assertNotIn("institute", html, name)
            self.assertNotIn("guardian", html, name)
        html = self.client.get(reverse("people")).content.decode()
        self.assertIn("Employees", html)
        self.assertIn("Team Lead", html)

    # 8. login required
    def test_dashboard_requires_login(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)


PNG_BYTES = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="edupulse-test-media-"))
class AvatarTests(TestCase):
    """Animated AI avatar: consent, validation, upload, remove."""

    def setUp(self):
        self.company = Company.objects.create(name="Avatar Co")
        self.user = User.objects.create_user(
            username="avatar_user", password="test12345",
            role=R.COMPANY_ADMIN, company=self.company)
        self.client.force_login(self.user)

    def tearDown(self):
        from django.conf import settings
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def _png(self, name="me.png"):
        return SimpleUploadedFile(name, PNG_BYTES, content_type="image/png")

    def test_upload_requires_consent(self):
        response = self.client.post(reverse("avatar_upload"),
                                    {"avatar": self._png()}, follow=True)
        self.assertContains(response, "tick the consent box")
        self.user.refresh_from_db()
        self.assertFalse(self.user.avatar)

    def test_upload_rejects_non_image(self):
        fake = SimpleUploadedFile("evil.png", b"not an image at all",
                                  content_type="image/png")
        response = self.client.post(
            reverse("avatar_upload"),
            {"avatar": fake, "consent": "on"}, follow=True)
        self.assertContains(response, "not a JPG, PNG, WEBP or GIF")
        self.user.refresh_from_db()
        self.assertFalse(self.user.avatar)

    def test_upload_rejects_oversize(self):
        big = SimpleUploadedFile(
            "big.png", PNG_BYTES + b"\x00" * (2 * 1024 * 1024),
            content_type="image/png")
        response = self.client.post(
            reverse("avatar_upload"),
            {"avatar": big, "consent": "on"}, follow=True)
        self.assertContains(response, "too large")
        self.user.refresh_from_db()
        self.assertFalse(self.user.avatar)

    def test_upload_success_and_remove(self):
        response = self.client.post(
            reverse("avatar_upload"),
            {"avatar": self._png(), "consent": "on"}, follow=True)
        self.assertContains(response, "Avatar updated")
        self.user.refresh_from_db()
        self.assertTrue(self.user.avatar)
        self.assertIsNotNone(self.user.avatar_consent_at)
        self.assertTrue(os.path.exists(self.user.avatar.path))

        response = self.client.post(reverse("avatar_remove"), follow=True)
        self.assertContains(response, "Avatar removed")
        self.user.refresh_from_db()
        self.assertFalse(self.user.avatar)
        self.assertIsNone(self.user.avatar_consent_at)

    def test_ai_page_shows_avatar_and_voice_controls(self):
        response = self.client.get(reverse("ai_bot"))
        self.assertContains(response, "Change avatar")
        self.assertContains(response, "This is my photo or I have "
                                      "permission to use it")
        self.assertContains(response, "Voice reply")
        self.assertContains(response, "micBtn")
        self.assertContains(response, "SpeechRecognition")
        self.assertContains(response, "speechSynthesis")

    def test_question_box_clears_and_input_stays_sticky(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            response = self.client.post(reverse("ai_bot"), {
                "question": "Who is absent today?"})
        # asked question shows as a chat bubble, box itself is empty
        self.assertContains(response, "Who is absent today?")
        self.assertContains(
            response, 'id="questionInput" value=""')
        self.assertNotContains(
            response, 'value="Who is absent today?"')
        # sticky input bar + internally scrolling chat log
        self.assertContains(response, "ask-card")
        self.assertContains(response, "position:sticky")
        self.assertContains(response, 'id="chatLog"')
        self.assertContains(response, "overflow-y:auto")
        self.assertContains(response, "chatLog.scrollTop")
        self.assertContains(response, "input.value=''")
        self.assertContains(response, "preventScroll:true")
        # Muse-style window: fills viewport, latest answer auto-shown
        # right above the input with no manual page scrolling
        self.assertContains(response, "chat-window")
        self.assertContains(response, "height:100dvh")
        self.assertContains(response, "scrollChatToBottom")
        self.assertContains(response, "chatLog.scrollHeight")
        self.assertContains(response, "Thinking...")
        # compact top control box, bigger readable chat text
        self.assertContains(response, "top-controls")
        self.assertContains(response, "width:40px;height:40px")
        self.assertContains(response, "font-size:16.5px")
        self.assertContains(response, "line-height:1.65")

    def test_avatar_upload_requires_login(self):
        self.client.logout()
        response = self.client.post(reverse("avatar_upload"),
                                    {"avatar": self._png(),
                                     "consent": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)


class AIUpgradeTests(TestCase):
    """Gemini 3.x brain: fallback chain, language, live data, history."""

    def setUp(self):
        self.company = Company.objects.create(name="Alpha Company")
        self.other = Company.objects.create(name="Beta Company")
        self.main = Branch.objects.create(company=self.company, name="Main")
        self.other_branch = Branch.objects.create(
            company=self.other, name="Beta Branch")
        self.admin = User.objects.create_user(
            username="alpha_admin", password="secret123",
            role=R.COMPANY_ADMIN, company=self.company)
        self.employee = User.objects.create_user(
            username="employee_a", password="secret123", role=R.EMPLOYEE,
            company=self.company, branch=self.main, progress_percent=40)
        self.beta_employee = User.objects.create_user(
            username="beta_employee", password="secret123", role=R.EMPLOYEE,
            company=self.other, branch=self.other_branch)
        course = Course.objects.create(company=self.company,
                                       title="Python Basics")
        now = timezone.now()
        self.live = Session.objects.create(
            company=self.company, branch=self.main, course=course,
            starts_at=now - timedelta(minutes=10),
            ends_at=now + timedelta(minutes=50))
        self.live.students.set([self.employee])
        Attendance.objects.create(session=self.live,
                                  student=self.employee, present=False)
        Fee.objects.create(
            company=self.company, branch=self.main, student=self.employee,
            amount_bdt=3000,
            due_date=timezone.localdate() - timedelta(days=2))
        Fee.objects.create(
            company=self.other, branch=self.other_branch,
            student=self.beta_employee, amount_bdt=9999,
            due_date=timezone.localdate() - timedelta(days=2))

    def test_gemini_fallback_order_and_config(self):
        from . import ai
        calls = []

        def fake_post(url, payload, headers, timeout=30):
            calls.append((url, payload, headers, timeout))
            if "generativelanguage.googleapis.com" in url:
                raise RuntimeError("quota")
            return {"choices": [{"message": {"content": "groq answer"}}]}

        env = {"GEMINI_API_KEY": "test-gemini", "GROQ_API_KEY": "test-groq"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ai, "_post_json", fake_post):
            result = ai.ask_ai("hello")
        self.assertEqual(result, "groq answer")
        self.assertIn("gemini-3.8-flash:generateContent", calls[0][0])
        self.assertIn("gemini-3.5-flash-lite:generateContent", calls[1][0])
        self.assertIn("gemini-2.5-flash:generateContent", calls[2][0])
        self.assertIn("groq.com", calls[3][0])
        self.assertEqual(calls[0][2], {"x-goog-api-key": "test-gemini"})
        self.assertTrue(all(call[3] == ai.AI_TIMEOUT_SECONDS
                            for call in calls))
        self.assertEqual(calls[0][1]["generationConfig"]["temperature"], 0.4)
        # Gemini 3.x: thinkingLevel dialect, headroom for thinking tokens.
        for call in calls[:2]:
            self.assertEqual(
                call[1]["generationConfig"]["thinkingConfig"],
                {"thinkingLevel": "low"})
            self.assertEqual(
                call[1]["generationConfig"]["maxOutputTokens"], 2048)
        # Gemini 2.5 (old keys): thinkingBudget dialect, thinking off.
        self.assertEqual(
            calls[2][1]["generationConfig"]["thinkingConfig"],
            {"thinkingBudget": 0})
        self.assertEqual(
            calls[2][1]["generationConfig"]["maxOutputTokens"], 800)

    def test_gemini_model_override_first_and_thinking_config(self):
        from . import ai
        with mock.patch.dict(os.environ,
                             {"GEMINI_MODEL": "models/gemini-3.5-flash-lite"},
                             clear=True):
            self.assertEqual(ai._gemini_models(), [
                "gemini-3.5-flash-lite", "gemini-3.8-flash",
                "gemini-2.5-flash"])
        self.assertEqual(ai._thinking_config("gemini-3.8-flash"),
                         {"thinkingLevel": "low"})
        self.assertEqual(ai._thinking_config("gemini-3.5-flash-lite"),
                         {"thinkingLevel": "low"})
        self.assertEqual(ai._thinking_config("gemini-2.5-flash"),
                         {"thinkingBudget": 0})
        self.assertIsNone(ai._thinking_config("gemini-2.5-flash-lite"))
        self.assertIsNone(ai._thinking_config("gemini-2.0-flash"))
        self.assertIsNone(ai._thinking_config("some-other-model"))

    def test_system_prompt_language_and_no_invent(self):
        from . import ai
        self.assertIn("Banglish", ai.SYSTEM_PROMPT)
        self.assertIn("Bangla script", ai.SYSTEM_PROMPT)
        self.assertIn("Never invent", ai.SYSTEM_PROMPT)
        self.assertEqual(ai.detect_language("ajke ke absent?"), "bn")
        self.assertEqual(ai.detect_language("আজকে কে absent?"), "bn")
        self.assertEqual(ai.detect_language("Who is absent today?"), "en")

    def test_company_context_live_data_and_isolation(self):
        from .views import build_company_context
        context = build_company_context(self.admin)
        self.assertIn("LIVE NOW", context)
        self.assertIn("Python Basics", context)
        self.assertIn("employee_a", context)       # absent + overdue
        self.assertIn("BDT 3000", context)
        self.assertNotIn("beta_employee", context)  # other company
        self.assertNotIn("9999", context)

    def test_history_passed_to_gemini(self):
        from . import ai
        captured = {}

        def fake_post(url, payload, headers, timeout=30):
            captured.update(payload)
            return {"candidates": [{"content": {"parts": [
                {"text": "follow-up answer"}]}}]}

        history = [{"role": "user", "text": "ajke ke absent?"},
                   {"role": "assistant", "text": "employee_a absent."}]
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"},
                             clear=True), \
                mock.patch.object(ai, "_post_json", fake_post):
            result = ai.ask_ai("tar fee koto baki?", history=history)
        self.assertEqual(result, "follow-up answer")
        roles = [c["role"] for c in captured["contents"]]
        self.assertEqual(roles, ["user", "model", "user"])
        self.assertIn("employee_a absent",
                      captured["contents"][1]["parts"][0]["text"])

    def test_no_key_answer_uses_company_data(self):
        self.client.force_login(self.admin)
        with mock.patch.dict(os.environ, {}, clear=True):
            response = self.client.post(reverse("ai_bot"), {
                "question": "ajke kar fee baki?"})
        self.assertContains(response, "employee_a")
        self.assertContains(response, "3000")
        self.assertNotContains(response, "9999")
        # conversation memory stored in session
        self.assertEqual(len(self.client.session["ai_history"]), 2)

    def test_gemini_403_header_falls_back_to_query_auth(self):
        from . import ai
        secret = "AQ.test-secret-value"
        calls = []

        def fake_post(url, payload, headers, timeout=30):
            calls.append((url, headers))
            if len(calls) == 1:
                raise ai.AIRequestError(
                    403, f"Permission denied for {secret}")
            return {"candidates": [{"content": {"parts": [
                {"text": "query auth answer"}]}}]}

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": secret},
                             clear=True), \
                mock.patch.object(ai, "_post_json", fake_post), \
                self.assertLogs("core.ai", level="WARNING") as logs:
            result = ai.ask_ai("hello")
        self.assertEqual(result, "query auth answer")
        self.assertEqual(calls[0][1], {"x-goog-api-key": secret})
        self.assertIn("gemini-3.8-flash:generateContent?key=", calls[1][0])
        self.assertEqual(calls[1][1], {})
        log_text = "\n".join(logs.output)
        self.assertIn("provider=Gemini", log_text)
        self.assertIn("model=gemini-3.8-flash", log_text)
        self.assertIn("status=403", log_text)
        self.assertNotIn(secret, log_text)

    def test_provider_error_body_is_parsed_and_redacted(self):
        from . import ai
        secret = "AQ.test-secret-value"
        body = json.dumps({"error": {
            "code": 403,
            "message": f"Generative Language API is disabled for {secret}",
            "status": "PERMISSION_DENIED",
            "details": [{"reason": "SERVICE_DISABLED"}],
        }}).encode()
        error = urllib.error.HTTPError(
            f"https://example.test/models/x:generateContent?key={secret}",
            403, "Forbidden", hdrs=None, fp=io.BytesIO(body))
        with mock.patch.object(ai.urllib.request, "urlopen",
                               side_effect=error):
            with self.assertRaises(ai.AIRequestError) as raised:
                ai._post_json(
                    f"https://example.test/models/x:generateContent"
                    f"?key={secret}", {}, {})
        self.assertEqual(raised.exception.status, 403)
        self.assertIn("Generative Language API is disabled",
                      raised.exception.message)
        self.assertIn("SERVICE_DISABLED", raised.exception.message)
        self.assertNotIn(secret, raised.exception.message)

    def test_diagnostic_only_for_company_admin(self):
        from . import ai
        secret = "AQ.admin-diagnostic-secret"
        reason = "Generative Language API has not been used in project"

        def fake_post(url, payload, headers, timeout=30):
            raise ai.AIRequestError(403, f"{reason} for {secret}")

        env = {"GEMINI_API_KEY": secret}
        self.client.force_login(self.admin)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ai, "_post_json", fake_post), \
                self.assertLogs("core.ai", level="WARNING") as logs:
            response = self.client.post(reverse("ai_bot"), {
                "question": "Who is absent today?"})
        self.assertContains(response, "Diagnostic:")
        self.assertContains(response, "Gemini gemini-3.8-flash")
        self.assertContains(response, "HTTP 403")
        self.assertContains(response, reason)
        self.assertContains(
            response, "Groq backup not configured (GROQ_API_KEY missing)")
        self.assertNotContains(response, secret)
        self.assertNotIn(secret, "\n".join(logs.output))

        self.client.force_login(self.employee)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ai, "_post_json", fake_post):
            response = self.client.post(reverse("ai_bot"), {
                "question": "Who is absent today?"})
        self.assertContains(
            response, "Sorry, the AI service could not be reached")
        self.assertNotContains(response, "Diagnostic:")
        self.assertNotContains(response, reason)
        self.assertNotContains(response, "Groq backup not configured")
        self.assertNotContains(response, secret)

    def test_free_provider_chain_order_headers_and_history(self):
        from . import ai
        calls = []

        def fake_post(url, payload, headers, timeout=30):
            calls.append((url, payload, headers, timeout))
            if "mistral.ai" in url:
                return {"choices": [{"message": {
                    "content": "mistral answer"}}]}
            raise ai.AIRequestError(429, "quota for sk-or-secretvalue123")

        env = {
            "GEMINI_API_KEY": "gemini-secret",
            "GROQ_API_KEY": "gsk_groqsecret123",
            "CEREBRAS_API_KEY": "csk-cerebrassecret123",
            "OPENROUTER_API_KEY": "sk-or-secretvalue123",
            "MISTRAL_API_KEY": "mistral-secret",
        }
        history = [{"role": "user", "text": "ajke ke absent?"},
                   {"role": "assistant", "text": "employee_a absent."}]
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ai, "_post_json", fake_post), \
                self.assertLogs("core.ai", level="WARNING") as logs:
            result = ai.ask_ai("tar fee koto?", history=history)
        self.assertEqual(result, "mistral answer")
        urls = [c[0] for c in calls]
        # Gemini models first, then Groq, Cerebras, OpenRouter, Mistral.
        self.assertIn("gemini-3.8-flash", urls[0])
        self.assertIn("api.groq.com", urls[3])
        self.assertIn("api.cerebras.ai", urls[4])
        self.assertIn("openrouter.ai", urls[5])
        self.assertIn("api.mistral.ai", urls[6])
        models = [c[1].get("model") for c in calls[3:]]
        self.assertEqual(models, [
            "llama-3.3-70b-versatile", "llama-3.3-70b",
            "deepseek/deepseek-chat-v3-0324:free",
            "mistral-small-latest"])
        # OpenRouter identification headers.
        self.assertEqual(calls[5][2]["X-Title"], "EduPulse Corporate")
        self.assertIn("HTTP-Referer", calls[5][2])
        # Same system prompt + history + question for backups.
        for call in calls[3:]:
            roles = [m["role"] for m in call[1]["messages"]]
            self.assertEqual(roles, ["system", "user", "assistant", "user"])
            self.assertIn("Banglish", call[1]["messages"][0]["content"])
            self.assertEqual(call[3], ai.AI_TIMEOUT_SECONDS)
        log_text = "\n".join(logs.output)
        for secret in env.values():
            self.assertNotIn(secret, log_text)

    def test_missing_backup_keys_diagnostics_and_model_overrides(self):
        from . import ai

        def fake_post(url, payload, headers, timeout=30):
            raise ai.AIRequestError(500, "down")

        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(ai, "_post_json", fake_post):
            answer, diagnostics = ai.ask_ai_with_diagnostics("hello")
        self.assertEqual(answer, "")
        joined = "; ".join(diagnostics)
        for missing in ("GEMINI_API_KEY missing", "GROQ_API_KEY missing",
                        "CEREBRAS_API_KEY missing",
                        "OPENROUTER_API_KEY missing",
                        "MISTRAL_API_KEY missing"):
            self.assertIn(missing, joined)
        self.assertFalse(ai._has_any_key())

        captured = {}

        def cerebras_ok(url, payload, headers, timeout=30):
            captured.update(payload)
            return {"choices": [{"message": {"content": "cerebras ok"}}]}

        env = {"CEREBRAS_API_KEY": "csk-test12345678",
               "CEREBRAS_MODEL": "qwen-3-32b"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ai, "_post_json", cerebras_ok):
            self.assertEqual(ai.ask_ai("hello"), "cerebras ok")
        self.assertEqual(captured["model"], "qwen-3-32b")
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(ai._has_any_key())
