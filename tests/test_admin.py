from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace
from time import time
from uuid import UUID, uuid4

import httpx
import pytest

from app.admin_resources import RESOURCES
from app.ai_knowledge import PublicKnowledge
from app.auth_service import SupabaseAuth
from app.session_service import session_hash
from test_auth import ADMIN_ID, HOST, STUDENT_ID, csrf, session_cookie, setup, sign_in


def uid(number):
    return str(UUID(int=number))


NORTH, SOUTH, FACTUAL = (uid(n) for n in range(1, 4))
PROGRAM, OTHER_PROGRAM = uid(4), uid(5)
COURSE, OTHER_COURSE = uid(6), uid(7)
STUDENT, TERM, ENROLLMENT = uid(8), uid(9), uid(10)
BUILDING, ROOM, OTHER_ROOM = uid(11), uid(12), uid(13)
ASSIGNMENT, SYNTHETIC_ARTICLE, GRADE = uid(14), uid(15), uid(16)
STAMP = "2099-01-01T00:00:00+00:00"
PROFILE_B = uid(17)
SCOPE = {str(ADMIN_ID): "admin", str(STUDENT_ID): "student", PROFILE_B: "student"}


def sample_rows():
    return {
        "campuses": {
            NORTH: {"code": "DEMO-N", "name": "Synthetic North Campus", "address": "Synthetic address"},
            SOUTH: {"code": "DEMO-S", "name": "Synthetic South Campus", "address": "Synthetic address"},
            FACTUAL: {"code": "FIX", "name": "Catalog control", "address": "Test control"},
        },
        "study_programs": {
            PROGRAM: {"code": "DEMO-CS", "name": "Synthetic Computing", "campus_id": NORTH},
            OTHER_PROGRAM: {"code": "DEMO-OTHER", "name": "Synthetic Other", "campus_id": SOUTH},
        },
        "courses": {
            COURSE: {"code": "DEMO-101", "name": "Synthetic Basics", "campus_id": NORTH, "program_id": PROGRAM,
                     "credits": 3},
            OTHER_COURSE: {"code": "DEMO-201", "name": "Synthetic Other", "campus_id": SOUTH,
                           "program_id": OTHER_PROGRAM, "credits": 4},
        },
        "buildings": {BUILDING: {"code": "LAB", "name": "Synthetic Lab", "campus_id": NORTH}},
        "classrooms": {
            ROOM: {"room_code": "L101", "name": "Synthetic Lab 101", "campus_id": NORTH, "building_id": BUILDING,
                   "directions": "Fixture only"},
            OTHER_ROOM: {"room_code": "L201", "name": "Synthetic Lab 201", "campus_id": SOUTH,
                         "building_id": uid(22), "directions": "Fixture only"},
        },
        "students": {
            STUDENT: {"user_id": str(STUDENT_ID), "nim": "DEMO-NIM-A", "program_id": PROGRAM, "campus_id": NORTH,
                      "class_name": "DEMO-A", "enrollment_year": 2099, "semester": 1, "academic_status": "active"},
            uid(40): {"user_id": uid(41), "nim": "OUTSIDE-SIMULATION-CONTROL", "program_id": PROGRAM, "campus_id": NORTH,
                      "class_name": "Control", "enrollment_year": 2099, "semester": 1, "academic_status": "active"},
        },
        "academic_terms": {
            TERM: {"year": 2099, "term": 1, "starts_at": STAMP, "ends_at": "2099-07-01T00:00:00+00:00"},
        },
        "enrollments": {
            ENROLLMENT: {"student_id": STUDENT, "course_id": COURSE, "term_id": TERM, "campus_id": NORTH,
                         "class_name": "DEMO-A", "final_letter": "A", "final_grade_points": 4},
        },
        "assignments": {
            ASSIGNMENT: {"title": "Synthetic assignment", "course_id": COURSE, "term_id": TERM,
                         "class_name": "DEMO-A", "due_at": "2099-04-01T00:00:00+00:00"},
        },
        "grades": {GRADE: {"enrollment_id": ENROLLMENT, "assessment_type": "exam",
                           "assessment_name": "Synthetic control", "score": 92}},
        "knowledge_base": {
            SYNTHETIC_ARTICLE: {"title": "Fixture review topic", "category": "services", "content": "Synthetic excerpt.",
                                "language": "en", "keywords": ["fixture"], "source_name": "Synthetic fixture",
                                "source_url": None, "campus_id": None, "is_synthetic": True, "is_published": True,
                                "updated_at": STAMP},
        },
        "profiles": {
            str(ADMIN_ID): {"full_name": "Synthetic Administrator", "role": "admin", "is_active": True},
            str(STUDENT_ID): {"full_name": "Synthetic Student 01", "role": "student", "is_active": True},
            PROFILE_B: {"full_name": "Synthetic Student 02", "role": "student", "is_active": True},
            uid(41): {"full_name": "Outside simulation account", "role": "student", "is_active": True},
        },
    }


