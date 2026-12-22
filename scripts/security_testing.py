"""Run development authorization checks from an interactive terminal."""

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
from getpass import GetPassWarning, getpass
from html.parser import HTMLParser
import logging
import re
import sys
from uuid import UUID, uuid4
import warnings

from cryptography.fernet import Fernet
from postgrest.exceptions import APIError
from psycopg.conninfo import conninfo_to_dict
from supabase import create_client
from supabase.lib.client_options import SyncClientOptions
from supabase_auth.errors import AuthApiError

from app import create_app
from app.auth_service import supabase_transport
from app.session_service import PostgresSessionStore, session_hash
from scripts.provision_synthetic_accounts import ACCOUNTS, MARKER


ORIGIN = "http://127.0.0.1"
STUDENTS = ("student01@campus.example", "student02@campus.example")
ADMIN = "admin@campus.example"
PRIVATE = {"server_sessions": "id", "login_attempts": "bucket", "ai_usage_counters": "id"}
UNPUBLISHED = "60000000-0000-4000-8000-000000000002"
SYNTHETIC = "60000000-0000-4000-8000-000000000001"
CAMPUS = "10000000-0000-4000-8000-000000000001"

# These IDs follow the reserved section-specific records in the student seed.
SEED_IDS = {
    "students": 710, "enrollments": 720, "assignments": 730,
    "achievements": 740, "class_schedules": 750, "exams": 760,
}

CASES = {
    "WEB-01": ("Guest routes and registration surface", "Public 200, private 303 to login, registration absent"),
    "WEB-02": ("Student dashboard authorization", "Both students 303 then 200, admin route 403"),
    "WEB-03": ("Admin dashboard authorization", "Admin 303 then 200, student route 403"),
    "WEB-04": ("CSRF and logout method", "Invalid CSRF 400, GET logout 405, valid forms accepted"),
    "WEB-05": ("Logout and replay", "Logout 303, cookie cleared, copied cookie redirects to login"),
    "WEB-06": ("Development cookie attributes", "Opaque session, HttpOnly, Lax, host-only, path /, loopback mode"),
    "WEB-07": ("Live throttle threshold and persistence", "429 after threshold, persists across workers/restart"),
    "WEB-08": ("Demo entry, route boundaries and exit", "Demo renders, private routes denied, guest view restored"),
    "API-01": ("Direct API identities and positive controls", "Three distinct marked accounts, active expected roles"),
    "API-02": ("Guest Data API access", "Seeded campus visible; exact private targets denied"),
    "API-03": ("Cross-student academic isolation", "Both owners and admin see seeded rows; other student gets zero"),
    "API-04": ("Effective profile role write privileges", "API roles lack INSERT and UPDATE on profiles.role"),
    "API-05": ("Direct role/status mutation and deactivation", "Write denied to student; disabled account loses private access"),
    "API-06": ("Unauthorized academic writes and admin CRUD", "Student grade writes denied; admin CRUD succeeds on fixture"),
    "API-07": ("Student conversation/message isolation", "Flask writes an owned turn; direct inserts and cross-owner access denied"),
    "API-08": ("Admin access to student conversations/messages", "Admin gets zero rows for both students"),
    "API-09": ("Seeded knowledge visibility", "Admin sees both seeds; guest and students see neither"),
    "API-10": ("Public and unpublished knowledge controls", "Published control visible; draft hidden from guest and students"),
    "API-11": ("Private infrastructure Data API restrictions", "Schema unavailable or explicit permission denial for all actors"),
    "DB-01": ("Private infrastructure RLS and grants", "Tables have RLS; API roles and session login lack data privileges"),
    "END-01": ("Flask test session cleanup", "All captured Flask sessions revoked"),
    "END-02": ("Direct Auth session cleanup", "SDK local-scope sign-out completes for each established session"),
    "END-03": ("Disposable fixture cleanup", "Run-scoped rows removed and no longer owner-visible"),
}


class CheckFailed(Exception):
    """Only fixed, non-sensitive diagnostic text is supplied to this exception."""


def ensure(condition, reason):
    if not condition:
        raise CheckFailed(reason)


def diagnostic(error):
    if isinstance(error, CheckFailed):
        return str(error)
    if isinstance(error, AuthApiError) and type(error.status) is int:
        return f"Supabase Auth HTTP {error.status}"
    # Do not stringify SDK, psycopg, Flask or HTTPX exceptions.
    return "Unexpected operation failure (details suppressed)"


class Report:
    def __init__(self):
        self.results = {}

    def run(self, test_id, operation):
        try:
            self.results[test_id] = ("PASS", operation())
            return True
        except Exception as error:
            self.results[test_id] = ("FAIL", diagnostic(error))
            return False

    def skip(self, test_id, reason):
        self.results[test_id] = ("SKIPPED", reason)

    def finish(self):
        print("| ID | Objective | Expected result | Actual result | Status |")
        print("| --- | --- | --- | --- | --- |")
        for test_id, (objective, expected) in CASES.items():
            status, actual = self.results.get(test_id, ("SKIPPED", "Run stopped before this check"))
            print(f"| {test_id} | {objective} | {expected} | {actual} | {status} |")
        return int(any(status == "FAIL" for status, _ in self.results.values()))


