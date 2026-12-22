from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from threading import Event, Lock
from time import time
from uuid import uuid4

import httpx
import pytest

from app import create_app
from app.auth_service import AuthUnavailable, SupabaseAuth
from app.conversation_service import CONVERSATION_COLUMNS, MESSAGE_COLUMNS
from app.session_service import session_hash
from test_academic_chat import STUDENT_B, academic_fixture, login_student
from test_ai_chat import completion, open_chat, send
from test_auth import HOST, STUDENT_ID, session_cookie, setup


BASE = "/api/conversations"
SQL_FILE = Path("supabase/migrations/20261130000600_chat_history.sql")


class HistoryDatabase:
    """Shared in-memory storage behind the real SDK and restricted function call boundaries."""

    def __init__(self):
        self.conversations = {}
        self.messages = []
        self.calls = []
        self.locks = {}
        self.down = self.commit_fails = self.rest_down = False
        self.clock = datetime(2026, 12, 1, tzinfo=timezone.utc)

    def now(self):
        self.clock += timedelta(microseconds=1)
        return self.clock.isoformat()

    def rest(self, student, request):
        if self.rest_down:
            return httpx.Response(503, json={"code": "PGRST001", "message": "Synthetic private diagnostic"})
        table = request.url.path.split("/")[-1]
        params = request.url.params
        assert "metadata" not in params["select"] and params["select"] not in ("", "*")
        if table == "messages":
            assert request.method == "GET" and params["select"] == MESSAGE_COLUMNS
            conversation_id = params["conversation_id"].removeprefix("eq.")
            owned = self.conversations.get(conversation_id, {}).get("user_id") == str(student)
            rows = [m for m in self.messages if owned and m["conversation_id"] == conversation_id]
            assert params["order"] == "created_at.desc,id.desc"
            rows.sort(key=lambda row: (row["created_at"], row["id"]), reverse=True)
        elif request.method == "POST":
            assert params["select"] == CONVERSATION_COLUMNS
            body = json.loads(request.content)
            assert set(body) == {"title"}
            identifier = str(uuid4())
            stamp = self.now()
            self.conversations[identifier] = {
                "id": identifier, "user_id": str(student), "title": body["title"],
                "created_at": stamp, "updated_at": stamp,
            }
            rows = [self.conversations[identifier]]
        else:
            assert params["user_id"] == f"eq.{student}"
            rows = [row for row in self.conversations.values() if row["user_id"] == str(student)]
            if "id" in params:
                rows = [row for row in rows if params["id"] == f"eq.{row['id']}"]
            elif request.method == "GET":
                assert params["order"] == "updated_at.desc,id.desc"
                rows.sort(key=lambda row: (row["updated_at"], row["id"]), reverse=True)
            if rows and request.method == "PATCH":
                body = json.loads(request.content)
                assert set(body) == {"title"}
                rows[0]["title"] = body["title"]
            elif rows and request.method == "DELETE":
                identifier = rows[0]["id"]
                del self.conversations[identifier]
                self.messages[:] = [m for m in self.messages if m["conversation_id"] != identifier]
        offset, limit = int(params.get("offset", 0)), int(params.get("limit", 51))
        projection = params["select"].split(",")
        return httpx.Response(200, json=[{key: row[key] for key in projection} for row in rows[offset:offset + limit]])

    @contextmanager
    def transaction(self, dsn, ca, role, *, operation, passthrough):
        assert (dsn, ca, role, operation) == (
            "postgresql://mock-history", "/fixture/ca.pem", "campus_chat_app", "history.turn",
        )
        assert passthrough
        if self.down:
            raise AuthUnavailable()
        conn = HistoryConnection(self)
        try:
            yield conn
            if conn.staged:
                if self.commit_fails:
                    raise AuthUnavailable()
                self.messages.extend(conn.staged)
                identifier = conn.staged[0]["conversation_id"]
                self.conversations[identifier]["updated_at"] = self.now()
        finally:
            if conn.lock:
                conn.lock.release()

    def make_message(self, identifier, request_id, kind, role, content, fingerprint=None, campus=None, references=None):
        return {
            "id": str(uuid4()), "conversation_id": identifier, "turn_id": request_id,
            "kind": kind, "role": role, "content": content, "created_at": self.now(),
            "metadata": {"fingerprint": fingerprint, "campus_key": campus},
            "display_references": references,
        }


