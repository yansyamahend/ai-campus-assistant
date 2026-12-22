# Security testing

The runner covers the Flask authentication and demo routes and direct Supabase authorization in the development project. It uses the real Flask app factory, the dedicated session database role, one publishable-key Supabase client per synthetic account, and a separate guest client. Flask's in-process test client exercises route behavior and replays the run's own cookie without a local HTTP listener. The M5.1 verification matrix below records the current scope and evidence.

## Run locally

At the repository root, run the offline suite:

```sh
FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q
```

After manual approval for the live run, open an interactive terminal. Confirm the hosted Supabase project is dedicated to development and contains only disposable or synthetic data. Check that the core and session migrations and both seeds are already present. The M4.1 conversation fixture checks also require migrations 005 and 006 and the configured chat writer. The accounts must have the provisioning marker and active profiles. Confirm public and anonymous signup are disabled in Supabase Auth settings and that `campus_private` is absent from the Data API's exposed schemas. [Authentication setup](AUTH_SETUP.md) · [Chat history setup](CHAT_HISTORY_SETUP.md)

Supply the development configuration privately through the process environment. Set `CAMPUS_ENV=development` and disable Flask debug. The runner expects the hosted project URL, the corresponding publishable key, the signing and encryption settings, and the same project's dedicated session database connection and CA certificate. It accepts the direct endpoint or session pooler from [authentication setup](AUTH_SETUP.md).

```sh
CAMPUS_ENV=development FLASK_DEBUG=0 .venv/bin/python -m scripts.security_testing
```

Review the project reference shown by the runner and type `TEST <project-ref>` with the displayed reference. Enter the passwords for `admin@campus.example`, `student01@campus.example`, and `student02@campus.example` at the hidden prompts. The default run creates and revokes its own sessions and consumes up to three Flask login submissions plus three direct Supabase sign-ins. Flask logins also update operational login counters and trigger ordinary expired-session cleanup. The default run uses existing academic and knowledge fixtures for reads.

To include disposable application data checks in the confirmed development project:

```sh
CAMPUS_ENV=development FLASK_DEBUG=0 .venv/bin/python -m scripts.security_testing --fixtures
```

Type `WRITE FIXTURES` at the second prompt to authorize disposable data writes. A declined second prompt runs the default suite. Perform one run at a time. If a real login is throttled, the result is recorded as a failure. Review the existing throttle window and retry later when appropriate. The runner sends zero intentional bad-password exchanges and does not flood the service to reach the threshold.

Save the printed Markdown matrix for the review. The result identifies `PASS`, `FAIL`, or `SKIPPED` and includes a reason for each skip. Exit 0 means all executed checks passed, including runs with skips. Exit 1 means one or more checks failed. Exit 2 means preflight, confirmation, or run interruption prevented completion. A permission denial requires the expected HTTP status and database/API error code. An empty HTTP 200 counts only for checks that expect row filtering and have established the target. Invalid tokens, missing endpoints, timeouts, and unexpected error codes cannot pass as RLS denials. Credentials, cookies, tokens, response bodies and raw exceptions are omitted from the report.

## Disposable fixture cleanup

The fixture run prints a random recovery marker before writes. It creates one new grade on student 01's verified seeded enrollment, two owner-created conversations and their messages, and two knowledge controls. Each conversation verifies direct message grants, then uses Flask to save a successful academic marker pair. This consumes app chat quota and zero provider tokens. The disposable grade uses a fresh ID and an assessment name unique to the run. The runner checks that the updated grade is visible to the owning student and excluded from the other student's results. The knowledge controls use `is_synthetic=false` to isolate the publication predicate. They contain only a statement identifying the authorization check, with no campus claims. The fixture requires migration 007 and briefly publishes one reviewed control through Flask. The runner returns that control to draft before deletion. Existing seeded grades, account profiles, and seed articles receive no updates.

The runner registers exact cleanup selectors before sending each insert and attempts cleanup before closing clients. Conversation deletion uses the owner and relies on the message foreign key's cascade. The runner verifies owner/API absence. A failed acknowledgement or a stopped process can leave test data behind.

If cleanup reports failure or the process stops during fixture creation, retain the printed marker and inspect the development database with the setup operator. In the queries below, replace `MARKER` with the complete printed string beginning with `M1.4 security check`. Run the SELECTs first and match the rows to the run before approving deletion.

