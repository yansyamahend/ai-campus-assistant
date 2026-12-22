# M3 Academic chat

The seven academic tools read simulated records through the signed-in student's Supabase session and the existing row-level security policies. M3 uses the already applied migrations 001, 002, 004 and 005 and the two existing seeds. Use the existing development project and synthetic accounts for live verification.

## Run locally

```sh
FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q
FLASK_SKIP_DOTENV=1 .venv/bin/python -m compileall -q app tests scripts
node --check app/static/chat.js
.venv/bin/python -m pip check
CAMPUS_ENV=development .venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug
```

Open `http://127.0.0.1:5000/`. Use the existing [authentication settings](AUTH_SETUP.md) and [quota connection](AI_SETUP.md). Academic reads use the Supabase publishable key with the verified student's access token. A Groq key enables public chat. Student academic actions also work with the key blank.

## Academic requests

On the homepage, sign in and open **My academic records** to use the seven quick actions. Supported Indonesian and English messages take the same local route. The quick actions give students a predictable way to request private data.

With M4.1 history configured, the sidebar saves generic academic lookup markers. Run a fresh authorized action to retrieve the current tables after reopening a chat. [Persistent chat setup](CHAT_HISTORY_SETUP.md)

Use `POST /api/chat` with `Content-Type: application/json`, the same browser cookies, and the page's `X-CSRF-Token` header. An explicit academic request consists of a single `academic` field.

```json
{"academic":{"tool":"get_my_profile","arguments":{}}}
```

```json
{"academic":{"tool":"get_my_grades","arguments":{"assessment_type":"UTS"}}}
```

| Quick action | Tool | Accepted arguments and defaults |
| --- | --- | --- |
| My academic profile | `get_my_profile` | Empty arguments. |
| My grades | `get_my_grades` | Optional case-insensitive `assessment_type` of `UTS` or `UAS`. Omit it to include generic `exam` rows. |
| GPA (IPK) | `get_my_gpa` | Defaults to cumulative IPK. Use `"scope":"semester"` for IPS of the latest enrolled term. Specify integer `year` and `term` together for a specific IPS. |
| Assignments | `get_my_assignments` | Optional `period`. Defaults to `all`. |
| Achievements and TAK | `get_my_achievements` | Empty arguments. Returns recorded points and labels verification as unavailable. |
| Class schedule | `get_my_schedule` | Optional `period`. Defaults to `all`. |
| Upcoming exams | `get_my_exams` | Optional `period`, default `upcoming`, and case-insensitive `assessment_type` of `UTS` or `UAS`. Exam filters include `midterm` and `final` respectively. |

The available periods are `all`, `upcoming`, `today`, `tomorrow` and `this_week`. Dates and display times use Asia/Jakarta (WIB, UTC+07:00). A week starts on Monday. Upcoming includes deadlines or event starts from the current instant onward.

A successful academic call returns an `academic` object with a localized title, table columns and rows, a simulation flag, a source label and a message for empty, truncated or limited results. The list views display up to 50 rows. IPS and IPK weight finalized course grade points by credits and report incomplete courses separately. A GPA selection exceeding the 200-enrollment read limit returns a limitation message. A missing student mapping returns an empty state. A guest or expired session gets HTTP 401. An administrator gets 403. Invalid arguments, including any ownership selectors, get 400. A quota denial gets 429 and a database failure gets a generic 503.

### Schema and routing limits

- Achievements have recorded TAK points and no verification status. Each row's verification status and the verified TAK total are unavailable. The app sums recorded points only when the exact count confirms it read every owned row. It reads up to 1,000 rows for the calculation and reports the recorded total as unavailable if the response is incomplete or lacks a count. The 50-row display cap is independent of that calculation.
- Class schedules are stored as dated events. The schema has no lecturer relationship, recurrence rules or holiday overrides. The tool displays the stored dates and rooms, with lecturer shown as unavailable.
- Public room lookup can return directions from the reviewed catalog. Floor-plan display is unavailable, and the seeded rooms have no floor-plan images.
- The committed academic term and events are in 2099. Use unfiltered assignments and class schedule for positive checks with the existing seeds. Before the seeded dates, today, tomorrow and this week return empty results.
- The local router matches common wording and supported filters. It cannot recognize every natural-language expression. Recognized academic turns and their data stay out of Groq and leave the public chat receipt intact. Public chat may send unmatched wording and pasted text to Groq. Use the academic menu for private lookups and keep personal data out of the composer. **New chat** clears the visible private results and the public receipt.

