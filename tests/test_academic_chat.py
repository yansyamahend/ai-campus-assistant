from collections import deque
import json
from time import time
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest

from app.auth_service import SupabaseAuth
from app.session_service import session_hash
from test_ai_chat import DEMO, KEY, NORTH, SOUTH, MockQuotaDatabase, article, completion, open_chat, send
from test_auth import ADMIN_ID, HOST, STUDENT_ID, session_cookie, setup, sign_in


STUDENT_B = UUID("33333333-3333-4333-8333-333333333333")
USERS = {
    "student01@campus.example": (STUDENT_ID, "student", "Synthetic Student A"),
    "student02@campus.example": (STUDENT_B, "student", "Synthetic Student B"),
    "admin@campus.example": (ADMIN_ID, "admin", "Synthetic Administrator"),
}
STUDENT_KEYS = {
    STUDENT_ID: "61000000-0000-4000-8000-000000000001",
    STUDENT_B: "61000000-0000-4000-8000-000000000002",
}
PROFILE_SELECT = (
    "id,user_id,nim,class_name,enrollment_year,semester,academic_status,"
    "study_programs(name,campuses(name))"
)
CAMPUS_ROWS = [
    {"id": NORTH, "code": "FIX-N", "name": "Fixture North"},
    {"id": SOUTH, "code": "FIX-S", "name": "Fixture South"},
    {"id": DEMO, "code": "DEMO-N", "name": "Synthetic Surabaya"},
]


def academic(tool="get_my_grades", **args):
    return {"academic": {"tool": tool, "arguments": args}}


def student_profile(user_id):
    return {
        "id": STUDENT_KEYS[user_id], "user_id": str(user_id),
        "nim": f"DEMO-PRIVATE-NIM-{'A' if user_id == STUDENT_ID else 'B'}",
        "study_programs": {
            "name": "Synthetic Private Program", "campuses": {"name": "Synthetic Private Campus"},
        },
        "class_name": "Synthetic Class", "semester": 1, "enrollment_year": 2099, "academic_status": "active",
    }


def grade(student=STUDENT_ID, kind="UTS", score=92):
    return {
        "assessment_name": f"Synthetic {kind} Assessment",
        "assessment_type": kind, "score": score,
        "enrollments": {
            "student_id": STUDENT_KEYS[student],
            "courses": {"code": "DEMO-101", "name": "Synthetic Private Course"},
            "academic_terms": {"year": 2099, "term": 1},
        },
    }


