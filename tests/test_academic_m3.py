from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import pytest

from app import academic_service
from app.academic_intent import academic_intent
from test_academic_chat import STUDENT_B, STUDENT_KEYS, academic, academic_fixture, login_student
from test_ai_chat import NORTH, SOUTH, completion, open_chat, send
from test_auth import STUDENT_ID, setup


JAKARTA = ZoneInfo("Asia/Jakarta")
NOW = datetime.fromisoformat("2026-11-29T17:20:00+00:00").astimezone(JAKARTA)
NEW_TOOLS = ("get_my_gpa", "get_my_assignments", "get_my_achievements", "get_my_schedule", "get_my_exams")
ENROLLMENT_SELECT = "student_id,course_id,campus_id,term_id,class_name"
GPA_SELECT = (
    ENROLLMENT_SELECT + ",final_letter,final_grade_points,"
    "courses(id,campus_id,credits),academic_terms!inner(id,year,term)"
)
ASSIGNMENT_SELECT = (
    "id,course_id,term_id,class_name,title,due_at,courses(id,campus_id,code,name),"
    "student_assignments(student_id,assignment_id,course_id,term_id,class_name,status)"
)
EVENT_SELECT = (
    "id,course_id,campus_id,term_id,class_name,classroom_id,starts_at,ends_at,"
    "courses(id,campus_id,code,name),classrooms(id,campus_id,room_code,name),"
    "academic_terms(id,year,term,starts_at,ends_at)"
)


def uid(number):
    return str(UUID(int=number))


def academic_term(term=2):
    starts, ends = (("2026-01-02", "2026-06-01") if term == 1 else ("2026-08-01", "2026-12-25"))
    return {"id": uid(200 + term), "year": 2026, "term": term,
            "starts_at": starts + "T00:00:00+07:00", "ends_at": ends + "T00:00:00+07:00"}


def enrollment(owner=STUDENT_ID, course=1, term=2, credits=3, points=4):
    return {
        "student_id": STUDENT_KEYS[owner], "campus_id": NORTH,
        "course_id": uid(course), "term_id": academic_term(term)["id"],
        "class_name": "M3-A" if owner == STUDENT_ID else "M3-B",
        "final_letter": "Fixture final" if points is not None else None, "final_grade_points": points,
        "courses": {"id": uid(course), "campus_id": NORTH, "credits": credits,
                    "code": f"DEMO-M3-{course}", "name": f"Fixture course {course}"},
        "academic_terms": academic_term(term),
    }


def assignment(due, identifier=300, owner=STUDENT_ID, status="pending"):
    base = enrollment(owner)
    row = {key: base[key] for key in ("course_id", "term_id", "class_name", "courses")}
    row.update(id=uid(identifier), title=f"Fixture task {identifier}", due_at=due)
    row["student_assignments"] = [] if status is None else [{
        "student_id": STUDENT_KEYS[owner], "assignment_id": row["id"], "status": status,
        **{key: row[key] for key in ("course_id", "term_id", "class_name")},
    }]
    return row


def event(starts, ends, identifier=400, owner=STUDENT_ID, kind=None):
    base = enrollment(owner)
    row = {key: base[key] for key in ("course_id", "term_id", "campus_id", "class_name", "courses", "academic_terms")}
    row.update(id=uid(identifier), starts_at=starts, ends_at=ends, classroom_id=uid(80),
               classrooms={"id": uid(80), "campus_id": NORTH, "room_code": "F101", "name": "Fixture lab"})
    if kind is not None:
        row["exam_type"] = kind
    return row


def achievement(owner=STUDENT_ID):
    return {"student_id": STUDENT_KEYS[owner], "title": "Fixture workshop", "category": "workshop",
            "date": "2026-10-15", "tak_points": 7}


def within_query_window(rows, params, column):
    bounds = {op: datetime.fromisoformat(value) for op, value in (
        param.split(".", 1) for param in params.get_list(column)
    )}
    return [row for row in rows if all(
        datetime.fromisoformat(row[column]) >= bound if op == "gte" else
        datetime.fromisoformat(row[column]) < bound
        for op, bound in bounds.items()
    )]