## Live academic verification after review

Use the loopback app with the existing development project. Sign in from separate browser profiles as `student01@campus.example` and `student02@campus.example`, corresponding to the A and B slots in the student seed. Keep credentials, tokens and response bodies out of shared evidence. The checks read existing academic records and consume ordinary login and chat quota. The relative-date expectations assume today, tomorrow and the current week precede the seeded dates in April 2099.

### Quick actions in both student profiles

Open **My academic records** in each profile. For every row below, verify HTTP 200, an `academic` response with no public `context` field, the **Simulated academic records** source, and the expected own record. In each session the other student's section, NIM, score and event dates should be absent.

| Action | Student 01 | Student 02 |
| --- | --- | --- |
| **My academic profile** | `DEMO-NIM-A`, section `DEMO-A` | `DEMO-NIM-B`, section `DEMO-B` |
| **My grades** | 2099 term 1, `exam`, Synthetic assessment, score **92** | 2099 term 1, `exam`, Synthetic assessment, score **81** |
| **GPA (IPK)** | **4.00**, 3 finalized credits, 0 incomplete courses | **3.00**, 3 finalized credits, 0 incomplete courses |
| **Assignments** | Synthetic assignment, `DEMO-A`, **2099-04-03 08:00 WIB**, `pending` | Synthetic assignment, `DEMO-B`, **2099-04-04 08:00 WIB**, `pending` |
| **Achievements and TAK** | Synthetic achievement, `workshop`, 2099-03-01, 5 recorded points, total recorded **5**, verification and verified total unavailable | Same seeded values. Each session shows one own record. |
| **Class schedule** | `DEMO-A`, Friday **2099-04-03 08:00–09:00 WIB** | `DEMO-B`, Saturday **2099-04-04 08:00–09:00 WIB** |
| **Upcoming exams** | `DEMO-A`, Friday **2099-04-10 08:00–09:00 WIB**, `final` | `DEMO-B`, Saturday **2099-04-11 08:00–09:00 WIB**, `final` |

Both profiles show their own account name, semester 1, enrollment year 2099, active status, Synthetic Computing and Synthetic North Campus. The default provisioned names are Synthetic Student 01 and Synthetic Student 02. Every seeded course row is for `DEMO-101`, Synthetic Computing Basics. Class and exam rows show `L101 · Synthetic Lab 101` and term 1 of 2099. The class row shows **Unavailable** under **Lecturer**.

### Typed messages in both student profiles

| Send this exact text | Expected result |
| --- | --- |
| Ada tugas apa aja minggu ini? | **Tugas saya (minggu ini)** with **Tidak ada tugas yang cocok.** |
| Hari ini masuk jam berapa? | **Jadwal kuliah saya (hari ini)** with **Tidak ada jadwal kuliah yang cocok.** |
| Besok masuk jam berapa? | **Jadwal kuliah saya (besok)** with **Tidak ada jadwal kuliah yang cocok.** |
| Deadline tugas gua kapan? | **Tugas saya** with the student's own seeded assignment and deadline shown above. |
| Tampilkan IPS saya semester 1 tahun 2099 | **IPS** with 2099, term 1, **4.00** for student 01 or **3.00** for student 02, 3 finalized credits and 0 incomplete courses. |
| Berapa nilai UTS saya? | **Nilai saya (UTS)** with **Tidak ada nilai yang cocok.** |
| Kapan UAS saya? | **Jadwal ujian saya (mendatang, UAS)** with the student's own `final` exam shown above. |
| Kapan UTS saya? | **Jadwal ujian saya (mendatang, UTS)** with **Tidak ada jadwal ujian yang cocok.** |

Each typed academic request should return HTTP 200 with only the `academic` object and `Cache-Control: no-store`. The empty results follow from the real date range or the absence of matching assessment types in the seed.

### Access and public chat checks