@dataclass
class ApiResult:
    status: int
    rows: list
    code: str | None = None

    @property
    def summary(self):
        if self.code in {"42501", "PGRST106"}:
            return f"HTTP {self.status} ({self.code})"
        if 200 <= self.status < 300:
            return f"HTTP {self.status}, {len(self.rows)} row(s)"
        return f"unexpected HTTP {self.status}"


class ScopedApi:
    def __init__(self, app, resources):
        self.status = None
        self.signed_in = False
        self.uid = None
        transport = resources.enter_context(supabase_transport())
        transport.event_hooks["response"].append(self.capture_status)
        self.client = create_client(
            app.config["SUPABASE_URL"], app.config["SUPABASE_PUBLISHABLE_KEY"],
            options=SyncClientOptions(httpx_client=transport, auto_refresh_token=False,
                                      persist_session=False, postgrest_client_retry=False),
        )

    def capture_status(self, response):
        self.status = response.status_code

    def authenticate(self, email, password):
        session = self.client.auth.sign_in_with_password({"email": email, "password": password}).session
        ensure(session is not None, "Auth returned no session")
        self.signed_in = True
        self.client.postgrest.auth(session.access_token)
        verified = self.client.auth.get_user(session.access_token).user
        ensure(verified.email == email and verified.app_metadata.get(MARKER) == email,
               "Auth identity is missing the expected synthetic account marker")
        self.uid = str(UUID(str(verified.id)))
        row = one(self.read("profiles", {"id": self.uid}, "id,role,is_active"), "own active profile")
        ensure(row == {"id": self.uid, "role": ACCOUNTS[email][1], "is_active": True},
               "Synthetic profile role or status mismatch")

    def execute(self, query, filters):
        for column, value in filters.items():
            query = query.eq(column, value)
        self.status = None
        try:
            rows = query.execute().data
        except APIError as error:
            return ApiResult(self.status or 0, [], error.code)
        return ApiResult(self.status or 0, rows)

    def read(self, table, filters, columns="id", schema="public"):
        query = self.client.schema(schema).table(table).select(columns).limit(2)
        return self.execute(query, filters)


def one(result, label):
    ensure(result.code is None and 200 <= result.status < 300 and len(result.rows) == 1,
           f"{label} expected one accessible row, got {result.summary}")
    return result.rows[0]


def empty(result, label):
    ensure(result.code is None and result.status == 200 and result.rows == [],
           f"{label} expected an RLS-filtered empty read, got {result.summary}")


def denied(result, label, *, zero_rows=False, hidden_schema=False):
    permission_error = result.status in {401, 403} and result.code == "42501"
    schema_unavailable = hidden_schema and result.status == 406 and result.code == "PGRST106"
    if permission_error or schema_unavailable:
        return result.summary
    if zero_rows and result.code is None and result.status == 200 and result.rows == []:
        return "HTTP 200, zero affected rows"
    raise CheckFailed(f"{label} expected a permission denial, got {result.summary}")


def seeded_id(table, index):
    return f"{SEED_IDS[table]}00000-0000-4000-8000-{index:012d}"


def enrollment_filters(index):
    return {"id": seeded_id("enrollments", index), "student_id": seeded_id("students", index)}


def check_academics(apis):
    admin = apis[ADMIN]
    for index, (owner, other) in enumerate((STUDENTS, STUDENTS[::-1]), start=1):
        owner_api = apis[owner]
        enrollment_id = seeded_id("enrollments", index)
        targets = [
            ("profiles", {"id": owner_api.uid}),
            ("students", {"id": seeded_id("students", index), "user_id": owner_api.uid}),
            ("enrollments", enrollment_filters(index)),
            ("grades", {"enrollment_id": enrollment_id, "assessment_type": "exam",
                        "assessment_name": "Synthetic assessment"}),
            ("student_assignments", {"assignment_id": seeded_id("assignments", index),
                                     "student_id": seeded_id("students", index)}),
        ] + [(table, {"id": seeded_id(table, index)})
             for table in ("assignments", "achievements", "class_schedules", "exams")]
        for table, filters in targets:
            admin_row = one(admin.read(table, filters), f"admin seed control for {table}")
            owner_row = one(owner_api.read(table, filters), f"owner seed control for {table}")
            ensure(owner_row == admin_row, f"Seed control mismatch for {table}")
            empty(apis[other].read(table, {"id": owner_row["id"]}), f"other student reading {table}")
    return "Owner and admin saw all 18 targets; cross-student reads returned HTTP 200 with zero rows"