@pytest.fixture
def m3(academic_fixture, monkeypatch):
    f = academic_fixture
    monkeypatch.setattr(academic_service, "_campus_now", lambda: NOW)
    f.enrollments = {
        STUDENT_ID: [enrollment(), enrollment(course=2, credits=1, points=2),
                     enrollment(course=3, credits=2, points=None), enrollment(course=4, term=1, credits=2, points=1)],
        STUDENT_B: [enrollment(STUDENT_B, points=3)],
    }
    f.assignments = {
        STUDENT_ID: [
            assignment("2026-11-29T16:59:00+00:00", 301),
            assignment("2026-11-29T17:00:00+00:00", 302, status=None),
            assignment("2026-11-29T17:30:00+00:00", 303, status="submitted"),
            assignment("2026-11-30T17:00:00+00:00", 304),
            assignment("2026-12-06T16:59:00+00:00", 305),
            assignment("2026-12-06T17:00:00+00:00", 306),
        ],
        STUDENT_B: [assignment("2026-11-29T17:30:00+00:00", 307, STUDENT_B)],
    }
    f.schedules = {
        STUDENT_ID: [
            event("2026-11-29T17:30+00:00", "2026-11-29T18:30+00:00", 401),
            event("2026-11-30T17:30+00:00", "2026-11-30T18:30+00:00", 402),
            event("2026-12-05T01:00+00:00", "2026-12-05T02:00+00:00", 403),
            event("2026-12-24T16:00+00:00", "2026-12-24T17:00+00:00", 404),
            event("2026-12-24T17:00+00:00", "2026-12-24T18:00+00:00", 405),
        ],
        STUDENT_B: [event("2026-11-30T02:00+00:00", "2026-11-30T03:00+00:00", 406, STUDENT_B)],
    }
    f.exams = {
        STUDENT_ID: [
            event("2026-11-29T16:00+00:00", "2026-11-29T16:30+00:00", 411, kind="UTS"),
            event("2026-11-29T18:00+00:00", "2026-11-29T19:00+00:00", 412, kind="midterm"),
            event("2026-11-30T18:00+00:00", "2026-11-30T19:00+00:00", 413, kind="final"),
            event("2026-12-02T01:00+00:00", "2026-12-02T02:00+00:00", 414, kind="exam"),
        ],
        STUDENT_B: [event("2026-11-30T02:00+00:00", "2026-11-30T03:00+00:00", 415, STUDENT_B, "UAS")],
    }
    f.achievements = {STUDENT_ID: [achievement()], STUDENT_B: [{**achievement(STUDENT_B), "tak_points": 2}]}

    def enrollments(owner, params):
        assert params["student_id"] == f"eq.{STUDENT_KEYS[owner]}"
        rows = f.enrollments[owner]
        if "academic_terms.year" in params:
            rows = [row for row in rows if params["academic_terms.year"] == f"eq.{row['academic_terms']['year']}"
                    and params["academic_terms.term"] == f"eq.{row['academic_terms']['term']}"]
        return rows

    def events(records, owner, params):
        rows = within_query_window(records[owner], params, "starts_at")
        if "or" in params:
            types = {value.removeprefix("exam_type.ilike.").casefold() for value in params["or"][1:-1].split(",")}
            rows = [row for row in rows if row["exam_type"].casefold() in types]
        return rows

    def assignments(owner, params):
        rows = within_query_window(f.assignments[owner], params, "due_at")
        if "student_assignments.or" in params:
            assert "student_assignments!inner(" in params["select"]
            allowed = {term.split(".", 2)[2].strip('"') for term in params["student_assignments.or"][1:-1].split(",")}
            rows = [row for row in rows if any(record["status"].casefold() in allowed
                                              for record in row["student_assignments"])]
            return rows[:int(params["limit"])]
        return rows

    f.academic_tables.update(
        enrollments=enrollments,
        assignments=assignments,
        achievements=lambda owner, params: f.achievements[owner],
        class_schedules=lambda owner, params: events(f.schedules, owner, params),
        exams=lambda owner, params: events(f.exams, owner, params),
    )
    return f