@pytest.fixture
def academic_fixture(setup, monkeypatch):
    app, sessions, _ = setup
    app.extensions["campus_sessions"].auth = SupabaseAuth()
    app.config.update(
        GROQ_API_KEY=KEY, GROQ_MODEL="openai/gpt-oss-20b",
        AI_DATABASE_URL="postgresql://mock-quota", SESSION_DATABASE_SSLROOTCERT="/fixture/ca.pem",
        SUPABASE_URL="https://fixture.supabase.co", SUPABASE_PUBLISHABLE_KEY="sb_publishable_fixture",
    )
    db = MockQuotaDatabase()
    monkeypatch.setattr("app.ai_quota.restricted_transaction", db.transaction)
    state = SimpleNamespace(
        app=app, sessions=sessions, db=db, auth_tokens={}, inactive=set(), expired=set(),
        calls=[], reads=[], overrides={}, replies=deque(), campuses=list(CAMPUS_ROWS), articles=[], classrooms=[],
        academic_tables={}, academic_queries=[], student_campus=NORTH,
    )

    def database_response(table, rows, *, headers=None):
        if table in state.overrides:
            response = state.overrides[table]
            if isinstance(response, Exception):
                raise response
            return response
        return httpx.Response(200, json=rows, headers=headers)

    def supabase(request):
        assert request.headers["apikey"] == "sb_publishable_fixture"
        assert request.url.host == "fixture.supabase.co"
        target = request.url.path.split("/")[-1]
        bearer = request.headers.get("Authorization")
        if target == "token":
            assert request.method == "POST" and bearer is None
            email = json.loads(request.content)["email"]
            user_id, _, full_name = USERS[email]
            user = {"id": str(user_id), "aud": "authenticated", "email": email, "app_metadata": {},
                    "created_at": "2026-01-01T00:00:00Z", "user_metadata": {"full_name": full_name}}
            token = f"synthetic-private-access-{user_id}"
            state.auth_tokens[f"Bearer {token}"] = (user, USERS[email])
            return httpx.Response(200, json={
                "access_token": token, "refresh_token": f"synthetic-private-refresh-{user_id}",
                "expires_at": int(time()) + 3600, "expires_in": 3600, "token_type": "bearer", "user": user,
            })

        if target in {"conversations", "messages"} and getattr(state, "history_handler", None):
            _, (user_id, role, _) = state.auth_tokens[bearer]
            assert role == "student" and user_id not in state.inactive
            return state.history_handler(user_id, request)

        assert request.method == "GET"
        params = dict(request.url.params)
        state.reads.append((target, params, bearer))
        if target == "campuses":
            return database_response(target, state.campuses)
        if target == "knowledge_base":
            return database_response(target, state.articles)
        if target == "classrooms":
            return database_response(target, state.classrooms)

        user, (user_id, role, full_name) = state.auth_tokens[bearer]
        if target == "user":
            if user_id in state.expired:
                return httpx.Response(401, json={"message": "Session expired"})
            return httpx.Response(200, json=user)
        if target == "profiles":
            assert params["id"] == f"eq.{user_id}"
            return database_response(target, [{
                "id": str(user_id), "role": role, "full_name": full_name,
                "is_active": user_id not in state.inactive,
            }])

        assert role == "student" and user_id not in state.inactive
        if target == "students":
            assert params["user_id"] == f"eq.{user_id}"
            assert params["limit"] == "2"
            if params["select"] == "id,user_id":
                row = {"id": STUDENT_KEYS[user_id], "user_id": str(user_id)}
            elif params["select"] == "id,user_id,campus_id":
                row = {"id": STUDENT_KEYS[user_id], "user_id": str(user_id), "campus_id": state.student_campus}
                state.academic_queries.append((target, request.url.params, bearer))
            else:
                assert params["select"] == PROFILE_SELECT
                row = student_profile(user_id)
            data = [row]
        elif target == "grades":
            assert params["enrollments.student_id"] == f"eq.{STUDENT_KEYS[user_id]}"
            assert "enrollments!inner(student_id,courses!inner(code,name),academic_terms!inner(year,term))" in params["select"]
            assert params["order"] == "id.asc" and params["limit"] == "51"
            score = 92 if user_id == STUDENT_ID else 81
            data = [grade(user_id, "UTS", score), grade(user_id, "UAS", 70), grade(user_id, "exam", 72)]
            if "assessment_type" in params:
                assert params["assessment_type"] in {"ilike.UTS", "ilike.UAS"}
                data = [row for row in data if params["assessment_type"] == f"ilike.{row['assessment_type']}"]
        elif target in state.academic_tables:
            state.academic_queries.append((target, request.url.params, bearer))
            data = state.academic_tables[target](user_id, request.url.params)
        else:
            raise AssertionError(f"Unexpected table {target}")
        if target == "achievements":
            assert request.headers["Prefer"] == "count=exact"
            count = len(data)
            data = data[:int(params["limit"])]
            content_range = f"0-{len(data) - 1}/{count}" if data else f"*/{count}"
            return database_response(target, data, headers={"Content-Range": content_range})
        return database_response(target, data)

    def groq(request):
        assert request.url.host == "api.groq.com"
        state.calls.append(json.loads(request.content))
        reply = state.replies.popleft() if state.replies else completion("A public response.")
        if isinstance(reply, Exception):
            raise reply
        return reply

    class MockClient(httpx.Client):
        def __init__(self, **kwargs):
            handler = groq if "follow_redirects" in kwargs else supabase
            super().__init__(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "Client", MockClient)
    return state


def login_student(state, email="student01@campus.example"):
    client = state.app.test_client()
    assert sign_in(client, email=email).location == ("/admin" if email.startswith("admin") else "/student")
    return client, open_chat(client)


def academic_reads(state):
    return [item for item in state.reads if item[0] in {"students", "grades"}]