def check_guest(guest, apis):
    one(guest.read("campuses", {"id": CAMPUS}), "public campus control")
    results = []
    for table, filters in (
        ("profiles", {"id": apis[STUDENTS[0]].uid}),
        ("students", {"id": seeded_id("students", 1), "user_id": apis[STUDENTS[0]].uid}),
        ("grades", {"enrollment_id": seeded_id("enrollments", 1), "assessment_type": "exam",
                    "assessment_name": "Synthetic assessment"}),
    ):
        row = one(apis[STUDENTS[0]].read(table, filters), f"guest target control for {table}")
        results.append(denied(guest.read(table, {"id": row["id"]}), table))
    return "Public campus HTTP 200; private access denied with " + ", ".join(sorted(set(results)))


def check_private_api(apis):
    results = [
        denied(api.read(table, {}, column, schema="campus_private"), table, hidden_schema=True)
        for api in apis for table, column in PRIVATE.items()
    ]
    return f"All {len(results)} requests denied with " + ", ".join(sorted(set(results)))


def check_role_acl(app):
    with app.app_context(), PostgresSessionStore().transaction("security.profile_acl") as connection:
        rows = connection.execute("""
            select has_column_privilege(actor, 'public.profiles', 'role', 'INSERT'),
                   has_column_privilege(actor, 'public.profiles', 'role', 'UPDATE')
            from (values ('anon'::name), ('authenticated'::name)) as roles(actor)
        """).fetchall()
    ensure(rows == [(False, False)] * 2, "An API database role can write profiles.role")
    return "PostgreSQL denies column INSERT and UPDATE privileges to anon and authenticated"


def check_private_acl(app):
    with app.app_context(), PostgresSessionStore().transaction("security.private_acl") as connection:
        rows = connection.execute("""
            select c.relrowsecurity,
                   has_any_column_privilege(actor, c.oid, 'SELECT, INSERT, UPDATE, REFERENCES'),
                   has_table_privilege(actor, c.oid, 'DELETE, TRUNCATE, TRIGGER, MAINTAIN')
            from (values ('anon'::name), ('authenticated'::name),
                         ('service_role'::name), ('campus_session_app'::name)) as roles(actor)
            cross join (values ('campus_private.server_sessions'),
                               ('campus_private.login_attempts'),
                               ('campus_private.ai_usage_counters')) as tables(target)
            join pg_catalog.pg_class c on c.oid = target::regclass
        """).fetchall()
    ensure(rows == [(True, False, False)] * 12, "Unexpected private table RLS or effective data privileges")
    return "RLS enabled on all three tables; no direct data privileges for the four roles"


def check_seed_knowledge(guest, apis):
    for record_id, published in ((UNPUBLISHED, False), (SYNTHETIC, True)):
        row = one(apis[ADMIN].read("knowledge_base", {"id": record_id}, "id,is_published,is_synthetic"),
                  "admin knowledge seed control")
        ensure(row["is_published"] is published and row["is_synthetic"] is True,
               "Knowledge seed flags did not match the expected fixture")
        for api in (guest, *(apis[email] for email in STUDENTS)):
            empty(api.read("knowledge_base", {"id": record_id}), "restricted knowledge")
    return "Admin saw both seeds; guest and both students received HTTP 200 with zero rows"


class Fixtures:
    def __init__(self):
        self.marker = f"M1.4 security check {uuid4()}"
        self.pending = []
        self.prepare_delete = {}

    def register(self, api, table, filters):
        empty(api.read(table, filters), f"pre-insert fixture collision check for {table}")
        self.pending.append((api, table, filters))

    def create(self, api, table, values, filters, *, prepare_delete=None):
        self.register(api, table, filters)
        if prepare_delete is not None:
            self.prepare_delete[(table, filters["id"])] = prepare_delete
        row = one(api.execute(api.client.table(table).insert(values), {}), f"create {table} fixture")
        # Capture the server-generated conversation ID for an independent cascade check.
        if table == "conversations":
            self.pending[-1] = (api, table, {**filters, "id": row["id"]})
        return row

    def cleanup(self):
        failures = []
        for api, table, filters in reversed(self.pending):
            try:
                prepare = self.prepare_delete.get((table, filters.get("id")))
                if prepare:
                    prepare()
                result = api.execute(api.client.table(table).delete(), filters)
                ensure(result.code is None and result.status == 200, f"cleanup {table}: {result.summary}")
                empty(api.read(table, filters), f"cleanup verification for {table}")
                if table == "conversations" and "id" in filters:
                    empty(api.read("messages", {"conversation_id": filters["id"]}), "message cascade")
            except Exception:
                failures.append(table)
        ensure(not failures, "Cleanup could not be verified for " + ", ".join(failures))
        return f"Deletion and absence checked for {len(self.pending)} fixture selectors"