class HistoryConnection:
    def __init__(self, db):
        self.db = db
        self.lock = None
        self.staged = []
        self.value = None

    def execute(self, sql, parameters):
        reminder = "append_reminder_turn" in sql
        if reminder:
            student, identifier, request_id, fingerprint, question, answer = parameters
            parameters = student, identifier, request_id, fingerprint, None, question, answer, "[]"
        student, identifier, request_id, fingerprint, campus = parameters[:5]
        identifier, request_id = str(identifier), str(request_id)
        db = self.db
        db.calls.append((sql, parameters))
        owned = db.conversations.get(identifier, {}).get("user_id") == str(student)
        messages = [m for m in db.messages if m["conversation_id"] == identifier and m["kind"] is not None]
        if "begin_chat_turn" in sql:
            if not owned:
                self.value = {"status": "missing"}
                return self
            lock = db.locks.setdefault(identifier, Lock())
            if not lock.acquire(blocking=False):
                self.value = {"status": "busy"}
                return self
            self.lock = lock
            pair = [m for m in messages if m["turn_id"] == request_id]
            if pair:
                user, assistant = pair
                self.value = ({"status": "saved", "kind": assistant["kind"], "answer": assistant["content"],
                               "references": assistant["display_references"]}
                              if user["metadata"]["fingerprint"] == fingerprint else {"status": "conflict"})
            else:
                turns = [[u["content"], a["content"]] for u, a in zip(messages[::2], messages[1::2])
                         if u["kind"] == "public" and u["metadata"]["campus_key"] == campus]
                self.value = {"status": "ready", "turns": turns[-4:]}
        else:
            assert (reminder or "append_chat_turn" in sql) and self.lock is not None
            self.value = owned
            if owned:
                question, answer, references = parameters[5:]
                kind = "reminder" if reminder else "public" if campus else "academic"
                if kind == "academic":
                    assert question is answer is None and json.loads(references) == []
                    question, answer = "Academic lookup", "Use My academic records for a fresh lookup."
                self.staged = [
                    db.make_message(identifier, request_id, kind, "user", question, fingerprint, campus, []),
                    db.make_message(identifier, request_id, kind, "assistant", answer, references=json.loads(references)),
                ]
        return self

    def fetchone(self):
        return (self.value,)


@pytest.fixture
def history(academic_fixture, monkeypatch):
    fixture = academic_fixture
    fixture.app.config["CHAT_DATABASE_URL"] = "postgresql://mock-history"
    fixture.history_db = HistoryDatabase()
    fixture.history_handler = fixture.history_db.rest
    monkeypatch.setattr("app.conversation_service.restricted_transaction", fixture.history_db.transaction)
    return fixture


def call(client, method, path=BASE, body=None, token=None):
    headers = {} if token is None else {"X-CSRF-Token": token}
    kwargs = {} if body is None else {"json": body}
    return client.open(path, method=method, base_url=HOST, headers=headers, **kwargs)


def new_chat(client, token, title="Fixture conversation"):
    result = call(client, "POST", body={"title": title}, token=token)
    assert result.status_code == 201
    return result.json["conversation"]


def chat(client, token, identifier, question="Fixture question", request_id=None, **fields):
    return call(client, "POST", f"{BASE}/{identifier}/messages", {
        "message": question, "request_id": str(request_id or uuid4()), **fields,
    }, token)


