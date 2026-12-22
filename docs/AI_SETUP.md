# M2.1 AI chat setup

The homepage serves guest and signed-in chat. Sign-in, sign-out, and the student and administrator dashboards use the existing account system. Supabase anonymous sign-in stays disabled. Chat setup uses the existing Supabase development project and a Groq account with access to the configured model.

## Database migration

After reviewing M2.1, apply [the quota migration](../supabase/migrations/20261130000500_ai_quotas.sql) once in the intended development project's SQL Editor. Run it as the database owner after the core and auth migrations. Keep `campus_private` outside the Data API's exposed schemas. The migration adds two quota functions and extends the existing private counters. It leaves accounts, academic records and previous migrations intact.

Use an interactive administrative `psql` connection to the same project and set a new dedicated random runtime password at the hidden prompt.

```sql
\password campus_ai_app
alter role campus_ai_app login;
```

Configure `AI_DATABASE_URL` with the dedicated role, the database, and the URL-encoded password. Use `campus_ai_app` on the direct Postgres endpoint, or `campus_ai_app.<project-ref>` on the project's **Session pooler** endpoint. Use the existing `SESSION_DATABASE_SSLROOTCERT` for the same project. The app verifies TLS with `verify-full` and checks both database identities before issuing a quota call. Follow the connection format in [authentication setup](AUTH_SETUP.md).

Review the effective privileges as the database operator.

```sql
select role_name,
       has_function_privilege(role_name,
           'campus_private.consume_ai_chat(text,text,text,integer,integer,integer)', 'execute') as chat_execute,
       has_function_privilege(role_name,
           'campus_private.reserve_ai_completion(integer,integer,integer)', 'execute') as provider_execute,
       has_any_column_privilege(role_name, 'campus_private.ai_usage_counters',
           'select,insert,update') or has_table_privilege(role_name,
           'campus_private.ai_usage_counters', 'delete,truncate') as direct_counter_access
from (values ('campus_ai_app'), ('campus_session_app'), ('anon'),
             ('authenticated'), ('service_role')) as roles(role_name);
```

Only `campus_ai_app` should have either execute privilege among these roles. All five direct-access results should be false. Check that the counter table has RLS enabled, that the runtime login cannot assume `campus_ai_owner`, and that it has no schema creation privileges or access to the session functions. Keep `campus_ai_owner` as a non-login role.

## Environment and local start

Set values privately in the local ignored `.env` or the process environment. All entries in [the template](../.env.example) are blank. Retain the auth configuration from M1.3 and use `CAMPUS_ENV=development` for loopback testing.

| Variable | Default or required value |
| --- | --- |
| `GROQ_API_KEY` | Groq API key. A blank key disables public chat. |
| `GROQ_MODEL` | `openai/gpt-oss-20b`. Select a Groq chat model that supports local function calling. |
| `AI_DATABASE_URL` | Dedicated `campus_ai_app` connection URI from the database step. |
| `AI_GUEST_SESSION_DAILY_LIMIT` | 10 submissions per guest browser session |
| `AI_GUEST_IP_DAILY_LIMIT` | 30 guest submissions per socket peer IP |
| `AI_ACCOUNT_DAILY_LIMIT` | 30 submissions per verified student or administrator |
| `AI_GLOBAL_DAILY_LIMIT` | 100 submissions across the application |
| `AI_PROVIDER_REQUESTS_DAILY_LIMIT` | 120 Groq attempts across the application |
| `AI_PROVIDER_TOKENS_DAILY_LIMIT` | 500,000 conservatively reserved tokens across the application |