def check_grade(fixtures, apis):
    admin = apis[ADMIN]
    student = apis[STUDENTS[0]]
    one(admin.read("students", {"id": seeded_id("students", 1), "user_id": student.uid, "nim": "DEMO-NIM-A"}),
        "synthetic enrollment owner")
    enrollment = one(student.read("enrollments", enrollment_filters(1)), "synthetic enrollment")
    ensure(enrollment == one(admin.read("enrollments", enrollment_filters(1)), "admin enrollment control"),
           "Academic control enrollment mismatch")
    grade = {
        "id": str(uuid4()), "enrollment_id": enrollment["id"], "assessment_type": "M1.4",
        "assessment_name": fixtures.marker, "score": 42,
    }
    target = {"id": grade["id"], "assessment_name": fixtures.marker}
    # Try INSERT on the same absent fixture that the admin will use as the positive control.
    fixtures.register(admin, "grades", target)
    result = student.execute(student.client.table("grades").insert(grade), {})
    insert_denial = denied(result, "student grade insert")
    first = one(admin.execute(admin.client.table("grades").insert(grade), {}), "admin grade insert")
    ensure(first["id"] == grade["id"], "Admin inserted an unexpected grade")
    one(student.read("grades", target), "student can see the grade targeted by write checks")
    update = student.execute(student.client.table("grades").update({"score": 0}), target)
    update_denial = denied(update, "student grade update", zero_rows=True)
    delete = student.execute(student.client.table("grades").delete(), target)
    delete_denial = denied(delete, "student grade delete", zero_rows=True)
    unchanged = one(admin.read("grades", target, "score"), "admin grade read after student writes")
    ensure(unchanged["score"] == 42, "Student changed the fixture grade")
    updated = one(admin.execute(admin.client.table("grades").update({"score": 43}), target),
                  "admin grade update")
    ensure(updated["score"] == 43, "Admin grade update did not return the expected score")
    owner_grade = one(student.read("grades", target, "score"), "owner sees updated grade")
    ensure(owner_grade == {"score": 43}, "The owning student did not see the updated grade")
    empty(apis[STUDENTS[1]].read("grades", target), "other student cannot see the updated grade")
    removed = one(admin.execute(admin.client.table("grades").delete(), target), "admin grade delete")
    ensure(removed["id"] == grade["id"], "Admin deleted an unexpected grade")
    return (f"Admin CRUD succeeded; student insert {insert_denial}; update {update_denial}; "
            f"delete {delete_denial}; updated grade visible only to its student owner")


def create_chats(fixtures, apis, browsers, chats):
    for index, email in enumerate(STUDENTS, start=1):
        owner = apis[email]
        title = f"{fixtures.marker} student {index}"
        conversation = fixtures.create(owner, "conversations", {"title": title},
                                       {"title": title, "user_id": owner.uid})
        for role in ("user", "assistant"):
            payload = {"conversation_id": conversation["id"], "role": role, "content": fixtures.marker,
                       "metadata": {"tool": "synthetic test marker"}}
            denied(owner.execute(owner.client.table("messages").insert(payload, returning="minimal"), {}),
                   f"direct owner {role} insert")
        empty(owner.read("messages", {"conversation_id": conversation["id"]}), "no direct inserts persisted")
        browsers.save_academic_marker(email, conversation["id"])
        one(owner.read("conversations", {"id": conversation["id"]}), "owner conversation")
        message = one(owner.read("messages", {"conversation_id": conversation["id"], "role": "assistant"},
                                 "id,kind,content"), "server-written assistant marker")
        ensure(message["kind"] == "academic" and message["content"] == "Use My academic records for a fresh lookup.",
               "Server-written assistant marker has unexpected content")
        one(owner.read("messages", {"conversation_id": conversation["id"], "role": "user"}), "server-written user marker")
        chats[email] = (conversation["id"], message["id"])


def check_chats(apis, chats, *, as_admin=False):
    write_denials = []
    for owner, other in (STUDENTS, STUDENTS[::-1]):
        api = apis[ADMIN if as_admin else other]
        conversation_id, message_id = chats[owner]
        target = {"id": conversation_id}
        owner_api = apis[owner]
        conversation = one(owner_api.read("conversations", target, "title"), "owner conversation control")
        one(owner_api.read("messages", {"id": message_id}), "owner message control")
        empty(api.read("conversations", target), "foreign conversation")
        empty(api.read("messages", {"id": message_id}), "foreign message")
        if not as_admin:
            payload = {"conversation_id": conversation_id, "role": "user", "content": "M1.4 cross-owner check"}
            result = api.execute(api.client.table("messages").insert(payload, returning="minimal"), {})
            write_denials.append(denied(result, "foreign message append"))
            # A same-value update still returns a row if authorized and preserves the recovery marker.
            update = api.execute(api.client.table("conversations").update(conversation), target)
            write_denials.append(denied(update, "foreign conversation update", zero_rows=True))
            delete = api.execute(api.client.table("conversations").delete(), target)
            write_denials.append(denied(delete, "foreign conversation delete", zero_rows=True))
            one(owner_api.read("conversations", target), "owner read after foreign writes")
            one(owner_api.read("messages", {"id": message_id}), "owner message after foreign writes")
    outcome = "Both foreign conversations and messages returned HTTP 200 with zero rows"
    if write_denials:
        outcome += "; writes denied with " + ", ".join(sorted(set(write_denials)))
    return outcome