def result(client, token, payload):
    response = send(client, token, payload)
    assert response.status_code == 200
    assert set(response.json) == {"academic"}
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json["academic"]["simulation"] is True
    return response.json["academic"]


def query(f, table):
    return next(params for target, params, _ in reversed(f.academic_queries) if target == table)


def test_credit_weighted_gpa_uses_final_points_and_exact_term_embed(m3):
    client, token = login_student(m3)
    ipk = result(client, token, academic("get_my_gpa"))
    assert ipk["rows"] == [["2.67", 6, 1]] and "finalized" in ipk["message"]
    assert ipk["title"] == "Cumulative GPA (IPK)"
    assert query(m3, "students")["select"] == "id,user_id,campus_id"
    assert dict(query(m3, "enrollments")) == {
        "select": GPA_SELECT, "student_id": f"eq.{STUDENT_KEYS[STUDENT_ID]}", "order": "id.asc", "limit": "201",
    }
    ips = result(client, token, {"message": "Berapa IPS gue semester 2 tahun 2026?"})
    assert ips["title"] == "IPS" and ips["rows"] == [[2026, 2, "3.50", 4, 1]]
    assert query(m3, "enrollments")["academic_terms.year"] == "eq.2026"
    assert query(m3, "enrollments")["academic_terms.term"] == "eq.2"
    assert [table for table, _, _ in m3.reads if table == "grades"] == []
    assert all(bearer == f"Bearer synthetic-private-access-{STUDENT_ID}" for _, _, bearer in m3.academic_queries)
    assert not m3.calls and m3.db.counters["provider"] == 0


def test_gpa_distinguishes_no_finals_zero_points_and_latest_enrolled_term(m3):
    client, token = login_student(m3)
    m3.enrollments[STUDENT_ID] = [enrollment(term=1, points=0), enrollment(term=2, points=None)]
    data = result(client, token, academic("get_my_gpa", scope="semester"))
    assert data["rows"] == [[2026, 2, "Unavailable", 0, 1]] and "no finalized" in data["message"]
    data = result(client, token, academic("get_my_gpa", year=2026, term=1))
    assert data["rows"] == [[2026, 1, "0.00", 3, 0]]
    data = result(client, token, academic("get_my_gpa", year=2025, term=1))
    assert not data["rows"] and "no finalized" in data["message"]


def test_gpa_does_not_return_partial_aggregate_when_enrollments_exceed_limit(m3):
    client, token = login_student(m3)
    m3.enrollments[STUDENT_ID] = [enrollment(course=course) for course in range(1, 202)]
    data = result(client, token, academic("get_my_gpa"))
    assert data["rows"] == [] and "too many enrollments" in data["message"]


@pytest.mark.parametrize("period,tasks", [
    ("all", [301, 302, 303, 304, 305, 306]),
    ("upcoming", [303, 304, 305, 306]),
    ("today", [302, 303]),
    ("tomorrow", [304]),
    ("this_week", [302, 303, 304, 305]),
])
def test_assignment_windows_in_jakarta_and_left_embed(m3, period, tasks):
    client, token = login_student(m3)
    rows = result(client, token, academic("get_my_assignments", period=period))["rows"]
    assert [row[0] for row in rows] == [f"Fixture task {identifier}" for identifier in tasks]
    params = query(m3, "assignments")
    assert params["select"] == ASSIGNMENT_SELECT
    assert params["student_assignments.student_id"] == f"eq.{STUDENT_KEYS[STUDENT_ID]}"
    assert params["order"] == "due_at.asc,id.asc" and params["limit"] == "51"
    assert query(m3, "enrollments")["select"] == ENROLLMENT_SELECT
    if period == "today":
        assert params.get_list("due_at") == ["gte.2026-11-30T00:00:00+07:00", "lt.2026-12-01T00:00:00+07:00"]
        assert rows == [
            ["Fixture task 302", "DEMO-M3-1 · Fixture course 1 · M3-A", "2026-11-30 00:00+07:00", "Unavailable"],
            ["Fixture task 303", "DEMO-M3-1 · Fixture course 1 · M3-A", "2026-11-30 00:30+07:00", "submitted"],
        ]
    if period == "this_week":
        assert params.get_list("due_at") == ["gte.2026-11-30T00:00:00+07:00", "lt.2026-12-07T00:00:00+07:00"]


