# M4.1 persistent chat history

Signed-in students can create, open, rename, and delete their conversations from the history sidebar. Public questions, assistant replies, and validated citations are saved. An academic lookup shows its live result in the current page and saves two generic markers. Open **My academic records** to run a fresh lookup after a reload. Public text can contain personal information and may be sent to Groq, so keep personal data out of public questions and conversation titles.

## Apply the migration after review

1. In the existing synthetic development project, confirm migrations 001, 002, 004 and 005 are applied and `campus_private` is absent from the exposed Data API schemas. Use the same trusted database owner as the earlier migrations.
2. Apply [migration 006](../supabase/migrations/20261130000600_chat_history.sql) once. It changes message grants and adds provenance fields and a restricted writer. Existing rows retain their values. The new fields stay null on legacy rows. Data API clients that read messages should select approved columns explicitly, for example `id,conversation_id,role,content,created_at,kind,display_references`.
3. In administrative `psql` for that project, set a dedicated random password at the hidden prompt, then enable the writer login.

   ```sql
   \password campus_chat_app
   alter role campus_chat_app login;
   ```

4. Supply `CHAT_DATABASE_URL` privately through the process environment. Use the same project's direct host with username `campus_chat_app` or its **Session pooler** host with username `campus_chat_app.<project-ref>`. Use a URL-encoded password and omit URI options. The app uses the existing `SESSION_DATABASE_SSLROOTCERT` with `verify-full` and checks PostgreSQL's session and current role before its calls. Use the same signing secret across workers and restarts for retry fingerprints. Keep the existing auth, quotas, and optional Groq settings. [Connection format](AUTH_SETUP.md)

Use the existing development configuration and start the app from the project root. This command uses the exported process environment and skips dotenv loading.

```sh
FLASK_SKIP_DOTENV=1 CAMPUS_ENV=development .venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug
```

Open `http://127.0.0.1:5000/`. Without `CHAT_DATABASE_URL`, the student page uses the temporary chat UI and history endpoints return 503 to students. A blank Groq key still permits conversation management and academic lookups.

## HTTP API

All history routes require a verified active student session. Requests use same-origin cookies. Write requests require `X-CSRF-Token` from the page. Send JSON for `POST` and `PATCH`. Successful history responses use `Cache-Control: no-store`.

| Method and path | Body and response |
| --- | --- |
| `POST /api/conversations` | `{}` or `{"title":"Study questions"}`. Returns 201 with `conversation`. |
| `GET /api/conversations?offset=0&limit=20` | Returns `conversations` in newest activity order and `next_offset`. |
| `GET /api/conversations/<id>?offset=0&limit=30` | Returns `conversation`, `messages`, and `next_offset`. Starts from the newest messages and orders each page chronologically for display. |
| `PATCH /api/conversations/<id>` | `{"title":"New title"}`. Returns the updated `conversation`. |
| `DELETE /api/conversations/<id>` | Returns 204. The foreign key cascades the delete to the conversation's messages. |
| `POST /api/conversations/<id>/messages` | Accepts `request_id` (UUID), `message` and optional `campus`, or `request_id` and one `academic` action. Returns `answer` and `references` for public chat, `academic` for a fresh lookup, or `reminder` for a local reminder request after migration 009. |

A conversation response contains its ID, title, and timestamps. Message pages contain IDs, display roles, kinds, plain text, timestamps, and display references. Titles accept 1–120 trimmed characters. List and message pages accept limits of 1–50 and offsets of 0–10,000. A null `next_offset` ends pagination. Older pages can shift when another tab writes while paging.

An invalid ID shape, extra field, or invalid title returns 400. A valid foreign ID and an absent ID both return 404 with the same error. Guests and expired sessions get 401, and administrators get 403. Management requests make zero Groq calls and consume zero chat quota. After migration 007, creation has a separate allowance of 30 conversations per UTC day and 100 saved conversations per student. The creation endpoint returns 429 with `Retry-After` or 409 at those limits. Message submissions use the existing chat quota and public provider reservations.

### Send and retry

```json
{"request_id":"1bde3f5c-72ea-4d1b-9664-508dfb18eacc","message":"Suggest a study habit."}
```

```json
{"request_id":"9f124baf-456c-49d2-a601-57e54a0c120c","academic":{"tool":"get_my_profile","arguments":{}}}
```

The server allows one in-flight send per conversation. HTTP 409 with `Retry-After` means another send is active. After a timeout or connection error, retry in the same conversation with the same payload and request ID. A committed public reply is returned with `replayed: true`. A committed academic or reminder request returns only `replayed: true`, and the interface reopens the stored messages. A retried reminder never returns a ticket. Use a fresh ID for a new submission and a new preview. Reusing an ID for different input returns 409. The browser retains its retry ID for the same draft while the current view stays open. Quota charges may already have been applied if processing failed before commit.

## Private reminder history migration 009

[Migration 009](../supabase/migrations/20261130000900_private_reminder_history.sql) is prepared for independent review and explicit approval. It depends on the applied chat and reminder migrations. Apply it before enabling this version of the saved reminder flow. The migration expands the existing message check constraint and adds a private insert function for the existing `campus_chat_app` role. The operator needs ownership of the messages table and private schema and authority to administer `campus_chat_owner`. Replacing the check constraint takes a table lock and validates existing rows. Schedule the reviewed migration with that lock in mind. Existing conversation and message rows retain their data. A pre-009 app cannot render the new message kind once new reminder rows exist, so coordinate the app switch with the schema change.