def check_knowledge_controls(fixtures, guest, apis, browsers):
    admin = apis[ADMIN]
    with browsers.app.app_context(), PostgresSessionStore().transaction("security.publication_acl") as conn:
        grants = conn.execute("""
            select to_regprocedure(
                'campus_private.set_knowledge_publication(text,uuid,uuid,timestamptz,boolean)'
            ) is not null,
            has_column_privilege('authenticated', 'public.knowledge_base', 'is_published', 'INSERT'),
            has_column_privilege('authenticated', 'public.knowledge_base', 'is_published', 'UPDATE')
        """).fetchone()
    ensure(grants == (True, False, False), "Reviewed publication migration and grants are required")
    for published in (False, True):
        record_id = str(uuid4())
        values = {
            "id": record_id, "title": fixtures.marker, "category": "security-test",
            "content": "Temporary authorization check. This record contains no campus information.",
            "source_name": "Local M1.4 security test", "language": "en",
            "source_url": "https://fixture.example/authorization-check",
            "is_synthetic": False,
        }
        filters = {"id": record_id, "title": fixtures.marker}
        fixtures.create(admin, "knowledge_base", values, filters, prepare_delete=(
            lambda target=filters: unpublish_control(admin, browsers, target)
        ))
        if published:
            browsers.change_publication(record_id, "publish")
        target = {"id": record_id}
        row = one(admin.read("knowledge_base", target, "is_published,is_synthetic"), "knowledge control")
        ensure(row == {"is_published": published, "is_synthetic": False}, "Knowledge control flags mismatch")
        for api in (guest, *(apis[email] for email in STUDENTS)):
            result = api.read("knowledge_base", target)
            if published:
                one(result, "published knowledge control")
            else:
                empty(result, "unpublished non-synthetic control")
    return "Both controls verified by admin; guest and students saw only the published control"


def unpublish_control(admin, browsers, target):
    result = admin.read("knowledge_base", target, "is_published")
    ensure(result.code is None and result.status == 200 and len(result.rows) <= 1,
           "Could not verify publication state before fixture cleanup")
    if result.rows and result.rows[0]["is_published"] is True:
        browsers.change_publication(target["id"], "unpublish")


class _FormTokenParser(HTMLParser):
    def __init__(self, field):
        super().__init__()
        self.field = field
        self.values = set()

    def handle_starttag(self, tag, attrs):
        if tag != "input" or ("name", self.field) not in attrs:
            return
        names = {value for name, value in attrs if name == "name"}
        values = {value for name, value in attrs if name == "value"}
        if names != {self.field} or not values:
            self.values.add(None)
        self.values.update(values)


def _form_token(response, field, label):
    parser = _FormTokenParser(field)
    parser.feed(response.get_data(as_text=True))
    parser.close()
    # A page with multiple forms can repeat the same token.
    value = next(iter(parser.values)) if len(parser.values) == 1 else None
    ensure(value and value.strip() and value.isascii(),
           f"Expected a valid {label} in HTTP {response.status_code}")
    return value


def csrf(response):
    return _form_token(response, "csrf_token", "CSRF form field")


def expect_http(response, status, label, location=None):
    ensure(response.status_code == status, f"{label} expected HTTP {status}, got {response.status_code}")
    if location is not None:
        ensure(response.location == location, f"{label} returned an unexpected redirect")


def guest_routes(app):
    client = app.test_client()
    for path in ("/", "/health", "/login"):
        expect_http(client.get(path, base_url=ORIGIN), 200, path)
    for path in ("/student", "/admin"):
        expect_http(client.get(path, base_url=ORIGIN), 303, path, "/login")
    for path in ("/register", "/signup"):
        expect_http(client.get(path, base_url=ORIGIN), 404, path)
    return "Public routes HTTP 200, protected routes HTTP 303 to /login, registration routes HTTP 404"


def guest_csrf(app):
    client = app.test_client()
    token = csrf(client.get("/login", base_url=ORIGIN))
    expect_http(client.post("/login", base_url=ORIGIN), 400, "missing login CSRF")
    expect_http(app.test_client().post("/login", base_url=ORIGIN, data={"csrf_token": token}),
                400, "foreign login CSRF")
    return "Guest CSRF checks passed"