Provider availability and limits are account- and model-specific. Check them in Groq before choosing budget values. Both app and provider budgets reset at 00:00 UTC. Groq can apply tighter windows independently. Keep the same signing key and quota configuration across workers. Behind a reverse proxy, guest requests sharing one socket peer share its IP allowance. [Groq models](https://console.groq.com/docs/models) · [Groq rate limits](https://console.groq.com/docs/rate-limits)

```sh
.venv/bin/python -m pip install -r requirements.txt
FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q
CAMPUS_ENV=development .venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug
```

Open `http://127.0.0.1:5000/`. Keep message bodies, cookies and credentials out of logs and shared screenshots. Use synthetic questions and omit personal data because the chat text goes to Groq.

## Chat HTTP contract

This contract describes the temporary endpoint. The configured student history sidebar uses the separate conversation API. [Persistent chat contract](CHAT_HISTORY_SETUP.md#http-api)

Load `GET /` to obtain the page's CSRF value and establish browser cookies. Use `POST /api/chat` with `Content-Type: application/json`, the matching `X-CSRF-Token` header and the same-origin cookies. The body limit is 16 KiB.

```json
{"message":"Where can I find information about the library?", "campus":"Exact campus name or code"}
```

Public requests accept `message` (1–2,000 characters), optional `campus`, and optional `context`. A public success returns `answer` as plain text, `references` with server-supplied source metadata, and an opaque `context`. The browser sends that value on the next public turn. Omit it for a new conversation. Context is encrypted, expires after 30 minutes, and is tied to the browser or sign-in session and campus filter. The browser keeps it in page memory. Reloading, switching campus filters or choosing **New chat** starts fresh context. Quotas apply across chats. M2.2 also accepts a separate academic action body and handles common academic messages locally. See [academic requests](ACADEMIC_SETUP.md#academic-requests).

Error bodies contain `error`. An expired sign-in returns 401, invalid input or CSRF returns 400, an oversized body returns 413, and an unsupported media type returns 415. Application and upstream limits return 429 with `Retry-After`. Database/configuration or provider problems may return 503, unusable completions or tool calls may return 502, and provider timeouts return 504.

## Manual AI checks after review

1. As a guest, send one short Indonesian or English question about student life. Confirm the response language, loading and keyboard controls, including Enter and Shift+Enter. Use a follow-up in the other language and confirm the prior turn is available. Select **New chat** and check that the visible messages clear.
2. Sign in with an existing synthetic student, open chat from the Campus AI link, and ask a question about an unverified room, fee or regulation. Confirm that the reply asks for the campus where appropriate or says verified information is unavailable. Confirm the dashboard and sign-out still work. The existing DEMO rows should never appear as factual context.
3. For a small live quota smoke test, use a disposable setup with a fresh test bucket and set `AI_GUEST_SESSION_DAILY_LIMIT=1`. Submit once, restart Flask with the same configuration, and submit again in the same browser. Verify 429 and a `Retry-After` header on the second request. For concurrency, use the quota functions in an isolated PostgreSQL development stack with a synthetic subject hash and an allowance of one. Run two calls for that same subject in parallel, expecting one success and one positive retry interval. Inspect that the denied call left the global count unchanged. These database checks can run without Groq calls.
4. When a genuinely reviewed article is available in the development project, ask a matching question with the correct campus selected. Confirm that the cited name, HTTPS link and update date match the article. Try another campus and confirm the first campus's article is excluded. Use the offline tests for source attribution until reviewed material is available.

## Adding verified public information later

Collect public material from a campus-controlled source. Record its canonical HTTPS URL, source name, campus scope, language, topic, and when an operator last checked it. Confirm applicable campus names, dates and policies, and write a concise excerpt with searchable keywords. Use a null campus only if the source applies globally. Have an operator verify the text against the source before inserting or publishing through a reviewed data import. Insert as a draft, set `is_synthetic=false` after review, and publish once the source and scope are confirmed. Update `updated_at` on corrections and unpublish obsolete guidance.

Room and course tools read the existing public catalog. Add campus, building, classroom, program and course rows under a factual campus only after reviewing the public source. The catalog schema has no per-row publication or provenance fields. Keep records that still need review outside the public catalog. The committed knowledge and catalog fixtures are fictional and remain excluded from factual chat, including in an administrator's chat.

## M6.3.4 browser acceptance after review

Use a disposable loopback setup with synthetic student and catalog fixtures, existing migrations, and no hosted connection. Load the setup values in the process environment. Run the local-only checks with Groq unset. Start once with `CHAT_DATABASE_URL` unset for temporary chat, then restart with the disposable history connection to repeat the checks in saved chat.

```sh
env -u GROQ_API_KEY FLASK_SKIP_DOTENV=1 CAMPUS_ENV=development CAMPUS_CHAT_ROUTING_DIAGNOSTICS=1 \
  .venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug
```

1. In temporary chat and then in a saved conversation, ask “Could you explain whether term GPA and cumulative GPA count the same credits?” Then request your midterm grades and follow with “How about finals?” Expect an explanation without a lookup, followed by a fresh filtered table on each record request.
2. Ask “Could you show me where room [synthetic room code] is?” Supply the fixture campus separately if asked, then ask about a different room without restating the campus. Check the directions against the fixture catalog. Send “What's on my personal study timetable?” and answer “Study reminders.” Check that the result is a reminder list, with no preview or write.
3. Send “Remind me to rehearse the project demo tomorrow.” Reply “at eight,” then “evening.” Expect a specific time clarification, a reviewable preview, and no write after sending “okay.” Open a separate tab or saved conversation and check that it cannot resume the activity. Reload the original conversation. Verify summary labels, the absence of old controls and the generic academic markers. An empty or ambiguous draft can be dropped with **New chat**.
4. Ask for an unreviewed minimum CGPA for graduation at a named campus. Expect the verification limitation. Ask “Tugas yang belum kelar apa saja?” and check the status filter in the fresh assignment result. If separately authorized to use the provider against synthetic fixtures, ask an unrelated programming question and try unfamiliar paraphrases with consent on and off. Use the development events to check the proposed operation, provider attempts, final action status and persistence. Keep private text, receipts and browser network captures out of the review record.

## M6.3.4.1 browser acceptance after independent review

Use the preceding loopback setup with synthetic accounts and enable `CAMPUS_ENV=development CAMPUS_CHAT_ROUTING_DIAGNOSTICS=1`. With Groq unset, check the local fallbacks and history first. Verify the consented semantic cases only in a separately authorized operator run. Repeat each intent family in temporary or saved chat and use the other mode for a different paraphrase.

1. **Concept versus record.** Compare two unfamiliar questions about cumulative versus term averages, including attached and spaced Indonesian question particles. Then request an actual GPA. Expect a general explanation for the conceptual questions and a fresh own-record result for the data request. Use a misspelled paraphrase in the consented run and record its actual route.
2. **Read versus clarify.** Ask for the personal study blocks you arranged, then for your class timetable. Ask about “my agenda” without specifying which type, and clarify in a full sentence that you mean the sessions you added yourself. Repeat with an unclear answer and verify the next reply gives the supported choices and retires the pending question.
3. **Context and topic change.** Ask for one type of exam in a supported date window, then refer to the other assessment type without restating the date. Verify the window is preserved. While a schedule choice is pending, ask a distinct programming question and check that it gets its own reply. Repeat an unresolved private reference with consent off and check that no provider request runs.
4. **Advice, policy and action.** Ask how to prepare for graduation, then ask for an official minimum at a named campus without reviewed policy evidence. Expect general advice and a verification limitation respectively. Request a genuine reminder, supply a missing field and answer “okay” to the preview. Verify that saving still needs the explicit confirmation button.
5. **History.** Reload the saved conversation. Check that academic summaries, private replies and historical previews are distinct, that omitted text remains represented by markers and that old previews have no confirmation controls.

Record only the intent family, expected result, actual result and sanitized route, validation, dispatch and persistence events. The log name is `app.intent_diagnostics`. Keep browser request bodies, receipts and identifiers out of the review record.

## M6.3.4.2 browser review

Load process settings for an isolated development instance with synthetic fixtures. Start the app from WSL with the built-in stderr diagnostics:

```sh
FLASK_SKIP_DOTENV=1 CAMPUS_ENV=development CAMPUS_CHAT_ROUTING_DIAGNOSTICS=1 \
  .venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug
```

Unset `GROQ_API_KEY` for local-only checks. In a separately authorized provider run, use the existing model and quota settings and stop on a rate limit. Repeat across temporary and saved chat with different synthetic wording. Review the final sanitized events rather than inferring routes from HTTP status.

1. Ask two public education questions with different constraints, such as how credits affect GPA and how to organize a week with a fixed lab deadline. Check that each answer addresses the constraint. Compare with a request for your recorded grades.
2. Ask for midterm exam times in a supported date window. Follow up with the finals in that same window. Check the effective date filter in the result against synthetic data and verify the context disposition in diagnostics. Ask for a different record or an unrelated programming concept to check that the previous filter is cleared.
3. Ask to pencil a study activity into your agenda with a clear date and time, then ask to view existing study reminders. Verify preview versus listing. Send an incomplete reminder, switch language with a standalone request, and supply the missing field. Check that the preview and confirmation controls use the selected language. Acknowledge the preview without confirming and check that the reminder list has no new entry.
4. Ask for a campus-specific graduation requirement absent from the reviewed fixtures. Expect a verification limitation. Repeat a private reference with consent off and verify that its wording stays local. Reload the saved transcript to check its summaries and preview replay restrictions.

The planner and answer steps can each reserve a provider request on an eligible educational turn. Record the actual request and reservation counts before deciding whether to continue. Avoid collecting request bodies or raw provider responses.

## M6.3.4.3 acceptance after independent review

Use the loopback diagnostic command above with a disposable local instance, synthetic fixtures and isolated process settings. Unset `GROQ_API_KEY` for local checks. Use a separately authorized operator run for live checks, keep the existing quotas and stop on rate limiting.

1. Ask for a reminder tomorrow in a phrasing that requires planning. Compare the preview date to the current WIB day. Try an explicit future ISO date and then a request containing two incompatible dates. Verify a valid preview, a conflict clarification and no write before clicking the confirmation button.
2. Start a reminder without specifying its time or with an ambiguous hour. Supply the missing detail in a separate turn. Confirm one preview explicitly, then try the same confirmation again and verify that it cannot create a duplicate.
3. Seed distinguishable finals and midterms on at least two dates. Ask for one assessment type within a supported window. Follow with a supported filter-only change in Indonesian or English. Check the actual rows for the retained and replaced filters. Send a fresh full request and check that it uses its own scope.
4. Set a language in a standalone instruction. Then use a language directive alongside a private lookup or a reminder detail and check the response, labels and next turn. Switch to another conversation or reload to verify the documented reset. Compare a real instruction with a quoted example containing the same words.
5. Check adaptive public education, study reminders and abstention for an unverified campus policy. Repeat a private follow-up with consent off. Record sanitized routes, action statuses and receipt behavior only.

Repeat across temporary and saved chat. Keep raw request bodies, records and receipts out of the review log.

## M6.3.4.4 reminder acceptance after independent review

Use the existing loopback diagnostic startup command and synthetic accounts. Replace the sample date with tomorrow's actual WIB calendar day when testing a live browser. The automated reproduction keeps December 4, 2026 at 10:39 WIB as its reference. Live provider probes remain operator-controlled within existing request and quota limits.

1. On temporary and saved chat, ask for a reminder for tomorrow at 9 AM. Repeat with tomorrow's ISO calendar date. In each case verify the displayed activity, date and 09:00 WIB, and check that the Reminders list stays unchanged before confirmation.
2. Start without a date and provide a separate `tgl [day] bulan [month] [year]` reply. Start another reminder without a time and answer `jam 9 pagi`. Check that each first answer asks only for the missing component and that the next answer provides the preview. Repeat using a bare hour and check for AM/PM clarification. An unusable temporal answer should close that draft with directions to the Reminders form.
3. State tomorrow and the matching day-of-month in one request. Then use a different day-of-month or an explicit alternative. Check that only the compatible request can produce a ticket. Switch to a public topic during clarification and check that the draft no longer applies to subsequent browser replies.
4. Acknowledge a valid preview without clicking the confirmation control and verify zero writes. Explicitly confirm once and check the displayed row. Replay the same confirmation request and verify no duplicate. Use a separate conversation or student login to check that the draft cannot be resumed there.

Record visible outcomes and sanitized reason codes. Keep raw messages, provider replies, receipts and tickets outside the diagnostic record.

## M6.3.5 retrieval acceptance after independent review

Replay the synthetic development fixture from the repository root. It uses a Flask test client, an in-memory read-only snapshot and a mock provider transport.

```sh
review_dir=$(mktemp -d)
FLASK_SKIP_DOTENV=1 .venv/bin/python -m scripts.ai_retrieval_eval \
  --data benchmarks/ai_candidate_m635/development.json \
  --output "$review_dir/retrieval.json"
```

1. Check the ranking for an older relevant article among newer articles that share one incidental term. Read the displayed excerpt alongside its expected fact and source identity.
2. Check an exact decimal room identifier, a partial identifier and a request naming two campuses. Expect only the exact room for one verified campus. Check that the response displays the selected campus, catalog label and directions together.
3. Ask an unfamiliar Indonesian and English paraphrase for a reviewed topic in a disposable reviewed fixture. Compare a question with a supported fact and an unsupported detail, an institution-wide source and a campus override, and two divergent versions. Compare the actual citation label and link to the applicable source.
4. Verify an educational question still reaches public generation and that synthetic instruction text cannot grant a write or private lookup. Use the fixture cases to inspect the attempt counts and compare their emitted reference objects.
5. For any future reviewed institutional corpus, record separate human judgments for relevance, claim support, citation correctness and abstention. Record when the host, scope or applicable period cannot be verified. The fixture report measures deterministic behavior and scripted integration. [Official-source checklist](ADMIN_SETUP.md#official-knowledge-collection-checklist)

## M6.3.7 performance verification

Run the offline and mocked development checks before authorizing a live provider evaluation. Use the same virtual environment, frozen workloads and settings for before-and-after comparisons. The optimization evaluator reports request sizes, conservative reservations, mocked fixture read counts and pacing-adjusted latency. Those results describe the local harness. Actual token usage and provider latency for the candidate require a separately authorized live run.

For browser acceptance, verify an ordinary technical explanation in each language and a follow-up that needs prior public context. Ask for a known reviewed public source and an unsupported campus detail. Verify applicable references and clean abstention. Ask for completed-only assignments with a disposable student and check that the reply explains the filter, with no academic rows or reminder instructions. Then request unfinished assignments and verify the returned records. Repeat on temporary and saved chat where configured. [Independent WSL commands and bounded live plan](LIVE_AI_EVALUATION.md#m637-performance-validation)