@pytest.fixture
def admin_fixture(setup, monkeypatch):
    app, sessions, _ = setup
    app.extensions["campus_sessions"].auth = SupabaseAuth()
    app.config.update(SUPABASE_URL="https://admin-fixture.supabase.co",
                      SUPABASE_PUBLISHABLE_KEY="sb_publishable_fixture", CHAT_DATABASE_URL="synthetic-history")
    state = SimpleNamespace(
        app=app, data={resource: {} for resource in RESOURCES} | sample_rows(), calls=[], writes=[],
        override=None, article_rows=None, publication_calls=[], deny_publication=False, draft_guard=True,
        marked={str(STUDENT_ID), PROFILE_B},
    )
    state.data["buildings"][uid(22)] = {"code": "LAB", "name": "Synthetic Second Lab", "campus_id": SOUTH}

    def raw(table, record_id):
        return state.data[table].get(record_id, {})

    def embeds(table, row):
        row = deepcopy(row)
        if table in ("buildings", "study_programs"):
            row["campuses"] = raw("campuses", row["campus_id"])
        if table in ("courses", "classrooms"):
            relation = ("study_programs", "program_id") if table == "courses" else ("buildings", "building_id")
            target, key = relation
            row[target] = embeds(target, raw(target, row[key]))
        if table in ("assignments", "enrollments", "class_schedules", "exams"):
            row["courses"] = embeds("courses", raw("courses", row["course_id"]))
            row["academic_terms"] = raw("academic_terms", row["term_id"])
        if table in ("enrollments", "achievements"):
            row["students"] = raw("students", row["student_id"])
        if table in ("grades", "student_assignments"):
            enrollment = raw("enrollments", row.get("enrollment_id"))
            if table == "student_assignments":
                enrollment = next((candidate for candidate in state.data["enrollments"].values()
                                   if all(candidate[key] == row[key] for key in
                                          ("student_id", "course_id", "term_id", "class_name"))), {})
            row["enrollments"] = embeds("enrollments", enrollment) if enrollment else None
        return row

    def matches(row, column, condition):
        value = row
        for key in column.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        op, arg = condition.split(".", 1)
        if op == "eq":
            return str(value).casefold() == arg.casefold()
        if op == "is":
            return value is None
        if op == "in":
            return str(value) in [v.strip('"') for v in arg.strip("()").split(",")]
        assert op == "ilike", condition
        regex = re.escape(arg).replace(r"\*", ".*")
        return isinstance(value, str) and re.fullmatch(regex, value, re.I)

    def handle(request):
        assert request.url.host == "admin-fixture.supabase.co"
        assert request.headers["apikey"] == "sb_publishable_fixture"
        table = request.url.path.rsplit("/", 1)[-1]
        bearer = request.headers.get("authorization")
        if table == "token":
            email = json.loads(request.content)["email"]
            identity = str(ADMIN_ID if email.startswith("admin") else STUDENT_ID)
            user = {"id": identity, "email": email, "aud": "authenticated",
                    "app_metadata": {}, "user_metadata": {}, "created_at": "2026-01-01T00:00:00Z"}
            return httpx.Response(200, json={"access_token": f"access-{identity}", "refresh_token": "fixture-refresh",
                                              "token_type": "bearer", "expires_in": 3600,
                                              "expires_at": int(time()) + 3600, "user": user})
        identity = bearer.removeprefix("Bearer access-") if bearer else None
        if table == "user":
            return httpx.Response(200, json={"id": identity, "aud": "authenticated",
                                              "app_metadata": {}, "user_metadata": {},
                                              "created_at": "2026-01-01T00:00:00Z"})
        params = request.url.params
        if table == "profiles" and params["select"] == "id,full_name,role,is_active":
            return httpx.Response(200, json=[{"id": identity, **raw(table, identity)}])
        if table == "knowledge_base" and not identity and state.article_rows is not None:
            state.calls.append((request.method, table, params, identity))
            return httpx.Response(200, json=state.article_rows)
        assert SCOPE.get(identity) == "admin"
        assert table in RESOURCES or (table == "campus_synthetic_accounts" and request.method == "GET")
        assert params["select"] and params["select"] != "*"
        state.calls.append((request.method, table, params, identity))
        if state.override:
            chosen = state.override(request, table)
            if chosen is not None:
                return chosen
        filters = [(col, predicate) for col, predicate in params.multi_items()
                   if col not in {"select", "limit", "offset", "order", "or"}]
        if table == "campus_synthetic_accounts":
            rows = [{"id": key, "full_name": raw("profiles", key)["full_name"]} for key in state.marked]
        else:
            rows = [dict(embeds(table, row), id=key) for key, row in state.data[table].items()]
        rows = [row for row in rows if all(matches(row, col, predicate) for col, predicate in filters)]
        if request.method == "HEAD":
            assert request.headers["Prefer"] == "count=exact" and params["limit"] == "1"
            return httpx.Response(200, headers={"Content-Range": f"*/{len(rows)}"})
        if request.method == "GET":
            offset = int(params.get("offset", 0))
            return httpx.Response(200, json=rows[offset:offset + int(params.get("limit", 40))])
        body = json.loads(request.content) if request.content else {}
        state.writes.append((request.method, table, params, body))
        if table == "knowledge_base" and request.method in ("POST", "PATCH"):
            assert "is_published" not in body and "updated_at" not in body
            body = body | {"is_published": False, "updated_at": datetime.now(timezone.utc).isoformat()}
        if request.method == "POST":
            key = str(uuid4())
            state.data[table][key] = body
            return httpx.Response(201, json=[{"id": key}])
        for row in rows:
            if request.method == "PATCH":
                state.data[table][row["id"]].update(body)
            elif request.method == "DELETE":
                del state.data[table][row["id"]]
        return httpx.Response(200, json=[{"id": row["id"]} for row in rows])

    class ScopedClient(httpx.Client):
        def __init__(self, **options):
            super().__init__(transport=httpx.MockTransport(handle), **options)

    monkeypatch.setattr(httpx, "Client", ScopedClient)

    @contextmanager
    def publication_connection(dsn, ca, role, *, operation):
        assert role == "campus_session_app" and operation in {"admin.publication", "admin.draft_guard"}

        def execute(statement, args=None):
            if operation == "admin.draft_guard":
                assert "save_knowledge_draft" in statement and args is None
                return SimpleNamespace(fetchone=lambda: (state.draft_guard,))
            assert statement == "select campus_private.set_knowledge_publication(%s, %s, %s, %s, %s)"
            digest, actor, identifier, revision, publish = args
            state.publication_calls.append(args)
            row = state.data["knowledge_base"][str(identifier)]
            if state.deny_publication or digest not in sessions.rows or sessions.rows[digest][0] != actor:
                outcome = "denied"
            elif row["updated_at"] != revision.isoformat() or row["is_published"] is publish:
                outcome = "conflict"
            else:
                row.update(is_published=publish, updated_at=(revision + timedelta(microseconds=1)).isoformat())
                outcome = "changed"
            return SimpleNamespace(fetchone=lambda: (outcome,))

        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr("app.session_service.restricted_transaction", publication_connection)
    return state