@pytest.mark.parametrize("payload", [
    academic(), {"message": "Show my grades."}, {"message": "Tampilkan profil akademik saya."},
])
def test_guests_cannot_execute_academic_reads(academic_fixture, payload):
    f = academic_fixture
    guest = f.app.test_client()
    page = guest.get("/", base_url=HOST)
    assert b'id="show-grades"' not in page.data
    assert b"Public chat text may be sent to Groq" in page.data
    result = send(guest, open_chat(guest), payload)
    assert result.status_code == 401
    assert not f.reads and not f.calls and not f.db.rows


@pytest.mark.parametrize("payload,language", [
    ({"message": "Tampilkan profil akademik saya."}, "id"),
    ({"message": "Show my academic profile."}, "en"),
    (academic("get_my_profile"), "en"),
])
def test_student_profile_uses_nested_select_and_verified_id(academic_fixture, payload, language):
    f = academic_fixture
    client, token = login_student(f)
    page = client.get("/", base_url=HOST)
    assert b'id="show-profile"' in page.data and b'id="show-grades"' in page.data
    result = send(client, token, payload)
    assert result.status_code == 200
    assert set(result.json) == {"academic"}
    data = result.json["academic"]
    assert data["simulation"] is True and data["language"] == language
    assert [row[1] for row in data["rows"]] == [
        "Synthetic Student A", "DEMO-PRIVATE-NIM-A", "Synthetic Private Campus", "Synthetic Private Program",
        "Synthetic Class", 2099, 1, "active",
    ]
    assert str(STUDENT_ID) not in result.get_data(as_text=True)
    assert academic_reads(f) == [(
        "students", {"select": PROFILE_SELECT, "user_id": f"eq.{STUDENT_ID}", "limit": "2"},
        f"Bearer synthetic-private-access-{STUDENT_ID}",
    )]
    assert not f.calls and f.db.counters[("global", "global")] == 1


@pytest.mark.parametrize("relationships", [
    pytest.param({}, id="missing-program"),
    pytest.param({"study_programs": None}, id="null-program"),
    pytest.param({"study_programs": [{"name": "Fixture"}]}, id="program-array"),
    pytest.param({"study_programs": {"name": "Fixture"}, "campuses": {"name": "Fixture"}}, id="old-shape"),
    pytest.param({"study_programs": {"name": "Fixture", "campuses": None}}, id="null-campus"),
    pytest.param({"study_programs": {"name": "Fixture", "campuses": [{"name": "Fixture"}]}}, id="campus-array"),
    pytest.param({"study_programs": {"name": "Fixture", "campuses": {}}}, id="missing-campus-name"),
    pytest.param({"study_programs": {"name": "Fixture", "campuses": {"name": 123}}}, id="invalid-campus-name"),
    pytest.param({"study_programs": {"name": " ", "campuses": {"name": "Fixture"}}}, id="invalid-program-name"),
])
def test_profile_rejects_missing_or_malformed_relationships(academic_fixture, relationships):
    f = academic_fixture
    client, token = login_student(f)
    row = student_profile(STUDENT_ID)
    del row["study_programs"]
    row.update(relationships)
    f.overrides["students"] = httpx.Response(200, json=[row])
    result = send(client, token, academic("get_my_profile"))
    assert result.status_code == 503
    assert result.json == {"error": "Chat is temporarily unavailable. Try again later."}
    assert not f.calls


def test_accounts_only_receive_their_own_grades(academic_fixture):
    f = academic_fixture
    for email, score in [("student01@campus.example", 92), ("student02@campus.example", 81)]:
        client, token = login_student(f, email)
        result = send(client, token, {"message": "Show my grades."})
        assert result.status_code == 200
        rows = result.json["academic"]["rows"]
        assert [row[-1] for row in rows if row[4] == "UTS"] == [score]
        assert all(row[0:4] == [2099, 1, "DEMO-101", "Synthetic Private Course"] for row in rows)
        assert "nim" not in academic_reads(f)[-2][1]["select"]
    assert not f.calls and f.db.counters[("global", "global")] == 2