def test_student_sidebar_creation_listing_renaming_and_cascading_deletion(history):
    client, token = login_student(history)
    assert b'data-history-url="/api/conversations"' in client.get("/", base_url=HOST).data
    assert call(client, "GET").json == {"conversations": [], "next_offset": None}
    initial = new_chat(client, token, "  <img src=x onerror=alert(1)>  ")
    identifier = initial["id"]
    assert initial["title"] == "<img src=x onerror=alert(1)>"
    assert set(initial) == {"id", "title", "created_at", "updated_at"}
    path = f"{BASE}/{identifier}"
    assert call(client, "GET", path).json["messages"] == []
    rename = call(client, "PATCH", path, {"title": "Renamed fixture"}, token)
    assert rename.json["conversation"]["title"] == "Renamed fixture"
    newer = new_chat(client, token)
    first = call(client, "GET", f"{BASE}?limit=1")
    assert first.headers["Cache-Control"] == "no-store"
    assert first.json == {"conversations": [newer], "next_offset": 1}
    assert call(client, "GET", f"{BASE}?limit=1&offset=1").json["conversations"] == [rename.json["conversation"]]
    assert not history.calls and not history.db.rows
    assert chat(client, token, identifier).status_code == 200
    assert len(history.history_db.messages) == 2
    assert call(client, "DELETE", path, token=token).status_code == 204
    assert call(client, "GET", path).status_code == 404
    assert not history.history_db.messages
    assert len(history.calls) == 1


def test_student_b_foreign_operations_share_the_missing_response(history):
    one, a_token = login_student(history)
    two, b_token = login_student(history, "student02@campus.example")
    a, b = new_chat(one, a_token), new_chat(two, b_token)
    for client, token, own, other in ((one, a_token, a, b), (two, b_token, b, a)):
        assert call(client, "GET").json["conversations"] == [own]
        for method, body in (("GET", None), ("PATCH", {"title": "Foreign rename"}), ("DELETE", None)):
            foreign = call(client, method, f"{BASE}/{other['id']}", body, token)
            missing = call(client, method, f"{BASE}/{uuid4()}", body, token)
            assert foreign.status_code == missing.status_code == 404 and foreign.json == missing.json
        assert chat(client, token, other["id"]).status_code == 404
    assert not history.calls and not history.db.rows and not history.history_db.messages
    assert history.history_db.conversations[b["id"]]["user_id"] == str(STUDENT_B)


def test_guest_and_admin_keep_temporary_chat_and_cannot_access_history(history):
    student, token = login_student(history)
    identifier = new_chat(student, token)["id"]
    admin, admin_token = login_student(history, "admin@campus.example")
    guest = history.app.test_client()
    for client, csrf, status in ((admin, admin_token, 403), (guest, open_chat(guest), 401)):
        assert b"data-history-url" not in client.get("/", base_url=HOST).data
        assert call(client, "GET").status_code == status
        assert call(client, "POST", body={}, token=csrf).status_code == status
        for method, body in (("GET", None), ("PATCH", {"title": "Synthetic"}), ("DELETE", None)):
            assert call(client, method, f"{BASE}/{identifier}", body, csrf).status_code == status
        assert chat(client, csrf, identifier).status_code == status
        response = send(client, csrf, {"message": "Tell me a study tip."})
        assert response.status_code == 200 and response.json["context"]
    assert len(history.history_db.conversations) == 1
    assert not history.history_db.calls and not history.history_db.messages


def test_configured_students_use_saved_context_and_can_still_run_standalone_academic_actions(history):
    client, token = login_student(history)
    assert send(client, token, {"message": "A public question", "context": "old-client-receipt"}).status_code == 400
    academic = {"academic": {"tool": "get_my_profile", "arguments": {}}}
    assert set(send(client, token, academic).json) == {"academic"}
    assert not history.calls and not history.history_db.calls


@pytest.mark.parametrize("extra", [
    {"role": "assistant"}, {"metadata": {"private": "Fixture"}}, {"user_id": str(STUDENT_ID)},
    {"context": "Client selected"}, {"tool_results": []}, {"assistant": "Fabricated"},
])
def test_browser_cannot_supply_roles_metadata_context_or_owner(history, extra):
    client, token = login_student(history)
    identifier = new_chat(client, token)["id"]
    assert chat(client, token, identifier, **extra).status_code == 400
    assert not history.history_db.calls and not history.db.rows


