# M6.2 academic reminders

M6.2 adds in-app personal reminders for active students and read-only academic reminder views. It does not send push or email notifications, and it does not run a background scheduler. A reminder only appears in the app while the user visits it. Fictional academic rows are labelled simulated.

## Migration order and preflight

Migration 008 is forward-only. It follows the already applied migrations 001, 002, 004, 005, 006 and 007. Do not edit or rerun an applied migration. Do not apply optional migration 003 (`supabase/optional/20261130000300_reminders_web_push.sql`): it creates a different `public.reminders` table plus push and delivery objects. Migration 008 intentionally stops if those objects exist. If migration 003 is already installed, stop and review the schema with an operator; do not drop or rename objects to force migration 008 through.

Before a separately approved application of 008, run these read-only preflight checks in the intended database:

```sql
select current_database(), current_setting('server_version');

select to_regclass('public.profiles') is not null as core_schema_present,
       to_regclass('campus_private.server_sessions') is not null as session_store_present,
       to_regprocedure('campus_private.is_active_user()') is not null as active_helper_present,
       to_regprocedure('campus_private.is_admin()') is not null as admin_helper_present,
       to_regclass('public.reminders') is null as no_existing_reminders,
       to_regclass('public.push_subscriptions') is null as no_optional_push_schema,
       to_regclass('campus_private.notification_logs') is null as no_optional_delivery_schema;

select rolname, rolsuper, rolcanlogin, rolinherit, rolbypassrls
from pg_roles
where rolname in ('authenticated','anon','service_role','campus_session_app');
```

Confirm migrations 001, 002 and 004–007 are installed, the existing `campus_session_app` role and session table are intact, and all compatibility booleans are true. Compare the target schema with the applied migration set. Run the migration under the migration operator that owns the affected schemas and tables and can create and manage the writer role. Review `supabase/migrations/20261130000800_academic_reminders.sql` before separately authorizing any commit.

The operator confirmed migration 008 committed successfully on hosted PostgreSQL 17.12 and the general security ACL review passed. Use `scripts/security_acl.sql` and the read-only checks below to review a target that already has 008. Expect both reminder relations to have RLS. The authenticated role can read, update the permitted fields or delete a row only as its active student owner. Only `campus_session_app` receives execute permission on the create function among runtime and API roles. `campus_reminder_writer` owns the function and has NOLOGIN and NOBYPASSRLS. API roles have no receipt-table access.

```sql
select n.nspname, c.relname, c.relrowsecurity, c.relforcerowsecurity,
       c.relowner::regrole as owner
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where (n.nspname = 'public' and c.relname = 'reminders')
   or (n.nspname = 'campus_private' and c.relname = 'reminder_receipts');

select schemaname, tablename, policyname, roles, cmd, qual, with_check
from pg_policies
where (schemaname, tablename) in (('public','reminders'),('campus_private','reminder_receipts'))
order by schemaname, tablename, policyname;

select role_name,
       has_function_privilege(role_name,
         'campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz)', 'EXECUTE') as create_execute,
       has_any_column_privilege(role_name, 'public.reminders', 'INSERT') as direct_insert,
       has_table_privilege(role_name, 'campus_private.reminder_receipts', 'SELECT,INSERT,UPDATE,DELETE') as receipt_access
from (values ('anon'),('authenticated'),('service_role'),('campus_ai_app'),
             ('campus_chat_app'),('campus_session_app')) as roles(role_name);
```

Expected execution is true only for `campus_session_app`. Direct INSERT and receipt access are false for all listed roles. The exact table-owner and RLS policy review is required in the target database. No remote migration or database mutation was performed as part of this implementation.

### Transactional dry run for a target awaiting migration 008

1. On a separate development target where 008 has yet to be applied, use the restricted migration operator. Run the seven preflight checks above and confirm that these three queries return null for both objects and no rows for the role:

   ```sql
   select to_regclass('campus_private.reminder_receipts');
   select to_regprocedure('campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz)');
   select rolname from pg_roles where rolname = 'campus_reminder_writer';
   ```

2. Make a disposable copy of the corrected 008 SQL. Keep its opening `BEGIN` and replace only its final `COMMIT;` with `ROLLBACK;`. Paste the complete copy as one SQL Editor submission. For an in-transaction review, insert the read-only RLS and ACL queries above immediately before `ROLLBACK;`. The expected result is that all migration statements succeed and the transaction rolls back.
3. If any statement fails, record the error and ensure the transaction has rolled back. After either outcome, run the preflight and absence queries again in a fresh query. Confirm the absence of the reminder table, receipt table, create function and writer role. A passing dry run verifies DDL compatibility with the hosted operator. Runtime RLS and concurrency still need behavioral verification.