def demo_routes(app):
    client = app.test_client()
    page = client.get("/", base_url=ORIGIN)
    expect_http(client.post("/demo/start", base_url=ORIGIN, data={"csrf_token": csrf(page)}),
                303, "enter demo", "/")
    page = client.get("/", base_url=ORIGIN)
    ensure(b'id="demo-label">Demo Mode' in page.data, "Demo label did not render")
    for path in ("/student", "/admin"):
        expect_http(client.get(path, base_url=ORIGIN), 303, "demo protected route", "/login")
    expect_http(client.get("/api/conversations", base_url=ORIGIN), 401, "demo history")
    expect_http(client.post("/demo/exit", base_url=ORIGIN, data={"csrf_token": csrf(page)}),
                303, "exit demo", "/")
    ensure(client.get_cookie(app.config["DEMO_COOKIE_NAME"], domain="127.0.0.1") is None,
           "Exit left a demo cookie in the browser")
    page = client.get("/", base_url=ORIGIN)
    ensure(b"Try Interactive Demo" in page.data and b'id="demo-label"' not in page.data,
           "Exit did not return the guest view")
    return "Demo label rendered, protected routes denied and exit restored the guest view"


class BrowserSessions:
    def __init__(self, app):
        self.app = app
        self.clients = {}
        self.tokens = {}

    def login(self, email, password):
        client = self.app.test_client()
        self.clients[email] = client
        page = client.get("/login", base_url=ORIGIN)
        expect_http(page, 200, "login form")
        role = ACCOUNTS[email][1]
        response = client.post("/login", base_url=ORIGIN, data={
            "email": email, "password": password, "csrf_token": csrf(page),
            "role": "admin" if role == "student" else "student",
        })
        cookie = self.cookie(client)
        if cookie:
            self.tokens[email] = cookie.value
        expect_http(response, 303, "valid login", f"/{role}")
        ensure(cookie is not None, "Successful login did not issue a session cookie")
        expect_http(client.get(f"/{role}", base_url=ORIGIN), 200, "own dashboard")
        other = "admin" if role == "student" else "student"
        expect_http(client.get(f"/{other}?role={other}", base_url=ORIGIN), 403, "other dashboard")

    def cookie(self, client):
        return client.get_cookie(self.app.config["SESSION_COOKIE_NAME"], domain="127.0.0.1")

    def change_publication(self, identifier, action):
        client = self.clients[ADMIN]
        path = f"/admin/knowledge_base/{identifier}/confirm/{action}"
        page = client.get(path, base_url=ORIGIN)
        expect_http(page, 200, "knowledge review")
        response = client.post(path, base_url=ORIGIN, data={
            "ticket": _form_token(page, "ticket", "confirmation ticket"),
            "confirm": "yes", "csrf_token": csrf(page),
        })
        expect_http(response, 303, "reviewed knowledge transition")

    def csrf_checks(self):
        client = self.clients[STUDENTS[0]]
        expect_http(client.get("/logout", base_url=ORIGIN), 405, "GET logout")
        expect_http(client.post("/logout", base_url=ORIGIN), 400, "missing logout CSRF")
        expect_http(client.post("/logout", base_url=ORIGIN, data={"csrf_token": "wrong"}),
                    400, "mismatched logout CSRF")
        expect_http(client.get("/student", base_url=ORIGIN), 200, "session after rejected logout")
        return "Invalid login and logout forms returned HTTP 400; GET logout returned HTTP 405; session persisted"

    def save_academic_marker(self, email, conversation_id):
        client = self.clients[email]
        headers = {"X-CSRF-Token": csrf(client.get("/student", base_url=ORIGIN))}
        path = f"/api/conversations/{conversation_id}/messages"
        payload = {"request_id": str(uuid4()), "academic": {"tool": "get_my_profile", "arguments": {}}}
        forged = client.post(path, base_url=ORIGIN, headers=headers, json=payload | {
            "role": "assistant", "metadata": {"tool": "synthetic test marker"},
        })
        expect_http(forged, 400, "client-selected role or metadata")
        result = client.post(path, base_url=ORIGIN, headers=headers, json=payload)
        expect_http(result, 200, "authorized academic lookup through Flask")
        ensure(isinstance(result.json, dict) and set(result.json) == {"academic"}, "Unexpected academic response")

    def cookies(self):
        client = self.clients[STUDENTS[0]]
        session = self.cookie(client)
        expect_http(client.get("/student", base_url=ORIGIN), 200, "cookie check dashboard")
        csrf_cookie = client.get_cookie(self.app.config["CSRF_COOKIE_NAME"], domain="127.0.0.1")
        ensure(session and session_hash(session.value), "Session cookie shape is unexpected")
        for cookie, name in ((session, "campus_dev_session"), (csrf_cookie, "campus_dev_csrf")):
            ensure(cookie and cookie.key == name and cookie.http_only and cookie.same_site == "Lax"
                   and cookie.origin_only and cookie.path == "/" and not cookie.secure,
                   "Development cookie attributes differ from expectations")
        expect_http(self.app.test_client().get("/login", base_url=ORIGIN,
                    environ_overrides={"REMOTE_ADDR": "192.0.2.20"}), 403, "non-loopback sign-in")
        return "Development session and CSRF cookie attributes matched; non-loopback request returned HTTP 403"

    def logout_and_replay(self):
        email = STUDENTS[0]
        client = self.clients[email]
        role = ACCOUNTS[email][1]
        page = client.get(f"/{role}", base_url=ORIGIN)
        expect_http(page, 200, "pre-logout dashboard")
        replay = self.app.test_client()
        replay.set_cookie(self.app.config["SESSION_COOKIE_NAME"], self.tokens[email], domain="127.0.0.1")
        expect_http(replay.get(f"/{role}", base_url=ORIGIN), 200, "pre-logout replay control")
        response = client.post("/logout", base_url=ORIGIN, data={"csrf_token": csrf(page)})
        expect_http(response, 303, "valid logout", "/")
        ensure(self.cookie(client) is None, "Logout left the session cookie in the browser")
        expect_http(replay.get(f"/{role}", base_url=ORIGIN), 303, "post-logout replay", "/login")
        del self.tokens[email]
        return "Valid logout returned HTTP 303 and cleared the cookie; copied cookie went from HTTP 200 to HTTP 303"

    def cleanup(self):
        failures = 0
        with self.app.app_context():
            for token in self.tokens.values():
                try:
                    self.app.extensions["campus_sessions"].revoke(token)
                except Exception:
                    failures += 1
        ensure(failures == 0, f"Could not verify revocation of {failures} Flask test session(s)")
        return f"Session-store revocation completed for {len(self.tokens)} remaining test session(s)"


