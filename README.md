# Campus AI (working title)
Independent academic research prototype for Telkom University students. Not an official service; iGracias and SIRAMA integration is simulated. Research title: Pemanfaatan Artificial Intelligence sebagai Asisten Digital dalam Meningkatkan Efisiensi Pelayanan Informasi Kampus.

Solo developer, Codex-assisted. The target is 14 days at 2–3 hours/day using free-tier infrastructure where possible. Read AGENTS.md before coding and see [the milestone plan](docs/DEVELOPMENT_PLAN.md). Use only synthetic student data and avoid campus credentials in demos and fixtures.

## Run M0 locally on Windows PowerShell

From the project directory with Python 3 installed:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m flask --app app run
```

Open http://127.0.0.1:5000/ for the homepage or http://127.0.0.1:5000/health for the JSON health response. M0 runs locally without credentials or external services.

## M1.2 database setup

See the [migration order, SQL Editor instructions and security checks](docs/DATABASE_SETUP.md). The Flask scaffold still runs without database credentials. On WSL, use `.venv/bin/python -m pytest -q` to run its smoke tests.

## M1.3 authentication

See the [authentication setup guide](docs/AUTH_SETUP.md) for the forward-only migration, dedicated database login, loopback startup, synthetic account provisioning and manual security checks. The homepage and health endpoint still work without authentication credentials.

## M2.1 AI chat

See [AI setup](docs/AI_SETUP.md) for the forward-only quota migration, Groq and database configuration, WSL startup, and manual guest and student checks. The homepage and authentication routes remain available when Groq is unconfigured.

## M3 Academic chat

The **My academic records** menu gives signed-in students local access to their simulated profile, grades, GPA, assignments, achievements and TAK, class schedule, and exams. The academic tools work with Groq disabled. [Local startup, privacy limits, and exact live checks for both synthetic students](docs/ACADEMIC_SETUP.md)

## M4.1 Student chat history

Signed-in students can create, reopen, rename, and delete chats. Academic lookups save display markers and can be run again from the academic menu. [Migration, API, and manual authorization checks](docs/CHAT_HISTORY_SETUP.md)

## M4.2 Administrator dashboard

The existing administrator account can manage the campus directory, simulated academics, and knowledge drafts at `/admin`. Factual articles require review before publishing. [Supported operations and manual verification](docs/ADMIN_SETUP.md)

## M4.3 Interactive demo

Choose **Try Interactive Demo** on the homepage to try all seven academic lookups with fictional records and a fixed WIB calendar. [Local setup and manual verification](docs/DEMO_SETUP.md)

## M7.1 deployment preparation

The proposed demo uses a Render web service with the existing Supabase and Groq projects. The deployment guide covers the pinned runtime, local WSGI smoke test, ingress verification and operator release gates. [Deployment guide](docs/DEPLOYMENT.md)
