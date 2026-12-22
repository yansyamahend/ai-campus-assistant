# Browser acceptance

## M6.5.1 review

The operator ran the M6.5 WSL suite (1,059 passed in 27.65 seconds), passed all three Flask fixture page checks and started all four manual fixture server configurations. The operator observed light and dark themes at **307 × 845 px**, gave positive responsive layout feedback and visually confirmed PDF quiz rendering. Quiz scoring and the complete browser matrix still await verification. Two real mathematics lecture PDFs exposed formula extraction limitations. Invalid tutor responses observed in a mock workspace establish fixture behavior only.

| Candidate browser check | Operator procedure | Status |
| --- | --- | --- |
| Theme selector and keyboard | In the chat workspace tab to Theme. Select Dark or Light using the keyboard. Open PDF Tutor, sign in, open Reminders and render an academic table. Check the administrator workspace separately. Inspect focus and navigation wrapping at 307 px and at the widths below. | NOT RUN |
| Preference persistence and System | Reload and open another tab on the same origin. Change Theme in one tab and check the other. Select System and change the OS or emulated color preference. Repeat with site storage blocked. | NOT RUN |
| Mixed text response | Use the offline tutor tests below to verify the sent prose and page. Browser presentation of the partial-coverage notice, local abstentions and citation remains to be checked. | NOT RUN |
| Quiz scoring | Run the quiz workspace with its supplied PDF and five-question task. Select answers 1, 2, 3, 4, 1 and check for 5/5, explanations and disabled controls. | NOT RUN |

Run the following from the checkout. The fixture server commands below support manual testing on loopback.

```sh
export FLASK_SKIP_DOTENV=1 PYTHON_DOTENV_DISABLED=1
.venv/bin/python -m pytest -q -rs
.venv/bin/python -m pytest -q -rs tests/test_theme.py tests/test_pdf_tutor*.py
.venv/bin/python -m pytest -q tests/manual_ui.py::test_fixture_pages
for f in app/static/*.js; do node --check "$f" || exit 1; done
```

## M6.5 historical checks

**Browser sign-off is pending.** The local regression suite passed 1,059 tests in 31.17 s. Three additional Flask fixture page checks passed in 0.48 s, including sign-in, role-specific pages, skip targets and CSP headers. Node syntax checks passed on five production scripts. Node DOM doubles exercised safe rendering, stale responses, confirmation, quiz scoring and disposal. These tools do not lay out a page or operate a real browser.

Applying the same candidate fixture-page assertion to M6.4 yielded three failures: each workspace served its page but lacked the skip-to-main link. All three pass on M6.5. This is a before/after markup check; browser focus traversal remains unverified.

## Frontend inventory and changes

| Journey | Entry and existing interactions | M6.5 presentation changes |
| --- | --- | --- |
| Guest and demo | `/`, POST `/demo/start`, POST `/demo/exit`. Public chat, example questions and seven local demo lookups. | Compact heading and separate demo action, empty transcript prompt, persistent demo label and wrapping navigation. |
| Student workspace | `/login`, `/student`, `/`, POST `/logout`. Saved chats, rename, confirmed deletion, history pagination and account-scoped settings. | Skip-to-main link, current-page navigation, compact login form, composer before settings, keyboard dismissal of mobile history and focus restoration on rename cancellation. |
| Academic and public results | Existing chat actions for profile, grades, credit-weighted GPA, courses within results, assignments, achievements, classes, exams and classroom lookup. | Local horizontal scrolling for structured tables, aligned numbers, distinct simulation/source text and citation list. Original source labels and links are retained. |
| Public answer formatting | Temporary and reloaded public assistant replies. | Plain DOM headings, bullet lists and complete fenced code blocks for uncited public prose. Code keeps whitespace and is horizontally scrollable and keyboard-focusable. Other Markdown remains literal. Cited replies, user text, historical reminder summaries and private replies stay literal. |
| PDF Tutor | `/tutor`, POST `/api/tutor`. One file, explicit consent, available tasks and temporary quiz. | File input now references the existing size/page guidance and privacy notice. Separated limitations, expanded choice targets and distinct keyboard and selected states. |
| Reminders | `/reminders`, preview/confirm, edit/cancel and review/delete. Chat preview, inline receipt and read-only reminder history. | Personal status emphasis, separate academic deadlines, review details, destructive control styling and spacing around confirmation feedback. |
| Administrator | `/admin`, resource lists, editors, scoped option searches and confirmations. | Shared form and focus treatment, mobile action targets, narrower-screen filter wrapping, active resource highlighting and readable tabular numbers. |