def logged(state, role="admin"):
    client = state.app.test_client()
    email = "admin@campus.example" if role == "admin" else "student01@campus.example"
    assert sign_in(client, email=email).status_code == 303
    return client, csrf(client.get("/", base_url=HOST))


def get(client, path):
    return client.get(path, base_url=HOST)


def post(client, path, token, **fields):
    return client.post(path, base_url=HOST, data={"csrf_token": token, **fields})


def review(client, table, key, action, *, expected=200):
    response = get(client, f"/admin/{table}/{key}/confirm/{action}")
    assert response.status_code == expected
    if expected != 200:
        return None
    return re.search(rb'name="ticket" type="hidden" value="([^"]+)"', response.data)[1].decode()


def article(**changes):
    return {"title": "Fixture review topic", "category": "services", "language": "en",
            "content": "Disposable review control without campus claims.", "keywords": "fixture, review, fixture",
            "source_name": "Source review control", "source_url": "https://example.org/reference", "campus_id": "",
            "is_synthetic": "factual", **changes}


def test_overview_requires_active_administrator_and_queries_exact_bounded_counts(admin_fixture):
    state = admin_fixture
    guest = state.app.test_client()
    assert get(guest, "/admin").status_code == 303
    student, student_token = logged(state, "student")
    assert get(student, "/admin").status_code == 403
    assert post(student, "/admin/campuses/new", student_token, name="Synthetic").status_code == 403
    assert get(student, "/admin/students/options/user_id").status_code == 403
    assert not state.calls
    admin, _ = logged(state)
    result = get(admin, "/admin")
    assert result.status_code == 200 and result.headers["Cache-Control"] == "no-store"
    assert b"Administrator dashboard" in result.data and b"Unavailable" not in result.data
    assert len(state.calls) == 10 and all(call[0] == "HEAD" for call in state.calls)
    for label, count in (("Simulation student records", 1), ("Study programs", 2),
                         ("Published factual articles", 0), ("Excluded published synthetic articles", 1)):
        assert re.search(fr"{label}</a></dt>\s+<dd>{count}</dd>".encode(), result.data)
    assert b"OUTSIDE-SIMULATION-CONTROL" not in get(admin, "/admin/students").data
    state.data["profiles"][str(ADMIN_ID)]["is_active"] = False
    assert get(admin, "/admin/campuses").status_code == 303


