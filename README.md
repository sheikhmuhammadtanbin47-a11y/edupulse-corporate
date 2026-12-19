# EduPulse Corporate — Company Training & Workforce Monitoring SaaS

A company-based Django SaaS: live monitoring of every branch,
training session, employee and training billing payment in one dashboard, with an AI bot,
automation alerts, proper role management and strict company/branch data
isolation. English UI, dark dashboard style.

## Features

- **Roles:** Super Admin, Company Admin, Branch Manager, Trainer,
  Employee, Team Lead. Every user only sees their own company;
  branch managers only their branch, trainers only their training
  sessions, employees only their own records, team leads only their
  linked team member.
- **Roster-gated registration:** an admin adds approved employee
  IDs to the roster; registration only works with an approved, unclaimed ID.
- **Live monitoring dashboard:** training sessions live now, today's
  training sessions per branch, present/absent, overdue training
  billing, latest alerts. Auto-refreshes.
- **Training sessions & self check-in attendance:** training program,
  trainer, branch, room/link, schedule, enrolled employees. Employees
  tap **Check in** themselves when they arrive (open 30 minutes before
  start until end, enrolled employees only, no duplicates); the
  trainer/admin sees live who arrived and at what time, and can still
  correct mistakes. Sessions complete automatically when their end
  time passes — no manual completion step.
- **Employees:** progress % (auto-updated from attended / completed
  sessions), attendance %, overdue training billing count per employee.
- **Training billing & simple payment confirmation:** due dates,
  overdue list, income collected today / this month. An employee who
  paid by bKash/Nagad/bank submits the transaction ID; the status
  shows **Pending verification** instantly, the admin verifies with
  one tap, and it shows **Paid** everywhere with a notification to the
  employee. No payment gateway is connected — verification is the
  admin checking the transaction ID. An optional secret-protected
  webhook (`PAYMENT_WEBHOOK_SECRET`, POST `/payments/webhook/`) is
  ready if a real gateway is added later.
- **Tasks:** admin/manager/trainer assigns work to a specific
  employee (title, description, deadline, priority). The employee
  sees **My Tasks** and marks In Progress / Done themselves; the
  dashboard and Employees page update automatically, overdue tasks
  raise alerts, and the AI bot knows open/overdue tasks.
- **AI bot:** answers questions from uploaded company documents
  (pure-Python TF-IDF-lite retrieval + Google Gemini, Groq fallback).
  Without an API key it answers with the most relevant document excerpts.
- **Animated AI avatar + voice:** on the AI Bot page, tick the consent
  box ("This is my photo or I have permission to use it"), click
  **Change avatar**, and pick a photo from your file manager
  (JPG/PNG/WEBP/GIF, max 2 MB). The bot then uses that photo as its
  circular avatar: it floats/bobs while idle, pulses while listening,
  spins while thinking, and bobs with a sound-wave animation while
  speaking. **Remove avatar** deletes it. Voice input uses the
  browser's Web Speech API (Bangla bn-BD or English en-US, mic button);
  voice reply reads the answer aloud with speech synthesis (toggle +
  stop button; Bangla answers use a Bangla voice when available).
  Voice works best in **Chrome**; other browsers may not support
  speech recognition and will show a clear message. Honest limit: this
  is an animated photo avatar with motion/wave effects, not realistic
  video face animation or lip-sync (that needs paid services such as
  D-ID or HeyGen). No face recognition or face-swap is performed.
  Avatar files are stored under `media/avatars/`; on Render's free
  tier the disk is ephemeral, so uploaded avatars reset on redeploy —
  use object storage (e.g. S3/Cloudinary) for production.
- **AI daily summary:** one click on the dashboard, built from today's
  real numbers (AI-polished when a key is set).
- **Automation alerts:** overdue training billing, absent employees,
  training sessions starting within an hour, branches with no training
  session today. Optional Slack webhook.
- **Subscription plans:** Free / Basic / Pro with branch and user limits
  shown on the Company page (no payment gateway).

## Run locally

```bash
python -m venv venv
venv/Scripts/activate        # Windows; on Linux/Mac: source venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```

Open http://127.0.0.1:8000/

### Demo logins