The palette uses quiet neutral surfaces and a teal accent with OS-selected light/dark colors. Text and system/local font fallbacks require no network. The desktop chat sidebar becomes a disclosure at 768 px and below. The layout keeps natural page scrolling and bounds transcript, code and table scrolling independently. There are no animated loading or typing effects. The application continues to show its independent research identity. The backend API, data values, deadlines, generation, quotas and role checks were outside the change.

Modified presentation files are `app/templates/base.html`, `home.html`, `login.html`, `tutor.html`, `reminders/index.html`, `reminders/confirm.html`, `admin/confirm.html`, and `app/static/site.css`, `admin.css`, `chat.js`. Extended the literal-rendering assertions in `tests/test_ai_rendering.py`. Added `tests/manual_ui.py` as an explicit local review fixture. It uses the existing test backends in memory and the existing Werkzeug server. The browser fixture is outside application routing and normal pytest discovery.

## Responsive and accessibility verification

| CSS viewport | Light browser | Dark browser | Observe at this size |
| --- | --- | --- | --- |
| 360 px | NOT RUN | NOT RUN | Demo nav wraps, upload native control and date fields fit, composer and submit stay reachable. |
| 390 px | NOT RUN | NOT RUN | Long title, code and wide table scroll within their regions. Quiz choices remain tappable. |
| 768 px | NOT RUN | NOT RUN | History disclosure opens, Escape returns focus, admin management disclosure stays usable. |
| 1024 px | NOT RUN | NOT RUN | Desktop sidebar and workspace coexist. Filters, consent, rename and confirmation fit. |
| 1440 px | NOT RUN | NOT RUN | Bounded reading width, long history and source references remain readable. |

Source palette calculations (light/dark) passed for body text on a surface (14.25/14.43), muted text on the page (5.91/9.90), accent on a soft background (6.76/8.30), button text on accent (7.71/9.29) and control borders on a surface (4.56/6.57). These are selected CSS token ratios. Native controls, per-state contrast, actual sizes, focus clipping, 200% zoom, screen-reader announcements and reduced-motion rendering await browser inspection. The current sandbox has no usable Linux browser driver. Edge's WSL launch and the Wayland display socket were denied. Before/after screenshots were NOT RUN.

## Exact operator commands

Run from the checkout in WSL, using the project virtual environment and Node. No service credentials or database are needed. Flask fixture apps use synthetic accounts, mocked HTTP and mocked database results. For manual review the existing Werkzeug server binds only to loopback with a disposable TLS certificate. A normal terminal must permit listening on port 8765. Keep the debugger off. Start with a fresh browser profile or clear this loopback origin's site data between workspaces.

```sh
export FLASK_SKIP_DOTENV=1 PYTHON_DOTENV_DISABLED=1
.venv/bin/python -m pytest -q -rs
.venv/bin/python -m pytest -q tests/manual_ui.py::test_fixture_pages
for f in app/static/*.js; do node --check "$f" || exit 1; done
.venv/bin/python -m flask --app app:create_app routes
.venv/bin/python -c 'from app.tutor_pdf import parser_available; assert parser_available()'
```

Run **one workspace at a time**. Open `https://127.0.0.1:8765/` in the local review browser. The fixture uses a self-signed certificate for this loopback origin. Stop it with Ctrl+C after recording observations. Stopping the server is a manual interruption of pytest and does not certify acceptance. The fixture accounts are `student01@campus.example` for student workflows and `admin@campus.example` in the administration workspace. Use the repository's synthetic test password `fixture-password`.

```sh
.venv/bin/python -m pytest -s -q 'tests/manual_ui.py::test_preview[chat]'
AI_GUEST_SESSION_DAILY_LIMIT=1 .venv/bin/python -m pytest -s -q 'tests/manual_ui.py::test_preview[chat]'
.venv/bin/python -m pytest -s -q 'tests/manual_ui.py::test_preview[admin]'
.venv/bin/python -m pytest -s -q 'tests/manual_ui.py::test_preview[quiz]'
```