@pytest.mark.parametrize("resource", RESOURCES)
def test_every_allowlisted_resource_has_a_list_and_controlled_create_form(admin_fixture, resource):
    admin, _ = logged(admin_fixture)
    assert get(admin, f"/admin/{resource}").status_code == 200
    response = get(admin, f"/admin/{resource}/new")
    assert response.status_code == 200
    for field in RESOURCES[resource].create:
        assert f'name="{field.name}"'.encode() in response.data
    if resource == "students":
        assert b"Outside simulation account" not in response.data


@pytest.mark.parametrize("table", ["profiles", "messages", "conversations", "ai_usage_counters", "server_sessions"])
def test_private_and_unlisted_resources_are_denied_for_admin(admin_fixture, table):
    admin, token = logged(admin_fixture)
    assert get(admin, f"/admin/{table}").status_code == 404
    assert post(admin, f"/admin/{table}/new", token, user_id=str(STUDENT_ID)).status_code == 404
    assert not admin_fixture.calls
    assert get(admin, "/api/conversations").status_code == 403
    assert get(admin, f"/api/conversations/{uid(311)}").status_code == 403


def test_pagination_search_and_related_options_are_bounded(admin_fixture):
    admin, _ = logged(admin_fixture)
    for n in range(100, 128):
        admin_fixture.data["campuses"][uid(n)] = {"name": f"Synthetic Fixture {n}", "code": f"DEMO-{n}", "address": "Test"}
    first = get(admin, "/admin/campuses?q=Fixture")
    assert first.status_code == 200 and b"Next page" in first.data
    params = admin_fixture.calls[-1][2]
    assert params["limit"] == "21" and params["name"] == "ilike.*Fixture*"
    next_page = get(admin, "/admin/campuses?q=Fixture&offset=20")
    assert b"Previous page" in next_page.data and b"Next page" not in next_page.data
    results = get(admin, "/admin/study_programs/options/campus_id?q=Fixture")
    assert len(results.json["options"]) == 25
    assert set(results.json["options"][0]) == {"id", "label"}
    assert results.json["next_offset"] == 25
    more = get(admin, "/admin/study_programs/options/campus_id?q=Fixture&offset=25").json
    assert len(more["options"]) == 3 and more["next_offset"] is None
    rooms = get(admin, "/admin/class_schedules/options/classroom_id").json["options"]
    assert {room["label"].split(" · ")[-1] for room in rooms} == {"DEMO-N", "DEMO-S"}
    assert get(admin, "/admin/campuses?offset=10001").status_code == 400
    assert get(admin, "/admin/campuses?q=a&q=b").status_code == 400
    assert get(admin, "/admin/student_assignments/options/role").status_code == 404
    assert get(admin, "/admin/campuses?q=bad%2Cfilter").status_code == 400


@pytest.mark.parametrize("resource,values,derived", [
    ("campuses", {"code": "DEMO-FIXTURE", "name": "Synthetic fixture campus", "address": "Fixture"},
     {"code": "DEMO-FIXTURE"}),
    ("buildings", {"campus_id": NORTH, "code": "B7", "name": "Synthetic Annex"}, {"campus_id": NORTH}),
    ("classrooms", {"building_id": BUILDING, "room_code": "L202", "name": "Synthetic Room", "directions": "Fixture"},
     {"campus_id": NORTH, "building_id": BUILDING}),
    ("study_programs", {"campus_id": NORTH, "code": "DEMO-ART", "name": "Synthetic Arts"}, {"campus_id": NORTH}),
    ("courses", {"program_id": PROGRAM, "code": "DEMO-102", "name": "Synthetic Course", "credits": "2"},
     {"campus_id": NORTH, "credits": 2}),
    ("students", {"user_id": PROFILE_B, "program_id": PROGRAM, "nim": "DEMO-NIM-B", "semester": "2",
                  "class_name": "DEMO-B", "enrollment_year": "2099", "academic_status": "active"},
     {"campus_id": NORTH, "user_id": PROFILE_B, "semester": 2}),
    ("academic_terms", {"year": "2100", "term": "1", "starts_at": "2100-01-01T07:00", "ends_at": "2100-07-01T07:00"},
     {"starts_at": "2100-01-01T00:00:00+00:00"}),
    ("enrollments", {"student_id": STUDENT, "course_id": COURSE, "term_id": TERM, "class_name": "DEMO-A",
                     "final_letter": "A", "final_grade_points": "3.75"}, {"campus_id": NORTH, "final_grade_points": 3.75}),
    ("grades", {"enrollment_id": ENROLLMENT, "assessment_type": "exam", "assessment_name": "Synthetic extra", "score": "88"},
     {"enrollment_id": ENROLLMENT, "score": 88.0}),
    ("assignments", {"section_enrollment_id": ENROLLMENT, "title": "Synthetic new task", "due_at": "2099-04-12T13:30"},
     {"class_name": "DEMO-A", "course_id": COURSE, "term_id": TERM}),
    ("student_assignments", {"assignment_id": ASSIGNMENT, "student_id": STUDENT, "status": "pending"},
     {"class_name": "DEMO-A", "course_id": COURSE, "term_id": TERM}),
    ("achievements", {"student_id": STUDENT, "title": "Synthetic practice", "date": "2099-05-01",
                      "tak_points": "0", "category": "workshop"}, {"tak_points": 0}),
    ("class_schedules", {"section_enrollment_id": ENROLLMENT, "classroom_id": ROOM, "starts_at": "2099-04-12T08:00",
                         "ends_at": "2099-04-12T10:00"}, {"campus_id": NORTH, "class_name": "DEMO-A"}),
    ("exams", {"section_enrollment_id": ENROLLMENT, "classroom_id": ROOM, "starts_at": "2099-04-12T08:00",
               "ends_at": "2099-04-12T10:00", "exam_type": "midterm"}, {"campus_id": NORTH, "class_name": "DEMO-A"}),
])
def test_create_flows_use_authorized_user_scoped_explicit_payloads(admin_fixture, resource, values, derived):
    admin, token = logged(admin_fixture)
    result = post(admin, f"/admin/{resource}/new", token, **values)
    assert result.status_code == 303, result.get_data(as_text=True)
    verb, table, params, body = admin_fixture.writes[-1]
    assert verb == "POST" and table == resource and params["select"] == "id"
    assert "id" not in body and "section_enrollment_id" not in body and "reviewed_catalog" not in body
    assert {key: body[key] for key in derived} == derived
    assert all(identity == str(ADMIN_ID) for *_, identity in admin_fixture.calls)