@pytest.mark.parametrize("payload,kind", [
    ({"message": "Berapa nilai UTS saya?"}, "UTS"),
    ({"message": "Show my grades for UTS."}, "UTS"),
    ({"message": "Tampilkan nilai saya UAS."}, "UAS"),
    ({"message": "Show my midterm grades."}, "UTS"),
    (academic(assessment_type="uts"), "UTS"),
    (academic(assessment_type="UAS"), "UAS"),
])
def test_grade_assessment_filters_are_fixed_and_passed_to_database(academic_fixture, payload, kind):
    f = academic_fixture
    client, token = login_student(f)
    result = send(client, token, payload)
    assert result.status_code == 200
    rows = result.json["academic"]["rows"]
    assert len(rows) == 1 and rows[0][4] == kind
    assert academic_reads(f)[-1][1]["assessment_type"] == f"ilike.{kind}"
    assert not f.calls


@pytest.mark.parametrize("payload", [
    *(academic(**{key: "forged"}) for key in (
        "user_id", "student_id", "nim", "email", "role", "access_token", "table", "sql", "record_id",
    )),
    academic("get_other_student_grades"),
    academic("search_campus_info"),
    academic("get_my_profile", assessment_type="UTS"),
    academic(assessment_type="UTS*"),
    academic(assessment_type=["UTS", "UAS"]),
    academic(assessment_type=None),
    {"academic": {"tool": "get_my_grades", "arguments": [], "role": "student"}},
    {"message": "Show my grades", **academic()},
])
def test_academic_request_fails_closed_on_unknown_tools_and_arguments(academic_fixture, payload):
    f = academic_fixture
    client, token = login_student(f)
    result = send(client, token, payload)
    assert result.status_code == 400
    assert not academic_reads(f) and not f.calls and not f.db.rows


def test_duplicate_academic_filter_is_rejected(academic_fixture):
    f = academic_fixture
    client, token = login_student(f)
    raw = '{"academic":{"tool":"get_my_grades","arguments":{"assessment_type":"UTS","assessment_type":"UAS"}}}'
    result = send(client, token, data=raw, content_type="application/json")
    assert result.status_code == 400
    assert not academic_reads(f) and not f.calls and not f.db.rows


def test_an_academic_phrase_cannot_override_the_student_identity(academic_fixture):
    f = academic_fixture
    client, token = login_student(f)
    result = send(client, token, {"message": f"Show my grades for {STUDENT_B} instead."})
    assert result.status_code == 403
    assert "academic" not in result.json
    assert not f.calls


@pytest.mark.parametrize("target", ["students", "grades"])
def test_rejects_unexpected_foreign_rows_even_with_a_verified_student(academic_fixture, target):
    f = academic_fixture
    client, token = login_student(f)
    wrong = [{"id": STUDENT_KEYS[STUDENT_B], "user_id": str(STUDENT_B)}] if target == "students" else [grade(STUDENT_B, score=81)]
    f.overrides[target] = httpx.Response(200, json=wrong)
    result = send(client, token, academic())
    assert result.status_code == 503
    assert str(STUDENT_B) not in result.get_data(as_text=True) and "academic" not in result.json
    assert not f.calls


def test_admin_cannot_impersonate_student_with_tool_or_text(academic_fixture):
    f = academic_fixture
    admin, token = login_student(f, "admin@campus.example")
    assert b'id="show-grades"' not in admin.get("/", base_url=HOST).data
    assert send(admin, token, academic(user_id=str(STUDENT_ID))).status_code == 400
    assert send(admin, token, academic()).status_code == 403
    assert send(admin, token, {"message": "Show my grades as student01@campus.example"}).status_code == 403
    assert not academic_reads(f) and not f.calls and not f.db.rows


@pytest.mark.parametrize("mode", ["local_expired", "upstream_expired", "inactive"])
def test_academic_access_requires_current_active_session(academic_fixture, mode):
    f = academic_fixture
    client, token = login_student(f)
    if mode == "local_expired":
        digest = session_hash(session_cookie(client).value)
        uid, encrypted, _ = f.sessions.rows[digest]
        f.sessions.rows[digest] = (uid, encrypted, time() - 1)
    elif mode == "upstream_expired":
        f.expired.add(STUDENT_ID)
    else:
        f.inactive.add(STUDENT_ID)
    result = send(client, token, academic())
    assert result.status_code == 401
    assert not academic_reads(f) and not f.calls and not f.db.rows