def cleanup_direct(clients):
    count = failures = 0
    for api in clients:
        if api.signed_in:
            count += 1
            try:
                api.client.auth.sign_out({"scope": "local"})
            except Exception:
                failures += 1
    ensure(not failures, f"Local-scope Auth sign-out failed for {failures} session(s)")
    return f"Local-scope Auth sign-out completed for {count} established direct session(s)"


def run_live(app, passwords, fixtures, report):
    browsers = BrowserSessions(app)
    clients = []
    apis = {}
    web_ok = {}
    with ExitStack() as resources:
        try:
            report.run("WEB-01", lambda: guest_routes(app))
            report.run("WEB-08", lambda: demo_routes(app))
            guest_csrf_ok = report.run("WEB-04", lambda: guest_csrf(app))
            guest = ScopedApi(app, resources)
            failures = []
            for email in ACCOUNTS:
                api = ScopedApi(app, resources)
                clients.append(api)
                try:
                    api.authenticate(email, passwords[email])
                    ensure(all(api.uid != prior.uid for prior in apis.values()), "Duplicate Auth identity")
                    apis[email] = api
                except Exception as error:
                    failures.append(f"{email}: {diagnostic(error)}")
            report.results["API-01"] = (
                ("FAIL", ", ".join(failures)) if failures else
                ("PASS", "Three distinct marked Auth users with active profiles and expected roles")
            )

            for test_id, emails in (("WEB-02", STUDENTS), ("WEB-03", (ADMIN,))):
                issues = []
                for email in emails:
                    if email not in apis:
                        issues.append(f"{email}: direct Auth identity could not be verified")
                        continue
                    try:
                        browsers.login(email, passwords[email])
                        web_ok[email] = True
                    except Exception as error:
                        issues.append(f"{email}: {diagnostic(error)}")
                count = sum(email in web_ok for email in emails)
                actual = f"{count} account(s) completed login and dashboard checks"
                if issues:
                    status = "FAIL" if any(email in apis and email not in web_ok for email in emails) else "SKIPPED"
                    report.results[test_id] = (status, actual + "; " + ", ".join(issues))
                else:
                    report.results[test_id] = ("PASS", actual + "; observed HTTP 303, 200 and 403")
            if web_ok.get(STUDENTS[0]):
                if guest_csrf_ok:
                    report.run("WEB-04", browsers.csrf_checks)
                report.run("WEB-06", browsers.cookies)
            else:
                if guest_csrf_ok:
                    report.skip("WEB-04", "Guest CSRF passed; authenticated logout CSRF could not run")
                for test_id in ("WEB-05", "WEB-06"):
                    report.skip(test_id, "Student Flask session was not established")

            report.skip("WEB-07", "No live threshold traffic; local throttle test and SQL review only")
            report.run("API-04", lambda: check_role_acl(app))
            report.skip("API-05", "No disposable remote account; existing profile roles and status are protected")
            report.run("DB-01", lambda: check_private_acl(app))

            live_cases = {
                "API-02": lambda: check_guest(guest, apis),
                "API-03": lambda: check_academics(apis),
                "API-09": lambda: check_seed_knowledge(guest, apis),
                "API-11": lambda: check_private_api([guest, *apis.values()]),
            }
            if failures:
                for test_id in (*live_cases, "API-06", "API-07", "API-08", "API-10"):
                    report.skip(test_id, "All three verified synthetic identities are required")
            else:
                for test_id, operation in live_cases.items():
                    report.run(test_id, operation)
                if fixtures is None:
                    for test_id in ("API-06", "API-07", "API-08", "API-10"):
                        report.skip(test_id, "Disposable fixture writes were not approved")
                else:
                    report.run("API-06", lambda: check_grade(fixtures, apis))
                    chats = {}
                    if all(web_ok.get(email) for email in STUDENTS):
                        report.run("API-07", lambda: prepare_and_check_chats(fixtures, apis, browsers, chats))
                    else:
                        report.skip("API-07", "Both Flask student sessions are required for the controlled append")
                    if len(chats) == len(STUDENTS):
                        report.run("API-08", lambda: check_chats(apis, chats, as_admin=True))
                    else:
                        report.skip("API-08", "Both owner conversation/message controls are required")
                    if web_ok.get(ADMIN):
                        report.run("API-10", lambda: check_knowledge_controls(fixtures, guest, apis, browsers))
                    else:
                        report.skip("API-10", "A verified Flask administrator session is required")
            if web_ok.get(STUDENTS[0]):
                report.run("WEB-05", browsers.logout_and_replay)
        finally:
            if fixtures and fixtures.pending:
                report.run("END-03", fixtures.cleanup)
            else:
                report.skip("END-03", "No fixture writes were attempted")
            if browsers.tokens or web_ok:
                report.run("END-01", browsers.cleanup)
            else:
                report.skip("END-01", "No Flask test session token was captured")
            if any(api.signed_in for api in clients):
                report.run("END-02", lambda: cleanup_direct(clients))
            else:
                report.skip("END-02", "No direct Auth session was established")