@pytest.mark.parametrize("change", [
    {"id": GRADE}, {"created_at": STAMP}, {"role": "admin"}, {"is_active": "false"}, {"user_id": PROFILE_B},
    {"enrollment_id": ENROLLMENT}, {"score": "101"}, {"score": "-1"}, {"score": "NaN"}, {"score": "Infinity"},
])
def test_grade_edit_rejects_mass_assignment_invalid_points_and_ownership_changes(admin_fixture, change):
    admin, token = logged(admin_fixture)
    data = {"assessment_type": "exam", "assessment_name": "Synthetic extra", "score": "91"} | change
    assert post(admin, f"/admin/grades/{GRADE}/edit", token, **data).status_code == 400
    assert not admin_fixture.writes


def test_admin_rejects_bad_fk_wrong_campus_wrong_section_and_date_ranges(admin_fixture):
    admin, token = logged(admin_fixture)
    basic_grade = {"assessment_type": "exam", "assessment_name": "Synthetic fixture", "score": "92"}
    assert get(admin, "/admin/grades/invalid/edit").status_code == 400
    assert post(admin, "/admin/grades/new", token, enrollment_id=uid(999), **basic_grade).status_code == 400
    assert post(admin, "/admin/grades/new", token, enrollment_id="bad-query", **basic_grade).status_code == 400
    assert post(admin, "/admin/courses/new", token, program_id=PROGRAM, credits="0",
                code="DEMO-X", name="Synthetic course").status_code == 400
    assert post(admin, "/admin/enrollments/new", token, student_id=STUDENT, course_id=OTHER_COURSE, term_id=TERM,
                class_name="DEMO-A", final_letter="", final_grade_points="").status_code == 400
    assert post(admin, "/admin/enrollments/new", token, student_id=STUDENT, course_id=COURSE, term_id=TERM,
                class_name="DEMO-A", final_letter="A", final_grade_points="").status_code == 400
    assert post(admin, "/admin/enrollments/new", token, student_id=STUDENT, course_id=COURSE, term_id=TERM,
                class_name="DEMO-A", final_letter="A", final_grade_points="4.1").status_code == 400
    admin_fixture.data["assignments"][ASSIGNMENT]["class_name"] = "DEMO-B"
    assert post(admin, "/admin/student_assignments/new", token, assignment_id=ASSIGNMENT,
                student_id=STUDENT, status="pending").status_code == 400
    assert post(admin, "/admin/academic_terms/new", token, year="2100", term="1", starts_at="2100-02-01T08:00",
                ends_at="2100-01-01T08:00").status_code == 400
    assert post(admin, "/admin/academic_terms/new", token, year="2100", term="1", starts_at="2100-02-30T08:00",
                ends_at="2100-07-01T08:00").status_code == 400
    assert post(admin, "/admin/class_schedules/new", token, section_enrollment_id=ENROLLMENT, classroom_id=OTHER_ROOM,
                starts_at="2099-05-12T08:00", ends_at="2099-05-12T10:00").status_code == 400
    assert post(admin, "/admin/exams/new", token, section_enrollment_id=ENROLLMENT, classroom_id=ROOM,
                starts_at="2099-08-12T08:00", ends_at="2099-08-12T10:00", exam_type="final").status_code == 400
    assert not admin_fixture.writes