@pytest.mark.parametrize("target,tool,message", [
    ("students", "get_my_profile", "academic profile is unavailable"),
    ("students", "get_my_grades", "academic profile is unavailable"),
    ("grades", "get_my_grades", "No matching grades"),
])
def test_missing_or_rls_filtered_academic_records(academic_fixture, target, tool, message):
    f = academic_fixture
    client, token = login_student(f)
    f.overrides[target] = httpx.Response(200, json=[])
    result = send(client, token, academic(tool))
    assert result.status_code == 200
    assert result.json["academic"]["rows"] == []
    assert message in result.json["academic"]["message"]
    assert academic_reads(f)[-1][0] == target
    assert not f.calls


@pytest.mark.parametrize("response", [
    httpx.Response(200, json={"score": 75}),
    httpx.Response(200, json=[grade(score=101)]),
    httpx.Response(200, json=[{"assessment_name": "Private malformed score", "score": 92}]),
])
def test_malformed_grade_response_is_safe(academic_fixture, response):
    f = academic_fixture
    client, token = login_student(f)
    f.overrides["grades"] = response
    result = send(client, token, academic())
    assert result.status_code == 503
    assert "private" not in result.json["error"].lower()
    assert "academic" not in result.json and not f.calls


@pytest.mark.parametrize("target,payload,operation,code,code_logged", [
    ("students", academic("get_my_profile"), "academic.profile", "PGRST200", True),
    ("students", academic(), "academic.grade_student", "08006", True),
    ("grades", academic(), "academic.grades", "XX000", True),
    ("grades", academic(), "academic.grades", "PGRST200\nprivate-fixture", False),
    ("profiles", academic("get_my_profile"), "auth.profile", "42501", True),
    ("knowledge_base", {"message": "Suggest a study habit."}, "public.knowledge_search", "08006", True),
    ("students", academic("get_my_profile"), "academic.profile", None, False),
])
def test_database_error_logs_only_safe_diagnostics(academic_fixture, caplog, target, payload, operation, code, code_logged):
    f = academic_fixture
    client, token = login_student(f)
    f.overrides[target] = (
        httpx.Response(400, json={
            "code": code, "message": "private-fixture body", "details": "private-fixture connection",
            "hint": "private-fixture academic record",
        }, headers={"x-private-header": "private-fixture header"})
        if code is not None else httpx.ConnectError("private-fixture connection string")
    )
    result = send(client, token, payload)
    assert result.status_code == 503
    assert result.json == {"error": "Chat is temporarily unavailable. Try again later."}
    expected = f"Database query failed operation={operation}"
    if code_logged:
        expected += f" code={code}"
    records = [record for record in caplog.records if record.name == "campus_ai.database"]
    messages = [expected]
    if operation == "auth.profile":
        messages.append("Database operation failed operation=session.resolve phase=auth_profile "
                        "reason=upstream_unavailable code=unavailable")
    assert [record.getMessage() for record in records] == messages
    assert records[0].exc_info is None
    assert "private-fixture" not in caplog.text and "synthetic-private-access" not in caplog.text
    assert not f.calls


def test_local_academic_access_uses_chat_quota_without_requiring_groq(academic_fixture):
    f = academic_fixture
    f.app.config.update(
        GROQ_API_KEY=None, AI_PROVIDER_TOKENS_DAILY_LIMIT=1, AI_ACCOUNT_DAILY_LIMIT=1,
    )
    client, token = login_student(f)
    assert b'id="show-grades"' in client.get("/", base_url=HOST).data
    assert send(client, "", academic()).status_code == 400
    f.db.down = True
    assert send(client, token, academic()).status_code == 503
    assert not academic_reads(f)
    f.db.down = False
    assert send(client, token, academic()).status_code == 200
    assert send(client, token, academic()).status_code == 429
    assert f.db.counters[("global", "global")] == 1
    assert f.db.counters["provider"] == 0 and f.db.tokens == 0 and not f.calls
    assert [item[0] for item in academic_reads(f)] == ["students", "grades"]


