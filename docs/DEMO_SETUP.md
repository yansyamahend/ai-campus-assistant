# M4.3 Secure Interactive Demo

Choose **Try Interactive Demo** on the homepage without signing in. **Demo Mode** stays visible while you chat. The academic menu and suggested questions read a fictional profile and schedule. Use **Exit Demo** to clear the conversation and return to guest chat.

## Run locally

Use the existing development settings privately in the process environment. The demo needs a valid Flask signing configuration and the existing persistent quota connection `AI_DATABASE_URL` with `SESSION_DATABASE_SSLROOTCERT`. Public chat additionally uses the Supabase publishable key and a Groq key. The fixture reads work with both public services disabled. Use the normal auth and history settings to verify the existing accounts. [Authentication setup](AUTH_SETUP.md) · [AI setup](AI_SETUP.md) · [Chat history setup](CHAT_HISTORY_SETUP.md)

```sh
FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q tests/test_demo.py
FLASK_SKIP_DOTENV=1 CAMPUS_ENV=development .venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug
```

Open `http://127.0.0.1:5000/`. This milestone uses the existing quota functions and requires no migration, seed, additional Auth account or service secret. Each accepted demo academic lookup uses one guest chat submission and zero Groq reservations. Entry and exit use zero quota. Existing browser, peer and global allowances still reset at the UTC daily boundary.

## Fictional calendar and results

The fixture clock is **Monday, 30 November 2026, 09:00 WIB** in Asia/Jakarta (UTC+07:00). Today covers all of 30 November. Tomorrow is 1 December. This week runs from 30 November through 6 December. Upcoming starts at the simulated clock time, so a class starting at 07:00 today appears in **today** and is excluded from **upcoming**. The fixture clock stays fixed. The demo session expires after 30 minutes of actual elapsed time from entry.

| Action | Expected demo result |
| --- | --- |
| Academic profile | Ari Rekaan, FICTION-001, Digital Systems Design at Fictional Meridian Campus |
| Grades | REK course codes, assignment and UTS/UAS assessments. Use **Berapa nilai UTS saya?** to see only UTS scores. |
| Cumulative GPA (IPK) | **3.78** from 9 finalized credits. Two courses are incomplete. |
| Current semester GPA (IPS) | **Tampilkan IPS saya.** shows **3.67** from 6 finalized credits for 2026 term 2. Two courses are incomplete. |
| Assignments | A graded task on 29 November, submitted and pending tasks on 30 November, and pending tasks on 1 and 2 December. **Show my assignments due tomorrow.** shows Prototype notes at 17:00 WIB. |
| Achievements and TAK | Two achievements with 8 and 4 recorded points. Total recorded is 12. Verification status and verified points are unavailable. |
| Class schedule | **Hari ini masuk jam berapa?** shows 07:00 and 10:00 classes on 30 November. **Show my class schedule tomorrow.** shows a 09:00 class on 1 December. |
| Exams | **Kapan UTS saya?** shows the midterm at 13:00 on 30 November. **Kapan UAS saya?** shows finals at 13:00 on 1 and 16 December. |

The fixture stores final grade points as inputs. Term 1 contributes 3 credits at 4.00. Term 2 contributes 4 credits at 3.50 and 2 at 4.00. The weighted GPA uses only finalized credits and rounds to two decimal places. Assessment scores are separate record values. The demo makes no claim about an institution's grade conversion or TAK verification policies.

## Manual live verification after source review

Run these checks on the loopback app using the existing synthetic development configuration. Use a fresh browser profile for demo and separate profiles for each signed-in account. Record the observed statuses and visible behavior. Keep cookies, credentials, receipts and user text out of shared evidence. Live sends consume normal application quota.

1. On the guest homepage, confirm both the public composer and **Try Interactive Demo** are available. Enter the demo. Check the sticky label, notice, simulated time, seven actions, examples, and exit control at desktop and mobile widths in light and dark mode. Run all seven actions and compare with the table above. Use a separate permitted quota window for further sends if the browser reaches its limit.
2. To check the academic path without public services, restart with `GROQ_API_KEY= SUPABASE_URL= SUPABASE_PUBLISHABLE_KEY=` set for this run and the existing signing and quota configuration. Run the assignment and exam examples. Confirm the local tables still render, with both Indonesian and English labels matching the prompt language. Restore the normal process settings before testing public chat.
3. Ask a public question, run **My grades**, and ask a public follow-up. Confirm the public exchange continues and the academic response contains only the `academic` object with the demo simulation label. Inspect the browser's API responses locally. The offline suite inspects the provider payload and checks that academic text and tables are absent. If a reviewed public article is available, verify its answer, source and campus scope as described in the AI setup guide. Leave positive live attribution pending if reviewed content is unavailable. [Live public chat checks](AI_SETUP.md#manual-ai-checks-after-review)
4. Open a second demo tab, leave the demo in the first, and check that the temporary view clears in both tabs when BroadcastChannel is available. Refresh either tab and confirm it shows guest chat. Reenter and check for a blank chat. Using the same-origin Network panel, reuse the old demo receipt with the current page's CSRF token on a public follow-up. Expect 400. Repeat with a second browser profile. For a real-time expiry check, leave the demo open for over 30 minutes, then reload. Expect guest chat and a fresh demo entry action.
5. In demo mode, open `/student` and `/admin`. Expect redirects to sign-in. Call `GET /api/conversations` and submit `POST /api/conversations` with the demo page's CSRF header and JSON body `{}`. Expect 401 for both. Submit an academic action with an extra `student_id` or `reference_date` argument and expect 400. Remove the CSRF token from a demo start or exit form or a chat action and expect 400. The start and exit paths accept POST only.
6. Sign in from demo mode with an existing synthetic student. Confirm the demo label is gone and the student's existing history and authorized academic menu are available. Compare an own academic lookup with the demo profile. Sign out, return to guest chat, then reenter the demo and check that its fixture is back. Repeat entry and sign-in with the existing administrator to confirm the dashboard is available and student chat history returns 403.
7. In a fresh development quota window, start with `AI_GUEST_SESSION_DAILY_LIMIT=1`. Load the homepage, enter demo mode, and run one academic quick action. Exit, reenter, and repeat it. Expect 429 with `Retry-After`. With public chat configured, the same browser should also receive 429 after returning to guest mode. A changed guest cookie still uses the same peer and global quotas.

The demo shares a read-only fixture across visitors. Its public receipts and visible conversations are temporary and browser-scoped. The local intent parser recognizes common wording and supported filters. Use the academic actions for predictable lookups and keep personal data out of public chat.
