# M4.2 administrator dashboard

Use the existing synthetic development project and active `admin@campus.example` account. Ordinary dashboard operations use the request-scoped Supabase client, the publishable key, and the administrator's verified access token. M5.1 requires the reviewed migration 007 for marked student selection, article edits and publication. Publication uses the existing restricted session connection. [Migration verification](SECURITY_TESTING.md#migration-compatibility-in-a-disposable-postgresql-cluster)

```sh
FLASK_SKIP_DOTENV=1 CAMPUS_ENV=development .venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug
```

Supply the existing development settings through the process environment. Open `http://127.0.0.1:5000/login` and sign in. The administrator overview is at `/admin`. It shows exact counts from scoped Data API queries. Unavailable counts are labeled. Guest requests redirect to sign-in and signed-in students receive HTTP 403.

## Resources and operations

The sidebar opens a paginated list for each resource. Each list supports search on its displayed search field. Articles also filter by publication status. Lists show 20 records per page. Related-record selectors start with 25 choices and support a bounded search and additional pages. Dates and times in forms use WIB (UTC+07:00). Database timestamps are written in UTC.

| Resource | Supported operations and constraints |
| --- | --- |
| Campuses, buildings, classrooms, study programs, courses | Create, list, edit, and confirm deletion. Existing restrictive foreign keys block deletion of referenced rows. Campus classification stays fixed and dependent locations and courses retain their original campus relationships. |
| Student academic records | Create, list, and edit synthetic data. Creation links an existing active student with the trusted Auth provisioning marker and allowlisted synthetic email. The link and program are fixed after creation. Account fields are outside this interface. |
| Academic terms | Create, list, and edit. The end must follow the start. A date edit that excludes an existing class or exam is rejected. |
| Enrollments | Create, list, and edit. The student and course must share a campus. Final letter and grade points from 0 to 4 are entered together or left blank together. Student, course, term and section stay fixed. |
| Grades | Create, list, edit, and confirm deletion. The enrollment stays fixed and scores range from 0 to 100. |
| Assignments | Create, list, and edit. Choose an enrollment to derive the course, term and section. |
| Student assignments | Create, list, edit status, and confirm deletion. The chosen student must be enrolled in the assignment's exact course, term and section. |
| Achievements and TAK | Create, list, edit, and confirm deletion. TAK points are nonnegative recorded integers. Verification is unavailable in the schema. |
| Class and examination schedules | Create, list, edit, and confirm deletion. Select an enrollment to fix the section and a classroom at the same campus. Events fit within their academic term. Schedules are dated records. |
| Knowledge articles | Create drafts, list, edit, review and publish factual drafts, unpublish, and confirm deletion of drafts. Editing a published article moves it to draft. |

Deletion is disabled for students, enrollments, academic terms and assignments to protect dependent records. Migration 007 also revokes those deletes at the Data API boundary. Floor-plan changes, lecturer identities, and account provisioning are outside this dashboard. Academic management uses `DEMO-NIM-` identifiers and `DEMO-` campuses for simulation scope. The selector displays profile names for eligible Auth-marked accounts and relies on the marker for eligibility.

### Routes

- `GET /admin/<resource>` lists an allowlisted resource. It accepts `q`, a bounded `offset`, and a publication `state` for articles.
- `GET` and `POST` on `/admin/<resource>/new` and `/admin/<resource>/<id>/edit` render and submit the browser forms.
- `GET /admin/<resource>/options/<field>` returns the allowed related-record IDs and display labels with a next offset. It accepts `q` and `offset`.
- `GET` and `POST` on `/admin/<resource>/<id>/confirm/<action>` display and submit the review for an allowed delete, publish, or unpublish operation.

Successful mutations redirect to the list with feedback. Write requests use the form's CSRF token and accept only the fields displayed for that operation.

## Enter reviewed factual information