def test_achievement_points_are_visible_but_verified_total_has_no_schema_support(m3):
    client, token = login_student(m3)
    data = result(client, token, {"message": "Berapa poin TAK gua?"})
    assert data["columns"][-2:] == ["Status verifikasi", "Poin TAK tercatat"]
    assert data["rows"] == [["Fixture workshop", "workshop", "2026-10-15", "Tidak tersedia", 7]]
    assert "Total TAK tercatat adalah 7 poin." in data["message"]
    assert "Total TAK terverifikasi tidak tersedia" in data["message"]
    assert dict(query(m3, "achievements")) == {
        "select": "student_id,title,date,category,tak_points", "student_id": f"eq.{STUDENT_KEYS[STUDENT_ID]}",
        "order": "date.desc,id.asc", "limit": "1000",
    }


def test_recorded_tak_total_includes_rows_outside_the_display_limit(m3):
    client, token = login_student(m3)
    m3.achievements[STUDENT_ID] = [
        {**achievement(), "title": f"Fixture workshop {index}"} for index in range(50)
    ] + [{**achievement(), "title": "Hidden from display", "tak_points": 13}]
    data = result(client, token, academic("get_my_achievements"))
    assert len(data["rows"]) == 50
    assert data["rows"][-1][0] == "Fixture workshop 49"
    assert "Showing up to 50 records." in data["message"]
    assert "Total recorded TAK points are 363." in data["message"]
    assert "Verified TAK total is unavailable." in data["message"]


@pytest.mark.parametrize("content_range", ["0-0/2", "0-0/1001", "0-0/*"])
def test_recorded_tak_total_requires_an_exact_matching_count(m3, content_range):
    client, token = login_student(m3)
    m3.overrides["achievements"] = httpx.Response(
        206, json=[achievement()], headers={"Content-Range": content_range},
    )
    data = result(client, token, academic("get_my_achievements"))
    assert data["rows"][0][-1] == 7
    assert "Total recorded TAK points are unavailable." in data["message"]
    assert "Verified TAK total is unavailable." in data["message"]


def test_recorded_tak_total_is_zero_for_a_confirmed_empty_list(m3):
    client, token = login_student(m3)
    m3.achievements[STUDENT_ID] = []
    data = result(client, token, academic("get_my_achievements"))
    assert not data["rows"]
    assert "No achievements are recorded." in data["message"]
    assert "Total recorded TAK points are 0." in data["message"]
    assert "Verified TAK total is unavailable." in data["message"]


@pytest.mark.parametrize("period,count", [("all", 4), ("today", 1), ("tomorrow", 1), ("this_week", 3)])
def test_class_schedule_checks_term_bounds_and_never_projects_recurrence(m3, period, count):
    client, token = login_student(m3)
    data = result(client, token, academic("get_my_schedule", period=period))
    assert len(data["rows"]) == count and "dated events" in data["message"]
    assert all(row[4:] == ["F101 · Fixture lab", "Unavailable", 2026, 2] for row in data["rows"])
    if period == "all":
        assert data["rows"][-1][3] == "2026-12-25 00:00+07:00"
    if period == "today":
        assert data["rows"][0][1:4] == ["Monday", "2026-11-30 00:30+07:00", "2026-11-30 01:30+07:00"]
    params = query(m3, "class_schedules")
    assert params["select"] == EVENT_SELECT and params["campus_id"] == f"eq.{NORTH}"
    assert params["order"] == "starts_at.asc,id.asc" and params["limit"] == "51"