### Actor setting and scope

PostgreSQL validates function-level configuration entries when creating the function. A custom parameter placeholder requires superuser or explicit parameter `SET` permission in that validation path. Like migration 006, migration 008 sets its actor at runtime using transaction-local `set_config`. It overwrites any caller value with the active student derived from the verified server session before protected work and clears it after success. On error, rollback of the failed statement's transaction or savepoint discards the function's setting and writes. A caller's own setting can reappear after rollback, but it conveys no rights because the API and runtime roles lack writer privileges. [PostgreSQL configuration validation](https://github.com/postgres/postgres/blob/REL_17_STABLE/src/backend/utils/misc/guc.c) · [PostgreSQL SET and rollback semantics](https://www.postgresql.org/docs/17/sql-set.html)

## User behavior and data handling

- `/reminders` requires an active student session. Guests are redirected to sign-in, administrators receive 403, and a demo visitor sees only a local fictional read-only example.
- The form supports create, edit, cancel and confirmed delete. Titles are rendered as literal text. Pages contain at most ten rows and the database caps a student at 50 active or cancelled stored reminders. Delete frees a storage slot.
- Dates entered in forms use Asia/Jakarta (WIB). The server converts them to timezone-aware UTC instants. `remind_at` cannot be later than `due_at`. The supported database range is 2000 through 2100.
- Chat recognizes Indonesian and English list and create requests through the grammar below. Create returns a signed five-minute preview. The user must submit its CSRF-protected confirmation. Tickets bind to the active browser session and exact payload, carry a unique request ID, and the database consumes them once. Altered, expired, replayed and cross-session tickets fail.
- Submitting a review in chat or on the reminder page disables its buttons and shows a saving indicator while the browser waits. An accepted create redirects to the reminders page. Replay and the 50-row storage limit give separate recovery messages when PostgreSQL identifies the reason. Other conflicts prompt the user to check the list before trying again.
- After approved migration 009, saved student chats retain private reminder requests and plain text summaries. Preview history shows the scheduled time as an unconfirmed historical preview. Listing history saves only the number of displayed reminders. Clarification and negation replies retain their explanatory text. Conversation history never stores the server-generated confirmation ticket or other authentication data. It omits request text that resembles credentials, but cannot identify every secret pasted into free text.
- Private reminder turns bypass Groq, public retrieval, public tools, and model context. Temporary chat still keeps reminder turns only in the open page. A sentence that does not match the local reminder intent may follow the public chat flow.
- Chat confirmation saves inline. The Reminders page shows the current saved records and confirmation success appears in chat only after the database commits the write. After a reload, a historical preview remains read-only and does not reflect later confirmation status. Send a fresh request to get a new review if the original live preview is gone. [Migration 009 and manual checks](CHAT_HISTORY_SETUP.md#private-reminder-history-migration-009)
- Automatic academic reminders are recomputed from the student's current authorized assignments, exams and class schedule. Completed or otherwise non-pending assignments are omitted. Updated deadlines appear from the academic source. The view follows existing campus, enrollment and section authorization. It does not create duplicate reminder rows.
- Dates and assignment data can change. Automatic reminders inherit the academic source's simulation status and are labelled accordingly. Personal reminders are user-created, not academic record updates.

### Chat grammar

| Part | Supported wording |
| --- | --- |
| Create | Examples include `ingatkan saya`, `ingetin aku`, `buatkan pengingat`, `remind me`, and `set a reminder`. Indonesian pronouns include `saya`, `aku`, `gua`, `gue`, and `gw`. Common polite prefixes are accepted. |
| List | Examples include `Tampilkan reminder gua`, `Apa saja pengingat saya?`, and `Show my upcoming reminders`. Chat lists upcoming personal reminders. Filtered list requests get guidance to use the dedicated page. |
| Date | One of `hari ini`, `besok`, `lusa`, `today`, `tomorrow`, `the day after tomorrow`, or an ISO date such as `2026-12-04`. The date can lead the command or appear within it, as in `Besok ingatkan gua belajar cpp jam 6 pagi`. |
| Time | Use `jam`, `pukul`, or `at` with a 24-hour time containing minutes, or with an explicit daypart or AM/PM. Examples include `pukul 19.30`, `jam 6 pagi`, `jam 3 sore`, `jam 7 malam`, and `at 7 PM`. All times use Asia/Jakarta (WIB). |

For Indonesian time phrases, `pagi` accepts hours 1–11, `siang` accepts noon and 1–3 PM, `sore` accepts 3–6 PM, and `malam` accepts 6–11 PM and midnight. `12 malam` and `12 AM` mean 00:00 at the start of the stated date. Use `00:00` if the boundary could be unclear. `12 pagi` and a bare `jam 6` require clarification. Minutes default to zero only when the request includes a daypart or AM/PM.

Requests need one contiguous title, one date and one time. The parser handles common whitespace and punctuation, and asks for clarification for recognized commands with missing details, alternative times, recurring schedules, weekday-only dates, or timezones other than WIB. It excludes common informational, quoted, negated and hypothetical forms from reminder actions. Recognition is rule based, so unfamiliar wording can still enter ordinary public chat. Use the dedicated form for sensitive titles or phrasing the parser cannot resolve. Every chat creation requires the preview and explicit confirmation.

Create requests accept one trailing polite phrase after the date and time, such as `ya`, `yaa`, `dong`, `tolong`, `makasih`, `jangan lupa`, or `please`. If the title follows both the date and time, separate the polite phrase with a comma. A condition, second date or time, or additional instruction in the suffix requires clarification. A direct negation such as `Besok jangan ingetin gua belajar jam 6 pagi` gets a local reply explaining that no reminder was created or cancelled. To cancel an existing reminder, use the Reminders page.

## Local checks

Use the workspace virtual environment and keep real environment files out of shell output:

```sh
FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q
FLASK_SKIP_DOTENV=1 .venv/bin/python -m scripts.postgres_reminders
```

The integration runner initializes a fresh cluster from `/usr/lib/postgresql/18/bin`, uses only a private Unix socket, applies the existing compatibility fixture, and removes the temporary cluster. A restricted non-superuser migration role reproduces the original parameter error with a probe before applying the corrected 008. The `--single-user` diagnostic mode can run the migration, ACL and actor cleanup checks without a listener. Standalone mode bypasses row filtering, so the runner reports dynamic RLS and independent-connection checks as NOT RUN and exits nonzero.

## Manual verification after independent source review

1. Run the full integration runner from a normal terminal that permits a private Unix socket. Expect a successful restricted migration, the four existing PASS checks for ownership and privileges, validation and replay, the 50-row capacity race and receipt capacity, plus the new actor lifecycle PASS. Confirm cleanup.
2. In two independent synthetic student browser profiles, create a reminder as student A. Confirm A can see/edit/cancel/delete it, and B receives 404 or sees no row for A's ID. Verify a student cannot alter `user_id`, select admin fields, submit extra or repeated form fields, or omit CSRF.
3. As the administrator and as a guest, request `/reminders`, the preview, and chat list/create intents. Confirm there is no access to personal reminder rows or creation. In demo mode, confirm the read-only example is labelled fictional and create is denied.
4. Use the owner's authenticated Data API token in an isolated test project to read, update and delete the owner's row, then repeat for the other student and admin. Confirm cross-owner and admin requests affect zero rows. Confirm direct INSERT and all private receipt table requests are denied. This is a disposable live test and must not alter existing student accounts.
5. Confirm the automatic academic list changes after a disposable authorized deadline update and excludes the assignment after its status changes from pending. Verify the user's original academic rows after cleanup.
6. Try the informal examples above and verify the title and WIB time on the preview. Test WIB-to-UTC conversion around midnight, missing dates and ambiguous times. With browser network throttling, submit the preview and verify the buttons disable immediately and the saving indicator appears. Check for a single POST from a rapid double click, then intentionally reuse a captured confirmation in the same authorized session and verify the replay message and link. Also test expiry, tampering, cross-browser confirmation and session deactivation. Recognized reminder intents should make zero Groq requests.
7. On `/tutor`, confirm the concise quality notice says generated answers and quizzes can be wrong and text extraction may misread equations or diagrams.

Do not claim that reminders notify users while the browser is closed. Migration 008 contains no delivery worker, scheduler, email or push subscription.

## M6.3.3 informal wording

This section describes the earlier milestone. The M6.3.3.1 section below describes current behavior.

For a supported informal request such as “Gw mau diingetin review hashing besok jam 8 malam,” chat offers the active student a choice to send that one message to Groq for interpretation. Cancel keeps the local clarification. Avoid personal details, student IDs, and credentials in the wording. The classifier receives the wording and interpretation contract. Academic records and stored chat are kept in Campus AI.

With consent, a validated proposal shows the ordinary **Confirm reminder** preview with the resolved WIB date and time. For “Ingatin gua belajar besok jam 7,” specify morning, evening, or a 24-hour clock time. To set precise values without AI interpretation, open **Reminders** and use the existing form. Preview and classifier consent perform no write. Use **Confirm and save** to commit a reminder. A saved reminder appears in the app. Push, email, and background delivery are unavailable.

## M6.3.3.1 manual browser verification

Use the existing synthetic student setup and a browser before 21:00 WIB for the two evening examples. Keep DevTools open on the Network tab and avoid capturing cookies, request text containing personal data, or confirmation tickets.

1. Sign in as a synthetic student. Confirm that **Pemrosesan lokal aktif** appears under **Interpretasi pesan pribadi**. Submit the five reminder prompts in the table below. Check the result and dismiss each preview. The personal reminder list should be unchanged.
2. Choose **Izinkan interpretasi AI untuk sesi login ini**. Reload in the same login and check that the setting remains enabled. If approved to use the existing development provider, send a harder request such as “I'd love a reminder to review hashing tomorrow at 8 PM.” Check the server reason code and the response. A preview should list the requested title and time. A provider error should produce local guidance and zero writes.
3. Choose **Gunakan pemrosesan lokal saja**, then resend that harder request from another tab in the same login. Check that no new classifier attempt is logged. Sign out and back in, or switch to the second synthetic student. Check that local processing is the default.
4. Send the two academic prompts. Confirm that the midterm reply displays the signed-in student's UTS records and that unfinished assignments include only recognized unfinished statuses. Check that “Apa itu reminder dalam Python?” still returns an educational answer. Inspect settings and logs without collecting response bodies containing records.
5. Explicitly confirm one preview. Check that exactly one reminder appears and that the confirmation response reports the committed status. If a chat call returns 503, record only the time, operation, phase, reason and SQLSTATE from sanitized diagnostics for comparison with other requests.

| Message | Expected browser result |
| --- | --- |
| Ntar malem ingetin gua belajar Python jam 9 | Tonight, 21:00 WIB preview |
| Nanti malem ingetin gua belajar mobile legend jam 9 | Tonight, 21:00 WIB preview |
| Gw mau diingetin review hashing besok jam 8 malam | Tomorrow, 20:00 WIB preview |
| Tolong ingetin aku belajar Alpro besok jam 7 malam yaa, jangan lupa | Tomorrow, 19:00 WIB preview |
| Ingatin gua belajar besok jam 7 | “Maksudnya pukul 07:00 atau 19:00 WIB?” |
| Tugas yg blm kelar apa aja? | Own assignments with recognized unfinished status and a notice about unknown statuses |
| How did I do on my midterm? | Own UTS grades, or the existing empty state if none are recorded |

## M6.3.3.2 reminder interpretation and confirmation

With session consent on, unfamiliar phrasing can use semantic interpretation. State one activity, one date, and a WIB time. Common Indonesian and English numbers written as words and supported relative dates are accepted when the time can be resolved independently. A bare 1–12 hour gets a clarification about morning or evening. A request for upcoming study reminders can use existing personal reminders categorized as study. Use the Reminders page to see the full list or edit records.

An in-chat preview carries a ticket for the current browser session and expires after five minutes. The confirmation form sends the ticket and CSRF proof to the same-origin confirmation endpoint. Wait for the committed response before treating a reminder as saved. After a generic invalid or expired result, request a fresh preview. If you saw a connection failure after submission, check Reminders before trying again. For diagnosis, record the HTTP status and fixed `confirmation_*` event without copying the ticket, message, or session identifiers. A successful commit stores an in-app reminder. Push, email, background and recurring delivery remain unavailable.

## M6.3.3.5 source evidence checks

Typed reminder previews can carry short source excerpts for the date and time. The server verifies those excerpts in the message, resolves the supported time in WIB and compares the result with the proposal. It asks for the affected detail when the time is ambiguous, the date or activity is missing, the category differs, or the known constraints conflict. A preview remains an unsaved proposal. Use the existing confirmation control to save a reminder and verify the committed response.
