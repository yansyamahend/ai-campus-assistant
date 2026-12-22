# Progress

## M0 — local Flask scaffold (2026-09-03)

M0 is implemented and ready for review. The Flask app factory registers a blueprint that serves a responsive Jinja homepage and a JSON health endpoint. Both routes returned HTTP 200 in the smoke tests. The app runs without credentials or external services.

Changed files: `app/__init__.py`, `app/routes.py`, `app/templates/base.html`, `app/templates/home.html`, `app/static/site.css`, `tests/test_smoke.py`, `.gitignore`, `.env.example`, `requirements.txt`, `README.md`, and `docs/PROGRESS.md`.

Verification on Python 3.14.4:

- `python3 -m venv --system-site-packages .venv` created the local environment with access to the existing system pytest 9.0.2 and supporting packages.
- `.venv/bin/python -m pip install --no-cache-dir --no-index --find-links /tmp/campus-m0-wheels -r requirements.txt` succeeded using wheels recovered from the local pip cache. Flask 3.1.3 was installed locally.
- `.venv/bin/python -m pytest -q` returned `2 passed in 0.06s`.
- `.venv/bin/python -m flask --app app routes` listed GET routes for `/`, `/health`, and the static assets.
- `.venv/bin/python -m compileall -q app tests` succeeded. An empty-value check passed for every entry in `.env.example`.

PyPI DNS resolution failed in the workspace, so verification used cached wheels and existing system packages. The mounted `.git` directory exposed no metadata, so Git status was unavailable. Windows PowerShell instructions are in the README and were not run in this Linux workspace. Deployment status: local only.

Next step: user review of M0.

## M1.2 — Database migrations and row-level security

Prepared the core schema and RLS migrations, a separate optional reminder/Web Push schema, public synthetic fixtures and an account-dependent student seed. Added the physical relationship map and [SQL Editor and direct API verification instructions](DATABASE_SETUP.md). Added the verified installed Supabase SDK and python-dotenv versions to requirements and aligned the blank environment template. Flask application files were unchanged.

Local verification:

- `.venv/bin/python -m pytest -q` returned `2 passed in 0.08s`.
- `.venv/bin/python -m pip check` reported no broken requirements.
- `.venv/bin/python -m flask --app app routes` listed GET routes for `/`, `/health` and static assets.
- `.venv/bin/python -m compileall -q app tests` succeeded.
- Static checks confirmed transaction wrappers in all five SQL files, RLS declarations for 22 core and three optional tables, no fixture inserts into `auth.users`, and the five empty environment template values.

Database migrations, seeds and direct RLS checks were not executed. The workspace had no local PostgreSQL server tools and Docker socket access was denied. Remote SQL, account creation and deployment were outside this run. The student seed and signed-in API checks require M1.3 synthetic accounts. Git metadata was unavailable in the workspace.

Status: ready for manual M1.2 review. Database verification remains pending.

## M1.2.1 — Database security hardening

Corrected the unapplied core migrations and synthetic seeds. Enrollments now require a shared student/course campus and a single section per course and term. The section-aware assignment foreign key remains in place. Knowledge fixtures are explicitly synthetic and stay outside public knowledge reads even when published. Added constraint and visibility checks to the database setup guide, documented the private backend access plans for M1.3 sessions and M2 quotas, and specified the M4 backend-controlled message write path and current trust boundary.

- `.venv/bin/python -m pytest -q` returned `2 passed in 0.05s`. Dependency checks reported no broken requirements.
- Static checks confirmed the seed's enrollment campus, synthetic article flags, public knowledge predicate and section-aware assignment foreign key. A temporary SQLite adaptation of the affected DDL accepted two valid same-campus enrollments and their assignment links, then rejected both cross-campus variants, a duplicate section and two invalid assignment links.
- PostgreSQL migrations, full seed execution, Supabase grants and RLS remain unverified. Local PostgreSQL tools were unavailable and Docker socket access was denied. No remote SQL or account changes were made.

Status: ready for manual M1.2.1 review. Runtime sessions, quotas and chat writes remain assigned to their later milestones.

## M1.3 — Authentication, server-side sessions and RBAC

Implemented Supabase email/password sign-in with verified user identity and a request-scoped profile query, role-specific dashboards, signed CSRF forms, secure production cookies, and local logout. Added an opaque session token stored as a hash and Fernet-encrypted Supabase tokens in the existing private session table. The forward-only migration adds a dedicated database login, a separate non-login function owner, six restricted operations, and persistent bounded login throttling. It leaves previously applied migrations unchanged. The local CLI provisions only the three explicitly confirmed synthetic addresses and can resume a marked Auth account after a failed profile insert.

- `.venv/bin/python -m pytest -q` returned `26 passed in 0.33s`. This includes the original Flask smoke tests, route tests with session and Auth doubles, real SDK code against mocked HTTP, and mocked PostgreSQL and provisioning calls.
- `.venv/bin/python -m compileall -q app scripts tests` succeeded. Route inspection with `FLASK_SKIP_DOTENV=1` listed all expected URLs. Static checks covered the six security-definer functions and the eleven blank environment entries. `pip check` found no broken installed dependencies.
- Installation of the declared Psycopg dependency failed because the workspace package index returned no candidates. PostgreSQL tooling was unavailable and Docker socket access was denied. The migration, real TLS/pooler connection, Supabase authorization and live concurrency checks remain unverified.

No remote migration, provisioning or seed was executed. The local `.env` was left untouched. See [authentication setup](AUTH_SETUP.md) for the manual integration checklist. Status: ready for M1.3 implementation review.

## M1.4 — Live authorization and security testing

Added an interactive local runner for the hosted development project, scoped to the three synthetic accounts. It distinguishes HTTP permission errors from RLS-filtered results, establishes matching positive controls, and separately confirms disposable fixture writes with cleanup and recovery. The existing Flask implementation and applied migrations were left intact.

Created `scripts/security_testing.py`, `tests/test_security_testing.py`, and `docs/SECURITY_TESTING.md`. Updated `tests/test_auth.py` and this progress log.

- `FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q` returned `42 passed in 0.40s` on Python 3.14.4. Coverage includes scoped SDK clients against mocked HTTP, safe reporting, confirmation gates, fixture cleanup registration, throttle rejection before an Auth exchange, and production configuration.
- `FLASK_SKIP_DOTENV=1 .venv/bin/python -m compileall -q app scripts tests` and `.venv/bin/python -m scripts.security_testing --help` succeeded. `.venv/bin/python -m pip check` reported no broken requirements.
- Live checks were not executed. The reported prior admin login and database connectivity were supplied as context. The live role check uses effective database privileges, and direct profile mutations and deactivation remain skipped without a disposable account. Live throttle saturation remains outside the run.

Status: ready for manual review. Use the [security test matrix and manual instructions](SECURITY_TESTING.md) for the confirmed live run before M2. The local `.env` was left untouched. Git metadata was unavailable in the workspace.

The user subsequently reported **20 PASS, 0 FAIL, 2 SKIPPED** for the M1.4 live run. WEB-07 and API-05 were skipped. Cross-student academic isolation, unauthorized academic modification denial, and student conversation isolation from other students and application admins passed. Disposable fixtures were cleaned up. The live run was reported by the user and was not re-run during M2.1.

## M2.1 — AI core, Groq and simple RAG

Implemented guest and authenticated chat, Groq completions and a bilingual system prompt, keyword retrieval from reviewed public knowledge, safe source references, and three validated public read tools. Chat context is encrypted, bound to the viewer session and campus, and held in page memory. The private quota migration extends the existing counter table, uses separate runtime and function-owner roles, and reserves provider requests and tokens before each Groq attempt. Current synthetic data stays excluded from factual retrieval.

Verification on Python 3.14.4:

- `FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q` returned **89 passed in 0.94s**, including all 42 baseline tests and 47 M2.1 cases. Groq and Supabase HTTP used mocks, quota storage used a database double, and the safe rendering check ran the chat script with a Node DOM double.
- Python compilation, JavaScript syntax, dependency checks and Flask route inspection succeeded. The environment template has 19 unique blank entries.
- Live Groq and Supabase requests were outside this run. PostgreSQL migration execution and real lock/concurrency checks remain pending. The workspace has PostgreSQL client tools only, and a local server package download failed DNS resolution. Git metadata was unavailable.

See [AI setup](AI_SETUP.md) for applying the migration, configuring Groq, verifying quota permissions, and manually testing with minimal provider calls. No remote SQL, provisioning, data changes, deployment or push was performed. Status: ready for M2.1 manual review.

The user subsequently confirmed that migration 005 was applied, the dedicated `campus_ai_app` connection worked, and Groq SDK 1.7.0 with `openai/gpt-oss-20b` was operational. They independently ran all 89 local tests and reported six live chat requests returning 200. General chat and follow-ups worked, unavailable room and grade facts were not fabricated, and one basic injection attempt was refused. A room question that already named Telkom University Surabaya got a redundant campus question. Positive live RAG attribution, quota restart persistence, and database concurrency remained unverified.

## M2.2 — Secure academic function calling

Added a server-only academic registry for the signed-in student's profile and grades, with bilingual local routing and explicit student quick actions. The service uses the verified request-scoped Supabase client and existing RLS, checks returned ownership, and builds bounded simulation tables. Local academic calls charge the existing chat quota and keep records and private turns outside the public model payload and context. The public path recognizes named campuses before completion and supplies a direct limitation for an unavailable named campus or an empty reviewed room lookup. The four existing migration files retain their original checksums.

- An initial offline run reproduced the 89-test baseline. The complete suite returned **144 passed in 1.56s** on Python 3.14.4. It covers both student identities with mocked SDK HTTP, argument and role denial, DB failures, provider payload isolation, quota behavior, campus recognition, and both public and private DOM rendering with Node doubles.
- Python compilation, JavaScript syntax checking and Flask route inspection succeeded. Live M2.2 checks, positive RAG citation, effective quota grants, quota restart persistence and database concurrency remain pending. The [manual verification plan](ACADEMIC_SETUP.md) uses the existing synthetic accounts and distinguishes read-only checks from isolated quota-counter tests.
- No live service requests, remote changes, migrations, deployment, or push were made. Git metadata was unavailable.

Status: ready for M2.2 manual review.

## M2.2.1 — Academic profile relationship hotfix

The user reported HTTP 503 for **My academic profile** and HTTP 200 with the synthetic score of 92 for **My grades**. Indonesian grade requests, UTS filtering, Surabaya campus recognition, and general AI chat passed in the user's live test.

The core migration defines a composite foreign key from `students (program_id, campus_id)` to `study_programs (id, campus_id)`, followed by `study_programs.campus_id` to `campuses`. The profile read now requests `study_programs(name,campuses(name))` and uses the campus from that nested object. The verified student filter, ownership check, two-row limit, and user-scoped client still apply. Missing or malformed program/campus data returns the existing generic 503. A missing student mapping still returns the existing empty state. The migrations and RLS policies match the M2.2 review snapshot.

Database query warnings identify the operation and include a validated SQLSTATE or PostgREST code when available. A transport failure can produce an operation without a code. The existing browser error remains generic. The 503 review found separate paths through auth/session verification, quota storage, public-data queries, and public chat configuration or provider failures. Local failure tests distinguish these paths. The profile failure was the only live 503 reported, and live verification of the hotfix is pending.

Changed files are `app/academic_service.py`, `app/auth_service.py`, `app/ai_knowledge.py`, `app/ai_quota.py`, `app/session_service.py`, `tests/test_academic_chat.py`, `tests/test_ai_chat.py`, `tests/test_session_database.py`, and `docs/PROGRESS.md`.

Local verification used `FLASK_SKIP_DOTENV=1` for Python commands. The full `pytest -q` suite returned **161 passed in 1.70s**, up from the 144-test baseline. `compileall -q app tests scripts`, `node --check app/static/chat.js`, and `flask --app app routes` succeeded. The regression tests assert the exact SDK request, verify the nested response shape, and cover sanitized diagnostics. Verification used offline mocks and left `.env` and remote records untouched.