@pytest.mark.parametrize("options,types,predicate", [
    ({}, ["midterm", "final", "exam"], None),
    ({"assessment_type": "uts"}, ["midterm"], "(exam_type.ilike.UTS,exam_type.ilike.midterm)"),
    ({"assessment_type": "UAS"}, ["final"], "(exam_type.ilike.UAS,exam_type.ilike.final)"),
    ({"period": "all", "assessment_type": "UTS"}, ["UTS", "midterm"], "(exam_type.ilike.UTS,exam_type.ilike.midterm)"),
])
def test_exams_use_actual_types_dates_and_room(m3, options, types, predicate):
    client, token = login_student(m3)
    data = result(client, token, academic("get_my_exams", **options))
    assert [row[5] for row in data["rows"]] == types
    assert all(row[4] == "F101 · Fixture lab" for row in data["rows"])
    params = query(m3, "exams")
    assert params["select"] == EVENT_SELECT + ",exam_type" and params["or"] == predicate if predicate else "or" not in params
    assert params["campus_id"] == f"eq.{NORTH}"
    if options.get("period") != "all":
        assert params.get_list("starts_at") == ["gte.2026-11-30T00:20:00+07:00"]


def test_two_students_only_get_their_own_section_and_points(m3):
    for email, section, gpa, tak, task, exam in (
        ("student01@campus.example", "M3-A", "2.67", 7, "Fixture task 303", "midterm"),
        ("student02@campus.example", "M3-B", "3.00", 2, "Fixture task 307", "UAS"),
    ):
        client, token = login_student(m3, email)
        assert result(client, token, academic("get_my_gpa"))["rows"][0][0] == gpa
        achievements = result(client, token, academic("get_my_achievements"))
        assert achievements["rows"][0][-1] == tak
        assert f"Total recorded TAK points are {tak}." in achievements["message"]
        assignments = result(client, token, academic("get_my_assignments", period="upcoming"))["rows"]
        assert assignments[0][0] == task and all(row[1].endswith(section) for row in assignments)
        events = result(client, token, academic("get_my_schedule"))["rows"]
        exams = result(client, token, academic("get_my_exams"))["rows"]
        assert exams[0][5] == exam and all(row[0].endswith(section) for row in events + exams)


@pytest.mark.parametrize("tool", NEW_TOOLS)
def test_new_tools_require_student_and_csrf_and_reject_supplied_owner(m3, tool):
    guest = m3.app.test_client()
    assert send(guest, open_chat(guest), academic(tool)).status_code == 401
    admin, token = login_student(m3, "admin@campus.example")
    assert send(admin, token, academic(tool)).status_code == 403
    client, token = login_student(m3)
    assert send(client, "", academic(tool)).status_code == 400
    for key in ("student_id", "user_id", "class_name", "campus_id"):
        assert send(client, token, academic(tool, **{key: str(STUDENT_B)})).status_code == 400
    assert not m3.academic_queries and not m3.calls and not m3.db.rows


@pytest.mark.parametrize("payload", [
    academic("get_my_gpa", scope="yearly"), academic("get_my_gpa", scope=[]),
    academic("get_my_gpa", scope="cumulative", year=2026, term=1),
    academic("get_my_gpa", year=2026), academic("get_my_gpa", term=1),
    academic("get_my_gpa", year="2026", term=1), academic("get_my_gpa", year=2026, term=True),
    academic("get_my_gpa", year=1899, term=1), academic("get_my_gpa", year=2026, term=2147483648),
    academic("get_my_assignments", period=["today", "tomorrow"]),
    academic("get_my_schedule", period="next_week"), academic("get_my_exams", assessment_type="UTS,UAS"),
    academic("get_my_achievements", verified=True),
])
def test_invalid_arguments_do_not_reach_the_academic_database_or_quota(m3, payload):
    client, token = login_student(m3)
    assert send(client, token, payload).status_code == 400
    assert not m3.academic_queries and not m3.calls and not m3.db.rows