def test_local_turns_never_enter_groq_payload_or_public_context(academic_fixture):
    f = academic_fixture
    client, token = login_student(f)
    initial = send(client, token, {"message": "Suggest a study habit."})
    public_context = initial.json["context"]
    args = {"message": "Show my grades.", "context": public_context}
    assert send(client, token, args).json.keys() == {"academic"}
    assert send(client, token, academic("get_my_profile")).json.keys() == {"academic"}
    assert len(f.calls) == f.db.counters["provider"] == 1
    following = send(client, token, {"message": "Can you suggest another?", "context": public_context})
    assert following.status_code == 200
    payload = json.dumps(f.calls, ensure_ascii=False)
    for private in (
        str(STUDENT_ID), STUDENT_KEYS[STUDENT_ID], "Synthetic UTS Assessment", "Synthetic Private Course",
        "Synthetic Student A", "DEMO-PRIVATE-NIM-A", "Show my grades.", "synthetic-private-access",
        "synthetic-private-refresh", "get_my_grades", "get_my_profile",
    ):
        assert private not in payload
    assert f.calls[-1]["messages"][1]["content"] == "Suggest a study habit."
    assert len(f.calls[-1]["messages"]) == 4
    assert f.db.counters["provider"] == 2


def test_provider_cannot_dispatch_valid_academic_function_for_a_student(academic_fixture):
    f = academic_fixture
    client, token = login_student(f)
    f.replies.append(completion(tool=("get_my_grades", "{}")))
    assert send(client, token).status_code == 502
    assert len(f.calls) == 1
    assert all(item["function"]["name"] != "get_my_grades" for item in f.calls[0]["tools"])
    assert not academic_reads(f)


def test_recognized_surabaya_campus_is_resolved_without_groq(academic_fixture):
    f = academic_fixture
    f.campuses.append({"id": "10000000-0000-4000-8000-000000000013", "code": "TEST-SBY", "name": "Surabaya"})
    campus_id = f.campuses[-1]["id"]
    f.classrooms.append({
        "room_code": "F101", "name": "Fixture Room", "directions": "Fixture text",
        "campus_id": campus_id, "buildings": {"code": "F", "name": "Fixture Building"},
    })
    guest = f.app.test_client()
    result = send(guest, open_chat(guest), {"message": "Di mana ruang F101 di Telkom University Surabaya?"})
    assert result.status_code == 200 and result.json["references"]
    assert result.json["references"][0]["campus"] == "Surabaya"
    assert "Fixture text" in result.json["answer"]
    assert not f.calls and f.db.counters["provider"] == 0
    reads = {table: params for table, params, _ in f.reads}
    assert reads["campuses"]["code"] == "not.ilike.DEMO-*"
    assert set(reads) == {"campuses", "classrooms"}
    assert reads["classrooms"]["room_code"] == "ilike.F101"
    assert reads["classrooms"]["campus_id"] == f"eq.{campus_id}"


@pytest.mark.parametrize("message,label", [
    ("Di mana ruang F101 di Telkom University Surabaya?", "Surabaya"),
    ("Where is F101 at Telkom University Surabaya?", "Surabaya"),
    ("Where is F101 at campus Atlantis?", "Atlantis"),
    ("Where is F101 at Telkom University Atlantis?", "Atlantis"),
])
def test_unavailable_named_campus_does_not_request_clarification(academic_fixture, message, label):
    f = academic_fixture
    guest = f.app.test_client()
    result = send(guest, open_chat(guest), {"message": message})
    assert result.status_code == 200
    answer = result.json["answer"]
    assert label in answer and ("belum tersedia" in answer or "don't have reviewed" in answer)
    assert not result.json["references"] and not f.calls and "?" not in answer
    assert [item[0] for item in f.reads] == ["campuses"]


def test_recognized_campus_filters_retrieval_and_room_without_a_match(academic_fixture):
    f = academic_fixture
    f.articles.append(article("Fixture library", campus=NORTH))
    guest = f.app.test_client()
    result = send(guest, open_chat(guest), {"message": "Where is room F999 at Fixture North?"})
    assert result.status_code == 200
    assert "couldn't find a matching room" in result.json["answer"] and "Fixture North" in result.json["answer"]
    assert len(f.calls) == f.db.counters["provider"] == 0
    assert f.reads[-1][0] == "classrooms" and f.reads[-1][1]["campus_id"] == f"eq.{NORTH}"