The demo password is **not** in this repo. It is set with the
`DEMO_PASSWORD` environment variable (Render dashboard →
Environment; locally, set it in your shell before seeding). Every
`seed_demo` run creates/updates all demo users with that password,
so to change it: edit `DEMO_PASSWORD` on Render and redeploy (the
build runs `seed_demo`). Never share the value in chat, GitHub or
screenshots. Without `DEMO_PASSWORD`, seeding only uses a public
local-dev default for brand-new users and logs a warning — never
run that way on a public site.

| Username | Role |
|---|---|
| superadmin | Super Admin (sees all companies) |
| company_admin | Company Admin |
| branch_manager | Branch Manager (Head Office — Sales only) |
| trainer | Trainer |
| employee1 / employee2 / employee3 | Employee (Sales / Support / Engineering) |
| team_lead | Team Lead (linked to employee1) |

Roster ID `E-100` is free: try registering a new account with it.

## Environment variables (Render dashboard only, never in code)

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Neon Postgres connection string |
| `SECRET_KEY` | Django secret (Render can generate it) |
| `DEBUG` | `False` in production |
| `ALLOWED_HOSTS` | e.g. `edupulse-corporate.onrender.com` |
| `GEMINI_API_KEY` | **Required** for smart AI answers (Gemini 3.8 Flash, falling back to 3.5 Flash-Lite, then 2.5 Flash for older keys) |
| `GEMINI_MODEL` | Optional model override (tried first; default chain starts with `gemini-3.8-flash`) |
| `GROQ_API_KEY` | Optional free AI backup 1: Groq Llama 3.3 70B (key from groq.com) |
| `CEREBRAS_API_KEY` | Optional free AI backup 2: Cerebras Llama 3.3 70B (key from cloud.cerebras.ai) |
| `OPENROUTER_API_KEY` | Optional free AI backup 3: OpenRouter free model (key from openrouter.ai) |
| `MISTRAL_API_KEY` | Optional free AI backup 4: Mistral Small (key from console.mistral.ai) |
| `GROQ_MODEL` / `CEREBRAS_MODEL` / `OPENROUTER_MODEL` / `MISTRAL_MODEL` | Optional model overrides for the backups |
| `SLACK_WEBHOOK_URL` | Optional: post new alerts to Slack |
| `PAYMENT_WEBHOOK_SECRET` | Optional: secret for the future payment-gateway webhook |
| `DEMO_PASSWORD` | Password for all demo logins, applied on every `seed_demo` run. Set only in Render Environment, never share. Change it + redeploy to rotate demo logins |
| `TIME_ZONE` | Default `Asia/Dhaka` |

## Deploy on Render (free) + Neon

1. Push this folder to a GitHub repository.
2. Create a free Neon Postgres database and copy its connection string.
3. On Render: **New → Web Service**, connect the GitHub repo.
   `render.yaml` in this project pre-fills build/start commands.
4. In the service **Environment** tab add `DATABASE_URL` (Neon string),
   `DEMO_PASSWORD` (your own demo-login password, never shared),
   `GEMINI_API_KEY`, any of the optional free backup keys
   (`GROQ_API_KEY`, `CEREBRAS_API_KEY`, `OPENROUTER_API_KEY`,
   `MISTRAL_API_KEY`), and optionally `SLACK_WEBHOOK_URL`.
   AI order: Gemini -> Groq -> Cerebras -> OpenRouter -> Mistral;
   providers without a key are skipped automatically.
5. Deploy. Then open the Render **Shell** and run
   `python manage.py seed_demo` once for demo data, or
   `python manage.py createsuperuser` for a clean start.
6. Automation: run `python manage.py run_alerts` on a schedule
   (or press "Run automation now" on the Alerts page).

## Tests

```bash
python manage.py test
```

Covers company isolation, role access, roster registration, attendance,
overdue-billing alerts, document retrieval without an API key, live
training-session detection, and company-based wording in rendered pages.

## Honest limitations

- Document upload is paste-text (no PDF/Word parsing yet).
- Retrieval is keyword/TF-IDF-lite, not vector embeddings.
- No real payment gateway: payment confirmation is employee submits
  transaction ID -> admin verifies. A gateway (bKash merchant /
  SSLCommerz) would need a merchant account; the webhook stub is
  ready for it.
- Alerts run when triggered (page button / management command), not on a
  built-in scheduler; use a cron/pinger for scheduled runs.
- Free Render instances sleep when idle, so first load can be slow.