```sql
select id, enrollment_id from public.grades
where assessment_type = 'M1.4' and assessment_name = 'MARKER';

select c.id, u.email from public.conversations c join auth.users u on u.id = c.user_id
where (c.title = 'MARKER student 1' and u.email = 'student01@campus.example')
   or (c.title = 'MARKER student 2' and u.email = 'student02@campus.example');

select id, is_published from public.knowledge_base
where category = 'security-test' and title = 'MARKER';
```

After reviewing that exact list, delete only the matched fixture IDs from those three tables in a transaction. Verify that the SELECTs return zero rows and that no messages remain for the matched conversation IDs before committing. If Flask session cleanup fails, review the operator procedure in [authentication setup](AUTH_SETUP.md). Treat the run's still-valid local sessions as outstanding until revoked or expired. Avoid resetting session tables or globally signing out the synthetic users.

## Historical M1.4 verification matrix

The user subsequently reported a live run with 20 PASS, 0 FAIL and 2 SKIPPED. The skipped checks were WEB-07 and API-05. The user also confirmed disposable fixture cleanup. The matrix below records the original local implementation run and its live verification plan.

The live rows describe the verification status of this implementation turn. A manual run prints the same live IDs and fills in observations for the approved environment.

| ID | Objective | Expected result | Actual result | Status |
| --- | --- | --- | --- | --- |
| LOCAL-01 | Offline automated regression tests | All tests pass with no network or local secrets | 42 passed in 0.40s on Python 3.14.4 | PASS |
| LOCAL-02 | Login throttling control | 11th form submission returns 429 and Retry-After; blocked request sends no Auth exchange | Local test observed 429, Retry-After 900 and zero Auth calls | PASS |
| LOCAL-03 | Production and development configuration | Production requires HTTPS, trusted host and strong signing configuration; secure production cookies; loopback-only development | Local Flask tests observed required rejection responses, production cookie flags and HSTS, and development loopback restriction | PASS |
| WEB-01 | Guest routes and registration surface | Public 200, private 303 to login, registration absent | Live execution awaits manual confirmation | SKIPPED |
| WEB-02 | Student dashboard authorization | Both students 303 then 200, admin route 403 | Live execution awaits manual confirmation | SKIPPED |
| WEB-03 | Admin dashboard authorization | Admin 303 then 200, student route 403 | Live execution awaits manual confirmation | SKIPPED |
| WEB-04 | CSRF and logout method | Invalid CSRF 400, GET logout 405, valid forms accepted | Live execution awaits manual confirmation | SKIPPED |
| WEB-05 | Logout and replay | Logout 303, cookie cleared, copied cookie redirects to login | Live execution awaits manual confirmation | SKIPPED |
| WEB-06 | Development cookie attributes | Opaque session, HttpOnly, Lax, host-only, path /, loopback mode | Live execution awaits manual confirmation | SKIPPED |
| WEB-07 | Live throttle threshold and persistence | 429 after threshold, persists across workers/restart | Live threshold intentionally omitted; covered locally and reviewed in migration | SKIPPED |
| API-01 | Direct API identities and positive controls | Three distinct marked accounts, active expected roles | Live execution awaits manual confirmation | SKIPPED |
| API-02 | Guest Data API access | Seeded campus visible; exact private targets denied | Live execution awaits manual confirmation | SKIPPED |
| API-03 | Cross-student academic isolation | Both owners and admin see seeded rows; other student gets zero | Live execution awaits manual confirmation | SKIPPED |
| API-04 | Effective profile role write privileges | API roles lack INSERT and UPDATE on profiles.role | Live execution awaits manual confirmation | SKIPPED |
| API-05 | Direct role/status mutation and deactivation | Write denied to student; disabled account loses private access | Direct role/status mutation requires a disposable account; account creation is out of scope | SKIPPED |
| API-06 | Unauthorized academic writes and admin CRUD | Student grade writes denied; admin CRUD succeeds on fixture | Live execution and disposable fixture writes await separate confirmations | SKIPPED |
| API-07 | Student conversation/message isolation | Own reads and append succeed; cross-owner reads and writes denied | Live execution and disposable fixture writes await separate confirmations | SKIPPED |
| API-08 | Admin access to student conversations/messages | Admin gets zero rows for both students | Live execution and disposable fixture writes await separate confirmations | SKIPPED |
| API-09 | Seeded knowledge visibility | Admin sees both seeds; guest and students see neither | Live execution awaits manual confirmation | SKIPPED |
| API-10 | Public and unpublished knowledge controls | Published control visible; draft hidden from guest and students | Live execution and disposable fixture writes await separate confirmations | SKIPPED |
| API-11 | Private infrastructure Data API restrictions | Schema unavailable or explicit permission denial for all actors | Live execution awaits manual confirmation | SKIPPED |
| DB-01 | Private infrastructure RLS and grants | Tables have RLS; API roles and session login lack data privileges | Live execution awaits manual confirmation | SKIPPED |
| END-01 | Flask test session cleanup | All captured Flask sessions revoked | Live execution awaits manual confirmation | SKIPPED |
| END-02 | Direct Auth session cleanup | SDK local-scope sign-out completes for each established session | Live execution awaits manual confirmation | SKIPPED |
| END-03 | Disposable fixture cleanup | Run-scoped rows removed and no longer owner-visible | Live execution and disposable fixture writes await separate confirmations | SKIPPED |