The quiz workspace prints the path to a harmless generated PDF. Its first provider response is a fixed five-question quiz. Choose five questions before submitting. Restart the workspace for a second trial. Use a fresh quota-limited chat workspace for the quota row. Restarting these test doubles resets their in-memory data. Actual PostgreSQL durability and effective RLS have separate operator evidence. For the frozen development commands, use the offline/mock loop in [release readiness](RELEASE_READINESS.md#frozen-development-comparison). Eleven reports matched the archived development verdicts, including the original benchmark's known failures. No held-out execution or live provider calls were part of this comparison.

For paired screenshots, run the same fixture from the M6.4 review archive first. Copy only the isolated launcher into a temporary directory. Pick the same workspace, fixture data and visual settings on both versions. Stop the baseline before starting the candidate.

```sh
review_base=$(mktemp -d)
review_python="$PWD/.venv/bin/python"
unzip -q M6.4-review.zip 'app/*' 'tests/*.py' -d "$review_base"
cp tests/manual_ui.py "$review_base/tests/manual_ui.py"
(cd "$review_base" && "$review_python" -m pytest -s -q 'tests/manual_ui.py::test_preview[chat]')
```

## Interactive acceptance sheet

For each row, record workspace, build, browser/version, viewport, theme, observed result and PASS or FAIL. Use NOT RUN for an unexercised row. Store screenshots of synthetic UI only. Capture the same page, fixture state, viewport and theme from the M6.4 archive and this candidate. Exclude DevTools network payloads, cookies and tickets.

| Journey and operation | Acceptance observation | Browser result |
| --- | --- | --- |
| Guest asks a public question, then starts a new chat | Loading resolves to a literal answer. New chat clears the transcript. No student controls. | NOT RUN |
| Start demo, try all academic actions, then exit | Persistent demo label and fictional data throughout. Values, deadlines and table columns stay readable. Exit restores guest UI. | NOT RUN |
| Consume the last guest unit in demo and exit | A subsequent guest submission returns the quota message. Reentry on the same browser cannot reset it. | NOT RUN |
| Student signs in and out using keyboard | Labeled fields, visible focus, role-correct dashboard, session loss prevents fresh private reads. | NOT RUN |
| Student asks for grades, GPA, schedule and exams | Source and simulation label remain visible, wide tables can be scrolled by touch and keyboard. | NOT RUN |
| Save five turns, create another conversation, reopen and reload the first | All saved turns appear in the original order. Long text wraps, code remains readable. Rename and cancel restore useful focus. Cancel native delete confirmation leaves the conversation intact. | NOT RUN |
| Preview a personal reminder, confirm once, try a duplicate | No success before server acknowledgement. Saving disables the controls, the same confirmation cannot create a second row. Reminders shows one personal record. | NOT RUN |
| Reopen the historical reminder preview | Read-only historical text carries no active confirmation. Due/overdue indicators and read-only academic deadlines are distinct. | NOT RUN |
| Pick the sample PDF and submit without and then with consent | Missing consent prevents processing. With consent, the fixture quiz shows five questions. Choose answers 1, 2, 3, 4, 1 in order for 5/5. Check explanations, page references and disabled scored controls. | NOT RUN |
| Admin opens overview, list, editor and cancel/confirm view | Active navigation and fixed fields remain identifiable. Admin cannot open student personal history or reminders. | NOT RUN |
| Two tabs, demo exit or student logout in one, then Back/reload in the other | Stale private actions fail. Check cached pages, late responses, sensitive transcript disposal and absence of cross-account results. | NOT RUN |
| At each matrix width, both themes, reduced motion and keyboard only | Skip link reaches main, disclosure and native confirmation dismiss correctly, no clipped focus or unintended horizontal page scroll. Resize long results and check zoom. | NOT RUN |

For overflow inspection in browser DevTools compare `document.documentElement.scrollWidth` with `document.documentElement.clientWidth`. An intentionally overflowing table or code block should scroll inside its region. No visual defect count or browser-wide accessibility pass has been established. The operator's conditional M6.4 acceptance covers local security and reliability. Production dependencies, WSGI configuration, hosted verification, official sources, formal scoring and candidate lock remain open.