def prepare_and_check_chats(fixtures, apis, browsers, chats):
    create_chats(fixtures, apis, browsers, chats)
    return check_chats(apis, chats)


def live_project(app):
    config = app.config
    ensure(config["CAMPUS_DEVELOPMENT"] and not config["DEBUG"], "Set CAMPUS_ENV=development and disable debug")
    ensure(isinstance(config["SECRET_KEY"], str) and len(config["SECRET_KEY"]) >= 32,
           "A development Flask signing secret is required")
    ensure((config["SUPABASE_PUBLISHABLE_KEY"] or "").startswith("sb_publishable_"),
           "Configure the Supabase publishable key")
    match = re.fullmatch(r"https://([a-z0-9]+)\.supabase\.co/?", config["SUPABASE_URL"] or "")
    ensure(match, "Configure the hosted development Supabase HTTPS project origin")
    project = match[1]
    url = config["SESSION_DATABASE_URL"] or ""
    ensure(url.startswith(("postgresql://", "postgres://")), "The dedicated session database URI is required")
    dsn = conninfo_to_dict(url)
    host, user = dsn.get("host", ""), dsn.get("user")
    direct = host == f"db.{project}.supabase.co" and user == "campus_session_app"
    pooler = host.endswith(".pooler.supabase.com") and user == f"campus_session_app.{project}"
    ensure(not (set(dsn) - {"user", "password", "host", "port", "dbname"})
           and (direct or pooler) and dsn.get("port") == "5432" and dsn.get("dbname") == "postgres"
           and dsn.get("password") and config["SESSION_DATABASE_SSLROOTCERT"],
           "Configure the same project's dedicated session database connection and CA")
    Fernet(config["SESSION_ENCRYPTION_KEY"] or "")
    return project


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", action="store_true",
                        help="offer a separate confirmation for disposable grade, chat and knowledge writes")
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    report = Report()
    fixtures = None
    try:
        ensure(sys.stdin.isatty(), "An interactive terminal is required")
        app = create_app()
        project = live_project(app)
        print(f"Development project {project}. The run creates and revokes test sessions and uses login counters.",
              file=sys.stderr)
        if input(f"Type TEST {project} to confirm live execution: ") != f"TEST {project}":
            print("Live confirmation declined.", file=sys.stderr)
            report.finish()
            return 2
        if args.fixtures:
            print("Fixture checks write disposable grades, conversations, messages and knowledge rows. "
                  "One temporary control is public in the development Data API.", file=sys.stderr)
            if input("Type WRITE FIXTURES to confirm those changes: ") == "WRITE FIXTURES":
                fixtures = Fixtures()

        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            passwords = {email: getpass(f"Password for {email}: ") for email in ACCOUNTS}
        ensure(all(passwords.values()), "Three non-empty synthetic passwords are required")
        if fixtures:
            print(f"Fixture recovery marker: {fixtures.marker}", flush=True)
        run_live(app, passwords, fixtures, report)
    except (Exception, KeyboardInterrupt) as error:
        print(f"Run interrupted: {diagnostic(error)}", file=sys.stderr)
        report.finish()
        return 2
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