def test_term_edit_rejects_ranges_excluding_existing_events(admin_fixture):
    admin, token = logged(admin_fixture)

    def event_outside_new_bounds(request, table):
        if table == "class_schedules":
            assert request.url.params["term_id"] == f"eq.{TERM}"
            assert "starts_at.lt.2099-03-01T00:00:00+00:00" in request.url.params["or"]
            return httpx.Response(200, json=[{"id": uid(51)}])

    admin_fixture.override = event_outside_new_bounds
    response = post(admin, f"/admin/academic_terms/{TERM}/edit", token, year="2099", term="1",
                    starts_at="2099-03-01T07:00", ends_at="2099-06-01T07:00")
    assert response.status_code == 409 and b"exclude an existing class or exam" in response.data
    assert not admin_fixture.writes


def test_edit_grade_and_delete_only_after_fresh_confirmation_and_csrf(admin_fixture):
    admin, token = logged(admin_fixture)
    path = f"/admin/grades/{GRADE}"
    result = get(admin, f"{path}/edit")
    assert result.status_code == 200 and b"Fixed record fields" in result.data
    values = {"assessment_type": "exam", "assessment_name": "Synthetic updated", "score": "91.5"}
    assert admin.post(f"{path}/edit", base_url=HOST, data=values).status_code == 400
    assert post(admin, f"{path}/edit", token, **values).status_code == 303
    assert admin_fixture.data["grades"][GRADE]["score"] == 91.5
    ticket = review(admin, "grades", GRADE, "delete")
    assert post(admin, f"{path}/confirm/delete", token, ticket=ticket).status_code == 400
    admin_fixture.data["grades"][GRADE]["score"] = 90
    assert post(admin, f"{path}/confirm/delete", token, ticket=ticket, confirm="yes").status_code == 409
    ticket = review(admin, "grades", GRADE, "delete")
    assert post(admin, f"{path}/confirm/delete", token, ticket=ticket, confirm="yes").status_code == 303
    assert GRADE not in admin_fixture.data["grades"]


@pytest.mark.parametrize("resource,record", [
    ("students", STUDENT), ("enrollments", ENROLLMENT), ("academic_terms", TERM), ("assignments", ASSIGNMENT),
])
def test_parent_deletions_are_disabled_before_database_access(admin_fixture, resource, record):
    admin, token = logged(admin_fixture)
    path = f"/admin/{resource}/{record}/confirm/delete"
    assert get(admin, path).status_code == 405
    assert post(admin, path, token, ticket="fake", confirm="yes").status_code == 405
    assert not admin_fixture.calls and not admin_fixture.writes


def test_catalog_requires_factual_review_and_prevents_fixture_reclassification(admin_fixture):
    admin, token = logged(admin_fixture)
    values = {"code": "FACT", "name": "Catalog control", "address": "Fixture"}
    assert post(admin, f"/admin/campuses/{NORTH}/edit", token, **values, reviewed_catalog="yes").status_code == 400
    assert post(admin, "/admin/campuses/new", token, **values).status_code == 400
    assert post(admin, "/admin/campuses/new", token, **values, reviewed_catalog="yes").status_code == 303
    assert "reviewed_catalog" not in admin_fixture.writes[-1][3]
    assert post(admin, f"/admin/classrooms/{ROOM}/edit", token, room_code="L101", name="Catalog control",
                directions="Fixture", reviewed_catalog="yes").status_code == 400


def test_knowledge_draft_review_publish_unpublish_and_delete_workflow(admin_fixture):
    state = admin_fixture
    admin, token = logged(state)
    path = "/admin/knowledge_base"
    assert post(admin, path + "/new", token, **article(is_published="true")).status_code == 400
    assert post(admin, path + "/new", token, **article(campus_id=NORTH)).status_code == 400
    assert post(admin, path + "/new", token, **article()).status_code == 303
    identifier = next(id for id in state.data["knowledge_base"] if id != SYNTHETIC_ARTICLE)
    row = state.data["knowledge_base"][identifier]
    assert row["is_synthetic"] is row["is_published"] is False and row["keywords"] == ["fixture", "review"]
    assert post(admin, f"{path}/{SYNTHETIC_ARTICLE}/edit", token, **article()).status_code == 400
    review(admin, "knowledge_base", SYNTHETIC_ARTICLE, "publish", expected=400)
    ticket = review(admin, "knowledge_base", identifier, "publish")
    confirm = f"{path}/{identifier}/confirm/"
    assert post(admin, confirm + "publish", token, ticket=ticket).status_code == 400
    row["title"] = "Revised fixture"
    assert post(admin, confirm + "publish", token, ticket=ticket, confirm="yes").status_code == 409
    ticket = review(admin, "knowledge_base", identifier, "publish")
    assert post(admin, confirm + "publish", token, ticket=ticket, confirm="yes").status_code == 303
    assert row["is_published"] is True
    review(admin, "knowledge_base", identifier, "delete", expected=409)
    ticket = review(admin, "knowledge_base", identifier, "unpublish")
    assert post(admin, confirm + "unpublish", token, ticket=ticket, confirm="yes").status_code == 303
    assert row["is_published"] is False
    ticket = review(admin, "knowledge_base", identifier, "delete")
    assert post(admin, confirm + "delete", token, ticket=ticket, confirm="yes").status_code == 303
    assert identifier not in state.data["knowledge_base"]