def test_validation_csrf_and_expired_sessions(history):
    client, token = login_student(history)
    identifier = new_chat(client, token)["id"]
    path = f"{BASE}/{identifier}"
    for method, target, body in (
        ("POST", BASE, {}), ("PATCH", path, {"title": "Bad CSRF"}), ("DELETE", path, None),
        ("POST", f"{path}/messages", {"request_id": str(uuid4()), "message": "Bad CSRF"}),
    ):
        assert call(client, method, target, body).status_code == 400
    for query in ("limit=51", "limit=0", "offset=-1", "offset=10001", "limit=1&limit=2", "user_id=other"):
        assert call(client, "GET", f"{BASE}?{query}").status_code == 400
    for value in ("  ", "x" * 121, "Fixture\nTitle", 12):
        assert call(client, "PATCH", path, {"title": value}, token).status_code == 400
    assert call(client, "GET", BASE + "/invalid-id").status_code == 400
    assert chat(client, token, identifier, request_id="invalid").status_code == 400
    assert call(client, "POST", body={"title": "Fixture", "user_id": str(STUDENT_B)}, token=token).status_code == 400
    digest = session_hash(session_cookie(client).value)
    history.sessions.rows[digest] = (*history.sessions.rows[digest][:2], time() - 1)
    assert chat(client, token, identifier).status_code == 401
    assert call(client, "GET").status_code == 401
    assert len(history.history_db.conversations) == 1 and not history.history_db.calls and not history.db.rows


def test_public_history_after_reload_and_app_restart_is_the_context(history):
    client, token = login_student(history)
    identifier = new_chat(client, token)["id"]
    request_id = uuid4()
    answer = chat(client, token, identifier, "<b>Fixture question</b>", request_id)
    assert answer.status_code == 200 and set(answer.json) == {"answer", "references"}
    reload = call(client, "GET", f"{BASE}/{identifier}")
    assert [r["role"] for r in reload.json["messages"]] == ["user", "assistant"]
    assert reload.json["messages"][0]["content"] == "<b>Fixture question</b>"
    assert all("metadata" not in row and "turn_id" not in row for row in reload.json["messages"])

    restarted = create_app(dict(history.app.config), session_store=history.sessions, auth_service=SupabaseAuth())
    other = restarted.test_client()
    other.set_cookie("__Host-campus_session", session_cookie(client).value, domain="campus.test")
    after_restart = call(other, "GET", f"{BASE}/{identifier}")
    assert after_restart.json == reload.json
    next_answer = chat(other, open_chat(other), identifier, "What else?")
    assert next_answer.status_code == 200
    messages = history.calls[-1]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[1]["content"] == "<b>Fixture question</b>"


def test_history_pages_bound_size_keep_order_and_omit_legacy_roles_and_metadata(history):
    client, token = login_student(history)
    identifier = new_chat(client, token)["id"]
    db = history.history_db
    legacy = db.make_message(identifier, None, None, "assistant", "Legacy synthetic text")
    legacy["metadata"] = {"verified": True, "source_url": "javascript:alert(1)"}
    db.messages.append(legacy)
    assert chat(client, token, identifier).status_code == 200
    path = f"{BASE}/{identifier}?limit=2"
    newest = call(client, "GET", path)
    assert newest.json["next_offset"] == 2 and [r["kind"] for r in newest.json["messages"]] == ["public", "public"]
    prior = call(client, "GET", path + "&offset=2")
    assert prior.json["next_offset"] is None
    row, = prior.json["messages"]
    assert row["role"] == row["kind"] == "legacy"
    assert row["content"] == "Legacy synthetic text" and row["references"] == []
    assert "Legacy synthetic text" not in json.dumps(history.calls)