New reminder turns use kind `reminder`, the same per-conversation lock, and the same unique conversation/request/role index as other turns. Stored previews are read-only and describe what was proposed. Confirmation happens in the live chat and the current state is visible on the Reminders page. Past reminder turns that were never saved cannot be recovered from chat history. Academic turns still persist only generic markers, and the Groq context query still selects only public pairs.

Verify locally on a disposable PostgreSQL cluster that permits a private Unix socket.

```sh
FLASK_SKIP_DOTENV=1 .venv/bin/python -m scripts.postgres_reminders --with-history
```

Use `--with-history --single-user` to exercise the migration and SQL smoke assertions where socket binding is unavailable. Standalone mode does not verify RLS row filtering or transactions across independent connections.

After review and an approved migration in a test environment, create a synthetic conversation, send five public questions, then add a reminder preview, clarification, list, and negation. Confirm the preview and check that the page stays in the same conversation and reports success only after the server accepts the write. Create a second conversation and reopen the first. Reload and restart Flask, then verify the transcript and older pages. Historical previews should have no confirmation control. Check reminder content is absent from a subsequent provider payload, and repeat the cross-owner, administrator, retry and deletion checks below. If ordinary messages are missing, compare the owner's conversation response and its pagination with the rendered transcript before drawing conclusions about stored rows.

## Manual verification with both synthetic students

Run these checks in the development project after applying 006. Use separate browser profiles for `student01@campus.example` and `student02@campus.example`, and disposable conversations with distinct synthetic titles. Sign-in creates ordinary server-side sessions and sends may consume quota. Keep test results and status codes locally without tokens, credentials, or response bodies.

1. As student 01, create **M4 Student 01**. Send “Suggest a study habit.” Open **My academic records** and click **My grades**. The current result shows score 92. As student 02, create **M4 Student 02** and repeat, expecting 81.
2. Reload both pages and restart local Flask with the same configuration. Reopen each conversation. The public exchange and any validated citations should still appear. The private lookup should show only the two generic markers. Use the menu to fetch its current result again. Send a public follow-up and check that it can reference prior public replies in that conversation.
3. Rename each conversation. In the browser's same-origin Network tools, copy its URL path and try the other student's ID with list, load, rename, delete, and send. Confirm each list shows only its own conversations and each foreign ID operation returns the same 404 as a random valid UUID. Submit a role or metadata field with an owned request and confirm 400. Drop the CSRF header from a mutation and confirm 400.
4. With the same body and request ID, replay one successful public send. Expect the saved answer with `replayed: true` and one pair of messages in history. A different message with the same ID gets 409. Try rapid submits in two tabs on the same conversation. A request still being processed gets 409 with `Retry-After`, or a request that reaches the server after the first commits gets a saved reply if its ID matches. Switch conversations while a reply is loading, then sign out in another tab. Verify late replies never repopulate the cleared or switched view in a browser supporting BroadcastChannel.
5. In a fresh guest profile and in the synthetic administrator's profile, verify that temporary chat works and history is absent. Test `GET /api/conversations` for 401 and 403 respectively. The administrator gets 403 for the known student IDs as well.
6. Delete the disposable conversations as their respective owners. Confirm each disappears from the list and its old URL returns 404. Verify direct Data API grant and ownership controls separately. [Database and authorization checks](SECURITY_TESTING.md#m41-conversation-authorization)

Search across conversation titles is deferred. The sidebar can page through the history. The interface follows the device's light or dark preference. Legacy rows display as **Legacy message** without their original role or metadata, and they never become model history. With history configured, students send public messages through the persistent endpoint and can still run standalone academic actions through `POST /api/chat`. Guests and administrators use the temporary endpoint. Each in-flight persistent send holds one restricted writer connection while generating its reply.

## M6.3.4 history presentation and retry behavior

A historical academic lookup is labeled **Academic lookup summary** and contains the original fixed markers. Use a quick action or a fresh chat question to retrieve current records. **Private reply summary** identifies local clarifications and private-boundary responses. A historical reminder preview remains read-only and has an explicit historical label. Older reminder-kind rows that have no recognizable reminder summary are conservatively labeled as private summaries. Their stored content is preserved.

Migration 009's existing private writer is reused for non-public summaries. The server assigns the presentation label when loading the transcript. Public catalog answers kept outside public history return citations on the current response and save only a transcript summary. The current schema gives private turns no stored reference metadata. A separate reviewed migration would be needed to retain structured private-response metadata or clickable sources for those historical summaries.

New text-turn retry fingerprints bind the operation to the submitted question, campus, per-turn consent override and follow-up receipt, independently of the route and effective login consent on retry. Older text-turn retry IDs from the previous fingerprint version can return HTTP 409. Replay returns only a previously saved public answer or the existing private replay marker. It does not issue a follow-up receipt or recreate confirmation. An expired follow-up receipt receives HTTP 400 before a retry can reach the saved turn. Reload the conversation to view its existing summary. Refreshing or switching the active view clears its follow-up state. Pending drafts and record selections cannot be restored from history.

## M6.3.4.1 display history and provider context

The transcript is owner-visible. Private lookup prompts or replies may be replaced by fixed display markers and summaries under the current storage contract. The provider context is built from public pairs selected by the restricted history writer. Private summaries, the original private text, and the encrypted follow-up receipt stay outside that selection. The display behavior and historical rows remain unchanged in this milestone.

If preserving more original user-visible private text is approved later, review a separate owner-scoped display store keyed to the saved conversation and turn. Give the history display reader explicit access and keep the provider-context reader outside that store's grants and queries. Define consent to storage, retention and deletion, redaction of detected sensitive data, and export behavior before rollout. Verify ownership, cascade, replay and provider exclusion on disposable PostgreSQL and during an independent security review. Previously omitted text cannot be recovered. This proposal changes no schema or data.