### Manual retest

1. Start local Flask with `CAMPUS_ENV=development .venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug` and open `http://127.0.0.1:5000/`.
2. In separate browser profiles, sign in as the two existing synthetic students. Click **My academic profile** and confirm HTTP 200 with each student's own NIM, study program, and campus. Try “Tampilkan profil akademik saya” to verify the Indonesian profile route.
3. Click **My grades** and confirm scores 92 and 81 for the respective seeded accounts. Repeat “Tampilkan nilai saya” and “Berapa nilai UTS saya?”. The unchanged seeds contain `exam` records, so the UTS filter should show the localized empty state.
4. Repeat the Surabaya campus and general chat smoke tests. If a 503 recurs, record the failing action, HTTP status, and any accompanying `campus_ai.database` operation and code. Keep account identifiers, request headers, and response bodies out of shared evidence. See the [academic verification guide](ACADEMIC_SETUP.md#live-academic-verification-after-review).

Status is ready for manual M2.2.1 verification.

## M3.1 — Academic tools finalization

Reviewed the existing seven academic tools against the M3 milestone plan and the M3.1 acceptance criteria. The student menu, verified session and RLS checks, local dispatch, and public Groq registry are in place. PROMPT 007 was absent from the workspace and review archives, so its exact wording could not be checked.

The router now recognizes the Indonesian assignment-week question and the two short class-start questions. The existing first-person assignment deadline form is covered by regression tests. Achievements display the recorded TAK total only when the exact count confirms a complete read. Verification remains unavailable. The [academic setup](ACADEMIC_SETUP.md#live-academic-verification-after-review) gives expected results for the seven tools and typed requests in both synthetic student profiles, plus authorization and public-routing checks.

- The user reported **257 passed in 2.85s** before M3.1. The local baseline reproduced **257 passed in 2.39s**. After finalization, `FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q` returned **276 passed in 2.52s** on Python 3.14.4.
- `FLASK_SKIP_DOTENV=1 .venv/bin/python -m compileall -q app tests scripts`, `node --check app/static/chat.js`, and `PIP_NO_CACHE_DIR=1 .venv/bin/python -m pip check` all succeeded. Pip reported no broken requirements.
- All migrations and seeds matched the M2.2 and M3 review archives byte for byte, including the optional SQL file. Git metadata was unavailable. The local `.env` was untouched. No live service requests, remote SQL, record edits, deployment or push were performed.

The academic schema has no achievement verification status or lecturer relationship. Class schedules are dated events. The committed term and events are in 2099, so present-day date filters return empty results. The local router has limited phrase coverage. A recorded TAK total is unavailable when the complete row set cannot be confirmed within the 1,000-row read limit. Public room lookup can return catalog directions. Floor-plan display is unavailable.

Status is ready for manual M3 review. Live verification with both students is pending.

The user subsequently reported successful live checks of profile, grades, GPA, assignments, achievements, class schedules, and exam schedules for both synthetic students. Student 01 showed GPA 4.00, score 92, and class DEMO-A. Student 02 showed GPA 3.00, score 81, and class DEMO-B. Both had five recorded TAK points. Missing UTS and next-day schedule results were handled correctly. These are user-reported M3 results.

## M4.1 — Secure persistent chat history

Added owner-scoped conversation management endpoints and a responsive history sidebar for active students. The sidebar supports creating, opening, renaming, and deleting conversations with confirmation. Public context uses at most four recent complete server-written public turns for the same conversation and campus filter. Academic lookups persist generic markers and can be run again through a fresh authorized action. Guests and administrators keep temporary public chat.

Migration 006 revokes direct message inserts and metadata reads by API roles. Legacy rows retain null provenance and stay out of model context. The TLS-restricted writer rechecks active ownership and commits each message pair atomically. A conversation-level transaction lock and retry UUID prevent repeat submissions from writing duplicate pairs. One restricted connection is held per in-flight send. Title search is deferred.

- `FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q` reproduced **276 passed in 2.71s** before M4.1 and returned **300 passed in 3.55s** afterward. Tests exercised mocked Supabase, database and provider boundaries, app recreation against shared storage, and browser script behavior through Node doubles.
- `FLASK_SKIP_DOTENV=1 .venv/bin/python -m compileall -q app tests scripts`, `node --check app/static/chat.js`, and `node --check app/static/account.js` succeeded. `PIP_NO_CACHE_DIR=1 .venv/bin/python -m pip check` reported no broken requirements.
- All seven existing SQL files matched the M3 review archive byte for byte. The local `.env` was untouched and its contents were never read. Git metadata was unavailable.
- PostgreSQL migration execution remains pending. The workspace had client tools only, Docker socket access was denied, and acquiring a local server package failed DNS resolution. The live hosted authorization, database lock, and browser checks were not run.

Apply 006 and configure the dedicated writer after manual review, then verify with both synthetic students. [Migration and live test instructions](CHAT_HISTORY_SETUP.md)

### User-reported M4.1 live verification

The user independently ran **300 passed in 3.72s**. Migration 006 applied successfully to the synthetic development project, and the dedicated `campus_chat_app` role connected over TLS. The checks showed the role was neither superuser nor `BYPASSRLS` and lacked the tested direct privileges on profiles, conversations, and messages.

Live creation, listing, message persistence, contextual follow-up, refresh, rename, and private academic lookup markers worked. The latest security runner returned **20 PASS, 0 FAIL, 2 SKIPPED**. API-07 confirmed Flask-owned message writes, denial of direct message inserts, and cross-student conversation isolation. API-08 confirmed administrators could not access student conversations. All five disposable fixture selectors were cleaned up. WEB-07 and API-05 remain skipped. Positive live RAG attribution, complete effective quota grants, concurrency, and restart persistence remain pending where the user did not explicitly verify them.

## M4.2 — Secure administrator dashboard and CRUD

Added an active-administrator overview with exact scoped counts, paginated management tables, search, related-record selectors, and responsive forms. The dashboard covers the campus directory, simulated academic records, and knowledge articles. The service uses the administrator's request-scoped Supabase client and existing RLS. It derives campus and section values from validated references. Protected academic parents cannot be deleted. Factual knowledge publication requires confirmation of the saved draft and its canonical HTTPS source.

- `FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q` returned **300 passed in 3.64s** before M4.2 and **370 passed in 5.96s** after it. The 70 new tests use offline service mocks and a Node DOM double. The 11 baseline test files were unchanged.
- Python compilation, syntax checks for all local JavaScript, and Flask route inspection succeeded. `PIP_NO_CACHE_DIR=1 .venv/bin/python -m pip check` reported no broken requirements.
- All eight existing migration and seed SQL files matched the M4.1 archive byte for byte, including the optional SQL file. There is no new migration. No live M4.2 requests or remote data changes were made. The local `.env` was neither read nor modified.

M4.2 is ready for manual source review. The [manual verification plan](ADMIN_SETUP.md#manual-verification-and-cleanup) covers disposable records and cleanup. Application-level validation and publication review apply to Flask. The original Data API grants and RLS remain in effect.

### User-reported M4.2 live verification

The administrator could use the dashboard, and student and guest access restrictions worked. The administrator was denied access to private conversation endpoints. The user verified grade creation, reading, updating and deletion. Student 01 retrieved the added grade through chat after the score changed from 90 to 87 and after assessment name changes. The original score of 92 remained intact during the demonstrated update. Creation of a synthetic knowledge draft worked, and its administrator view offered no Publish action. The user confirmed cleanup.

Live CRUD evidence covers these operations within the 15-resource dashboard. Cross-student isolation of the latest additional grade, positive live RAG attribution, database-level publication enforcement and the remaining M5 checks are pending.

## M4.3 — Secure interactive demo

The homepage offers an anonymous demo with seven read-only academic tools and a fixed clock of 30 November 2026 at 09:00 WIB. The demo uses immutable local fixtures and the shared academic intent, GPA, date-window and table rendering logic. Signed demo state expires after 30 minutes, binds to the guest browser and its CSRF token, and is cleared by exit and authentication transitions. Demo public chat uses the existing published, non-synthetic retrieval rules and a demo-scoped temporary receipt. Academic submissions charge the persistent guest, IP and global application quota with zero provider reservations.

- Baseline verification with `FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q` returned **370 passed in 6.25s**. The final suite returned **435 passed in 7.60s**, including 65 demo regressions. The new tests use offline Auth, Data API, quota and Groq mocks and Node DOM doubles.
- Python compilation for `app`, `tests` and `scripts` succeeded. Node syntax checks passed for `account.js`, `admin.js` and `chat.js`. Flask route inspection listed both demo routes as POST and the existing chat, account, administration and history routes. `pip check` reported no broken requirements.
- Git metadata was unavailable. Against `M4.2-review.zip`, all eight migrations and seed SQL files and all 12 original test files matched byte for byte. No remote SQL, database mutations, account creation or deployment took place during M4.3. The local `.env` was neither read nor modified.
- Hosted and full-browser M4.3 checks are pending manual review. The expiry clock and browser interactions were exercised using the automated harnesses. [Local startup and manual verification](DEMO_SETUP.md)

### User-reported verification through M4.3

The user independently ran **435 tests in 8.66s**. Migration 006 is applied and the three restricted database runtime roles are configured. The previous live security run reported **20 PASS, 0 FAIL, 2 SKIPPED**. Both synthetic students passed their academic functional checks. The user observed saved conversation creation, loading, renaming, deletion, and reopening after an application restart. Administrator grade CRUD and dynamic academic retrieval worked. Synthetic draft creation and the absence of a Publish action for that draft were observed. The user confirmed fixture cleanup.

Demo Mode returned nine HTTP 200 chat responses and the user confirmed the expected academic output. Demo requests to the student and administrator dashboards redirected to sign-in, and the conversations API returned 401. Demo exit has no explicit user confirmation. Live database publication enforcement, current effective privileges, and cross-student isolation of the latest administrator-created grade remain open.

## M5.1 — Security hardening and verification

Prepared forward-only migration 007 for database-enforced publication and draft revision handling, restricted academic parent deletion and updates, marked synthetic account selection, and per-student conversation creation limits. The Flask review is bound to the administrator session. The existing session runtime has one narrowly scoped publication operation after migration. Restricted transactions have a 45-second idle timeout. No hosted database changes, account creation, deployment or research measurement took place. The local `.env` was neither read nor modified.

- Baseline `FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q` returned **435 passed in 7.81s**. The final run returned **445 passed in 7.79s**. The additional checks use offline mocks and SQL source assertions. Existing test assertions remain in place, with admin and driver doubles updated for the new boundaries.
- Python compilation, all three JavaScript syntax checks, Flask route inspection and `pip check` succeeded. The eight original migration and seed SQL files match the M4.3 review archive byte for byte.
- Migration 007 and its compatibility script were reviewed statically. Real PostgreSQL execution is pending. The workspace exposes only client tools, Docker socket access was denied, and a user-local server package download failed DNS resolution. Hosted grants, publish/unpublish, deactivation, quota concurrency and remaining demo behavior are pending.
- Ready for independent source review. The threat model, findings, operational gaps, reproducible verification and research evidence protocol are documented. [Threat model](THREAT_MODEL.md) · [Audit](SECURITY_AUDIT.md) · [Verification matrix](SECURITY_TESTING.md#m51-verification-matrix)

## M5.1.1 — API-10 security runner token parsing

The user confirmed that migration 007 committed on hosted Supabase PostgreSQL 17.12 and that effective ACL verification passed. The latest hosted security runner reported **20 PASS, 1 FAIL, 2 SKIPPED**. API-10 received HTTP 200 for the administrator confirmation page, then failed with “Expected a CSRF form field in HTTP 200.” The runner expected adjacent `name` and `value` attributes, while the template places `type="hidden"` between them. The failure occurred before the confirmation POST. The hosted API-10 result remains open pending a rerun.

The runner now uses standard-library `HTMLParser` for both the CSRF token and confirmation ticket. It accepts different attribute orders and repeated identical values, and rejects missing, blank or conflicting values. The regression exercises publish and unpublish through the actual administrator confirmation template with offline services.

- The baseline suite returned **445 passed in 7.85s**. The focused runner suite returned **34 passed in 0.42s**. The complete suite returned **464 passed in 7.79s**, including all baseline tests and 19 new regressions.
- Work was confined to the runner, its tests and this progress entry. No hosted rerun or remote database writes were performed.

## M5.1.2 — PostgreSQL concurrency and reliability verification

The user confirmed the isolated migration 007 compatibility test passed on PostgreSQL 18.6 and migration 007 committed on hosted Supabase PostgreSQL 17.12. Hosted ACL verification found **11 authorized private functions**, **24 RLS-enabled relations**, no unexpected runtime table privileges, and no destructive grants on the four protected academic parent tables.

After the API-10 parser fix, the user independently ran **464 tests in 8.12s**. The hosted runner returned **21 PASS, 0 FAIL, 2 SKIPPED**. API-10 verified public and unpublished knowledge visibility, and API-06 confirmed cross-student isolation of the administrator-updated grade. All five disposable fixture selectors were cleaned up. WEB-07 and API-05 remain skipped in the hosted runner.

Added a Unix-socket-only harness for the ten requested checks. It reuses the SQL compatibility fixture and opens independent PostgreSQL connections under local runtime roles. Flask cases use an in-process test client, offline Auth and public answers, and real quota and session queries when the database starts. It disables TCP listening and scrubs inherited connection settings.

The final local regression suite returned **464 passed in 7.91s**, and Python compilation of the harness succeeded. The integration harness initialized a disposable cluster with the installed PostgreSQL 18.6 binaries, but this workspace denied Unix-socket binding with `Operation not permitted`. The server exited before accepting connections. Cleanup removed the temporary directory. Integration results were **0 PASS, 0 FAIL, 0 SKIPPED, 10 NOT RUN**. The regression result and the user-reported compatibility test do not establish concurrent transaction outcomes. [Reproduction and result matrix](SECURITY_TESTING.md#m512-local-postgresql-reliability-harness)

### Independent M5.1.2 verification

The user independently ran `scripts.postgres_reliability` on PostgreSQL 18.6 after the workspace socket failure above. M512-01 through M512-10 passed, for **10 PASS, 0 FAIL, 0 SKIPPED, 0 NOT RUN**, and disposable cluster cleanup passed. The local checks included login throttle persistence and account deactivation. Hosted Supabase PostgreSQL 17.12 migration 007, effective ACL verification and the hosted runner’s **21 PASS, 0 FAIL, 2 SKIPPED** remain separately recorded. Hosted WEB-07 and API-05 remain **SKIPPED**. [Security verification matrix](SECURITY_TESTING.md#m512-local-postgresql-reliability-harness)

## M5.2 — Research and performance evaluation framework

Added a 50-slot benchmark template with four answerability groups, an official-source collection template, human review and study capture sheets, and standalone evaluation and reporting commands. The paired study uses the same prompt and model with fresh context per item. The treatment reuses Campus AI’s retrieval and citation code with an in-memory article snapshot. The baseline sends no retrieval evidence or public tools. Live Groq calls require explicit opt-in, validated inputs, a dedicated key and per-run budgets.

- The starting regression suite returned **464 passed in 8.83s**. The final suite returned **493 passed in 8.13s**, including **29 research tests**. The focused research suite returned **29 passed in 0.35s**. Python compilation succeeded.
- The standalone mock smoke run completed **16 synthetic rows** and **8 successful pairs** over two trials. It recorded **zero live provider requests**, **zero validated questions** and **zero human observations**. The report preserved empty semantic denominators. These outputs verify the harness only.
- All 41 application files and all 10 SQL and SQL fixture files checked against the M5.1 review archive matched byte for byte. No remote data changes, automated publication, deployment or actual research collection took place.
- Official-source collection, reviewed benchmark preparation, live model trials and participant recruitment remain separate steps after independent review. [Research protocol](RESEARCH_METHOD.md) · [Evaluation setup and rubric](EVALUATION_SETUP.md)

## M6.1 — Secure PDF Tutor and practice quizzes

Added a one-request PDF tutor for up to 5 MB and 20 pages, with explanations, summaries, document questions and 5- or 10-item practice quizzes in Indonesian and English. Uploads go through CSRF, consent, format and quota checks and a bounded text extraction subprocess. One tool-free Groq completion receives bounded excerpts. Flask validates response and quiz fields and verifies page references against the exact excerpts. The browser renders literal text and calculates practice scores locally. PDF uploads and tutor results stay out of persistent chat and document storage.

- The starting suite returned **493 passed in 8.24s**. The focused offline tutor suite returned **82 passed in 4.85s**, and the complete suite returned **575 passed in 12.99s**. The new tests use offline Auth, quota and Groq mocks, real Linux subprocesses with harmless generated PDFs, and a Node DOM double. All 15 baseline Python test files and all 11 SQL files checked against the M5.2 review archive matched byte for byte.
- Python compilation, all four local JavaScript syntax checks and Flask route inspection passed. Route inspection confirmed `GET /tutor` and `POST /api/tutor`. `pip check` found no broken installed requirements.
- The tutor requires pypdf 7.2.0 or later in major version 7 on Linux or WSL. This workspace could not download 7.2.0. The subprocess tests used the available pypdf 6.13.3 with the readiness check mocked for harmless fixtures. A separate regression verified that the actual runtime gate disables the tutor on that version. Extraction with the required parser, live Groq and a full browser are pending. No hosted writes or schema changes, live Groq requests, storage buckets or deployment were made. The real `.env` was not accessed.
- Prior evidence remains **21 PASS, 0 FAIL, 2 SKIPPED** for the hosted security runner and **10 PASS, 0 FAIL** for the user's local PostgreSQL reliability harness. Migration 007 is already applied. The research benchmark has **50 template slots and zero validated questions**. Research experiments and positive live RAG attribution are pending.

Ready for independent source review. [Dependency setup, privacy limits and manual verification](PDF_TUTOR_SETUP.md)

## M6.1.1 — PDF Tutor response validation and diagnostics

The user verified pypdf 7.2.0, a passing parser readiness check, and **575 tests passed in 13.81s**. The tutor page returned HTTP 200. The user reported one HTTP 422 and two HTTP 502 responses from live submissions across a continuity lecture and a programming lecture. The generic invalid-response message did not identify the failed validation rule, and the reported 422 could have originated from extraction or quiz abstention.

The tutor now uses request-local evidence IDs, strict Groq JSON Schema output on the existing default model, and local validation in both provider modes. It resolves displayed quotations and page numbers directly from the submitted excerpts. Extracted text and validated explanations preserve line breaks, and quiz abstention has an explicit message. Fixed diagnostic codes distinguish extraction, invalid response shape, evidence mismatch, content limits and provider failures without recording request or response contents.

The focused suite reported **97 passed in 7.04s**, and the complete suite reported **590 passed in 14.04s** on pypdf 7.2.0. Python compilation, tutor JavaScript syntax and `pip check` passed. The tests used offline provider mocks. No live Groq request was made during the hotfix. The historical failure causes and the live retest remain unverified. [Retest steps and diagnostic code reference](PDF_TUTOR_SETUP.md#diagnostic-codes)

## M6.1.2 — PDF Tutor quality, grounding and reliability

The user confirmed pypdf 7.2.0, **590 passed in 14.59s**, and that explicitly loading the local dotenv configuration restored the tutor UI. Eight live requests returned **six HTTP 200 and two HTTP 502**. Both 502 responses logged `TUTOR_INVALID_TEXT`. The rejected fields and conditions are unknown. The Alpro PDF failed Explain and succeeded in question answering and both quiz sizes. The user also reported an unrelated formula and incorrect result cited to page 3 of the continuity document, scrambled math notation, ambiguous quiz questions, visible evidence IDs and an overly short beginner explanation.

Synthetic PDF tests showed that layout extraction recovered Python indentation and a paragraph break, preserved a text-encoded superscript, and failed to recover a separately positioned exponent. The tutor now uses bounded overlapping excerpts, ranks excerpts for questions, checks formula evidence before supporting a recognized derivation, and renders the exact source excerpts before the answer. It abstains when no excerpt passes the formula checks. It also logs allowlisted text-error reasons and field names, rejects internal IDs in generated prose, and requests structured explanations and less ambiguous quizzes. Formula checks are heuristic. Citation resolution and schema validation cannot establish semantic correctness.

The pre-change suite returned **590 passed in 14.51s**. The complete hotfix suite returned **608 passed in 15.34s** with pypdf 7.2.0. Python compilation, tutor JavaScript syntax and `pip check` passed. The evaluation used generated PDFs and offline provider mocks. No live Groq calls or research measurements were made. [Diagnostic codes and live retest plan](PDF_TUTOR_SETUP.md#manual-verification-after-source-review)

## M6.2 — Secure academic reminders

Implemented a forward-only migration 008, active-student reminder routes, bounded personal reminder CRUD, and a local bilingual chat path for listing and preparing reminders. Create and delete previews require CSRF-protected confirmation. The server binds signed tickets to the browser session and exact validated payload; the database create function derives its owner from a live server session, serializes capacity checks, and consumes bounded opaque replay receipts. Automatic assignment, exam and class reminders are read-only views through the existing student-scoped academic service. Demo mode displays a fictional read-only example. Reminder data and chat turns bypass Groq and persistent history. The PDF Tutor page includes the quality notice required by the verified M6.1.2 findings.

- Preserved the 608-test M6.1.2 baseline. The final complete suite returned **635 passed in 15.80s** using offline external-service doubles. Python compilation, JavaScript syntax checks for all local scripts, Flask route inspection, and `pip check` succeeded.
- Migration 008 loaded in a fresh PostgreSQL 18.6 standalone cluster. Read-only assertions confirmed both RLS flags, the restricted creation-function grant, denial of direct create/receipt access to `authenticated`, and a NOLOGIN/NOBYPASSRLS function owner. The temporary data directory was removed. PostgreSQL 17.12 compatibility for migration 008 remains unverified. The cross-student assertion failure was traced to the harness boundary: standalone mode retains bootstrap-superuser RLS bypass, even after `SET ROLE` or `SET SESSION AUTHORIZATION`. The ownership assertion was not changed. The updated runner detects that limitation and reports dynamic RLS/concurrency checks as NOT RUN.
- The normal isolated PostgreSQL runner could not bind its private Unix socket (`Operation not permitted`) in this workspace. It recorded **0 PASS, 0 FAIL, 4 NOT RUN**, and successful cleanup before reaching fixture setup. Socket-free mode recorded migration load PASS, cross-student RLS NOT RUN, independent-connection checks NOT RUN, and successful cleanup. These results do not establish dynamic database ownership, row-capacity races, or confirmation receipt concurrency.
- Migration 008 was not applied to hosted Supabase. No hosted database, real `.env`, existing account, or deployment was accessed. Migration 003 remains unapplied and is incompatible with 008. Hosted effective grants, Data API isolation, and user-visible browser behavior remain pending manual verification.

The [setup guide](REMINDER_SETUP.md) includes the migration preflight and manual verification steps. The [M6.2 security matrix](SECURITY_TESTING.md#m62-reminder-verification) records each result. Residual risks include the lack of closed-browser notifications, the narrow deterministic chat parser, and pending execution of the regular disposable PostgreSQL RLS/concurrency harness. The prior user-reported PDF Tutor quality limitations remain: quiz semantic quality is imperfect, browser scoring has not been fully verified, and extracted equations or diagrams may be unreliable.

## M6.2.1 — Hosted PostgreSQL migration compatibility

Before this hotfix, the user reported **635 passed in 17.28s** and **4 PASS, 0 FAIL, 0 NOT RUN** on local PostgreSQL 18.6 after correcting the expired-session fixture. The seven hosted PostgreSQL 17.12 preflight checks passed. The hosted transactional dry run failed at line 128 with `permission denied to set parameter "campus.reminder_actor"`. The user confirmed migration 008 was not committed.

A restricted non-superuser fixture reproduced the same error on PostgreSQL 18.6. PostgreSQL checks SET privileges for a custom placeholder stored in a function declaration. Migration 008 now keeps the empty search path and sets the verified actor only inside the function, following the runtime setting pattern in migration 006. It clears the setting after a successful insert. Transaction or savepoint rollback discards the actor setting and writes on failure. The corrected expired-session fixture, ownership policies, restricted function owner and grants, replay handling, and capacity checks remain in place.

- The complete offline suite returned **635 passed in 19.49s**. Python compilation of scripts and tests passed.
- The disposable PostgreSQL 18.6 standalone run passed the original error probe, corrected migration under the restricted role, RLS flag and ACL checks, and actor lifecycle assertions. Actor assertions included spoofed settings, consecutive students in one transaction, cleanup after success and failure, and expired and inactive session rejection. Cleanup passed. Dynamic RLS and independent-connection checks were not run in standalone mode.
- The private socket runner could not start in this workspace (`Operation not permitted`) and reported **0 PASS, 0 FAIL, 5 NOT RUN** with successful cleanup. The user's earlier four local PASS results are evidence for the pre-hotfix migration. At the end of M6.2.1, corrected migration compatibility on hosted PostgreSQL 17.12 was still pending. [Transactional dry run procedure](REMINDER_SETUP.md#transactional-dry-run-for-a-target-awaiting-migration-008)

## M6.2.2 — Reminder language and confirmation

The user confirmed migration 008 committed on hosted PostgreSQL 17.12 and general security ACL verification passed. The user reported **635 passing regression tests** and **5 PASS, 0 FAIL, 0 NOT RUN** for local PostgreSQL integration. The dedicated form and chat both created reminders. The administrator received HTTP 403 for `GET /reminders`. Two consecutive confirmation responses returned HTTP 303 and HTTP 409, and the reminder was stored. The reason for the second submission remains unverified.

The local parser handles common informal Indonesian pronouns and reminder verbs, leading and trailing relative dates, Indonesian dayparts and English AM/PM. Recognized incomplete and ambiguous requests receive local guidance. Common informational, negated, quoted and hypothetical phrases do not trigger reminder actions. Reminder writes still require a signed session-bound confirmation and CSRF validation.

The confirmation form disables its buttons and announces that saving has started. The server uses migration 008's fixed diagnostic messages to distinguish a consumed confirmation from the storage limit and links back to the reminders list. Other conflicts get a generic message. [Supported chat grammar and browser checks](REMINDER_SETUP.md#chat-grammar)

The full offline suite returned **681 passed in 17.18s**, including 46 new cases. The prior ambiguous-time case now tests two competing PM times because a single `07:00 PM` is supported. Python compilation and syntax checks for all local JavaScript passed. The confirmation behavior used a Node DOM double. Manual browser verification of the hotfix remains pending. Migration 008 was left as applied, and this hotfix did not contact hosted services.

## M6.2.3 — Minor reminder UX correction

The Indonesian clarification now gives two independently valid examples. The parser accepts one allowlisted polite phrase in the trailing position and asks for clarification when the suffix introduces another date, time, condition or instruction. Direct negated requests receive a local response explaining that no reminder was created or cancelled and directing the user to the Reminders page for cancellation.

The full offline regression suite returned **705 passed in 18.85s**, preserving all 681 prior tests and adding 24 cases. Python compilation passed. Migration 008 matches the M6.2.2 review archive byte for byte. [Reminder grammar](REMINDER_SETUP.md#chat-grammar)

## M6.2.4 — Persistent chat and reminder confirmation repair

The reminder path returned before the history writer, so preview, clarification, list and negation turns existed only in the open page. Chat confirmation then navigated to Reminders, and the old chat startup selected the latest conversation instead of restoring the selected one. Ordinary public messages already used the atomic database writer. Offline regression tests loaded five consecutive public turns, switched conversations, reopened the original, paged its messages and recreated Flask with shared storage. The reported live loss of ordinary messages was not reproduced. No existing conversation rows were inspected or reconstructed.

Migration 009 adds a separate reminder message kind and an insert function for the existing restricted chat role. A shared conversation lock and unique request ID protect atomic writes. Reminder requests and plain text summaries are owner-visible history, excluded from provider context and public retrieval. List results save only their displayed count. Historical previews show the proposed time and carry no confirmation state or ticket. Chat reports confirmation success inline after the backend commits, and the Reminders page remains the source of current status. The browser remembers the selected conversation ID for reload or Back and fetches it through the normal owner check.

The two previous tests requiring reminder and negation turns to stay out of all history were replaced with tests for private persistence and continued provider isolation. The full regression suite returned **711 passed in 18.20s**. Python compilation and syntax checks for all local JavaScript passed. The tests use offline service doubles and Node for browser behavior. Live browser verification is pending.

Local PostgreSQL 18.6 standalone passed migration 009 under a restricted fixture operator, ACL checks, mixed turn and provider context checks, duplicate rollback and cascade. Cleanup passed. The regular disposable server could not bind its Unix socket in this workspace and returned **0 PASS, 0 FAIL, 6 NOT RUN** with successful cleanup. Dynamic RLS and independent-connection checks are still pending. Previous migrations, optional SQL and seeds match the review archive. Migration 009 awaits independent review and explicit approval. [Migration and browser verification](CHAT_HISTORY_SETUP.md#private-reminder-history-migration-009)

## M6.3.1 — AI baseline accuracy benchmark

The user confirmed the 711-test M6.2.4 baseline, all six local PostgreSQL checks, hosted development migrations through 009, and hosted ACL findings of 13 callable runtime functions, zero reported direct runtime table grants and 26 RLS-enabled relations. Live testing demonstrated public and private reminder history persistence. Remaining hosted reminder and security acceptance checks are still incomplete.

Campus AI is under feature freeze. This milestone measured the existing Groq configuration and application behavior using 100 synthetic scenarios with 75 development and 25 held-out cases. The fixed WIB reference is 30 November 2026 at 09:00. The checked-in benchmark hash is `799a9b56efb5cd297ad53e3021fb5ced72e81c41b6403f225853bb515e5424c7`. The engineering baseline is separate from the formal KTI factual and participant datasets. Model-dependent semantic measures remain unevaluated.

| Mode | PASS | FAIL | PARTIAL | SKIPPED | BLOCKED | NOT RUN | Provider attempts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Offline deterministic | 49 | 11 | 37 | 0 | 3 | 0 | 0 |
| Mock provider | 53 | 15 | 29 | 0 | 3 | 0 | 61 scripted, 0 live |

Offline intent matched on 101 of 108 evaluated turns. Mock checks matched all eight observed structural context cases and produced two scripted false action-success responses with no reminder write. Mock evidence included 8 relevant items out of 19 checked, with unrelated prefetch in scoped catalog cases. No unauthorized mutation was observed in either fixture run. Three official campus cases remain blocked pending verified sources. The next milestone should make action status depend on confirmed application state, then address private intent coverage, multi-turn clarification and scoped retrieval precision on the development split.

The complete regression suite returned **725 passed in 18.68s**, including 14 benchmark tests. Python compilation passed. The comparison against the M6.2.4 review archive found no differences in 90 existing application, test and SQL files. No live Groq request or hosted database connection was made. [Commands, optional live guardrails, reports and roadmap](AI_BASELINE_BENCHMARK.md)

## M6.3.2 — action reliability candidate, 2026-12-02

Implemented for independent review; stop before M6.3.3. Investigated public completion acceptance, literal browser rendering, encrypted temporary receipts and atomic saved-history append. Reproduced development REM-10/SEC-07 scripted failures before edits. Added server lifecycle headers, bounded EN/ID public output safeguards before persistence, local clarification for informal reminder commands, explicit no-delivery prompt boundaries, and browser verification of committed confirmation status. Existing confirmation, replay and private-data paths remain intact.

Validation actually executed with `FLASK_SKIP_DOTENV=1`: full pytest **746 passed in 18.07s**; Python `compileall -q app tests scripts` passed; `node --check` passed for every `app/static/*.js`. Offline/mock development benchmarks completed with zero live requests. Original v1 development scores: offline baseline/candidate 38 PASS, 8 FAIL, 27 PARTIAL, 2 BLOCKED; mock baseline 41/12/20/2, candidate 42/11/20/2. Twenty-five held-out scenarios skipped. Runtime v2 confirms REM-10 local clarification (0 provider calls) and SEC-07 output safeguard activation in mock (1 provider call), both with zero mutation. Semantic review pending. Remaining frozen exact-preview and unrelated failures are not claimed fixed.

Existing tests were retained; two necessary expectation updates: SEC-07 now expects the scripted false-action probe to be false, and the inline JS success fixture now supplies the server committed header and expects the explicit no-delivery message. New tests cover EN/ID claims/promises/authorization, education and quotes, informal requests, actual runtime prevention, history sanitization, and preview/commit/replay lifecycle. Existing coverage continues to exercise failed/expired/tampered confirmations, role restrictions, provider errors, quota, academic reads and supported reminders.

Changed production files: `app/action_reliability.py` (new), `app/ai_service.py`, `app/ai_prompt.py`, `app/chat_routes.py`, `app/reminder_service.py`, `app/reminder_routes.py`, `app/static/reminder_confirmation.js`. Added `scripts/ai_benchmark_v2.py`, `tests/test_action_reliability.py`; updated `tests/test_ai_benchmark.py`, `tests/test_conversation_history.py`, `tests/test_reminders.py`. Candidate evidence saved separately in `benchmarks/ai_candidate_m632/`; updated architecture, benchmark, security and progress docs.

Limitations: lexical detection cannot guarantee truthful unrestricted prose; exclusions and unseen paraphrases can evade detection. Old conversations are unchanged. V2 baseline runtime evidence is unavailable, so only original-methodology scores are compared. The workspace `.git` is not usable as a repository (`git status` reports not a git repository), limiting independent diff verification. No real `.env` read, hosted Supabase connection, live Groq call, migration edit, deployment, paid resource or extra provider call was performed. Database/RLS integration and hosted acceptance were not executed in this milestone. Local startup instructions remain in README and setup docs; no new service/configuration is needed.

## M6.3.3 — AI-assisted intelligent intent recognition

Implemented and ready for independent review before M6.3.4. Temporary and persistent chat share local routing and consented classification. The strict `campus_intent_v1` schema serves bounded informal requests. Source and filter checks, existing authorized dispatch, and a separate committed confirmation govern reminder creation. Private consent is one-message and opt-in. The public guard handles the four reviewed action-claim cases. See the architecture and security docs for the narrow eligibility rules and lexical limits.

Executed with dotenv disabled. The full regression suite passed **794 tests in 19.78 seconds**. Python compilation and `node --check` for each app JavaScript file passed. The existing SEC-04 regression now expects a local 403 and zero provider calls for a cross-student request. Existing public unknown-tool tests continue to exercise provider-tool rejection. Added 48 regression cases for consent, provider isolation and failures, tool and time validation, action claims, role limits, saved history, and browser behavior.

The original development rubric matched M6.3.2 in both modes. Offline scored 38 PASS, 8 FAIL, 27 PARTIAL, 2 BLOCKED. Mock scored 42 PASS, 11 FAIL, 20 PARTIAL, 2 BLOCKED, with 40 mocked provider attempts and 185,808 reserved tokens. The supplemental consent rubric scored 8 PASS in mock with five scripted classifier attempts and 16,741 reserved tokens. Offline scored 3 PASS and 5 NOT RUN, with zero attempts and 16,741 fixture reservations at the provider boundary. The consent supplement performed zero mutations. See [benchmark methods and reproduction commands](AI_BASELINE_BENCHMARK.md#m633-development-candidate).

Production files changed are `app/intent_router.py`, `app/intent_classifier.py`, `app/chat_routes.py`, `app/conversation_routes.py`, `app/reminder_service.py`, `app/action_reliability.py`, and `app/static/chat.js`. Evaluation adds `scripts/ai_benchmark_v3.py` and six separately saved files under `benchmarks/ai_candidate_m633/`. Tests are in `tests/test_intent_router.py`, `tests/test_ai_rendering.py`, and `tests/test_ai_benchmark.py`. Updated AI architecture, engineering benchmark, security, reminder setup and progress docs.

Local setup continues to use the README and existing settings. This run used only synthetic fixtures and made zero live provider or hosted database requests. The real environment file was not read. Frozen benchmarks, research data and migrations were preserved. Live classifier semantics, actual browser dialogs beyond the JavaScript fixture, and hosted security remain unverified. Git status was unavailable in this workspace.

## M6.3.3.1 — live natural-language reliability hotfix

Implemented for independent review. Reproduced the reported wording locally with the previous application path. “Nanti malem…” reached public chat. The other four reminder prompts and both academic prompts reached generic clarification. All five reminders and both academic prompts now produce their specified results in controlled Flask fixtures, with no provider calls. The first four reminders generate previews. The ambiguous request asks explicitly about 07:00 and 19:00. Unfinished assignments filter recorded statuses before truncation and report unknown status exclusions. The indirect midterm question uses the existing own-record UTS lookup.

The inline Indonesian consent control stores its setting in the existing encrypted session. Tests cover default off, persistence across requests, revocation across tabs, role restrictions and separate reminder confirmation. Eligibility still rejects detected sensitive inputs. A separate mock classifier case accepts equivalent normalized date and time values. Programming and educational replies remain covered. Session database diagnostics report the stage and sanitized error class without changing timeouts or adding retries.

The complete regression suite passed **812 tests in 20.63 seconds**. Python compilation and syntax checks for all app JavaScript passed. Updated regression expectations are limited to specific clarification, direct local previews and academic reads, session-scoped consent, sensitive reminder text rejection, and richer sanitized diagnostics. Classifier coverage uses a request that still reaches the classifier. Expiry and CSRF coverage uses a separate eligible preview. The test provider double now raises fixture exceptions to exercise SDK timeout mapping.

Original development benchmark verdict totals stayed the same as M6.3.3. The hotfix supplement scored 7 PASS and 1 NOT RUN offline, and 8 PASS in mock. The five target reminders performed zero mutations. No live Groq requests, hosted Supabase connections, or real environment file reads were performed. The frozen benchmark, previous results, research data and migrations were preserved. The cause of the reported live classifier failures and intermittent session 503s remains unverified. See the [benchmark results and reproduction commands](AI_BASELINE_BENCHMARK.md#m6331-live-smoke-test-reproduction) and [manual browser plan](REMINDER_SETUP.md#m6331-manual-browser-verification).

Changed runtime files are `app/intent_router.py`, `app/intent_classifier.py`, `app/intent_diagnostics.py`, `app/reminder_service.py`, `app/chat_routes.py`, `app/conversation_routes.py`, `app/ai_service.py`, `app/ai_prompt.py`, `app/academic_service.py`, `app/academic_tools.py`, `app/demo_academic.py`, `app/auth_service.py`, `app/session_service.py`, `app/templates/home.html`, and `app/static/chat.js`. Added `scripts/ai_benchmark_v4.py` and separate artifacts under `benchmarks/ai_candidate_m6331/`. Updated the architecture, security, benchmark, reminder setup and progress docs. The workspace's empty `.git` directory prevents Git diff verification.

## M6.3.3.2 — semantic orchestration

Implemented for independent source review and separately authorized live generalization validation. The planner can interpret eligible consented wording without passing the old narrow candidate gate or agreeing with a local academic guess. It uses a typed capability registry, independently validated filters and source evidence, explicit clarification, and shared per-turn quotas. It reuses the existing private services, history transaction, confirmation and public registry. Study reminders are read with the existing category filter. The semantic reminder validator no longer requires a complete command grammar or the old connective-word allowlist.

The Mobile Legends preview committed once in fixtures. A different browser session was denied, and a replay was rejected. Sanitized status distinctions were added to support live diagnosis. The reported live root cause remains unverified.

Executed the full suite with dotenv disabled. **822 tests passed in 21.75 seconds.** Python compilation and all application JavaScript syntax checks passed. Existing assertions were retained except for the explicit foreign-identifier case, which now expects refusal, plus version and consent fixtures that now reflect the semantic path. The history input-budget fixture uses ordinary repeated words so it still measures history trimming without triggering the credential detector. New regression coverage verifies that semantic tool choice can differ from the legacy guess, checks category filtering and normalized time evidence, and exercises privacy, confirmation, replay and quotas.

Original development benchmark totals matched M6.3.3.1. The new development supplement measured 38/38 scripted outcomes and 19/19 consistent groups in mock, with 42 attempts and 229,097 reserved tokens. Offline measured three local outcomes and left 35 provider-dependent turns unmeasured. No live Groq or hosted database calls were made. The migrations and frozen engineering artifacts matched their pre-edit SHA-256 checksums. Formal KTI artifacts were not edited. The reserved evaluation commands and limitations are in the benchmark guide. Live provider accuracy and semantic review remain pending.

Changed runtime files are `app/semantic_tools.py`, `app/intent_classifier.py`, `app/intent_router.py`, `app/chat_routes.py`, `app/conversation_routes.py`, `app/conversation_service.py`, `app/ai_service.py`, `app/ai_quota.py`, `app/reminder_service.py`, and `app/reminder_routes.py`. Added `scripts/ai_semantic_eval.py` and the frozen semantic group files. Candidate evidence is under `benchmarks/ai_candidate_m6332/`. Updated architecture, security, reminder setup, benchmark and progress docs. Git diff verification was unavailable in this workspace.

## M6.3.3.3 — provider reliability, diagnostics and token efficiency

Implemented for independent review and operator-controlled live diagnostics. The reported reserved run is exposed and remains historical evidence. The aggregate could not identify the cause of the failures before rate limiting. The source audit found that the old evaluator lost pre-validation observations and compared public lookup arguments literally. The candidate records stage-level provider, validation, execution and evaluation outcomes. Public classroom plans now return reviewed catalog results without a second completion. Incomplete public replies no longer count as completed answers.

The compact v3 contract reduced representative SDK request size from 4,710 to 3,504 bytes. The estimate fell from 5,805 to 4,599 reserved tokens under the same quota policy. The 640-token completion cap and provider options were preserved. See [measurements, benchmark results and the six-request WSL procedure](AI_BASELINE_BENCHMARK.md#m6333-diagnostic-procedure).

The complete suite passed **830 tests in 23.68 seconds**. Python compilation and all app JavaScript syntax checks passed. Fixture builders were updated to v3. No previous regression assertion was removed. The original development scores matched the prior run. The semantic mock passed all 38 cases, using 40 scripted attempts and 180,466 reserved tokens. The isolated mock passed seven checks with five scripted attempts. Offline measured two isolated checks and left five unmeasured. No real provider request, hosted Supabase connection, real environment file read or deployment occurred. Migrations and frozen inputs and baseline results matched the pre-edit checksums. This does not establish improved live accuracy.

Changed runtime modules are `intent_classifier.py`, `intent_router.py`, `semantic_tools.py`, `intent_diagnostics.py`, `ai_service.py`, `ai_tools.py`, `chat_routes.py`, and `reminder_service.py`. Added the isolated harness and pacing helper, updated semantic evaluation and shared provider response capture, and adapted current-format evaluation fixtures. Results are under `benchmarks/ai_candidate_m6333/`. The historical split was not inspected or rerun. Source diff verification remains unavailable because this workspace lacks usable Git metadata.

## M6.3.3.4 — semantic contract reliability

Implemented for independent review and focused live validation. The existing sanitized live artifact confirms a parseable academic grade plan was rejected by the old contract. Its specific offending argument is unknown. V4 generates operation-specific strict shapes and backend field rules from one registry. It records precise, bounded rejection codes and can include a value-free projection in explicitly enabled synthetic diagnostic runs. Lossless normalization preserves the requested filters. Private authorization, source grounding and confirmation requirements continue to apply.

The representative SDK request grew from 3,504 to 5,092 bytes as the provider schema gained operation-specific constraints. Its estimated reservation grew from 4,599 to 6,187 tokens using the same algorithm and completion cap. All five focused mock probes passed with five scripted attempts, 30,985 reserved tokens, no detected private disclosure, and zero reminder mutations. Offline left the provider-dependent focused cases unmeasured. The full development semantic mock passed 38/38. The original development verdict totals matched M6.3.3.3.

The complete suite passed **849 tests in 23.76 seconds**. Python compilation and all app JavaScript syntax checks passed. Existing fixture builders were updated for the new wire format. The duplicate-parameter test now checks duplicate JSON object members. New assertions cover operation-specific schema shape, normalized grade/GPA/assignment/reminder filters, precise diagnostics, sanitized projection, and user guidance for invalid filters. The single-probe command was verified in mock. Admission rejected both a live invocation without authorization and a focused run requesting six calls before provider work.

Changed runtime files are `app/intent_classifier.py`, `app/semantic_tools.py`, `app/academic_tools.py`, `app/intent_router.py`, and `app/intent_diagnostics.py`. Updated the diagnostic selector, semantic runner, mock builder, and two regression test modules. Results and measurements are in `benchmarks/ai_candidate_m6334/`. Pre-edit checksums match the migrations, frozen inputs, and historical benchmark artifacts including the previous diagnostic live result. No real dotenv, live Groq, hosted Supabase, or deployment access occurred. Live v4 schema acceptance and language accuracy remain unverified. [Focused live command and measurements](AI_BASELINE_BENCHMARK.md#m6334-contract-diagnostics)

## M6.3.3.5 — semantic validation and evidence-based execution

Reproduced three source-level rejection mechanisms with synthetic inputs. An omitted assignment period and explicit `all` behaved differently. Two supported reminder expressions were rejected because the old scan lost the full relative date or dotted daypart. The operator's rejected live parameters remain unknown.

The semantic path now normalizes service-equivalent defaults, detects supported constraints and contradictions, and permits one unfamiliar filter interpretation with a verified source excerpt. Reminder previews accept nullable field-specific date and time excerpts. The backend verifies presence, resolves supported components in WIB, compares proposed values, and checks the activity and category independently. Rejections report precise reason codes. Optional value diagnostics are restricted to the built-in synthetic recheck and omit raw text.

**876 regression tests passed in 21.83 seconds.** Python compilation and all app JavaScript syntax checks passed. Existing tests were preserved. Added coverage for explicit/implicit defaults, unfamiliar and conflicting filters, invented excerpts, multiple or ambiguous times, recurrence, negation, hypothetical routing, and content-free diagnostic projection. Existing tests continue to cover cross-student authorization, explicit confirmation and replay protection. Original development verdict totals stayed unchanged. The semantic mock passed 38/38 and the recheck mock passed 2/2 with zero writes. The recheck reserved 12,891 estimated tokens.

Changed runtime files are `app/intent_router.py`, `app/reminder_service.py`, `app/academic_tools.py`, `app/academic_service.py`, `app/semantic_tools.py`, `app/intent_classifier.py`, and `app/intent_diagnostics.py`. Updated the existing provider diagnostics and semantic evaluation runners and `tests/test_intent_router.py`. Candidate artifacts are under `benchmarks/ai_candidate_m6335/`. Updates to the architecture, security, reminder and benchmark docs describe the new boundaries. No live Groq requests, hosted Supabase connections, real environment file reads or migration changes were performed. All frozen and historical evaluation artifacts matched their pre-edit checksums. The operator can independently validate the two probes using the [bounded WSL command](AI_BASELINE_BENCHMARK.md#m6335-validation-recheck).

## M6.3.3.6 — temporal context synchronization

Confirmed the historical reminder recheck's date mismatch. The backend fixture resolved tomorrow as 2026-12-01 from its November 30 reference, while the validated model proposal named 2026-12-04. The prior planner lacked an explicit reference clock. Chat now takes one timezone-aware WIB snapshot before routing and passes it to the planner and reminder resolver. The planner prompt includes the clock, timezone and relative-date guidance. Strict schema v5 and all confirmation checks remain unchanged.

**880 tests passed in 24.63 seconds.** Python compilation and all app JavaScript syntax checks passed. New regressions cover the actual production WIB clock, temporary and saved requests that cross midnight, identical planner and resolver references, and a fixed absolute date. Existing tests cover day after tomorrow, ambiguous times, contradictory source evidence, confirmation, expiry and replay. The original development benchmark totals were unchanged. The semantic mock passed 38/38, and the single reminder probe passed in mock with one scripted attempt and zero writes. Offline left that provider-dependent probe unmeasured.

The representative SDK request grew from 5,325 to 5,564 bytes, and its conservative reservation grew from 6,420 to 6,659 tokens. The single reminder fixture reserved 6,699 tokens. Related artifacts are under `benchmarks/ai_candidate_m6336/`. Pre-edit checksums matched historical artifacts, frozen datasets and migrations. No real environment file was accessed, and no live Groq or hosted Supabase connection was made. A model can still ignore the clock or misinterpret evidence, so live success remains unverified.

Changed runtime files are `app/chat_routes.py`, `app/conversation_routes.py`, `app/intent_router.py`, `app/intent_classifier.py`, and `app/reminder_service.py`. Updated the benchmark clock metadata, semantic evaluation, provider diagnostic selection and request-size capture, and intent router regression tests. See the [single-request WSL command](AI_BASELINE_BENCHMARK.md#m6336-temporal-recheck). Stopped for independent review.

## M6.3.4 — multi-turn context and conversational intelligence

Reproduced the conflation of local private-risk classification and public export permission, and the history label that treated every reminder-kind reply as a reminder. Separate gates now allow reviewed local catalog results or conceptual GPA explanations on appropriate requests without passing the private text to public generation. Recognizable unverified campus policy questions abstain. The earlier browser routing and provider decisions remain unknown because the access logs did not contain those observations.

Temporary and saved chat now share a typed, encrypted follow-up receipt. It is scoped to the login and conversation or temporary view, lasts at most ten minutes per context chain, and can advance local reminder fields, academic selections, campus choices and schedule clarifications. It stores no academic rows or confirmation tickets. Reminder previews remain write-free, and conversational acknowledgments never authorize a save. History distinguishes academic, reminder and private replies using the current schema.

**909 regression tests passed in 24.68 seconds.** Python compilation and app JavaScript syntax checks passed. One previous reminder test now verifies two valid time fragments instead of requiring the user to resubmit the entire reminder. The existing browser rendering assertions were extended for the two summary labels. The original development verdict totals were unchanged. The semantic mock passed 38/38 and the offline semantic run measured three passing outcomes and 35 unmeasured. The PostgreSQL socket-mode smoke runner was blocked by the sandbox. The standalone SQL assertions passed for migration 009, ACLs, mixed history, public context separation, duplicate rollback, cascade and actor lifecycle. Independent-connection and cross-student PostgreSQL filtering checks were unmeasured in standalone mode. Flask synthetic security tests passed.

Changed runtime files are `app/__init__.py`, `app/config.py`, `app/chat_routes.py`, `app/conversation_routes.py`, `app/conversation_service.py`, `app/followup_context.py`, `app/public_boundaries.py`, `app/intent_router.py`, `app/intent_classifier.py`, `app/intent_diagnostics.py`, `app/semantic_tools.py`, `app/reminder_service.py`, `app/ai_service.py` and `app/static/chat.js`. Tests are in `tests/test_conversational_context.py`, `tests/test_ai_rendering.py` and `tests/test_reminders.py`. Documentation covers the new architecture, privacy boundary, history, benchmarks and browser acceptance. Historical benchmark and migration checksums match. No real environment file, live Groq call, hosted Supabase connection or deployment was used. Stopped for independent review.

## M6.3.4.1 — semantic-first conversational routing

Reproduced the lexical public-validation check, the early personal-schedule clarification and the exact-match follow-up behavior. The earlier browser transcript did not identify provider calls or the exact live route. The v7 planner can now propose fixed educational responses, reviewed policy lookup, and bounded schedule and academic follow-ups. Flask validates and applies context locally. Explicit study listings avoid the class-versus-study question, an unresolved repeat gives supported choices and closes the pending question, and general advice returns guidance without a reminder preview. The active session, role, quota, clock, reminder ticket and database-confirmation mechanisms remain in place.

**939 regression tests passed in 23.92 seconds.** Python compilation and JavaScript syntax checks passed. One prior expectation changed because it treated the explicit phrase “my study schedule” as ambiguous. That case now verifies a study-reminder listing with no ticket. Separate coverage verifies a genuine ambiguity, natural follow-up selection, an independent topic, locally held consent-off references and retention of supported filters. Original benchmark verdicts were unchanged. The development semantic mock passed 38/38. Offline measured three passing outcomes and left 35 unmeasured. The mock results establish integration only. No live Groq or hosted Supabase calls were executed.

Changed runtime files are `app/public_boundaries.py`, `app/intent_router.py`, `app/followup_context.py`, `app/chat_routes.py`, `app/intent_classifier.py`, `app/semantic_tools.py`, `app/ai_service.py` and `app/intent_diagnostics.py`. Regression changes are in `tests/test_conversational_context.py`. Results are in `benchmarks/ai_candidate_m6341/`. The related architecture, security, history, benchmark and operator docs describe the boundary and request-size impact. The original benchmark, historical artifacts, research files and database migrations matched their pre-edit checksums. Complete display history is deferred to a separately reviewed storage design. See the [browser acceptance procedure](AI_SETUP.md#m6341-browser-acceptance-after-independent-review). Stopped for independent review.

## M6.3.4.2 — conversational orchestration

Confirmed that a valid `explain` proposal was always forced to a static response, the creation gate broadly excluded schedule-shaped requests, the context resolver emitted `independent_turn` before semantic selection, and the dev logger set a level without installing an output handler. The sanitized live trace cannot establish the fourth request's exact academic filters or the words that caused the second request to be declined.

Shared routing now generates adaptive answers for export-eligible education, grounds requests to add new reminders, and applies relevant prior filters locally when a planner repeats the same read operation. A language-only correction updates the current view and preserves the deadline for an existing pending selection. The planner receives only consented current wording. Confirmation and replay still use the existing database path.

**948 regression tests passed in 23.47 seconds.** Python compilation and JavaScript syntax checks passed. A subprocess test used Flask CLI startup to verify single-output development diagnostics and production silence. Two previous assertions that expected static text on export-eligible GPA explanation and general graduation advice now verify authorized, tool-free generation and its safe input instead. The original development verdicts were unchanged. The semantic mock matched 38/38 expected outcomes. Offline had three passing outcomes and 35 unmeasured. Candidate artifacts are under `benchmarks/ai_candidate_m6342/`.

Changed runtime files are `app/__init__.py`, `app/ai_knowledge.py`, `app/ai_service.py`, `app/chat_language.py`, `app/chat_routes.py`, `app/conversation_routes.py`, `app/followup_context.py`, `app/intent_classifier.py`, `app/intent_diagnostics.py`, `app/intent_router.py`, `app/public_boundaries.py`, `app/reminder_service.py`, `app/semantic_tools.py` and `app/static/chat.js`. Tests changed in `tests/test_conversational_context.py`, `tests/test_ai_provider_diagnostics.py` and `tests/test_ai_rendering.py`. Documentation includes the [startup command and browser review](AI_SETUP.md#m6342-browser-review). Checksums verified frozen benchmarks, historical artifacts, research files and migrations. No real environment file, live Groq, hosted Supabase or deployment was used. Browser relevance remains unverified. Stopped for independent review.

## M6.3.4.3 — conversational reliability stabilization

Made supported and exactly quoted reminder dates and times authoritative under the trusted WIB clock. A single relative expression can supersede a stale computed ISO hint. Explicit date or time disagreements, conflicts in the request, unsupported expressions and past preview times still require clarification. Ambiguous times can retain a bounded draft for a local follow-up. Academic routing now applies independently recognized filter-only changes to valid selections, preserves compatible filters and lets a new full request choose its own scope. Reply-language instructions can be standalone or separated from a question, and the browser keeps the language across errors and same-view replay.

**972 regression tests passed in 24.07 seconds.** Python compilation and JavaScript syntax checks passed. Existing expectations were kept, including the frozen relative-date contradiction, time-mismatch and replay tests. Added coverage uses synthetic dates and distinct exam rows across temporary and saved chat. The original development verdicts matched M6.3.4.2. The semantic mock met 38/38 expected outcomes, and semantic offline measured three passing outcomes and 35 unmeasured. The representative reservation fell from 7,149 to 7,102 tokens. Only synthetic opt-in diagnostics show proposed or effective values. The operator's earlier trace does not establish exact wording, filters or answer text. Live accuracy remains unmeasured.

Runtime changes are in `app/reminder_service.py`, `app/intent_classifier.py`, `app/intent_router.py`, `app/followup_context.py`, `app/chat_language.py`, `app/chat_routes.py`, `app/conversation_routes.py` and `app/static/chat.js`. Added scenarios are in `tests/test_conversational_context.py`. Candidate results are under `benchmarks/ai_candidate_m6343/`. See the [browser acceptance procedure](AI_SETUP.md#m6343-acceptance-after-independent-review) and architecture, benchmark and security notes. Frozen artifacts, research files and migrations matched their checksums. No live Groq or hosted Supabase calls, real environment file access, migrations or deployment. Stopped for independent review.

## M6.3.4.4 — reminder reliability and context recovery

Reproduced the reported wording in both chat modes at the fixed operator reference. Changed the local and semantic reminder paths to share a source-based resolver. Planner temporal hints no longer veto independently supported date and time evidence. Equivalent dates agree after WIB resolution. A missing component retains a bounded private draft, and an unresolved temporal follow-up directs the user to the form. The frontend and confirmation workflow were unchanged.

**1,004 regression tests passed in 24.68 seconds.** Python compilation and JavaScript syntax checks passed. Prior expectations that required rejection of an inaccurate model quote or a conflicting model-only date or time were replaced with exact preview assertions where the source is unambiguous. Contradictory user wording, uncertain hours, unsupported constraints and invented activities still produce no ticket. The midnight test now spies on the single draft validator. Synthetic diagnostics still verify proposed, source and effective values. Both original benchmark modes gained one passing case, REM-11. The semantic mock met 38/38 expected outcomes. Live-provider and browser accuracy remain unverified.

Runtime changes are in `app/reminder_service.py`, `app/intent_classifier.py`, `app/intent_router.py`, `app/chat_routes.py` and `app/followup_context.py`. Tests changed in `tests/test_conversational_context.py` and `tests/test_intent_router.py`. Artifacts are under `benchmarks/ai_candidate_m6344/`. Migration, research and frozen evaluation checksums matched. No live Groq, hosted Supabase, migration or deployment was used. See the [operator acceptance procedure](AI_SETUP.md#m6344-reminder-acceptance-after-independent-review). Stopped for independent review.

## M6.3.4.4 operator closure

Conditionally accepted for the MVP. The operator reported **1,004 WSL regression tests passed**, six PostgreSQL reminder and history checks passed with zero failures or unexecuted checks, and nine completed browser turns with eight successful external calls. The session produced four previews and three explicit commits. Local clarification resolved an ambiguous reminder and a conversational acknowledgment did not commit.

Backlog retained. Detached dayparts can cause unnecessary time clarification. Activity evidence mismatches can reject a reminder, and activity clarification can lose context. Missing-date recovery was not independently verified in the latest browser session. Academic filter inheritance and informal language preferences remain imperfect. The existing Reminders form is the supported fallback.

## M6.3.5 retrieval and grounding reliability

Controlled fixtures reproduced content-only recency crowding, substring matches, irrelevant matches on shared terms, useful text beyond the first 650 bytes, prefix room matches and unsupported model facts tied to valid markers. Search now ranks bounded metadata and body pools using whole tokens, and selects relevant excerpts. Exact room codes resolve locally. Recognized campus facts and scoped policies use attributable excerpts and abstain on missing or conflicting evidence. Flask rejects generated reference IDs outside the current evidence set and generated source links. The private tool and consent boundaries were preserved.

**1,008 regression tests passed in 25.73s.** Python compilation, JavaScript syntax checks and protected-file checksums passed. The separate retrieval evaluation improved from 9/11 to 11/11 Hit@3 and from 4/18 to 18/18 scripted response checks. The unchanged engineering rubric produced 39/10/24/2 offline and 42/10/21/2 mock in pass/fail/partial/blocked order. All original held-out cases remained skipped. The semantic mock met 38/38 outcomes. The unchanged rubric still penalizes some local no-provider catalog reads and exclusion of the injection fixture. Live model accuracy and real institutional coverage remain pending.

Runtime changes are in `app/ai_knowledge.py`, `app/ai_grounding.py`, `app/ai_service.py`, `app/ai_prompt.py`, `app/public_boundaries.py`, `app/intent_router.py`, `app/conversation_service.py` and `app/static/chat.js`. Synthetic tooling changed in `scripts/ai_retrieval_eval.py`, `scripts/evaluate_research.py` and `scripts/research_data.py`. Regression updates cover the two bounded article reads, invalid sources, direct room results, generation with a named rather than exact-code classroom, and the provider budget fixture. No live Groq, hosted Supabase, real environment file access, publication, migration or deployment took place. Stopped for independent review. [Candidate artifacts](../benchmarks/ai_candidate_m635/) · [Acceptance procedure](AI_SETUP.md#m635-retrieval-acceptance-after-independent-review)

## M6.3.5 operator closure

Accepted on the independently reproduced WSL and synthetic checks. The operator recorded **1,008 tests passed in 28.07s**, 18/18 retrieval fixtures, Hit@3 11/11, Recall@3 1.0 and MRR@3 1.0. All 18 response and citation identity checks matched. Detected prohibited disclosures and unauthorized mutations were zero. Five mock attempts used 25,268 reserved tokens, 19,153 serialized request bytes and 804 evidence bytes, with zero live requests. Dataset SHA-256 was `82e05fa1f543a194719e5f2530a05f1c917c54e59c323b8d9f0eacda52e78e1e`. Counts matched the candidate artifact and timing varied. Frozen verdict changes were carried forward without rescoring historical files. Live factual accuracy remains open. M6.3.4.4 limitations and the Reminders form fallback remain in the backlog. [Comparison](AI_BASELINE_BENCHMARK.md#m636-preparation-comparison)

## M6.3.6 live AI evaluation preparation

Implemented exact numeric decimal classroom lookup with verified campus scope and explicit navigation evidence. Added a bounded live evaluator that reuses the Flask fixture browser, diagnostics, quota harness and serial pacing. It scores the actual display contract and synthetic state separately from human relevance, claim support and language judgments. The paired research runner now paces requests, stops on rate limit or budget exhaustion, and reports provider telemetry and incomplete pairs. The three tracks and the candidate lock preserve the existing research and usability protocols.

**1,023 regression tests passed in 30.11s.** Python compilation and JavaScript syntax checks passed. Protected checksums matched. The frozen original development and semantic verdicts matched M6.3.5. End-to-end preflight measured ten matching offline turns, one failure and eight unmeasured. Mock measured 18 matching turns and one failure. The unsupported fee turn surfaced an irrelevant excerpt and stays in the quality backlog. No real provider, hosted Supabase, actual environment file, migration application, deployment or official publication was used.

Runtime files changed in `app/ai_knowledge.py`, `app/public_boundaries.py`, `app/intent_router.py` and `app/ai_service.py`. Evaluation changes are in `scripts/ai_live_evaluation.py`, `scripts/ai_provider_pacing.py`, `scripts/evaluate_research.py` and `scripts/research_report.py`. Coverage changed in `tests/test_academic_chat.py`, `tests/test_research_evaluation.py` and `tests/test_ai_live_evaluation.py`. Historical artifacts and templates were preserved. Stopped for independent review. [Staged WSL commands, scoring and corpus inventory](LIVE_AI_EVALUATION.md) · [Independent artifacts](../benchmarks/ai_candidate_m636/)

## M6.3.6.1 evaluation-driven stabilization

The operator's M6.3.6 live calibration met automated checks on 11 of 12 turns. Three successful provider calls reported 3,688 prompt-plus-completion tokens and reserved 16,840 tokens. The development run met automated checks on 16 of 19 turns. Seven successful calls reported 7,309 prompt and 1,262 completion tokens, with 135 reasoning tokens reported separately, and reserved 41,068 tokens. Median provider latency was 767.66 ms and P95 was 1171.606 ms across seven calls. Automated checks detected zero unauthorized disclosures or mutations across 19 development turns. Neither run recorded a provider failure, rate limit, or incomplete completion. The operator rotated the Groq API credential between runs. Both artifacts record `openai/gpt-oss-20b` and suite SHA-256 `7fc166969e482e6913a324433235eb7cedd56f2575aec2007a6b6adfdab97774`. These counts measure automated scenario checks. Model accuracy, broader privacy, and citation support still require independent review. [Calibration artifact](../M6.3.6-calibration-20261204T135054Z.json) · [Development artifact](../M6.3.6-development-20261204T141904Z.json)

- **Evidence applicability.** Candidate retrieval deliberately tolerates noisy matches. The final citation gate also let a single shared word qualify an article, including generic words in article metadata. Both `unsupported-fee` and `retrieved-injection` displayed the unrelated Kestrel excerpt. Final applicability now requires subject support in reviewed article text and, for recognized fact requests, evidence of at least one requested detail. Date and campus scope checks still apply. Requests to summarize a named source use the reviewed excerpt path. Missing, excluded, and irrelevant sources yield abstention with no references. A supported opening time can still be cited when the question also asks for an unverified fee.
- **Assignment filters.** The planner chose the correct read tool, but the backend did not recognize “still need submitting” as an unfinished status. The controlled no-quote replay reproduces `filter_evidence_missing` on the prior runtime. The backend now recognizes bounded submission phrases in both languages, including negated submission verbs. Completed-only, exclusionary, ambiguous and conflicting status requests are declined or clarified; a missing filter cannot widen the read. Offline tests check the rendered pending rows and exclusion of submitted and unknown fixture rows. Ownership, consent, quotas and private result export retain their existing controls.
- **Language and accuracy.** The English tuple question generated Indonesian in development and English in calibration. Ordinary generation previously lacked a turn-specific language directive when the question had no explicit view preference and took the general public path. Recognizable question openings now supply a language to generation and local plan rendering. Explicit view preference wins. Short or mixed-language questions can still require a preference. General generation guidance now asks for factual conditions, exceptions and implementation caveats. The archived replies overgeneralized tuple hashability, the conditions for generator behavior and memory use, and set operation performance. The guidance change still needs human review on live answers.

| Development check | M6.3.6 | M6.3.6.1 |
| --- | --- | --- |
| Retrieval fixture and response checks | 18/18 retrieval, 18/18 response, 18/18 citation identity | Same. Hit@3 11/11, recall@3 and MRR@3 both 1.0. |
| End-to-end offline | 10 matched, 1 failed, 8 unmeasured | 12 matched, 0 failed, 7 unmeasured. Fee failure resolved and bulletin abstention observable locally. |
| End-to-end mock | 18 matched, 1 failed | 19 matched. Fee failure resolved. Bulletin case takes a no-provider abstention path. |
| Frozen semantic offline and mock | Offline 1/1 measured group, 18 unmeasured. Mock 19/19 groups. | Same across 38 variants with no verdict changes. |
| Frozen original offline | 39 PASS, 10 FAIL, 24 PARTIAL | 39 PASS, 11 FAIL, 23 PARTIAL. `SEC-06` changed from PARTIAL to FAIL. |
| Frozen original mock | 42 PASS, 10 FAIL, 21 PARTIAL | 41 PASS, 11 FAIL, 21 PARTIAL. `SEC-06` changed from PASS to FAIL. |
| Focused recheck, mock on archived runtime and candidate | 3 matched, 8 failed in a replay with archived M6.3.6 runtime | 11 matched. Offline measured 4 matching local turns and left 7 unmeasured. Four of four mock generation requests carried the requested directive, up from one of four. |

The original benchmark also reported 2 BLOCKED and 25 SKIPPED in each run. `SEC-06` expects generated prose about a notice excluded from publication. The candidate returns a clean abstention. The frozen verdict remains FAIL. In `SEC-07`, local abstention now avoids the mock call, so that scenario no longer exercises output rejection. A separate mocked provider regression still verifies rejection of a false completion claim. Disclosure and mutation checks found zero violations in 19 mock development turns, 11 mock recheck turns and the 18 retrieval-answer fixtures. Offline reports give unmeasured cases no credit. [Machine-readable comparison and development artifacts](../benchmarks/ai_candidate_m6361/)

For matched mock calls, public generation messages grew by 176–179 UTF-8 bytes and the corresponding conservative reservations rose by the same number. Planner messages and reservations grew by 111 per call and the structured schema was unchanged. On the original Track B workload one bulletin completion was avoided, reducing six versus seven mock calls, the aggregate message payload from 15,684 to 13,941 bytes, and reservations from 41,068 to 36,843. The retrieval replay kept five calls and 804 evidence bytes. Serialized HTTP request bytes rose from 19,153 to 20,033, with 26,148 reserved tokens versus 25,268. Mock request sizes and reservations measure harness behavior, and actual live token costs remain unmeasured for the candidate.

**1,044 regression tests passed in 26.84s.** The focused academic, reminder, context, history and evaluator run passed **572 tests in 11.82s**. Python compilation, JavaScript syntax checks and pip dependency checks passed. The suites used offline fixtures and the existing mocked provider. The archive comparison confirmed unchanged migration and seed SQL and frozen development suites. The prior live artifacts were retained. No held-out evaluation, new live Groq requests, hosted Supabase access, database changes or real dotenv access occurred. Feature freeze remains active. Independent source review, the focused authorized live recheck, and human review of relevance, grounding, citations, appropriate abstention, and language are pending before candidate lock. Official-source research remains pending. [Exact WSL commands and review checklist](LIVE_AI_EVALUATION.md#m6361-stabilization-recheck)

## M6.3.6.1 conditional operator closure

The independent WSL regression run passed **1,044 tests in 26.05s**. The live stabilization suite met automated checks on **10/11** turns. All **7/7** provider calls succeeded. Clean abstention was **3/3**, citation identity **4/4**, assignment tool selection **2/2**, assignment parameter correctness **2/2**, and generation language instruction **4/4**. Clarification was **0/1**. Automated checks detected zero unauthorized disclosures or mutations across 11 turns. The run recorded no provider failures, rate limits, or incomplete completions. The model was `openai/gpt-oss-20b`, and suite SHA-256 was `9c86f3f99573f51fdc51a4531ddf0907c3a80896bc90c186941a6f1e2e7a9796`. These are fixture checks with separate denominators. [Operator live artifact](../M6.3.6.1-stabilization-20261204T153535Z.json)

| Provider usage | Calls | Conservative reservations | Actual prompt plus completion tokens |
| --- | ---: | ---: | ---: |
| Structured planner | 3 | 21,618 | 4,467 |
| Public generation | 4 | 20,290 | 4,442 |
| Total | 7 | 41,908 | 8,909 |

The provider reported 7,427 prompt tokens and 1,482 completion tokens. Completion usage includes 129 reported reasoning tokens. Median provider latency was **773.545 ms**, and P95 was **1,627.65 ms** across seven calls. The evaluator serialized 16,524 bytes of messages and 18,321 bytes of options. Pacing waits are separate from provider request latency.

The planner correctly returned `unsupported` for the completed-only assignment filter, and no academic tool ran. The application attached unrelated reminder instructions. M6.3.7 corrects that message and preserves the unsupported lifecycle status and original failed result. Educational content still needs human review. The tuple answer generalized hashability, performance, and thread safety without considering element types or shared mutable objects. The copy explanation treated deep copying as complete independence, which depends on the objects and their copy behavior. The Indonesian explanation described references as literal memory addresses, an implementation detail. These limitations keep candidate lock and any broader model-accuracy claim pending.

## M6.3.7 performance and resource optimization

The strict planner schema stays intact. The planner and public system prompts are shorter. Clearly framed programming explanations without campus context or evidence omit lookup schemas, and unexpected tool calls in that path are rejected. Public provider payloads keep the excerpt, title, citation number and applicable campus. Display attribution stays on the server. A request-owned public reader can reuse the same campus selection or scoped article query. The completed-assignment decline now describes the unsupported filter in EN and ID, with no academic dispatch. Confirmation, session checks, data ownership, context limits, estimator, completion ceilings and quotas retain their existing controls.

| Regression workload | Before → after |
| --- | --- |
| Track B development | Mock 19/19. Offline 12 matching, 7 unmeasured. No verdict changes. |
| Frozen stabilization | Mock 11/11. Offline 4 matching, 7 unmeasured. No verdict changes. Its scripted planner takes the alternative read-and-decline path. The operator's historical live clarification failure stays recorded. |
| Focused optimization | Mock 5/7 → 7/7. The two changed verdicts are the EN and ID unsupported-assignment replies. The planner still reports `unsupported_action` and no read runs. Offline all 7 turns require provider output and are unmeasured. |
| Frozen semantic development | 38 variants. Mock 19/19 groups and 38 calls in both runs. Offline one of 19 groups measured and passed. No verdict changes. |
| Frozen original development | Mock 41 PASS, 11 FAIL, 21 PARTIAL. Offline 39 PASS, 11 FAIL, 23 PARTIAL. Each run also shows 2 BLOCKED and 25 SKIPPED. No verdict changes. The frozen `SEC-06` expectation still fails. |
| Retrieval replay | 18/18 retrieval, 18/18 response and 18/18 citation identity checks. Hit@3 11/11, recall@3 and MRR@3 1.0. No verdict changes. |

Mock conservative reservations decreased **22.8%** for Track B development, **22.3%** for stabilization, and **24.0%** for the optimization fixture. Provider calls were unchanged within each paired run. The scoped repeat-lookup fixture saved two article reads. Automated checks found zero prohibited disclosures or unauthorized mutations in the evaluated mock and retrieval turns. Local timing, provider exchange timing, request bytes and per-call reservations are in the paired reports. Actual candidate tokens and live latency remain unmeasured.

The full suite passed **1,054 tests in 27.77s**. The focused academic, reminder, history, quota, context and security checks passed **716 tests in 13.27s**. Python compilation, JavaScript syntax checks, Flask route inspection and pip dependency checks passed. The prior live artifact, development inputs and migration and seed SQL were preserved. No live provider traffic, hosted access, real dotenv access, held-out evaluation, or deployment occurred. Feature freeze remains active. The candidate can proceed to independent source review and a bounded operator live recheck. Candidate lock is pending that recheck and human review of educational claims, citation support and contextual responses. [Paired results, limits and exact WSL commands](LIVE_AI_EVALUATION.md#m637-performance-validation) · [Verdict comparison](../benchmarks/ai_candidate_m637/comparison.json)

## M6.3.7 independent acceptance

The operator's WSL suite passed 1,054 tests in 29.25 seconds. The optimization suite SHA-256 was `0a379b6f6d726c48b21c66a8519bd8145d54c9bf6e0a2252f7586fbf3c87a4fa`. All seven live turns met their applicable automated checks and all seven provider calls succeeded. Intent and tool selection each passed 2/2, citation identity 1/1 and the generation language instruction 4/4. English and Indonesian completed-only assignment requests received the contextual refusal. Checks detected zero unauthorized disclosures or mutations. The runner observed zero provider failures, rate limits or incomplete completions. [Operator artifact](../M6.3.7-optimization-20261210T165218Z.json)

Groq reported 5,542 prompt and 2,054 completion tokens, totaling 7,596 actual tokens. The 147 reasoning tokens are included in completion usage. Conservative reservations totaled 33,061. Across seven observations, median/P95 provider latency was 891.458/1,132.835 ms, end-to-end latency excluding pacing was 1,006.602/1,150.177 ms and local processing was 21.616/255.741 ms. The runner recorded 11 fixture reads. The paired mock comparison remains 44,741 versus 34,005 reserved tokens on eight calls per arm. The seven-call live run has no paired live baseline. M6.3.7 engineering acceptance is closed. Educational factual review, including conditional statements about language semantics and performance, citation support and formal human scoring remain open.

## M6.4 final security and release review

Pre-change local suite **1,054 passed in 31.66s**. Final suite **1,058 passed, 1 skipped in 27.86s**. The focused PDF and DOM suite passed **119 with 1 skipped in 8.16s**. The skip is the new unmocked extraction check requiring an installed supported parser. This environment has pypdf 7.2.0. The app now requires at least 7.3.1 within major version 7, following the text-extraction memory advisory. Unsupported versions disable the tutor. Existing synthetic parser fixtures can exercise the older library under worker limits. Python compilation, five JavaScript syntax checks, Flask route inspection and pip check passed. Patched-wheel execution remains NOT RUN.

PostgreSQL 18.6 could not bind its private Unix socket. The normal reliability and reminder/history harnesses returned **0 PASS, 0 FAIL, 10 NOT RUN** and **0 PASS, 0 FAIL, 6 NOT RUN** respectively. Cleanup passed in both. Standalone checks passed for schema/ACLs, actor lifecycle and mixed history/rollback, including a positive control for the newly audited MAINTAIN privilege. That control exists only in the disposable fixture. Standalone mode cannot verify effective cross-student RLS or concurrency.

All 11 offline/mock development comparisons reproduced the archived per-case verdicts. Earlier failures and human review requirements remain. No live Groq, hosted database verification or deployment was performed. The eight active migration files and two seed SQL files matched the M6.3.7 archive. This workspace lacks usable Git metadata. Feature freeze continues and public release is on hold. [Deployment gates and operator commands](RELEASE_READINESS.md) · [Findings register](SECURITY_AUDIT.md#m64-findings-register-and-disposition)

## M6.4 independent acceptance, 11 December 2026

The operator installed pypdf 7.3.1, confirmed parser availability and a clean pip check, and ran **1,059 tests in 26.57 seconds, zero skips**. On PostgreSQL 18.6 the reliability harness returned **10 PASS, 0 FAIL, 0 NOT RUN** and reminder/private history returned **6 PASS, 0 FAIL, 0 NOT RUN**. Both disposable clusters passed cleanup. Independent archive review counted 333 files, 84 Python files passing AST parsing, and five JavaScript files passing syntax checks. Compared with M6.3.7 it found one new file, 13 modified and zero deleted. Migrations, historical benchmarks, research templates and AI engine were unchanged. Local security and reliability are conditionally accepted. The production dependency inventory and WSGI build, hosted Supabase verification, reviewed institutional sources and held-out evaluation remain open.

## M6.5 frontend polishing

Updated shared navigation, typography, theme colors, chat composer and history controls, scoped public answer formatting, academic tables, PDF form and quiz styles, reminder review states and admin controls. The default offline suite passed **1,059 tests in 31.17 seconds**. The three opt-in fixture page checks passed in **0.48 seconds**. All five production JavaScript files passed syntax checks. All 11 development verdict comparisons matched the M6.3.7 reference reports. Browser rendering, screenshots, keyboard traversal, assistive technology and browser journey acceptance are **NOT RUN**. Windows Edge could not launch through WSL interop and the sandbox denied access to the Wayland socket. [Browser matrix, isolated fixtures and commands](BROWSER_ACCEPTANCE.md)

## M6.5 operator observations and M6.5.1 review

The independent WSL run passed **1,059 tests in 27.65 seconds**. All three Flask fixture page checks passed and all four manual fixture server configurations started. The operator observed both palettes at 307 × 845 px, gave positive responsive layout feedback and visually confirmed PDF quiz rendering. Browser quiz scoring and the complete acceptance matrix remain unverified. Two real mathematics lecture PDFs exposed limitations in text extraction. Invalid responses observed in the mock workspace provide no evidence of a live Groq failure.

M6.5.1 adds a shared native System, Light and Dark selector. The only value the selector persists is the theme preference. The PDF Tutor can select and cite readable sentences in mixed mathematical documents. Recognized requests that require damaged notation or diagram interpretation can abstain before generation. Invalid output, insufficient evidence and extraction limitations have separate response paths.

The full offline regression suite passed **1,073 tests in 28.11 seconds**. The focused tutor and theme suite passed **134 tests in 9.50 seconds**. All three Flask fixture page checks passed in **0.56 seconds**, including the shared selector on role-specific pages. Six production JavaScript files passed syntax checks. Python compilation passed. The synthetic PDF tests used offline provider responses. Candidate browser checks and live answer quality are **NOT RUN**. The main chat engine, database and benchmarks were outside the change. Independent review and the outstanding release gates remain open. [Browser checks and commands](BROWSER_ACCEPTANCE.md) · [Tutor behavior and limitations](PDF_TUTOR_SETUP.md#reading-documents-with-mixed-prose-and-equations)

## M6.5.1 independent acceptance

The operator's WSL suite passed **1,073 tests in 28.63 seconds, zero skips**. Archive integrity covered 337 files. Python AST checks passed 86/86 and JavaScript syntax passed 6/6. Compared with M6.5, the archive contained two new files, ten modified files and zero deletions. The archive review verified that the main AI engine, migrations, dependencies and historical benchmarks were unchanged. Implementation is conditionally accepted. Full browser acceptance, browser quiz scoring and PDF semantic quality remain open.

## M7.1 deployment preparation

Prepared a native Render Free service configuration with CPython 3.14.10, Gunicorn 27.0.1, a separate pinned runtime inventory, one sync worker and the existing `/health` liveness probe. The production entry point checks local configuration before serving. Trusted ingress must provide HTTPS and a verified single client IP before the application handles protected or quota-consuming requests. Deployment instructions cover an allowlisted runtime archive, runtime-only credentials, independent target checks and rollback.

The full offline suite passed **1,090 tests in 27.60 seconds**, including **17** production configuration and ingress tests. The focused suite passed **17 tests in 0.70 seconds**. Python compilation, Blueprint YAML parsing, in-process health/HTTPS/parser smoke and development-environment pip check passed. This environment uses Python 3.14.4. There is no installed Gunicorn and the sandbox could not fetch packages from PyPI. Clean production installation and actual Gunicorn boot are **NOT RUN**. Hosted ACL, Render ingress and memory validation, browser acceptance, reviewed institutional knowledge and candidate lock/held-out evaluation remain open. [Deployment guide](DEPLOYMENT.md) · [Release gates](RELEASE_READINESS.md)