def test_article_update_unpublishes_and_stored_markup_is_escaped(admin_fixture):
    admin, token = logged(admin_fixture)
    attack = '<img src=x onerror="alert(1)">'
    assert post(admin, "/admin/knowledge_base/new", token, **article(title=attack, content=attack)).status_code == 303
    identifier = next(id for id in admin_fixture.data["knowledge_base"] if id != SYNTHETIC_ARTICLE)
    ticket = review(admin, "knowledge_base", identifier, "publish")
    confirm = f"/admin/knowledge_base/{identifier}/confirm/publish"
    assert post(admin, confirm, token, ticket=ticket, confirm="yes").status_code == 303
    for path in ("/admin/knowledge_base", f"/admin/knowledge_base/{identifier}/edit"):
        response = get(admin, path)
        assert b"&lt;img" in response.data and attack.encode() not in response.data
    values = article(title=attack, content=attack)
    del values["is_synthetic"]
    assert post(admin, f"/admin/knowledge_base/{identifier}/edit", token, **values).status_code == 303
    assert admin_fixture.data["knowledge_base"][identifier]["is_published"] is False


def test_factual_draft_requires_source_name_and_canonical_url_before_publication(admin_fixture):
    admin, token = logged(admin_fixture)
    path = "/admin/knowledge_base"
    assert post(admin, f"{path}/new", token, **article(source_name="", source_url="")).status_code == 303
    identifier = next(id for id in admin_fixture.data["knowledge_base"] if id != SYNTHETIC_ARTICLE)
    ticket = review(admin, "knowledge_base", identifier, "publish")
    response = post(admin, f"{path}/{identifier}/confirm/publish", token, ticket=ticket, confirm="yes")
    assert response.status_code == 400 and b"Provide a source name" in response.data
    assert len(admin_fixture.writes) == 1


@pytest.mark.parametrize("unsafe", [
    "javascript:alert(1)", "http://example.org/x", "https://u:p@example.org/x", "https://example.org/x#anchor",
    "https://example.org:9999/x", "https://example.org/white space",
])
def test_unsafe_source_urls_are_rejected_before_writing(admin_fixture, unsafe):
    admin, token = logged(admin_fixture)
    assert post(admin, "/admin/knowledge_base/new", token, **article(source_url=unsafe)).status_code == 400
    assert not admin_fixture.writes


def test_public_rag_enforces_synthetic_exclusion_even_on_overbroad_response(admin_fixture):
    state = admin_fixture
    factual = {**state.data["knowledge_base"][SYNTHETIC_ARTICLE], "id": uid(99), "is_synthetic": False,
               "content": "Factual-control fixture with a matched topic", "source_url": "https://example.org/source"}
    state.article_rows = [dict(state.data["knowledge_base"][SYNTHETIC_ARTICLE], id=SYNTHETIC_ARTICLE), factual]
    with state.app.test_request_context():
        rows = PublicKnowledge(state.app.extensions["campus_sessions"].auth.client).search("Fixture review topic")
    assert len(rows) == 1 and rows[0].source_url == "https://example.org/source"
    params = state.calls[-1][2]
    assert params["is_published"] == "eq.true" and params["is_synthetic"] == "eq.false"