def test_academic_actions_persist_only_markers_and_replay_without_private_records(history):
    client, token = login_student(history)
    identifier = new_chat(client, token)["id"]
    assert chat(client, token, identifier, "Suggest a study habit.").status_code == 200
    private = "Show my grades. Private-synthetic-text"
    request_id = uuid4()
    response = chat(client, token, identifier, private, request_id)
    assert response.status_code == 200 and response.json["academic"]["rows"][0]
    assert chat(client, token, identifier, private, request_id).json == {"replayed": True}
    explicit = call(client, "POST", f"{BASE}/{identifier}/messages", {
        "request_id": str(uuid4()), "academic": {"tool": "get_my_profile", "arguments": {}},
    }, token)
    assert explicit.status_code == 200
    assert chat(client, token, identifier, "Suggest another.").status_code == 200
    stored = call(client, "GET", f"{BASE}/{identifier}").json["messages"]
    markers = [row["content"] for row in stored if row["kind"] == "academic"]
    assert markers == ["Academic lookup", "Use My academic records for a fresh lookup."] * 2
    for forbidden in (private, "DEMO-PRIVATE-NIM", "Synthetic UTS Assessment", "Academic lookup"):
        assert forbidden not in json.dumps(history.calls)
    assert len(history.calls) == history.db.counters["provider"] == 2
    assert history.db.counters[("global", "global")] == 4


def test_context_is_bounded_and_separate_for_campus_filters(history):
    client, token = login_student(history)
    identifier = new_chat(client, token)["id"]
    for index in range(7):
        assert chat(client, token, identifier, f"Fixture question {index}").status_code == 200
    messages = history.calls[-1]["messages"]
    assert len(messages) == 10 and messages[1]["content"] == "Fixture question 2"
    assert chat(client, token, identifier, "More study tips?", campus="FIX-N").status_code == 200
    assert [m["role"] for m in history.calls[-1]["messages"]] == ["system", "user"]
    second = new_chat(client, token)
    assert chat(client, token, second["id"], "Another topic.").status_code == 200
    assert [m["role"] for m in history.calls[-1]["messages"]] == ["system", "user"]