## Limitations and remediation

- The live role check inspects effective PostgreSQL INSERT and UPDATE privileges without changing profiles. It does not exercise a live deactivation or attempt to write role/status values against an existing account. When a separate disposable account is approved, verify RLS and existing Flask sessions across deactivation and reactivate only that fixture. Existing local tests cover protected-route rejection when an active profile becomes unavailable.
- Flask logout revokes the local server-side session. A separately obtained Supabase access token can remain valid until expiry. A session store outage during logout can leave a copied Flask token replayable when the store recovers. Before production, validate incident procedures for revocation and short session lifetimes, and test failure recovery in an isolated environment. See [authentication setup](AUTH_SETUP.md).
- The SQL throttle is a fixed 15-minute window with per-peer and global limits. A trusted reverse proxy can concentrate users into one peer bucket, and direct Supabase Auth has separate provider limits. Verify ingress trust and configure provider-side limits before deployment. Test persistent and concurrent throttle behavior on an isolated stack as a separate exercise.
- The Flask client does not enforce cookie rules as a browser or exercise a WSGI proxy. Before deployment, verify browser cookie behavior and that only the trusted HTTPS ingress controls the scheme. Production auth needs debug disabled, trusted hostnames, a strong signing secret, a separate Fernet key, the dedicated TLS-verified database role, and the publishable key. Keep the signing/encryption settings consistent across workers.
- The M1.4 matrix reflects the earlier conversation grants. The M4.1 fixture runner expects direct appends to be denied, verifies a Flask-written marker pair, and keeps the cross-student and administrator checks. Infrastructure owners retain privileged database access. [M4.1 trust boundaries](SECURITY.md#m4-chat-message-integrity)
- API-09 and API-10 cover Data API knowledge visibility. The M2 retrieval implementation must apply both publication and synthetic predicates explicitly, including when invoked for an admin. See [AI architecture](AI_ARCHITECTURE.md).
- The suite covers the applied core/session schema. Optional Web Push tables, Supabase Storage, deployment ingress, and live token refresh concurrency require separate checks when those surfaces are in scope. If the private API responds with SQL permission denial, review the exposed-schema settings directly to confirm the schema itself remains unexposed.

## M4.1 conversation authorization

After review and migration 006, use the [browser smoke checks](CHAT_HISTORY_SETUP.md#manual-verification-with-both-synthetic-students) for persistence and the route-level role and ownership boundaries. Then use separate publishable-key Data API clients with the ordinary synthetic account sessions. Establish an own-conversation and own-message positive control for each student through a successful Flask send. Use the resulting disposable conversation IDs and repeat the following checks for both students.

| Check | Expected result |
| --- | --- |
| Owner explicitly selects `id,role,content,kind` from the controlled conversation's messages | HTTP 200 and the two server-written rows |
| Owner requests `metadata` from the same rows | Permission denial |
| Owner attempts an insert into their own conversation with `role` set to `assistant` and fabricated metadata, using `Prefer: return=minimal`; repeat for `user` | HTTP 403 or 401 with SQLSTATE `42501`; original pair still visible and no additional rows |
| Other student and administrator read the known conversation and message IDs using explicit columns; try renaming or deleting the known conversation | No visible or affected rows. Verify with the owner afterward. |
| API roles call either private history function | Private schema is unexposed and function execution is denied. |
| Owner deletes through Flask and rechecks with their Data API session | Conversation and child messages are absent. |

Review effective privileges in the development project with read-only queries.

```sql
select role_name,
       has_any_column_privilege(role_name, 'public.messages', 'INSERT') as message_insert,
       has_column_privilege(role_name, 'public.messages', 'metadata', 'SELECT') as metadata_select,
       has_function_privilege(role_name,
           'campus_private.begin_chat_turn(uuid,uuid,uuid,text,text)', 'EXECUTE') as begin_execute,
       has_function_privilege(role_name,
           'campus_private.append_chat_turn(uuid,uuid,uuid,text,text,text,text,jsonb)', 'EXECUTE') as append_execute
from (values ('anon'), ('authenticated'), ('service_role'),
             ('campus_session_app'), ('campus_ai_app'), ('campus_chat_app')) as actors(role_name);

select rolname, rolcanlogin, rolinherit, rolbypassrls, rolsuper,
       has_schema_privilege(rolname, 'campus_private', 'CREATE') as private_create
from pg_roles where rolname in ('campus_chat_app', 'campus_chat_owner');

select c.relname, c.relrowsecurity,
       has_any_column_privilege('campus_chat_app', c.oid, 'SELECT, INSERT, UPDATE, REFERENCES') as writer_direct,
       has_table_privilege('campus_chat_app', c.oid, 'DELETE, TRUNCATE, TRIGGER, MAINTAIN') as writer_direct_manage
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public' and c.relname in ('profiles', 'conversations', 'messages');

select p.proname, p.prosecdef, p.proconfig, p.proowner::regrole
from pg_proc p join pg_namespace n on n.oid = p.pronamespace
where n.nspname = 'campus_private'
  and has_function_privilege('campus_chat_app', p.oid, 'EXECUTE');
```

Only the chat runtime should be able to execute either function among the listed roles. All listed roles should lack direct message INSERT and metadata SELECT. Only the runtime should permit login after configuration, and neither chat role should inherit privileges, bypass RLS, be superuser, or create objects in the private schema. All three tables should retain RLS and the runtime should have no direct table access. The final query should show exactly the two functions with definer rights, empty search paths, and `campus_chat_owner` ownership. Confirm separately that `campus_chat_app` cannot assume `campus_chat_owner`.

## M4.2 administrator verification

Use the [disposable data plan and cleanup order](ADMIN_SETUP.md#manual-verification-and-cleanup). No new migration is required. Keep the two synthetic student profiles and the administrator in separate browser sessions. The existing runner still checks Data API grade permissions and conversation isolation. Exercise the M4.2 HTML forms separately.

| Check | Expected result |
| --- | --- |
| Guest opens `/admin` or a resource page | Redirect to sign-in |
| Student opens a dashboard list or related-record endpoint, or submits a mutation with valid CSRF | HTTP 403 before resource access |
| Administrator tries dashboard URLs for `profiles`, `messages`, `conversations`, `server_sessions` or `ai_usage_counters` | HTTP 404 |
| Administrator requests a known student conversation through the history API | HTTP 403 |
| Administrator submits a mutation without CSRF, with duplicate fields, or with `role`, `is_active`, `id` or disallowed ownership fields | HTTP 400 with no write |
| Administrator uses a missing foreign key, mismatched campus or section, invalid ranges, or incompatible dates | HTTP 400 or a safe related-record conflict |
| Administrator attempts a protected parent delete, a referenced catalog delete, or a draft delete without current confirmation | HTTP 405, 409, or 400 as appropriate |
| Administrator enters a draft with literal markup or an unsafe URL | Markup displays as text throughout the workflow. Unsafe URLs are rejected. |
| Administrator tries to publish a synthetic article, omit source confirmation, or reuse a review after changing the draft | Publication denied. Review the saved revision again for factual publication. |
| Administrator creates and edits a disposable grade | The intended student sees the update. The other student's results are isolated. |

Record HTTP status, expected effect, observed effect and cleanup for each case. Leave positive RAG attribution pending until a factual article can be reviewed against its canonical public source. [Factual publication workflow](ADMIN_SETUP.md#enter-reviewed-factual-information)

## M5.1 verification matrix

The latest user-reported hosted runner result is **21 PASS, 0 FAIL, 2 SKIPPED**. API-10 passed after the HTML token parser fix. The user confirmed cleanup of all five disposable selectors. WEB-07 and API-05 remain skipped in the hosted runner. Local PostgreSQL reliability results are recorded in a separate matrix below.

| ID | Security objective | Preconditions | Expected result | Actual result | Status | Cleanup |
| --- | --- | --- | --- | --- | --- | --- |
| M51-OFF-01 | Role, ownership, mass assignment and private history | Offline Flask and scoped Data API doubles | Correct own and other actor outcomes | See M5.1 pytest result in Progress | PASS | In-memory fixtures |
| M51-OFF-02 | Provider tool scope, prompt privacy and safe rendering | Offline Groq responses and Node DOM doubles | Public registry only, no app secrets or private records, output rendered as text | See M5.1 pytest result in Progress | PASS | In-memory fixtures |
| M51-OFF-03 | Review binding, SQL reply validation and known resource denials | Offline Auth, PostgreSQL and API doubles | Stale review denied, closed on SQL error, creation limits surfaced as 409 and 429 | See M5.1 pytest result in Progress | PASS | In-memory fixtures |
| M51-DB-01 | 007 migration and compatibility | Fresh local PostgreSQL, existing synthetic migrations | Migration commits and compatibility checks pass | User confirmed isolated compatibility PASS on PostgreSQL 18.6 and successful hosted commit on Supabase PostgreSQL 17.12 | PASS | Disposable cluster for compatibility |
| M51-DB-02 | Hosted effective grants and RLS | Migration 007 and read-only operator inspection | Only documented functions callable, no unexpected runtime table privileges or destructive grants | User confirmed 11 authorized private functions, 24 RLS-enabled relations, no unexpected runtime table privileges, and no destructive grants on the four protected academic parent tables | PASS | Read only |
| M51-WEB-07 | Hosted login throttle threshold and restart persistence | Fresh isolated database window and one controlled peer | Attempts one through ten are processed, attempt eleven and post-restart retry return 429 | Skipped in hosted runner | SKIPPED | No test fixture |
| M51-API-05 | Hosted active-session loss after deactivation | Preapproved disposable account and trusted operator in an isolated project | Deactivated account loses private access | Skipped in hosted runner | SKIPPED | No test fixture |
| M51-API-06 | Isolation of administrator-updated grade | Both existing synthetic identities and approved unique disposable grade | Owner sees the changed score, other student sees zero matching rows | User confirmed hosted runner demonstrated the expected visibility | PASS | Disposable grade included in confirmed cleanup |
| M51-API-10 | Publication and draft visibility | 007 installed, administrator and approved controls | Approved revision publishes through Flask and only the published control is public | User confirmed hosted runner passed both visibility controls after parser fix | PASS | Both controls included in confirmed cleanup |
| M51-RAG-01 | Positive attribution for factual campus content | Reviewed public article and source snapshot | Provider reply cites a source supporting its factual claims | API-10 exercised visibility of controls. A positive factual attribution check remains open. | NOT RUN | None |
| M51-CON-01 | Duplicate and concurrent conversation writes | Disposable signed-in account and conversation | One atomic pair per request UUID, concurrent in-flight turn receives 409 or a saved replay | User reported PASS for M512-05 and M512-06 on local PostgreSQL 18.6 | PASS (local) | User confirmed disposable cluster cleanup |
| M51-CON-02 | Chat, provider and creation limits under concurrency and restart | Disposable cluster and independent quota identities | Exactly one request gets the final unit, denial leaves counters consistent, recreating Flask preserves limits | User reported PASS for M512-01 through M512-04 and M512-07 on local PostgreSQL 18.6 | PASS (local) | User confirmed disposable cluster cleanup |
| M51-DEMO-01 | Live demo exit, stale tab, shared quota and route denial | Fresh developer browser and isolated quota window | Guest role restored on exit, past demo context rejected, temporary route limits preserved | User observed nine HTTP 200 chat responses, expected academic results, private dashboard redirects and history 401. Full-browser exit and quota evidence remains open. | NOT RUN | None for this milestone |

### Migration compatibility in a disposable PostgreSQL cluster

Run the SQL compatibility file locally after independent review, using PostgreSQL server tools and a fresh, isolated cluster on a private Unix socket. The file checks the database name and socket before setup, then applies unchanged core migrations and the new migration inside the disposable cluster. Its Auth schema is a fixture for role and RLS semantics. Real Supabase Auth, TLS and PostgREST require the separate development checks.

```sh
campus_m51_dir=$(mktemp -d)
initdb -D "$campus_m51_dir/data" --auth=trust
pg_ctl -D "$campus_m51_dir/data" -o "-k $campus_m51_dir -c listen_addresses=''" -l "$campus_m51_dir/postgres.log" start
createdb -h "$campus_m51_dir" campus_m51_disposable
psql -X -h "$campus_m51_dir" -d campus_m51_disposable -v ON_ERROR_STOP=1 -f tests/sql/m5_1_compatibility.sql
pg_ctl -D "$campus_m51_dir/data" stop
```

The fixture-only setup affects the isolated cluster. Test operations after migration roll back. Stop the cluster after inspection and retire only this temporary directory when it is no longer needed. The migration owner must be the trusted core operator with the privileges needed for the existing role and Auth schema setup. Do not run the compatibility file against the hosted development project.

Before rollout, inspect current published factual rows, existing academic links and local migration test output. Apply 007 only under the separately approved migration process. Keep the original migrations and seeds. Reload or verify PostgREST's schema cache after applying 007. Confirm the updated draft and selector routes against the target.

### Read-only grant review for all three runtime roles

In the explicitly selected development database, run [the SQL inventory](../scripts/security_acl.sql) in a read-only operator session. Keep connection details out of the command transcript and report only role names, function names, booleans and outcomes. After 007, expect the following allowlists.

| Role | Allowed private functions |
| --- | --- |
| `campus_session_app` | `rotate_server_session`, `lock_server_session`, `replace_server_session_tokens`, `revoke_server_session`, `cleanup_server_sessions`, `consume_login_attempt`, `set_knowledge_publication` |
| `campus_ai_app` | `consume_ai_chat`, `reserve_ai_completion` |
| `campus_chat_app` | `begin_chat_turn`, `append_chat_turn` |

The runtime roles should have no inheritance, role memberships, direct data access, schema creation, superuser or RLS bypass privileges. Review the fixed empty search paths, expected non-login owners and effective execution. Confirm `campus_private` is absent from the Supabase Data API exposed schemas with the platform operator. A role's SQL schema usage grant does not determine which schemas PostgREST exposes. Use the existing read-only API checks as a second observation.

### Isolated throttle, deactivation and concurrency procedures

1. **WEB-07.** Use a disposable cluster or isolated development project with a fresh 15-minute window. Load the form to obtain a valid CSRF token. Submit ten forms with an empty password from the same peer, spaced normally. These exercise the existing pre-Auth throttle. Expect 401 for each, then 429 with `Retry-After` on the eleventh. Restart Flask with the same signing key and database during that window and verify another 429. Record timestamps and statuses. Keep all existing counters and let the test window expire.
2. **API-05.** Before any remote account fixture writes, obtain explicit operator approval for a unique disposable account and cleanup. The operator verifies its exact identifier and a run marker. Use the normal publishable-key authentication flow to verify its own profile and its Flask dashboard. Verify no role/status write grants for ordinary API roles with the read-only inventory. The operator deactivates only the disposable account, then the same Flask session and the earlier scoped Data API session should lose private access. Mark any unavailable prerequisite as skipped. Revoke the fixture sessions, remove the exact account through the operator workflow, and verify cleanup. Keep the established synthetic students and administrator unchanged.
3. **API-06.** The interactive runner's `--fixtures` path asks separately for writes. Check that it observes the owner and other-student results after a unique grade update. An optional Flask smoke test uses both independent student browser profiles and an independently approved disposable grade. Verify both established grades still display as expected after cleanup.
4. **CON-01.** With a disposable student-owned conversation, submit the same valid request UUID from two same-owner tabs. Use a held local offline provider reply if needed to make the overlap deterministic. Expect 409 while one request is active or an already-saved replay if it committed first. Reload and verify one user/assistant pair. Repeat with a second valid request ID to confirm a new pair. Run the database check with the real restricted writer on a disposable stack and verify the lock releases after a deliberately interrupted call. Delete the conversation as its owner.
5. **CON-02.** Use the existing isolated [quota function procedure](ACADEMIC_SETUP.md#outstanding-m21-checks) with fresh UTC window keys and a spare provider budget. Run two requests against the last app or provider unit. Record admitted and denied counts and read the resulting disposable counter values as operator. Verify Flask restart persistence with a threshold of one and the same browser, database, UTC window and signing key. Separately fill a disposable student's conversation creation allowance to 29. Open two same-owner browser sessions and submit one creation each concurrently. Expect one 201 and one 429 under the 100-conversation storage cap. Delete one owned test conversation, restart Flask, and verify the allowance remains exhausted. Use a different disposable account with 99 visible saved conversations for a storage-cap race. Expect one admitted create and one 409 under a fresh daily window. Record actual statuses and cleanup without truncating or resetting any existing counter.
6. **DEMO-01.** Use [demo verification](DEMO_SETUP.md#manual-live-verification-after-source-review) for session expiry, tamper handling in the isolated harness, login/logout transitions and exit across tabs. With a disposable allowance of one, run one academic action in demo mode, exit, reenter and expect 429. Confirm the same peer and global constraints after returning to guest. No provider call is needed for the demo academic check.

Current browser and operator checks are for systems under the project's control. The runner prompts before live use and before disposable fixture writes. Retain only sanitized test metadata and explicit cleanup outcomes. [Threat model](THREAT_MODEL.md) · [Audit and evidence protocol](SECURITY_AUDIT.md)

## M5.1.2 local PostgreSQL reliability harness

From the repository root, run this as a normal local user in a terminal where PostgreSQL can bind a Unix socket.

```sh
FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q
FLASK_SKIP_DOTENV=1 .venv/bin/python -m scripts.postgres_reliability
```

The harness starts the binaries under `/usr/lib/postgresql/18/bin` in a private temporary directory. TCP listening is disabled. It clears inherited application and connection settings, creates a named disposable database, and runs the existing SQL compatibility fixture. Runtime logins use the actual restricted database roles. Simulated Data API requests use an isolated authenticator that assumes `authenticated` and establishes the local fixture identity in the transaction.

The first four races hold the first transaction open until PostgreSQL reports the second backend waiting on it. The history checks use independent connections and the real writer functions. Flask checks use its test client and real PostgreSQL counters and sessions through a test-only Unix-socket transport. The Auth exchange and public answer are offline stand-ins. The profile read for deactivation uses local RLS. This scope excludes hosted TLS, Supabase Auth, PostgREST transport and browser rendering. The harness sends no Groq requests. Run in a stable UTC day and 15-minute throttle window. A window rollover during a check can affect the expected counts.

The harness prints one result per case plus a cleanup result. Exit 0 requires all ten checks and cleanup to pass. Exit 1 indicates a failed check, failed cleanup, or unmet setup prerequisite. The PostgreSQL process is stopped and its directory removed on normal completion, check failure, and handled interruption. If shutdown cannot be confirmed, the directory is retained for inspection.

### Local reliability results

The user independently ran the harness on PostgreSQL 18.6 and reported **10 PASS, 0 FAIL, 0 SKIPPED, 0 NOT RUN** plus successful disposable cluster cleanup. Local login throttle persistence and deactivation passed. Hosted WEB-07 and API-05 remain **SKIPPED**.

In the earlier agent workspace attempt, PostgreSQL failed to bind its Unix socket with `Operation not permitted` before fixture setup. That attempt recorded ten NOT RUN and successful cleanup. The table below records the subsequent independent run.

| ID | Boundary | Expected result and counter consistency | Actual result | Status | Cleanup |
| --- | --- | --- | --- | --- | --- |
| M512-01 | PostgreSQL application quota | One request admits the final guest unit and one is denied after waiting. Global, IP and browser counts each rise from 1 to 2. | User reported PASS for this local check | PASS | User confirmed cleanup |
| M512-02 | PostgreSQL provider budget | One final 80-token reservation admits and one is denied. Counter ends at 2 requests and 100 tokens. | User reported PASS for this local check | PASS | User confirmed cleanup |
| M512-03 | PostgreSQL daily creation trigger | Starting at 29, one transaction commits and one rolls back with PT429. Daily count stays at 30 after a delete. | User reported PASS for this local check | PASS | User confirmed cleanup |
| M512-04 | PostgreSQL saved-conversation trigger | Starting at 99 saved, one transaction commits and one rolls back with PT409. Afterward there are 100 saved and one daily charge. | User reported PASS for this local check | PASS | User confirmed cleanup |
| M512-05 | PostgreSQL writer and application history service | In-flight duplicate returns 409. Observer sees zero staged rows and one complete pair after commit. Replay succeeds. Conflicting input and a second append are rejected. | User reported PASS for this local check | PASS | User confirmed cleanup |
| M512-06 | PostgreSQL advisory lock and interrupted writer | Rollback and termination each discard the staged pair and timestamp. Retry acquires the lock and commits a pair. | User reported PASS for this local check | PASS | User confirmed cleanup |
| M512-07 | Flask test client and PostgreSQL quota | Recreated app in the same window still returns 429. Counters remain at the values after the first 200. | User reported PASS for this local check | PASS | User confirmed cleanup |
| M512-08 | Flask login, offline Auth and PostgreSQL throttle | Ten 401 responses reach Auth. Attempt eleven and the first after recreation are 429. Peer count is 10 and global delta is 12. | User confirmed local login threshold and persistence passed | PASS | User confirmed cleanup |
| M512-09 | Flask, offline identity and PostgreSQL session/profile RLS | An active session receives 200. After local deactivation it redirects to sign-in, revokes the session row and rejects cookie replay. | User confirmed local account deactivation passed | PASS | User confirmed cleanup |
| M512-10 | Flask demo transitions and PostgreSQL quota | Guest and demo use one unit each from the same buckets. Both are denied after transition. No provider reservation is added. | User reported PASS for this local check | PASS | User confirmed cleanup |

## M6.2 reminder verification

Migration 008 is forward-only and has not been applied remotely in this implementation turn. Do not apply optional migration 003; it defines an incompatible reminder table. The exact migration preflight and permitted manual checks are in [REMINDER_SETUP.md](REMINDER_SETUP.md).

The interrupted cross-student assertion was traced to the socket-free PostgreSQL test harness. A PostgreSQL standalone backend retains bootstrap-superuser RLS bypass. `SET ROLE authenticated` changes `current_user`, but `row_security_active('public.reminders')` remains false; `SET SESSION AUTHORIZATION` does not make this standalone backend a valid RLS test boundary. The original cross-student assertion remains unchanged. The harness now detects this precondition and reports dynamic RLS and concurrent checks as NOT RUN instead of reporting a false policy failure.

| ID | Security objective | Preconditions | Expected result | Actual result | Status | Cleanup |
| --- | --- | --- | --- | --- | --- | --- |
| M62-OFF-01 | Offline reminder routes, CSRF, mass assignment, session binding, replay, quotas, demo/admin/guest boundaries, private context and literal rendering | Flask, Supabase and Groq offline doubles | Own student operations pass; foreign and unauthorized operations fail without provider/history leakage | Complete suite: 635 passed in 15.80s, including reminder regressions. | PASS | In-memory fixtures |
| M62-DB-01 | Apply migration 008 and inspect schema/grants in disposable PostgreSQL | Fresh local PostgreSQL 18.6 cluster and migrations 001–007 fixture | Migration commits; two RLS relations, restricted creation function and no optional 003 objects | Migration loaded. RLS flags, `campus_session_app` execute grant, authenticated create/receipt denial, and NOLOGIN/NOBYPASSRLS owner assertions passed. | PASS (schema/ACL only) | Disposable directory removed |
| M62-DB-02 | Cross-student, admin and inactive-owner isolation through actual RLS | Regular local PostgreSQL server accepting Unix socket connections | Owners see only own rows; other student/admin/inactive actor sees or affects zero rows | The runner could not bind `/tmp/.../.s.PGSQL.5432` (`Operation not permitted`). | NOT RUN | Server exited; temporary directory removed |
| M62-DB-03 | Duplicate/replay, timestamp validation and 50-row/100-receipt cap | Regular isolated PostgreSQL server and independent connections | Invalid writes roll back; replay denied; creation races preserve capacity and one result | Assertions are retained in the integration harness, but no server listener was available in this workspace. | NOT RUN | No fixture rows persisted |
| M62-DB-04 | Concurrent per-student capacity and receipt serialization | Two independent local PostgreSQL connections | One contender wins each final slot; counts remain exact | No independent server connections could be opened in this workspace. | NOT RUN | No fixture rows persisted |
| M62-LIVE-01 | Hosted migration 008 and effective grants | Separately approved operator migration and read-only review | Migration applied, role/function allowlists match, Data API owner isolation succeeds | Not run; no hosted database was contacted. | NOT RUN | None |

Run the full `scripts.postgres_reminders` command in a normal local terminal where PostgreSQL can bind a private Unix socket. It must return four PASS checks plus successful cleanup before M62-DB-02 through M62-DB-04 can be marked PASS. `--single-user` is only a parser/schema diagnostic and must never be used as RLS evidence.

## M6.4 evidence reconciliation

Hosted results remain 21 PASS, 0 FAIL and 2 SKIPPED. The earlier API-10 parser failure was resolved in that run. WEB-07 and API-05 have independent local coverage only. The operator later verified migrations through 009 in hosted development, 13 callable runtime functions, zero reported direct runtime table grants and 26 RLS-enabled relations. The expanded MAINTAIN query still needs hosted verification. Earlier NOT RUN rows describe their own runs. The operator subsequently passed 10/10 reliability and 6/6 reminder/history checks in local PostgreSQL. In the M6.4 sandbox the listener failed before all 16 assertions. Standalone catalog and rollback evidence has narrower scope. [Commands and release matrix](RELEASE_READINESS.md)