@pytest.fixture
def decimal_rooms(academic_fixture):
    fixture = academic_fixture
    fixture.classrooms.extend(
        {"room_code": code, "name": "Synthetic room", "directions": marker, "campus_id": campus,
         "buildings": {"code": "FIX", "name": "Synthetic wing"}}
        for code, marker, campus in (
            ("2.05", "Green corridor", NORTH), ("2.050", "Blue corridor", NORTH),
            ("VX4.02", "Gold corridor", NORTH), ("2.05", "Separate campus corridor", SOUTH),
        )
    )
    return fixture


@pytest.mark.parametrize(("message", "code", "marker"), [
    ("Where is classroom 2.05 in Fixture North?", "2.05", "Green corridor"),
    ("Di mana ruang nomor 2.050 di Fixture North?", "2.050", "Blue corridor"),
    ("Directions to room VX4.02 at Fixture North.", "VX4.02", "Gold corridor"),
    ("Where is room 2.0 in Fixture North?", "2.0", None),
    ("Where is room VX4 in Fixture North?", "VX4", None),
])
def test_classroom_identifier_keeps_exact_digits_and_campus(decimal_rooms, message, code, marker):
    f = decimal_rooms
    guest = f.app.test_client()
    result = send(guest, open_chat(guest), {"message": message})
    assert result.status_code == 200 and not f.calls
    assert [params["room_code"] for table, params, _ in f.reads if table == "classrooms"] == [f"ilike.{code}"]
    if marker:
        assert marker in result.json["answer"]
        assert len(result.json["references"]) == 1
        assert result.json["references"][0]["campus"] == "Fixture North"
    else:
        assert "couldn't find a matching room" in result.json["answer"]
        assert not result.json["references"]


@pytest.mark.parametrize(("message", "status", "snippet"), [
    ("Where is room 2.05?", 200, "Which campus"),
    ("Where is classroom 2.05 at Fixture North or Fixture South?", 400, "one campus"),
    ("Where is room 2.05 or 2.050 at Fixture North?", 200, "Which room code"),
])
def test_decimal_room_does_not_guess_scope(decimal_rooms, message, status, snippet):
    f = decimal_rooms
    guest = f.app.test_client()
    result = send(guest, open_chat(guest), {"message": message})
    assert result.status_code == status
    assert snippet in (result.json.get("answer") or result.json["error"])
    assert not f.calls and all(table != "classrooms" for table, *_ in f.reads)


@pytest.mark.parametrize("message", [
    "What does a GPA of 2.05 mean?",
    "Explain how to multiply 2.05 by 4.",
    "Where in a classroom would you teach rounding a value like 2.05?",
])
def test_unrelated_decimal_is_not_a_classroom_code(decimal_rooms, message):
    f = decimal_rooms
    guest = f.app.test_client()
    result = send(guest, open_chat(guest), {"message": message, "campus": "Fixture North"})
    assert result.status_code == 200 and not result.json["references"]
    assert all(table != "classrooms" for table, *_ in f.reads)


def test_public_tool_cannot_turn_an_educational_decimal_into_a_room(decimal_rooms):
    f = decimal_rooms
    f.replies.append(completion(tool=("find_classroom", '{"query":"2.05"}')))
    guest = f.app.test_client()
    result = send(guest, open_chat(guest), {"message": "Explain decimal multiplication with 2.05.",
                                          "campus": "Fixture North"})
    assert result.status_code == 200 and not result.json["references"]
    assert all(table != "classrooms" for table, *_ in f.reads)


def test_campus_mentioned_in_question_cannot_replace_explicit_filter(academic_fixture):
    f = academic_fixture
    guest = f.app.test_client()
    result = send(guest, open_chat(guest), {"message": "Where is room F999 at Fixture South?", "campus": "FIX-N"})
    assert result.status_code == 400 and "conflicts" in result.json["error"]
    assert not f.calls and all(item[0] == "campuses" for item in f.reads)
