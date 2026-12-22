# M1.2 database setup and security checks

## Apply through Supabase SQL Editor after manual review

Use an empty, dedicated development project or a local Supabase stack. Confirm the project has the Data API enabled, automatic table grants disabled, RLS enabled, and public and anonymous sign-in disabled. Keep `campus_private` outside the Data API's exposed schemas. Use the same trusted database owner to run both core migrations so the RLS helpers can read the owner-controlled profile table.

In the intended project's **SQL Editor**, create a new query for each file, paste its entire contents, and click **Run** in this order. Check the result before proceeding. Each file runs in its own transaction. The migrations are one-time changes. Record the versions applied manually so a future migration runner does not reapply them.

1. [Core schema](../supabase/migrations/20261130000100_core_schema.sql) creates the tables and enables RLS before granting API access.
2. [Core access](../supabase/migrations/20261130000200_core_access.sql) adds authorization helpers, grants and policies.
3. Do not apply the optional [reminders and Web Push migration 003](../supabase/optional/20261130000300_reminders_web_push.sql). M6.2 uses forward-only migration 008, whose reminder table has a different schema and deliberately fails closed if migration 003 objects already exist. Apply 008 only after migrations 001, 002, 004, 005, 006 and 007 are installed and the [M6.2 preflight](REMINDER_SETUP.md#migration-order-and-preflight) has been reviewed.
4. [Public campus seed](../supabase/seeds/01_public_campus.sql) adds two fictional campuses, a catalog, one published synthetic article and one synthetic draft. Both articles are admin-visible only.
5. [Student seed](../supabase/seeds/02_students_existing_accounts.sql) follows the public seed and is deferred until M1.3. After two dedicated synthetic users have active student profiles, substitute their UUIDs for the two `null` placeholders in a SQL Editor copy. The seed creates academic records only and aborts for missing or invalid profiles. Both students are enrolled in the same synthetic course and term, in different class sections.

If a file fails, use the SQL Editor error to identify the cause before running the next file. Earlier successful files stay applied. The fixtures use reserved synthetic IDs and leave existing fixtures unchanged on a same-key rerun. Run them only against dedicated test data.

## API grants and RLS

| Role | Public information | Profiles and academic data | Private user data |
| --- | --- | --- | --- |
| `anon` | Read campus, building, room, floor plan and course/program catalogs, plus published non-synthetic articles | None | None |
| Active student via `authenticated` | Same as guest | Own profile, student records, grades, achievements and assignment statuses. Enrolled terms and course sections only for assignments, schedules and exams. No academic writes. | Own conversations, messages, notification preferences and M6.2 personal reminders. Reminder creation uses the restricted server function. |
| Active administrator via `authenticated` | Read and manage the catalog and knowledge base, including drafts | Academic CRUD, profile reads, and updates to profile name and active status | Own conversations and messages remain denied. Personal reminders are denied. |
| Inactive profile or authenticated user without a profile | Same public reads as guest | None | None |
| Infrastructure `service_role` | No application grants except profile provisioning | Profile select/insert and updates to name, role and active status for provisioning. This trusted role bypasses RLS. | No explicit table privileges |

The authenticated Postgres role has academic write grants because both application roles share it. Only active admins meet the write policies. Application clients cannot write profile roles or reassign chat ownership. The private, fixed-search-path authorization helpers return only the caller's active/admin status and derive identity from `auth.uid()`. Their schema is outside the Data API. Server sessions, counters, reminder receipts and any optional delivery logs use RLS with no client grants or policies. SQL Editor and other trusted database owners have elevated access and must not be used to test ordinary API behavior.

For owner-created rows, omit server-generated fields such as `id`, `user_id` and timestamps from the payload. Migration 006 revokes the legacy message INSERT grant and routes new messages through Flask. Keep historical roles and metadata untrusted. Store floor-plan paths for public assets only. Storage bucket policies and uploads are outside the core migrations. [M4.1 chat history setup](CHAT_HISTORY_SETUP.md)

## Verify in a disposable project with synthetic data

After applying the approved files, first inspect the schema as the database owner. Confirm `rowsecurity` is true for every application table and inspect the policy roles and grants. Below, the public table filter excludes unrelated tables that may already exist in the project.

```sql
select schemaname, tablename, rowsecurity
from pg_catalog.pg_tables
where schemaname = 'campus_private'
   or (schemaname = 'public' and tablename in (
       'profiles', 'campuses', 'buildings', 'floor_plans', 'classrooms', 'study_programs',
       'students', 'courses', 'academic_terms', 'enrollments', 'grades', 'assignments',
       'student_assignments', 'achievements', 'class_schedules', 'exams', 'knowledge_base',
       'conversations', 'messages', 'notification_preferences', 'reminders', 'push_subscriptions'
   ))
order by schemaname, tablename;

select schemaname, tablename, policyname, roles, cmd
from pg_catalog.pg_policies
where schemaname in ('public', 'campus_private')
order by schemaname, tablename, policyname;

select table_schema, table_name, grantee, privilege_type
from information_schema.role_table_grants
where table_schema in ('public', 'campus_private')
  and grantee in ('anon', 'authenticated', 'service_role')
order by table_schema, table_name, grantee, privilege_type;

select table_name, column_name, grantee, privilege_type
from information_schema.column_privileges
where table_schema = 'public'
  and grantee in ('anon', 'authenticated', 'service_role')
  and privilege_type in ('INSERT', 'UPDATE')
order by table_name, column_name, grantee, privilege_type;
```

Use direct Supabase Data API requests to `/rest/v1/<table>` with the publishable key in the `apikey` header. For the authenticated cases, also send the individual synthetic account's access token as a Bearer token. Keep credentials local. Test guest access after the public seed, then test authenticated cases after M1.3 provisioning and the student seed. Use exact IDs or NIM filters when verifying row visibility. Owner writes can request `Prefer: return=representation` to check returned rows. A filtered read, update or delete can succeed with zero visible or affected rows. Verify persistence using the original owner or administrator as appropriate.

| Actor | Exercise | Expected result |
| --- | --- | --- |
| Guest | Read catalogs and `knowledge_base` and attempt to read students, grades, conversations and preferences | Both catalog campuses are visible. Neither synthetic article is visible, including the published one. In a disposable test project, prepare one test control classified as non-synthetic and toggle its publication flag. Only the published control is visible. Keep this control out of committed seeds and normal retrieval. Private tables deny access. |
| Students A and B | Read profiles, students, enrollments, grades, achievements, student assignment statuses and terms. Filter for the other student's identifiers. | Each sees only their own records. |
| Students A and B | Read assignments, schedules and exams for their shared course and term. Query the other section explicitly. | Each sees only their own section. Cross-campus enrollment is rejected at write time, so no cross-campus event fixture is needed. |
| Student A | Attempt insert, update and delete on academic records. Attempt profile role and active-status changes. | Permission or RLS rejection, or zero affected rows. An admin confirms original data remains. |
| Active admin | Create, update and delete a temporary grade on a synthetic enrollment. Read the draft article. Update a student's active status. Try updating a profile role. | Grade CRUD and profile status updates succeed. Both synthetic articles are visible, including the draft. Role update is rejected. |
| Students A and B, and admin | After migration 006, A creates a conversation and sends a message through Flask. As B and admin, query, rename, and delete A's conversation by known ID. As A, try changing its owner or creating a conversation with an explicit foreign owner. | B and admin see and affect zero foreign rows through the Data API. Ownership writes fail. A can delete the conversation and its messages are removed. |
| Student A | After migration 006, try a direct message insert with the student's own conversation ID. | Both user and assistant inserts are denied. Follow the [M4.1 verification matrix](SECURITY_TESTING.md#m41-conversation-authorization). |
| Inactive student or admin | As admin, disable a synthetic student's profile. With that student's previously valid token retry private reads and writes. In a disposable project also test with a disabled synthetic admin, using another active admin or the trusted owner for setup. | Private access disappears immediately, public reads remain available. |
| Guest, both students and admin | Attempt API access to sessions, counters and optional delivery logs. After migration 008, test reminder owner and cross-owner reads, edits and deletes. | Private schema is unavailable on the Data API. No API role has table privileges there. Reminder rows are visible and mutable only by their active student owner; admins and other students see or affect zero rows. |
| Admin | Try a grade score above 100, a mismatched assignment/enrollment link, a split marker pair, and a schedule whose room belongs to another campus. | Constraints reject every invalid write. |

### Enrollment constraint cases

As an active admin, run each case separately against the seeded records. Verify the original enrollment and assignment status rows still read back unchanged after each rejected write.

| Write | Expected result |
| --- | --- |
| Enroll North student A in the South course for the demo term using the North campus ID. Repeat using the South campus ID. | Both writes fail with foreign key violation `23503`. North violates `enrollments_course_campus_fk` and South violates `enrollments_student_campus_fk`. |
| Insert a second enrollment for student A in the North course and demo term with section `DEMO-B`, supplying North campus and a fresh ID. | Unique violation `23505` on `enrollments_one_section_per_term`. |
| Link student A to the seeded section B assignment with the correct course, term and section B. | Foreign key violation `23503`. The assignment exists, but student A has no section B enrollment. |
| Link student A to the seeded section B assignment while supplying section A. | Foreign key violation `23503` on the assignment side because the assignment ID and section do not match. |

The original seed is the positive case. Both students can be enrolled in the same course and term in separate sections, and both have matching assignment statuses.

The optional delivery table provides the unique key and lease fields for future atomic claims. A scheduler must use a stable key per intended delivery, atomically acquire or renew a claim, and verify the claim token when recording an outcome. Keep logged errors sanitized and validate subscription destinations before any outbound network request. M1.2 includes no delivery worker or runtime session/counter integration.

## Run the Flask smoke tests locally

```sh
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m flask --app app run
```

The homepage and health endpoint work without Supabase credentials. M2.1 chat requires the additional [quota migration and setup](AI_SETUP.md).