@pytest.mark.parametrize("table,tool,malformed", [
    ("enrollments", "get_my_gpa", {**enrollment(STUDENT_B), "final_grade_points": 3}),
    ("enrollments", "get_my_gpa", {**enrollment(), "academic_terms": None}),
    ("enrollments", "get_my_gpa", {**enrollment(), "final_grade_points": None}),
    ("enrollments", "get_my_gpa", {**enrollment(), "courses": {"id": uid(1), "campus_id": NORTH, "credits": 0}}),
    ("assignments", "get_my_assignments", assignment("2026-12-01T09:00+07:00", owner=STUDENT_B)),
    ("assignments", "get_my_assignments", {**assignment("2026-12-01T09:00+07:00"), "student_assignments": None}),
    ("assignments", "get_my_assignments", {**assignment("2026-12-01T09:00+07:00"), "courses": []}),
    ("achievements", "get_my_achievements", achievement(STUDENT_B)),
    ("achievements", "get_my_achievements", {**achievement(), "tak_points": -1}),
    ("class_schedules", "get_my_schedule",
     event("2026-12-01T09:00+07:00", "2026-12-01T10:00+07:00", owner=STUDENT_B)),
    ("class_schedules", "get_my_schedule",
     {**event("2026-12-01T09:00+07:00", "2026-12-01T10:00+07:00"), "classrooms": None}),
    ("exams", "get_my_exams",
     {**event("2026-12-01T09:00+07:00", "2026-12-01T10:00+07:00", kind="UTS"), "campus_id": SOUTH}),
    ("exams", "get_my_exams", event("2026-12-01T09:00", "2026-12-01T10:00", kind="UTS")),
])
def test_unowned_or_malformed_database_rows_fail_closed(m3, table, tool, malformed):
    client, token = login_student(m3)
    m3.overrides[table] = httpx.Response(200, json=[malformed])
    response = send(client, token, academic(tool))
    assert response.status_code == 503
    assert response.json == {"error": "Chat is temporarily unavailable. Try again later."}
    assert not m3.calls


def test_foreign_assignment_status_fails_closed_even_on_own_assignment(m3):
    client, token = login_student(m3)
    row = deepcopy(m3.assignments[STUDENT_ID][2])
    row["student_assignments"][0]["student_id"] = STUDENT_KEYS[STUDENT_B]
    m3.overrides["assignments"] = httpx.Response(200, json=[row])
    assert send(client, token, academic("get_my_assignments")).status_code == 503


@pytest.mark.parametrize("table,tool,operation", [
    ("enrollments", "get_my_gpa", "academic.gpa"),
    ("assignments", "get_my_assignments", "academic.assignments"),
    ("achievements", "get_my_achievements", "academic.achievements"),
    ("class_schedules", "get_my_schedule", "academic.class_schedules"),
    ("exams", "get_my_exams", "academic.exams"),
])
def test_m3_database_failures_are_sanitized(m3, caplog, table, tool, operation):
    client, token = login_student(m3)
    m3.overrides[table] = httpx.Response(400, json={"code": "PGRST200", "details": "synthetic private fixture"})
    response = send(client, token, academic(tool))
    assert response.status_code == 503
    assert response.json == {"error": "Chat is temporarily unavailable. Try again later."}
    assert caplog.messages == [f"Database query failed operation={operation} code=PGRST200"]
    assert not m3.calls


@pytest.mark.parametrize("tool,message", [
    ("get_my_assignments", "No matching assignments"),
    ("get_my_achievements", "No achievements"),
    ("get_my_schedule", "No matching class events"),
    ("get_my_exams", "No matching exam events"),
])
def test_missing_records_return_honest_empty_states(m3, tool, message):
    client, token = login_student(m3)
    for table in ("assignments", "achievements", "class_schedules", "exams"):
        m3.overrides[table] = httpx.Response(200, json=[])
    data = result(client, token, academic(tool))
    assert not data["rows"] and message in data["message"]