1. Review the original public campus source and verify scope and accuracy. Keep fictional catalog data under a `DEMO-` campus. Use names beginning with **Synthetic** for its entries. Non-DEMO catalog records are available to public chat and require explicit source confirmation on each save. The catalog schema has no publication status or provenance fields.
2. For an article, select **Factual**, choose the exact factual campus or global scope, and enter a title, category, language, text, source name and canonical HTTPS URL. The article starts as a draft. Keep the text under 5,000 characters and the encoded form within the application's 16 KiB request limit. Up to 20 comma-separated keywords can aid retrieval.
3. Open **Review to publish**. Verify the displayed saved text, source and scope, check the confirmation box and publish. The review expires after 15 minutes. Changed articles require a new review. The URL is validated and stored. The app never fetches it or renders the article as HTML.
4. Ask guest chat a question containing distinctive terms from the reviewed article. Select its campus for a campus-specific article. Compare the answer and cited source name, link and date with the reviewed record. Repeat under a different campus as a scope control. Record this as pending if no verified source is available.
5. Unpublish an outdated or test-only article, then use the draft delete confirmation if it should be removed. The classification stays fixed after creation. Synthetic articles remain excluded from public retrieval, including previously published synthetic rows.

### Official knowledge collection checklist

- Find the responsible institution or campus unit, then verify the page or document against a link from that unit's official public site. Record the publisher, canonical HTTPS page or document URL, title and language. Check redirects, publication rights and related amendments during review.
- Record a minimal verbatim excerpt with the facts, definitions, exceptions and qualifications needed to answer the intended questions. Capture the section or page number and add concise Indonesian and English keywords where appropriate. Keep credentials, student information and internal documents outside the corpus.
- Verify the exact campus, program and audience. Choose institution-wide scope only after confirming it applies across campuses. Record the verification date, reviewer, applicable term, cohort or effective period where available, and a date for recheck. Record an unknown period explicitly in the review ledger.
- Compare competing versions and keep the authoritative applicable version. Hold contradictory or outdated content in draft or unpublish it. Distinguish general educational advice from institutional requirements. Keep verification and effective-period metadata in the review ledger and include necessary qualifications in the article excerpt.
- Before any separately authorized publication, have a reviewer compare the saved factual draft to the source and scope. Use the existing review-to-publish confirmation. In a separate synthetic acceptance check, test a supported question, a scope mismatch, a missing detail and the displayed citation. [Research source workflow](EVALUATION_SETUP.md#collect-and-approve-official-sources)

## Manual verification and cleanup

Run these checks only in the synthetic development project after source review. Use a unique marker such as `M4.2 review <unique tag>` and record the exact IDs of disposable rows. With only the unchanged seeds, expect two simulation students, two programs, two courses, one term, two assignments, two class events, two exams, one draft, one excluded synthetic article and zero published factual articles.

1. Use separate browser profiles for the administrator and both students. Confirm the administrator can see the overview and the students receive 403 for `/admin`, a resource listing and its related-record endpoint. Verify the administrator receives 403 for `GET /api/conversations` and a known student conversation ID.
2. As administrator, add a disposable grade with assessment type `exam`, the unique marker as assessment name, and score 73. Select `DEMO-NIM-A` in course `DEMO-101`, term 2099/1, section `DEMO-A`. Edit its score to 78. Verify it appears only for student 01 and both original scores 92 and 81 remain present. Test score 101, a missing enrollment ID, an unexpected field such as `role`, and a submission without CSRF. Each should fail.
3. Add a disposable synthetic campus and building, then a room whose directions say location guidance is unavailable in the simulation. Verify deletion of the campus is blocked while its building exists. Verify a classroom from the other synthetic campus is rejected when creating an event for the North campus enrollment. Delete the disposable room, then building, then campus.
4. Create a disposable synthetic draft, check its list and edit views, and verify publication is denied and public retrieval excludes it. For a factual publication test, follow the reviewed-source workflow above. Unpublish and delete any article created solely for this test.
5. Delete the disposable grade using its confirmation page. Reload both students' grades and verify the marker is absent and the original scores are intact. Confirm all disposable IDs are absent from the administrator lists. Exercises that create deletion-protected parent rows belong in a disposable local stack with an operator cleanup plan.

The dashboard validates confirmation and scope. Migration 007 enforces protected publication fields, draft revision invalidation, marked student links and protected academic permissions at the database boundary. [Authorization and manual checks](SECURITY_TESTING.md#m51-verification-matrix)