def test_model_input_budget_prunes_whole_saved_turns_before_provider_reservation(history):
    client, token = login_student(history)
    identifier = new_chat(client, token)["id"]
    for index in range(4):
        history.replies.append(completion("y" * 4000))
        assert chat(client, token, identifier, f"Fixture {index} " + "word " * 380).status_code == 200
    assert chat(client, token, identifier, "A short follow-up").status_code == 200
    messages = history.calls[-1]["messages"]
    assert 2 < len(messages) < 10
    assert [m["role"] for m in messages] == ["system"] + ["user", "assistant"] * ((len(messages) - 2) // 2) + ["user"]
    assert not any(m["content"].startswith("Fixture 0 ") for m in messages)


def test_provider_and_database_failures_never_display_or_commit_a_partial_turn(history):
    client, token = login_student(history)
    identifier = new_chat(client, token)["id"]
    request_id = uuid4()
    history.history_db.down = True
    response = chat(client, token, identifier, request_id=request_id)
    assert response.status_code == 503 and not history.calls
    history.history_db.down = False
    history.replies.append(httpx.Response(500, json={"error": {"message": "Sensitive synthetic provider error"}}))
    response = chat(client, token, identifier, request_id=request_id)
    assert response.status_code == 503 and "Sensitive" not in response.get_data(as_text=True)
    assert not history.history_db.messages
    history.history_db.commit_fails = True
    assert chat(client, token, identifier, request_id=request_id).status_code == 503
    assert not history.history_db.messages
    history.history_db.commit_fails = False
    assert chat(client, token, identifier, request_id=request_id).status_code == 200
    assert len(history.history_db.messages) == 2
    history.history_db.rest_down = True
    response = call(client, "GET")
    assert response.status_code == 503 and "diagnostic" not in response.get_data(as_text=True)


def test_concurrent_and_retried_posts_save_one_pair_and_spend_quota_once(history, monkeypatch):
    first, first_token = login_student(history)
    second, second_token = login_student(history)
    identifier = new_chat(first, first_token)["id"]
    request_id = uuid4()
    entered, resume = Event(), Event()
    from app.conversation_routes import public_answer

    def delayed(*args):
        entered.set()
        assert resume.wait(5)
        return public_answer(*args)

    monkeypatch.setattr("app.conversation_routes.public_answer", delayed)
    with ThreadPoolExecutor(1) as worker:
        inflight = worker.submit(chat, first, first_token, identifier, request_id=request_id)
        try:
            assert entered.wait(5)
            concurrent = chat(second, second_token, identifier, request_id=request_id)
            assert concurrent.status_code == 409 and concurrent.headers["Retry-After"] == "1"
        finally:
            resume.set()
        initial = inflight.result(timeout=5)
    assert initial.status_code == 200
    replay = chat(second, second_token, identifier, request_id=request_id)
    assert replay.json == initial.json | {"replayed": True}
    assert chat(second, second_token, identifier, "Changed body", request_id).status_code == 409
    assert len(history.history_db.messages) == 2
    assert history.db.counters["provider"] == history.db.counters[("global", "global")] == 1


def test_deleting_while_the_provider_runs_prevents_a_late_commit(history, monkeypatch):
    first, first_token = login_student(history)
    second, second_token = login_student(history)
    identifier = new_chat(first, first_token)["id"]
    entered, resume = Event(), Event()

    def delayed(*_):
        entered.set()
        assert resume.wait(5)
        return "Fixture reply that will not persist", []

    monkeypatch.setattr("app.conversation_routes.public_answer", delayed)
    with ThreadPoolExecutor(1) as worker:
        inflight = worker.submit(chat, first, first_token, identifier)
        try:
            assert entered.wait(5)
            assert call(second, "DELETE", f"{BASE}/{identifier}", token=second_token).status_code == 204
        finally:
            resume.set()
        assert inflight.result(timeout=5).status_code == 404
    assert not history.history_db.messages


def test_existing_account_quota_covers_persistent_sends_and_excludes_replay_and_management(history):
    history.app.config["AI_ACCOUNT_DAILY_LIMIT"] = "1"
    client, token = login_student(history)
    identifier = new_chat(client, token)["id"]
    request_id = uuid4()
    assert chat(client, token, identifier, request_id=request_id).status_code == 200
    assert chat(client, token, identifier, request_id=request_id).json["replayed"] is True
    denial = chat(client, token, identifier, "Another fixture")
    assert denial.status_code == 429 and int(denial.headers["Retry-After"]) > 0
    assert call(client, "GET", f"{BASE}/{identifier}").status_code == 200
    assert len(history.calls) == 1 and len(history.history_db.messages) == 2


def test_forward_migration_revokes_client_insert_and_limits_the_writer():
    sql = SQL_FILE.read_text().lower()
    assert "drop policy append_own_messages" in sql
    assert "revoke insert (conversation_id, role, content, metadata) on public.messages from authenticated" in sql
    assert "grant select (id, conversation_id, role, content, created_at, kind, display_references)" in sql
    assert "campus_chat_app nologin noinherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls" in sql
    assert sql.count("security definer\nset search_path = ''") == 2
    assert "revoke create on schema campus_private from campus_chat_owner" in sql
    assert "not (select campus_private.is_admin())" in sql
    assert "where turn_id is not null" in sql and "and u.kind = 'public'" in sql


def test_false_success_is_replaced_before_history_commit(history):
    from app.action_reliability import FALLBACK
    from test_ai_chat import completion
    client, token = login_student(history)
    identifier = new_chat(client, token)['id']
    history.replies.append(completion('I have created your reminder.'))
    response = chat(client, token, identifier, question='Explain a public bulletin')
    assert response.status_code == 200
    assert response.json['answer'] == FALLBACK
    assert response.headers['X-Action-Status'] == 'unsupported_action'
    assert response.headers['X-Action-Safeguard'] == 'blocked'
    assert history.history_db.messages[-1]['content'] == FALLBACK
    assert all('I have created' not in row['content'] for row in history.history_db.messages)
    assert len(history.calls) == 1