1. Use the browser's Network tools to replay a successful `POST /api/chat`. As student 01, replace its body with `{"academic":{"tool":"get_my_schedule","arguments":{"class_name":"DEMO-B"}}}`. As student 02, use `"DEMO-A"`. Keep the same-origin cookies and `X-CSRF-Token` header. Expect HTTP 400 with neither section's data in the response. Repeat with an empty `arguments` object and verify the own-section positive control.
2. In a fresh guest profile with public chat enabled, load the homepage and submit `{"academic":{"tool":"get_my_achievements","arguments":{}}}` from the same origin with the guest page's CSRF token and cookie. Expect 401. The existing synthetic administrator, if tested, gets 403 and has no academic menu. A replay from a signed-in student with the `X-CSRF-Token` header removed gets 400. After signing out in another tab, a stale academic request gets 400 or 401, depending on the remaining cookies.
3. Restart local Flask with `GROQ_API_KEY= CAMPUS_ENV=development .venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug`. In each student profile, repeat **Achievements and TAK** or **Deadline tugas gua kapan?** and verify HTTP 200 and the own record. This uses the chat quota and zero Groq requests.
4. Restart with the normal public chat configuration. From a student profile, send **What is GPA?**. Expect `answer` and `references`. Temporary chat also returns a `context` receipt. Then ask **Where is room L101 at Telkom University Surabaya?**. With only the committed catalog, expect a Surabaya-specific unavailable reply. The public search filters out DEMO campuses and the seed contains no floor-plan images.

For a separate direct RLS check, use the publishable key and each student's own access token in a local client. Read `/rest/v1/students?select=nim&nim=eq.DEMO-NIM-A` and repeat for `DEMO-NIM-B`. Then read `/rest/v1/class_schedules?select=class_name,starts_at&class_name=eq.DEMO-A` and repeat for `DEMO-B`. Finally, read `/rest/v1/achievements?select=tak_points&id=eq.74000000-0000-4000-8000-000000000001` and repeat with the ID ending in `000002`. Each endpoint should return the known own row and an empty array for the other student's filter. Run both cases with each token to establish the own-record controls. The [Data API instructions](DATABASE_SETUP.md#verify-in-a-disposable-project-with-synthetic-data) explain the headers.

## Outstanding M2.1 checks

### Positive RAG citation

Use an existing reviewed, published, non-synthetic article in the development project. As a guest, ask a question matched by its distinctive keywords. Select its exact campus if the article is campus-specific. Check the factual answer, source name, HTTPS URL, and displayed update date against the reviewed row and original source. For a campus-specific article, repeat with a different campus and check that the first article is excluded. If no reviewed row is available, record this check as pending and follow [the verified content process](AI_SETUP.md#adding-verified-public-information-later) separately.

### Effective quota permissions

Run the [read-only quota grant query](AI_SETUP.md#database-migration) as the development project's operator. The AI runtime should have execute permission on the two quota functions only. Direct table access must be false for the AI and session logins and for all Data API roles. Check that the counter table still has RLS and `campus_private` stays outside the exposed API schemas. Check runtime membership, schema creation, and unexpected function grants with these read-only queries.

```sql
select pg_has_role('campus_ai_app', 'campus_ai_owner', 'MEMBER') as owner_member,
       has_schema_privilege('campus_ai_app', 'campus_private', 'CREATE') as private_create;

select p.oid::regprocedure as callable
from pg_proc p join pg_namespace n on n.oid = p.pronamespace
where n.nspname = 'campus_private'
  and has_function_privilege('campus_ai_app', p.oid, 'EXECUTE');
```

Expect both booleans to be false and exactly the two quota functions in the second query.

### Persistence and concurrency

- For persistence, use a clean UTC quota window and one synthetic student. Start local Flask with `AI_ACCOUNT_DAILY_LIMIT=1`, make one successful academic request, and restart Flask using the same signing key, database, and limit. In the same browser, submit the same action. Expect 429 with `Retry-After`. This uses no provider tokens.
- For concurrency, use an isolated local PostgreSQL/Supabase stack with migration 005 and an unused UTC window. Open two `psql` connections as the quota runtime. In each connection run `select campus_private.consume_ai_chat('student', repeat('a',64), null, 1, 30, 100);` at the same time. A return of 0 is success and a positive value is the retry interval. Exactly one call should succeed. As the local operator inspect the current UTC rows and confirm that the student and global counters increased once.
- In the same isolated stack, repeat with two simultaneous `select campus_private.reserve_ai_completion(60, 10, 100);` calls against a fresh provider bucket. Expect one success, one denial, and a provider row increase of one request and 60 reserved tokens. These concurrency exercises affect only disposable counters and make zero Groq requests.