@pytest.mark.parametrize("question,tool,args", [
    ("Cek profil gua", "get_my_profile", {}),
    ("Nilai UTS aku berapa?", "get_my_grades", {"assessment_type": "UTS"}),
    ("berapa IPK gue", "get_my_gpa", {"scope": "cumulative"}),
    ("lihat IPS-ku", "get_my_gpa", {"scope": "semester"}),
    ("Cek tugas gue hari ini", "get_my_assignments", {"period": "today"}),
    ("Tugasku besok", "get_my_assignments", {"period": "tomorrow"}),
    ("Tampilkan tugas minggu ini", "get_my_assignments", {"period": "this_week"}),
    ("Ada tugas apa aja minggu ini?", "get_my_assignments", {"period": "this_week"}),
    ("Ada tugas apa saja pekan ini?", "get_my_assignments", {"period": "this_week"}),
    ("Ada tugas besok?", "get_my_assignments", {"period": "tomorrow"}),
    ("Deadline tugas gua kapan?", "get_my_assignments", {}),
    ("Kapan kelas gue besok?", "get_my_schedule", {"period": "tomorrow"}),
    ("Hari ini masuk jam berapa?", "get_my_schedule", {"period": "today"}),
    ("Besok masuk jam berapa?", "get_my_schedule", {"period": "tomorrow"}),
    ("Jam berapa masuk besok?", "get_my_schedule", {"period": "tomorrow"}),
    ("Lihat jadwal kuliah aku", "get_my_schedule", {}),
    ("Kapan UTS gua?", "get_my_exams", {"assessment_type": "UTS"}),
    ("Kapan jadwal ujian akhir semester saya?", "get_my_exams", {"assessment_type": "UAS"}),
    ("Achievement records for me: show my achievements", "get_my_achievements", {}),
    ("Show my final exam grades", "get_my_grades", {"assessment_type": "UAS"}),
    ("Show my midterm exam schedule", "get_my_exams", {"assessment_type": "UTS"}),
    ("Show my assignments due tomorrow", "get_my_assignments", {"period": "tomorrow"}),
    ("Show my class schedule this week", "get_my_schedule", {"period": "this_week"}),
])
def test_informal_bilingual_intent(question, tool, args):
    call = academic_intent(question)
    assert call.tool == tool and call.arguments == args


@pytest.mark.parametrize("question", [
    "Cek tugas dan jadwal ujian gue minggu ini", "IPS dan IPK gue berapa?", "Kapan UTS atau UAS gue?",
    "Show my assignments today and tomorrow.", "Cek jadwal gue minggu depan", "Show my cumulative GPA term 2, 2026",
    "Berapa IPS semester 2 gue?", "Show my GPA this semester.", "Show my grades for term 2.",
])
def test_ambiguous_queries_clarify_locally_without_reading_records(m3, question):
    client, token = login_student(m3)
    data = result(client, token, {"message": question})
    assert data["title"] in {"Academic lookup", "Pencarian akademik"} and not data["rows"]
    assert not m3.academic_queries and not m3.calls and m3.db.counters[("global", "global")] == 1


@pytest.mark.parametrize("question", [
    "Apa itu IPK?", "What is GPA?", "Kapan jadwal ujian di Telkom University Surabaya?",
    "Where is room F101 at Telkom University Surabaya?", "Tips mengerjakan tugas kuliah",
    "Ada tugas apa aja minggu ini untuk mahasiswa baru?",
    "Hari ini masuk jam berapa di perpustakaan?",
    "Besok masuk jam berapa di Telkom University Surabaya?",
])
def test_public_academic_information_is_not_an_account_lookup(question):
    assert academic_intent(question) is None