@pytest.mark.parametrize("code,status,label", [
    ("23505", 409, "unique values"), ("23503", 409, "related record"), ("23514", 400, "database constraints"),
    ("42501", 403, "denied"), ("PGRST001", 503, "temporarily unavailable"),
])
def test_database_errors_have_safe_messages_and_only_log_operation_and_code(admin_fixture, caplog, code, status, label):
    admin, token = logged(admin_fixture)

    def failure(request, table):
        if request.method == "PATCH" and table == "grades":
            return httpx.Response(400, json={"code": code, "message": "Synthetic private diagnostic",
                                            "details": "Sensitive fixture payload"})

    admin_fixture.override = failure
    response = post(admin, f"/admin/grades/{GRADE}/edit", token, assessment_type="exam",
                    assessment_name="Synthetic fixture", score="92")
    assert response.status_code == status and label.encode() in response.data
    assert b"Synthetic private diagnostic" not in response.data
    assert caplog.messages[-1] == f"Database query failed operation=admin.save.grades code={code}"


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required for the admin options test")
def test_related_choice_labels_are_rendered_as_text():
    code = r"""
      const assert = require("node:assert/strict");
      const fs = require("node:fs");
      const vm = require("node:vm");
      function element() {
        return {events: {}, value: "", children: [], dataset: {},
          append(child) { this.children.push(child); },
          replaceChildren(...children) { this.children = children; },
          addEventListener(type, callback) { this.events[type] = callback; },
          set innerHTML(_) { throw Error("HTML insertion"); },
        };
      }
      const field = element(), select = element(), controls = element(), choose = element(), input = element(), more = element();
      const label = '<svg onload="alert(1)">';
      const status = element();
      select.options = [element()];
      field.dataset.options = "/admin/courses/options/program_id";
      field.querySelector = (key) => ({select, ".admin-option-search": controls, ".admin-option-status": status})[key];
      controls.querySelector = (key) => ({input, ".admin-find-options": choose, ".admin-more-options": more})[key];
      const context = {
        URLSearchParams, AbortController,
        document: {
          querySelector: () => null, createElement: element,
          querySelectorAll: (key) => key === "[data-options]" ? [field] : [],
        },
        fetch: async () => ({ok: true, json: async () => ({options: [{id: "fixture", label}]})}),
      };
      vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), context);
      choose.events.click().then(() => {
        assert.equal(select.children[1].textContent, label);
        assert.equal(select.children[1].value, "fixture");
      }).catch((error) => { console.error(error); process.exitCode = 1; });
    """
    path = Path(__file__).resolve().parents[1] / "app/static/admin.js"
    subprocess.run([shutil.which("node"), "-e", code, str(path)], check=True, capture_output=True, text=True)


def test_marked_account_selector_accepts_renamed_students_and_excludes_name_lookalikes(admin_fixture):
    admin, token = logged(admin_fixture)
    admin_fixture.data["profiles"][PROFILE_B]["full_name"] = "Renamed marked student"
    unmarked = uid(41)
    admin_fixture.data["profiles"][unmarked]["full_name"] = "Synthetic Student 02"
    response = get(admin, "/admin/students/options/user_id")
    assert response.status_code == 200
    assert {"id": PROFILE_B, "label": "Renamed marked student"} in response.json["options"]
    assert unmarked not in {entry["id"] for entry in response.json["options"]}
    values = dict(program_id=PROGRAM, nim="DEMO-NIM-MARKED", class_name="DEMO-C",
                  enrollment_year="2099", semester="1", academic_status="active")
    assert post(admin, "/admin/students/new", token, user_id=unmarked, **values).status_code == 400
    assert post(admin, "/admin/students/new", token, user_id=PROFILE_B, **values).status_code == 303
    assert admin_fixture.writes[-1][3]["user_id"] == PROFILE_B


def test_publication_ticket_is_session_bound_and_database_denial_is_final(admin_fixture):
    state = admin_fixture
    admin, token = logged(state)
    path = "/admin/knowledge_base"
    assert post(admin, path + "/new", token, **article()).status_code == 303
    record, = set(state.data["knowledge_base"]) - {SYNTHETIC_ARTICLE}
    original_ticket = review(admin, "knowledge_base", record, "publish")
    assert sign_in(admin, email="admin@campus.example").status_code == 303
    token = csrf(get(admin, "/"))
    current_path = f"{path}/{record}/confirm/publish"
    assert post(admin, current_path, token, ticket=original_ticket, confirm="yes").status_code == 409
    assert not state.publication_calls
    ticket = review(admin, "knowledge_base", record, "publish")
    state.deny_publication = True
    assert post(admin, current_path, token, ticket=ticket, confirm="yes").status_code == 403
    assert state.data["knowledge_base"][record]["is_published"] is False
    digest, actor, article_id, revision, publish = state.publication_calls[0]
    assert digest == session_hash(session_cookie(admin).value) and actor == ADMIN_ID
    assert article_id == UUID(record) and revision.tzinfo is not None and publish is True
    assert all(operation != "PATCH" for operation, *_ in state.writes)


def test_knowledge_edit_fails_closed_without_database_draft_guard(admin_fixture):
    admin, token = logged(admin_fixture)
    admin_fixture.draft_guard = False
    fields = article(title="Changed title")
    del fields["is_synthetic"]
    path = f"/admin/knowledge_base/{SYNTHETIC_ARTICLE}/edit"
    assert post(admin, path, token, **fields).status_code == 503
    assert not admin_fixture.writes
    assert admin_fixture.data["knowledge_base"][SYNTHETIC_ARTICLE]["is_published"] is True