@pytest.mark.parametrize("message,title,table,row_index,first_value", [
    ("Ada tugas apa aja minggu ini?", "Tugas saya (minggu ini)", "assignments", 0, "Fixture task 302"),
    ("Hari ini masuk jam berapa?", "Jadwal kuliah saya (hari ini)", "class_schedules", 2, "2026-11-30 00:30+07:00"),
    ("Besok masuk jam berapa?", "Jadwal kuliah saya (besok)", "class_schedules", 2, "2026-12-01 00:30+07:00"),
    ("Deadline tugas gua kapan?", "Tugas saya", "assignments", 2, "2026-11-29 23:59+07:00"),
])
def test_common_indonesian_questions_require_student_and_stay_local(m3, message, title, table, row_index, first_value):
    payload = {"message": message}
    guest = m3.app.test_client()
    assert send(guest, open_chat(guest), payload).status_code == 401
    admin, token = login_student(m3, "admin@campus.example")
    assert send(admin, token, payload).status_code == 403
    assert not m3.academic_queries and not m3.db.rows

    m3.app.config["GROQ_API_KEY"] = ""
    client, token = login_student(m3)
    data = result(client, token, payload)
    assert data["title"] == title and data["language"] == "id"
    assert data["rows"][0][row_index] == first_value
    assert query(m3, table)
    assert not m3.calls and m3.db.counters["provider"] == 0


def test_m3_text_results_and_clarification_stay_out_of_public_context(m3):
    client, token = login_student(m3)
    public = send(client, token, {"message": "Suggest a study habit."})
    receipt = public.json["context"]
    private_messages = (
        "Cek tugas gue hari ini. private-synthetic-text", "Kapan UTS gua?", "Tampilkan prestasi dan IPK aku",
        "Ada tugas apa aja minggu ini?", "Hari ini masuk jam berapa?", "Besok masuk jam berapa?",
        "Deadline tugas gua kapan?",
    )
    for message in private_messages:
        result(client, token, {"message": message, "context": receipt})
    later = send(client, token, {"message": "Any other ideas?", "context": receipt})
    assert later.status_code == 200 and len(m3.calls) == m3.db.counters["provider"] == 2
    assert m3.db.counters[("global", "global")] == len(private_messages) + 2
    provider_json = json.dumps(m3.calls)
    for private in (*private_messages, "private-synthetic-text", "Fixture task",
                    "Fixture lab", str(STUDENT_ID), *NEW_TOOLS):
        assert private not in provider_json
    assert any(message["content"] == "Suggest a study habit." for message in m3.calls[1]["messages"])
    assert all(item["function"]["name"] in {"search_campus_info", "find_classroom", "get_courses"}
               for item in m3.calls[0]["tools"])


@pytest.mark.parametrize("tool", NEW_TOOLS)
def test_even_valid_provider_tool_call_cannot_dispatch_m3_tools(m3, tool):
    client, token = login_student(m3)
    m3.replies.append(completion(tool=(tool, "{}")))
    assert send(client, token).status_code == 502
    assert not m3.academic_queries


def test_migration_defines_only_the_embeds_used_for_m3():
    path = Path(__file__).resolve().parents[1] / "supabase/migrations/20261130000100_core_schema.sql"
    schema = path.read_text()

    def table(name):
        return schema.split(f"create table public.{name} (", 1)[1].split("\n);", 1)[0]

    assert "references public.academic_terms" in table("enrollments")
    assert "references public.courses (id, campus_id)" in table("enrollments")
    assert "references public.courses" in table("assignments")
    assert "references public.enrollments" not in table("assignments")
    assert "references public.assignments (id, course_id, term_id, class_name)" in table("student_assignments")
    assert "references public.students" in table("achievements")
    assert "verification" not in table("achievements")
    for name in ("class_schedules", "exams"):
        ddl = table(name)
        assert "references public.courses (id, campus_id)" in ddl
        assert "references public.classrooms (id, campus_id)" in ddl
        assert "references public.academic_terms" in ddl
        assert "references public.enrollments" not in ddl and "lecturer" not in ddl
