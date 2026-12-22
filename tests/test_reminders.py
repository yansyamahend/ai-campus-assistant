from contextlib import contextmanager
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
from uuid import uuid4

import httpx
import pytest
from itsdangerous import TimestampSigner
from psycopg import DatabaseError

from app import create_app
from app import reminder_service as service
from app.ai_service import ChatError
from app.auth_service import SupabaseAuth
from test_academic_chat import STUDENT_B, academic_fixture, login_student
from test_academic_m3 import m3
from test_ai_chat import open_chat, send
from test_ai_rendering import NODE, SCRIPT
from test_auth import HOST, STUDENT_ID, csrf, session_cookie, setup
from test_conversation_history import BASE, call, history, new_chat
from test_demo import enter


FORM = {"title": "Synthetic review", "category": "study",
        "remind_at": "2099-10-08T19:00", "due_at": "2099-10-08T21:00"}


@pytest.fixture
def reminder_api(m3, monkeypatch):
    """Use the real SDK with a scoped, offline REST/RPC double."""
    state = m3
    state.reminder_rows = {}
    state.receipts = set()
    state.reminder_calls = []
    parent = httpx.Client

    class Client(parent):
        def send(self, request, *args, **kwargs):
            target = request.url.path.rsplit("/", 1)[-1]
            if target != "reminders":
                return super().send(request, *args, **kwargs)
            assert request.url.host == "fixture.supabase.co"
            _, (owner, role, _) = state.auth_tokens[request.headers["authorization"]]
            assert role == "student" and owner not in state.inactive
            state.reminder_calls.append((owner, request))
            owner = str(owner)
            params = request.url.params
            body = json.loads(request.content) if request.content else None
            rows = [row for row in state.reminder_rows.values() if row["user_id"] == owner]
            assert params["user_id"] == f"eq.{owner}"
            if "id" in params:
                rows = [row for row in rows if params["id"] == f"eq.{row['id']}"]
            if "category" in params:
                rows = [r for r in rows if params["category"] == f"eq.{r['category']}"]
            if "status" in params:
                assert params["status"] == "eq.pending"
                rows = [row for row in rows if row["status"] == "pending"]
            if "due_at" in params:
                bound = datetime.fromisoformat(params["due_at"].removeprefix("gte."))
                rows = [row for row in rows if datetime.fromisoformat(row["due_at"]) >= bound]
            if request.method == "PATCH":
                assert set(body) in (service.FIELDS, {"status"})
                for row in rows:
                    row.update(body)
            if request.method == "DELETE":
                for row in rows:
                    del state.reminder_rows[row["id"]]
            if request.method == "GET" and "id" not in params:
                assert params["order"] == "status.desc,remind_at.asc,id.asc"
                rows.sort(key=lambda row: (row["status"] != "pending", row["remind_at"], row["id"]))
            offset = int(params.get("offset", 0))
            end = offset + int(params.get("limit", 11))
            return httpx.Response(200, request=request, json=rows[offset:end])

    @contextmanager
    def restricted(dsn, ca, role, *, operation, passthrough):
        assert role == "campus_session_app" and operation == "reminder.create"

        def execute(statement, values):
            assert statement.startswith("select id from campus_private.create_personal_reminder(")
            digest, request_id, title, category, remind_at, due_at = values
            actor = state.sessions.rows[digest][0]
            assert actor not in state.inactive
            receipt = actor, request_id
            replayed = receipt in state.receipts
            full = sum(row["user_id"] == str(actor) for row in state.reminder_rows.values()) >= service.CAPACITY
            if replayed or full:
                class Conflict(DatabaseError):
                    sqlstate = "PT409"
                    diag = SimpleNamespace(message_primary="Reminder request already consumed" if replayed
                                           else "Reminder storage limit reached")

                raise Conflict()
            state.receipts.add(receipt)
            identifier = uuid4()
            state.reminder_rows[str(identifier)] = {
                "id": str(identifier), "user_id": str(actor), "status": "pending",
                "title": title, "category": category, "remind_at": remind_at, "due_at": due_at,
            }
            return SimpleNamespace(fetchone=lambda: (identifier,))

        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(service, "restricted_transaction", restricted)
    monkeypatch.setattr(httpx, "Client", Client)
    return state


def open_page(client):
    response = client.get("/reminders", base_url=HOST)
    assert response.status_code == 200, response.data
    return response, csrf(response)


def form(client, path, token, **fields):
    return client.post(f"/reminders{path}", base_url=HOST, data={"csrf_token": token, **fields})


def review_token(response):
    assert response.status_code == 200
    return re.search(rb'name="ticket" value="([^"]+)"', response.data)[1].decode()


def create(client, token, **fields):
    review = form(client, "/preview", token, **(FORM | fields))
    value = review_token(review)
    assert form(client, "/confirm", token, ticket=value).status_code == 303
    return value


def test_create_edit_cancel_and_confirm_delete(reminder_api):
    f = reminder_api
    client, token = login_student(f)
    page, token = open_page(client)
    assert b"No reminders on this page" in page.data
    assert b"No notifications" in page.data
    preview = form(client, "/preview", token, **(FORM | {"title": '<img src=x onerror="alert(1)">'}))
    ticket = review_token(preview)
    assert b"&lt;img" in preview.data and b"<img src=x" not in preview.data
    assert b"2099-10-08 19:00+07:00" in preview.data and not f.reminder_rows
    assert form(client, "/confirm", token, ticket=ticket).status_code == 303
    identifier = next(iter(f.reminder_rows))
    row = f.reminder_rows[identifier]
    assert row["user_id"] == str(STUDENT_ID) and row["remind_at"] == "2099-10-08T12:00:00+00:00"
    page, _ = open_page(client)
    assert b"&lt;img" in page.data and b"<img src=x" not in page.data
    assert client.get(f"/reminders/{identifier}/edit", base_url=HOST).status_code == 200
    assert form(client, f"/{identifier}/edit", token, **(FORM | {"title": "Updated"})).status_code == 303
    assert row["title"] == "Updated"
    assert form(client, f"/{identifier}/cancel", token).status_code == 303
    assert row["status"] == "cancelled"
    assert form(client, f"/{identifier}/edit", token, **FORM).status_code == 404
    delete_page = client.get(f"/reminders/{identifier}/delete", base_url=HOST)
    assert b"Delete permanently" in delete_page.data and identifier in f.reminder_rows
    deletion = review_token(delete_page)
    assert form(client, "/delete", token, ticket=deletion).status_code == 303 and not f.reminder_rows
    assert form(client, "/confirm", token, ticket=ticket).status_code == 409 and not f.reminder_rows


def test_cross_student_access_and_mass_assignment(reminder_api):
    f = reminder_api
    first, first_token = login_student(f)
    create(first, first_token, title="Private A reminder")
    identifier = next(iter(f.reminder_rows))
    other, token = login_student(f, "student02@campus.example")
    assert b"Private A reminder" not in open_page(other)[0].data
    for action in ("edit", "delete"):
        assert other.get(f"/reminders/{identifier}/{action}", base_url=HOST).status_code == 404
    assert form(other, f"/{identifier}/edit", token, **FORM).status_code == 404
    assert form(other, f"/{identifier}/cancel", token).status_code == 404
    assert form(first, "/preview", first_token, user_id=str(STUDENT_B), **FORM).status_code == 400
    assert form(first, f"/{identifier}/edit", first_token, user_id=str(STUDENT_B), **FORM).status_code == 400
    assert f.reminder_rows[identifier]["title"] == "Private A reminder"


@pytest.mark.parametrize("mode,status", [("guest", 303), ("admin", 403), ("demo", 200)])
def test_nonstudent_reminders_and_demo_boundaries(reminder_api, mode, status):
    f = reminder_api
    if mode == "admin":
        client, token = login_student(f, "admin@campus.example")
    else:
        client = f.app.test_client()
        token = enter(client) if mode == "demo" else open_chat(client)
    page = client.get("/reminders", base_url=HOST)
    assert page.status_code == status
    if mode == "demo":
        assert b"Fictional examples" in page.data and b"New reminder" not in page.data
    denied = form(client, "/preview", token, **FORM)
    assert denied.status_code == (403 if mode == "admin" else 303)
    assert form(client, "/confirm", token, ticket="fake").status_code == denied.status_code
    out = send(client, token, {"message": "Show my upcoming reminders."})
    assert out.status_code == {"demo": 200, "guest": 401, "admin": 403}[mode]
    if mode == "demo":
        assert "Fictional" in out.json["reminder"]["rows"][0][0]
        assert send(client, token, {"message": "Ingatkan saya belajar Alpro besok jam 19.00."}).status_code == 403
    assert not f.reminder_calls and not f.calls


def test_confirm_requires_csrf_and_session_binding(reminder_api, monkeypatch):
    f = reminder_api
    first, token = login_student(f)
    stamp = TimestampSigner.get_timestamp
    advance = 0

    def clock(signer):
        return stamp(signer) + (advance if signer.salt == b"campus-reminder-confirmation-v1" else 0)

    monkeypatch.setattr(TimestampSigner, "get_timestamp", clock)
    proof = review_token(form(first, "/preview", token, **FORM))
    same_student_other_session, other_token = login_student(f)
    assert form(same_student_other_session, "/confirm", other_token, ticket=proof).status_code == 400
    assert form(first, "/confirm", "forged", ticket=proof).status_code == 400
    assert form(first, "/confirm", token, ticket=proof + "a").status_code == 400
    assert form(first, "/confirm", token, ticket=proof, title="tampered").status_code == 400
    advance = service.TICKET_TTL + 1
    assert form(first, "/confirm", token, ticket=proof).status_code == 400
    assert not f.reminder_rows


def test_active_session_is_required_at_confirmation(reminder_api):
    f = reminder_api
    client, token = login_student(f)
    proof = review_token(form(client, "/preview", token, **FORM))
    f.inactive.add(STUDENT_ID)
    response = form(client, "/confirm", token, ticket=proof)
    assert response.status_code == 303 and response.location == "/login"
    assert not f.reminder_rows


def test_bounded_list_and_capacity(reminder_api):
    f = reminder_api
    client, token = login_student(f)
    for n in range(service.CAPACITY):
        identifier = str(uuid4())
        f.reminder_rows[identifier] = {
            "id": identifier, "user_id": str(STUDENT_ID), "title": f"Capacity fixture {n}",
            "category": "study", "status": "pending",
            "remind_at": "2099-10-08T12:00:00+00:00", "due_at": "2099-10-08T12:00:00+00:00",
        }
    assert b"Next" in open_page(client)[0].data
    final = client.get("/reminders?page=5", base_url=HOST)
    assert final.data.count(b"<h3>Capacity fixture") == 10 and b">Next<" not in final.data
    for url in ("?page=6", "?page=1&page=2", "?user_id=forged"):
        assert client.get("/reminders" + url, base_url=HOST).status_code == 400
    proof = review_token(form(client, "/preview", token, **FORM))
    assert form(client, "/confirm", token, ticket=proof).status_code == 409
    assert len(f.reminder_rows) == service.CAPACITY


@pytest.mark.parametrize("value", ["2099-02-29T19:00", "2099-10-08T24:01", "2102-01-01T00:00",
                                  "2099-10-08T19:00Z", "2099-10-08T19:00+07:00", "09/10/2099 19:00", "infinity"])
def test_timestamp_validation(value):
    with pytest.raises(ChatError):
        service.local_time(value)


def test_timezone_conversion_dates_and_status():
    now = datetime(2026, 12, 2, 0, 30, tzinfo=service.WIB)
    intent = service.reminder_intent("Ingatkan saya belajar Alpro besok jam 19.00.")
    assert intent.tool == "create_my_reminder"
    payload = service.parse_chat_detail(intent.detail, now)
    assert payload == {"title": "belajar Alpro", "category": "study",
                       "remind_at": "2026-12-03T12:00:00+00:00", "due_at": "2026-12-03T12:00:00+00:00"}
    assert service.display(payload["remind_at"]) == "2026-12-03 19:00+07:00"
    due = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    row = payload | {"status": "pending", "remind_at": (due - timedelta(hours=1)).isoformat()}
    assert service.indicators(row, due - timedelta(hours=2)) == "Upcoming"
    assert service.indicators(row, due - timedelta(minutes=1)) == "Due"
    assert service.indicators(row, due + timedelta(minutes=1)) == "Overdue"
    assert service.indicators(row | {"status": "cancelled"}, due) == "Cancelled"
    with pytest.raises(ChatError):
        service.form_payload(FORM | {"due_at": "2099-10-08T18:59"})


@pytest.mark.parametrize("detail", ["study tomorrow", "study tomorrow morning", "study 02/12 at 19:00",
                                    "study today or tomorrow at 19:00", "study tomorrow at 07:00 PM or 08:00 PM",
                                    "study tomorrow at 19:00 UTC", "study tomorrow at 29:00"])
def test_ambiguous_chat_dates_are_rejected(detail):
    with pytest.raises(ChatError):
        service.parse_chat_detail(detail, datetime(2026, 12, 2, tzinfo=service.WIB))


@pytest.mark.parametrize("question,title,utc", [
    ("Ingatkan saya belajar Python besok jam 19.00.", "belajar Python", "2026-12-03T12:00:00+00:00"),
    ("besok ingatkan gua belajar cpp jam 6 pagi", "belajar cpp", "2026-12-02T23:00:00+00:00"),
    ("Tolong ingetin aku belajar Alpro besok jam 7 malam.", "belajar Alpro", "2026-12-03T12:00:00+00:00"),
    ("Ingatkan gue belajar SQL lusa jam 8 pagi.", "belajar SQL", "2026-12-04T01:00:00+00:00"),
    ("Buatkan pengingat belajar Python besok pukul 19.30.", "belajar Python", "2026-12-03T12:30:00+00:00"),
    ("Remind me to study Python tomorrow at 7 PM.", "study Python", "2026-12-03T12:00:00+00:00"),
    ("Tomorrow, remind me at 07:00 PM to study Python.", "study Python", "2026-12-03T12:00:00+00:00"),
    ("  Tolong,\tbesok, ingetin gw pukul 3 sore belajar Alpro  ! ", "belajar Alpro", "2026-12-03T08:00:00+00:00"),
    ("Ingatkan aku belajar Python pukul 12 siang besok.", "belajar Python", "2026-12-03T05:00:00+00:00"),
    ("Ingatkan aku besok belajar Python jam 12 malam.", "belajar Python", "2026-12-02T17:00:00+00:00"),
    ("Remind me on 2026-12-04 to study at 12 AM.", "study", "2026-12-03T17:00:00+00:00"),
])
def test_informal_reminders_preview_before_write_and_use_wib(reminder_api, monkeypatch, question, title, utc):
    f = reminder_api
    monkeypatch.setattr(service, "now_wib", lambda: datetime(2026, 12, 1, 19, tzinfo=timezone.utc))
    client, token = login_student(f)
    response = send(client, token, {"message": question})
    assert response.status_code == 200
    assert response.json["reminder"]["rows"][0][:3] == [title, service.display(utc), service.display(utc)]
    assert not f.calls and not f.reminder_rows and "context" not in response.json
    proof = response.json["reminder"]["ticket"]
    saved = form(client, "/confirm", token, ticket=proof)
    assert saved.status_code == 303
    assert [(row["title"], row["remind_at"]) for row in f.reminder_rows.values()] == [(title, utc)]


@pytest.mark.parametrize("question", [
    "Tampilkan reminder gua.", "Apa saja pengingat saya?", "Could you show my upcoming reminders?",
])
def test_informal_list_requests_stay_local(reminder_api, question):
    client, token = login_student(reminder_api)
    create(client, token, title="Private list fixture")
    response = send(client, token, {"message": question})
    assert response.status_code == 200
    assert response.json["reminder"]["rows"][0][0] == "Private list fixture"
    assert not reminder_api.calls and "context" not in response.json


@pytest.mark.parametrize("question", [
    "Besok ingatkan gua belajar cpp jam 6",
    "Tolong ingetin aku belajar Alpro besok jam 12 pagi",
    "Ingatkan gue belajar SQL lusa jam 9 sore",
    "Tolong ingetin aku belajar besok jam 19:30 WITA",
    "Ingatkan gue belajar SQL lusa jam 18:00 pagi",
    "Ingatkan gue belajar SQL lusa jam 8 atau 9 malam",
    "Ingatkan aku hari ini atau besok belajar jam 19:00",
    "Next Monday, remind me to study at 7 PM",
    "Remind me to study at 7 PM",
    "Remind me when I get home",
    "Remind me to study after tomorrow at 7 PM",
    "Ingatkan aku belajar setiap hari besok jam 7 malam",
    "Besok ingetin aku jam 7 malam",
    "Show my reminders for tomorrow",
    "Tampilkan reminder gua yang sudah dibatalkan",
])
def test_clear_unsupported_requests_receive_local_clarification(reminder_api, question):
    client, token = login_student(reminder_api)
    response = send(client, token, {"message": question})
    assert response.status_code == 200
    assert response.json["reminder"]["message"]
    assert "ticket" not in response.json["reminder"] and "context" not in response.json
    assert not reminder_api.calls and not reminder_api.reminder_rows


@pytest.mark.parametrize("question", [
    "Jangan ingatkan saya besok jam 7 malam",
    "Besok jangan ingetin gua belajar jam 6 pagi",
    "Please don't remind me to study tomorrow at 7 PM",
    "If I said remind me to study tomorrow at 7 PM, what would happen?",
    "Seandainya besok ingatkan saya belajar jam 7 malam",
    '"Besok ingatkan gua belajar cpp jam 6 pagi"',
    "“Ingatkan saya belajar Python besok jam 19.00.” adalah contoh",
    "Apa itu pengingat saya?",
    "How do I set a reminder?",
    "Remind me how the reminder feature works",
    "Create a reminder app for me",
    "Show reminder settings",
    "Tampilkan pengingat untuk pengguna lain",
])
def test_negations_examples_and_informational_questions_are_not_reminder_actions(question):
    if question == "Tampilkan pengingat untuk pengguna lain":
        assert service.reminder_intent(question) == service.ReminderIntent("get_my_reminders", "filter", "id")
    else:
        assert service.reminder_intent(question) is None


def test_confirmation_conflicts_offer_distinct_recovery(reminder_api):
    f = reminder_api
    client, token = login_student(f)
    proof = create(client, token)
    replay = form(client, "/confirm", token, ticket=proof)
    assert replay.status_code == 409 and b"This confirmation has already been used" in replay.data
    assert b'href="/reminders#personal-reminders"' in replay.data
    assert proof.encode() not in replay.data and len(f.reminder_rows) == 1
    for _ in range(service.CAPACITY - 1):
        create(client, token)
    preview = form(client, "/preview", token, **FORM)
    assert b"reminder_confirmation.js" in preview.data and b"data-reminder-confirmation" in preview.data
    full = form(client, "/confirm", token, ticket=review_token(preview))
    assert full.status_code == 409 and b"You have reached the 50-reminder limit" in full.data
    assert b"already been used" not in full.data and b'href="/reminders#personal-reminders"' in full.data
    assert len(f.reminder_rows) == service.CAPACITY


@pytest.mark.parametrize("code", ["PT409", "23505"])
def test_unclassified_conflict_does_not_claim_success_or_expose_database_details(reminder_api, monkeypatch, code):
    class Conflict(DatabaseError):
        sqlstate = code
        diag = SimpleNamespace(message_primary="Unexpected private diagnostic")

    def restricted(*args, **kwargs):
        raise Conflict()

    client, token = login_student(reminder_api)
    proof = review_token(form(client, "/preview", token, **FORM))
    monkeypatch.setattr(service, "restricted_transaction", restricted)
    result = form(client, "/confirm", token, ticket=proof)
    assert result.status_code == 409 and b"could not be saved with this confirmation" in result.data
    assert b"Unexpected private diagnostic" not in result.data and not reminder_api.reminder_rows


@pytest.mark.skipif(not NODE, reason="Node is needed for confirmation submit behavior")
def test_confirmation_disables_buttons_and_blocks_duplicate_submit():
    script = r"""
      const assert = require("node:assert/strict");
      const fs = require("node:fs");
      const vm = require("node:vm");
      const handlers = {};
      const button = () => ({disabled: false, dataset: {}});
      const save = button();
      const dismiss = button();
      const alreadyDisabled = {...button(), disabled: true};
      const fields = [{name: "ticket"}, {name: "csrf_token"}];
      const status = {textContent: "", dataset: {pendingMessage: "Saving…"}};
      const form = {
        matches: (selector) => selector === "form[data-reminder-confirmation]",
        dataset: {},
        querySelector: (selector) => {
          assert.equal(selector, "[role=status]");
          return status;
        },
        querySelectorAll: (selector) => {
          const buttons = [save, dismiss, alreadyDisabled];
          return buttons.filter((b) => selector === "button:enabled" ? !b.disabled :
            b.dataset.disabledByConfirmation === "true");
        }
      };
      const unrelated = {matches: () => false};
      const sandbox = {
        document: {addEventListener: (name, handler) => { handlers[name] = handler; },
          querySelectorAll: () => [form]},
        window: {addEventListener: (name, handler) => { handlers[name] = handler; }}
      };
      vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
      const submit = (target, defaultPrevented = false) => {
        const event = {target, defaultPrevented, preventDefault() { this.defaultPrevented = true; }};
        handlers.submit(event);
        return event.defaultPrevented;
      };
      assert.equal(submit(unrelated), false);
      assert.equal(submit(form, true), true);
      assert.equal(save.disabled, false);
      assert.equal(submit(form), false);
      assert.equal(save.disabled, true);
      assert.equal(dismiss.disabled, true);
      assert.equal(status.textContent, "Saving…");
      assert.equal(submit(form), true);
      assert(fields.every((field) => !field.disabled));
      handlers.pageshow({persisted: true});
      assert.equal(save.disabled, false);
      assert.equal(dismiss.disabled, false);
      assert.equal(alreadyDisabled.disabled, true);
      assert.equal(status.textContent, "");
      assert.equal(submit(form), false);
    """
    result = subprocess.run([NODE, "-e", script, str(Path(SCRIPT).with_name("reminder_confirmation.js"))],
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr


def test_automatic_reminders_follow_owned_academic_changes(reminder_api):
    f = reminder_api
    client, _ = login_student(f)
    page, _ = open_page(client)
    assert b"Simulated academic records" in page.data
    assert b"Fixture task 304" in page.data and b"2026-12-01 00:00" in page.data
    assert b"Fixture task 303" not in page.data and b"Fixture task 307" not in page.data
    assert b"Exam" in page.data and b"Class" in page.data
    row = next(row for row in f.assignments[STUDENT_ID] if row["title"] == "Fixture task 304")
    row["due_at"] = "2026-12-03T14:00:00+00:00"
    assert b"2026-12-03 21:00" in open_page(client)[0].data
    row["student_assignments"][0]["status"] = "graded"
    assert b"Fixture task 304" not in open_page(client)[0].data
    f.assignments[STUDENT_ID].append(f.assignments[STUDENT_B][0])
    page, _ = open_page(client)
    assert b"Automatic academic reminders are temporarily unavailable" in page.data
    assert b"Fixture task 307" not in page.data


def test_local_chat_preview_list_and_provider_isolation(reminder_api):
    f = reminder_api
    f.campuses = []
    client, token = login_student(f)
    control = send(client, token, {"message": "Summarize a public topic."})
    assert control.status_code == 200
    context = control.json["context"]
    missing = send(client, token, {"message": "Ingatkan saya belajar Alpro besok.", "context": context})
    assert missing.status_code == 200 and "ticket" not in missing.json["reminder"]
    draft = send(client, token, {"message": "Ingatkan saya private-reminder besok jam 19.00.", "context": context})
    assert draft.status_code == 200 and not f.reminder_rows and "context" not in draft.json
    assert form(client, "/confirm", token, ticket=draft.json["reminder"]["ticket"]).status_code == 303
    listed = send(client, token, {"message": "Tampilkan reminder saya.", "context": context})
    assert listed.json["reminder"]["rows"][0][0] == "private-reminder"
    assert "context" not in listed.json
    assert send(client, token, {"message": "Continue the public topic.", "context": context}).status_code == 200
    assert len(f.calls) == 2 and "private-reminder" not in json.dumps(f.calls)
    assert not any(
        tool["function"]["name"] in {"get_my_reminders", "create_my_reminder"}
        for payload in f.calls for tool in payload["tools"]
    )


def test_private_reminder_turns_are_saved_once_and_never_enter_model_context(reminder_api, history):
    f = reminder_api
    student, token = login_student(f)
    other, other_token = login_student(f, "student02@campus.example")
    identifier = new_chat(student, token)["id"]
    path = f"{BASE}/{identifier}/messages"
    body = {"message": "Remind me to work on private-title tomorrow at 19:00.", "request_id": str(uuid4())}
    assert call(other, "POST", path, body, other_token).status_code == 404
    draft = call(student, "POST", path, body, token)
    duplicate = call(student, "POST", path, body, token)
    assert draft.status_code == duplicate.status_code == 200
    assert duplicate.json == {"replayed": True}
    assert len(f.history_db.messages) == 2 and not f.calls and not f.reminder_rows
    proof = draft.json["reminder"]["ticket"]
    assert proof not in json.dumps(f.history_db.messages)
    assert call(student, "POST", "/reminders/confirm", {"ticket": proof}, token).json == {"saved": True}
    replay = call(student, "POST", "/reminders/confirm", {"ticket": proof}, token)
    assert replay.status_code == 409 and set(replay.json) == {"error"}
    public = call(student, "POST", path, {"message": "A public question", "request_id": str(uuid4())}, token)
    assert public.status_code == 200 and len(f.calls) == 1
    assert "private-title" not in json.dumps(f.calls) and "private-title" in json.dumps(f.history_db.messages)
    loaded = call(student, "GET", f"{BASE}/{identifier}").json["messages"]
    assert [entry["kind"] for entry in loaded] == ["reminder"] * 2 + ["public"] * 2
    assert "Historical reminder preview" in loaded[1]["content"]
    assert "does not record confirmation" in loaded[1]["content"]
    assert proof not in json.dumps(loaded)
    assert call(student, "POST", "/reminders/confirm", {"ticket": loaded[1]["content"]}, token).status_code == 400


def test_mixed_history_reopen_restart_pagination_and_ownership(reminder_api, history):
    f = reminder_api
    client, token = login_student(f)
    identifier = new_chat(client, token, "Original conversation")["id"]
    path = f"{BASE}/{identifier}"

    def post(text, request_id=None):
        return call(client, "POST", path + "/messages",
                    {"message": text, "request_id": str(request_id or uuid4())}, token)

    for number in range(5):
        assert post(f"Ordinary fixture message {number}").status_code == 200
    assert [row["content"] for row in call(client, "GET", path).json["messages"][::2]] == [
        f"Ordinary fixture message {number}" for number in range(5)
    ]
    create(client, token, title="Private list-only title")
    preview = post("Remind me to study private-preview tomorrow at 7 PM").json["reminder"]
    assert call(client, "POST", "/reminders/confirm", {"ticket": preview["ticket"]}, token).json == {"saved": True}
    request_id = uuid4()
    clarification = post("Ingatkan gua belajar private-clarification besok jam 6", request_id)
    assert "06:00 atau 18:00" in clarification.json["reminder"]["message"]
    assert post("Ingatkan gua belajar private-clarification besok jam 6", request_id).json == {"replayed": True}
    assert post("A different message", request_id).status_code == 409
    assert post("Show my upcoming reminders.").json["reminder"]["rows"]
    assert post("Besok jangan ingetin gua belajar private-negation jam 6 pagi").status_code == 200
    assert post("Another ordinary message").status_code == 200
    assert all("private-" not in json.dumps(payload) for payload in f.calls)
    assert len(f.calls) == 6

    second = new_chat(client, token, "Another conversation")["id"]
    assert call(client, "GET", f"{BASE}/{second}").json["messages"] == []
    reopened = call(client, "GET", path).json
    assert len(reopened["messages"]) == 20
    values = json.dumps(reopened)
    assert "Displayed 2 upcoming personal reminder" in values
    assert "Private list-only title" not in values and preview["ticket"] not in values
    assert next(row for row in reopened["messages"] if "Historical reminder preview" in row["content"])["kind"] == "reminder"
    recent = call(client, "GET", path + "?limit=6").json
    older = call(client, "GET", path + "?limit=20&offset=6").json
    assert older["messages"] + recent["messages"] == reopened["messages"]
    assert recent["next_offset"] == 6 and older["next_offset"] is None

    other, _ = login_student(f, "student02@campus.example")
    admin, _ = login_student(f, "admin@campus.example")
    assert call(other, "GET", path).status_code == 404
    assert call(admin, "GET", path).status_code == 403

    restarted = create_app(dict(f.app.config), session_store=f.sessions, auth_service=SupabaseAuth())
    browser = restarted.test_client()
    browser.set_cookie("__Host-campus_session", session_cookie(client).value, domain="campus.test")
    assert call(browser, "GET", path).json == reopened
    restart_token = open_chat(browser)
    assert call(browser, "PATCH", path, {"title": "Renamed after restart"}, restart_token).status_code == 200
    assert call(browser, "GET", path).json["messages"] == reopened["messages"]
    assert call(browser, "DELETE", path, token=restart_token).status_code == 204
    assert call(browser, "GET", path).status_code == 404 and not f.history_db.messages
    assert call(browser, "GET", f"{BASE}/{second}").status_code == 200


def test_inline_confirmation_expiry_csrf_and_credential_omission(reminder_api, history, monkeypatch):
    f = reminder_api
    client, token = login_student(f)
    identifier = new_chat(client, token)["id"]
    path = f"{BASE}/{identifier}"
    secret = "SyntheticCredential01234567890123456789"
    response = call(client, "POST", path + "/messages", {
        "message": f"Remind me to rotate API key {secret} tomorrow at 7 PM.", "request_id": str(uuid4()),
    }, token)
    assert response.status_code == 200
    assert "ticket" not in response.json["reminder"]
    preview = call(client, "POST", path + "/messages", {
        "message": "Remind me to study tomorrow at 7 PM.", "request_id": str(uuid4()),
    }, token)
    proof = preview.json["reminder"]["ticket"]
    assert call(client, "POST", "/reminders/confirm", {"ticket": proof}).status_code == 400
    assert call(client, "POST", "/reminders/confirm", {"ticket": proof, "user_id": str(STUDENT_B)}, token).status_code == 400

    stamp = TimestampSigner.get_timestamp
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda signer: stamp(signer) + (
        service.TICKET_TTL + 1 if signer.salt == b"campus-reminder-confirmation-v1" else 0))
    expired = call(client, "POST", "/reminders/confirm", {"ticket": proof}, token)
    assert expired.status_code == 400 and "expired" in expired.json["error"]
    data = call(client, "GET", path).json
    assert "Historical reminder preview" in data["messages"][-1]["content"]
    assert "omitted" in data["messages"][0]["content"]
    stored = json.dumps(f.history_db.messages)
    assert all(value not in stored for value in (secret, proof, token, session_cookie(client).value, "Reminder saved"))
    assert not f.reminder_rows and not f.calls


@pytest.mark.parametrize("outcome", ["saved", "expired", "unexpected"])
@pytest.mark.skipif(not NODE, reason="Node is needed for inline reminder confirmation")
def test_inline_confirmation_keeps_chat_and_requires_backend_success(outcome):
    script = r"""
      const assert = require("node:assert/strict");
      const fs = require("node:fs");
      const vm = require("node:vm");
      const outcome = process.argv[2];
      const button = {dataset: {}, disabled: false};
      const proof = {value: "fixture-ticket"};
      const status = {dataset: {pendingMessage: "Saving…"}, textContent: ""};
      const form = {
        dataset: {inlineConfirmation: ""},
        action: "/reminders/confirm",
        elements: {csrf_token: {value: "fixture-csrf"}, ticket: proof},
        matches: (value) => value === "form[data-reminder-confirmation]",
        closest: () => ({lang: "en"}),
        querySelector: () => status,
        querySelectorAll: () => [button]
      };
      let submit, respond, requests = 0;
      const sandbox = {
        document: {addEventListener: (_, fn) => { submit = fn; }},
        window: {addEventListener() {}},
        fetch: (url, options) => {
          requests += 1;
          assert.equal(url, "/reminders/confirm");
          assert.equal(options.redirect, "error");
          assert.equal(options.headers["X-CSRF-Token"], "fixture-csrf");
          assert.deepEqual(JSON.parse(options.body), {ticket: "fixture-ticket"});
          return new Promise((resolve) => { respond = resolve; });
        }
      };
      vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
      const event = () => ({target: form, defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; }});
      (async () => {
        const first = event();
        const waiting = submit(first);
        assert.equal(first.defaultPrevented, true);
        assert.equal(button.disabled, true);
        assert.equal(status.textContent, "Saving…");
        await submit(event());
        assert.equal(requests, 1);
        const data = outcome === "saved" ? {saved: true} :
          outcome === "expired" ? {error: "This confirmation is invalid or expired."} : {saved: false};
        respond({status: outcome === "expired" ? 400 : 200, ok: outcome !== "expired", headers: {get: () => outcome === "saved" ? "confirmed_and_committed" : "no_action_performed"}, json: async () => data});
        await waiting;
        assert.equal(status.textContent === "Reminder saved. No push or email delivery is scheduled.", outcome === "saved");
        if (outcome === "expired") assert.match(status.textContent, /expired/);
        if (outcome === "unexpected") assert.match(status.textContent, /Could not verify/);
      })().catch((error) => { console.error(error); process.exitCode = 1; });
    """
    result = subprocess.run([NODE, "-e", script, str(Path(SCRIPT).with_name("reminder_confirmation.js")), outcome],
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr


def test_reminder_history_commit_failure_returns_no_live_confirmation(reminder_api, history):
    client, token = login_student(reminder_api)
    identifier = new_chat(client, token)["id"]
    reminder_api.history_db.commit_fails = True
    result = call(client, "POST", f"{BASE}/{identifier}/messages", {
        "message": "Remind me to study Python tomorrow at 7 PM", "request_id": str(uuid4()),
    }, token)
    assert result.status_code == 503 and set(result.json) == {"error"}
    assert not reminder_api.history_db.messages and not reminder_api.reminder_rows and not reminder_api.calls


@pytest.mark.skipif(not NODE, reason="Node is needed for reminder chat rendering")
def test_chat_confirmation_renders_literal_title_and_uses_fixed_post_action():
    script = r"""
      const assert = require("node:assert/strict");
      const fs = require("node:fs");
      const vm = require("node:vm");
      function node(tag) {
        return { tag, children: [], append(...children) { this.children.push(...children); },
          setAttribute() {}, addEventListener() {}, set innerHTML(_) { throw Error("unsafe HTML"); } };
      }
      const form = {...node("form"), dataset: {reminderConfirmUrl: "/reminders/confirm"},
                    elements: {csrf_token: {value: "fixture-csrf"}}};
      const messages = node("main");
      const sandbox = {window: {addEventListener() {}}, document: {createElement: node,
        querySelector(selector) { return selector === "#chat-form" ? form :
                                   selector === "#chat-messages" ? messages : node("div"); }}};
      vm.createContext(sandbox);
      vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
      const title = '<img src=x onerror="alert(1)">';
      sandbox.appendAcademic({title, source: "Fixture", language: "en", rows: [[title]], columns: ["Title"]}, "ticket");
      const article = messages.children[0];
      assert.equal(article.children[0].textContent, title);
      const confirm = article.children.at(-1);
      assert.equal(confirm.action, "/reminders/confirm");
      assert.equal(confirm.method, "post");
      assert.deepEqual(confirm.children.slice(0, 2).map(field => [field.name, field.value]),
                       [["ticket", "ticket"], ["csrf_token", "fixture-csrf"]]);
    """
    result = subprocess.run([NODE, "-e", script, str(SCRIPT)], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr


def test_clarification_accepts_two_equivalent_time_fragments(reminder_api):
    client, token = login_student(reminder_api)
    reply = send(client, token, {"message": "Ingatkan saya belajar Alpro besok."})
    assert "ticket" not in reply.json["reminder"]
    assert reply.json["reminder"]["message"].startswith("Jam berapa WIB?")
    receipt = reply.headers["X-Chat-Followup"]
    previews = [
        send(client, token, {"message": time, "followup": receipt}).json["reminder"]
        for time in ("jam 7 malam", "19.00")
    ]
    assert all("ticket" in preview for preview in previews)
    assert previews[0]["rows"] == previews[1]["rows"]
    assert "19:00+07:00" in previews[0]["rows"][0][1]
    assert not reminder_api.calls and not reminder_api.reminder_rows


@pytest.mark.parametrize("prompt", [
    "Besok ingatkan gua belajar cpp jam 6 pagi ya",
    "Besok ingatkan gua belajar cpp jam 6 pagi yaa!",
    "Ingetin aku belajar cpp jam 6 pagi besok, dong.",
    "Ingatkan gua belajar cpp besok jam 6 pagi, tolong.",
    "Ingatkan gua belajar cpp besok jam 6 pagi MAKASIH!",
    "Ingatkan gua belajar cpp besok jam 6 pagi, jangan lupa.",
    "Besok ingatkan gua jam 6 pagi belajar cpp, ya.",
])
def test_bounded_polite_suffix_preserves_exact_preview(reminder_api, prompt):
    client, token = login_student(reminder_api)
    response = send(client, token, {"message": prompt})
    assert response.status_code == 200
    reply = response.json["reminder"]
    assert reply["rows"][0][0] == "belajar cpp" and "06:00+07:00" in reply["rows"][0][1]
    assert "ticket" in reply and "context" not in response.json
    assert not reminder_api.calls and not reminder_api.reminder_rows


def test_polite_words_in_title_are_preserved():
    intent = service.reminder_intent("Ingatkan aku baca bab Jangan Lupa besok jam 6 pagi ya")
    payload = service.parse_chat_detail(intent.detail, datetime(2026, 12, 2, tzinfo=service.WIB))
    assert payload["title"] == "baca bab Jangan Lupa"


@pytest.mark.parametrize("prompt", [
    "Besok ingatkan gua belajar cpp jam 6 pagi ya hapus yang lama",
    "Besok ingatkan gua belajar cpp jam 6 pagi, jangan lupa kirim email",
    "Besok ingatkan gua belajar cpp jam 6 pagi ya kalau tidak hujan",
    "Besok ingatkan gua belajar cpp jam 6 pagi ya atau lusa",
    "Besok ingatkan gua belajar cpp jam 6 pagi ya atau jam 8 pagi",
    "Besok ingatkan gua belajar cpp jam 6 pagi, jangan kalau hari libur",
    "Besok ingatkan gua belajar cpp jam 6 pagi ya dong makasih",
    "Besok ingatkan gua jam 6 pagi belajar cpp, lalu hubungi saya",
    "Besok ingatkan gua jam 6 pagi ya",
])
def test_unsupported_suffixes_and_missing_titles_prompt_for_clarification(reminder_api, prompt):
    client, token = login_student(reminder_api)
    response = send(client, token, {"message": prompt})
    assert response.status_code == 200
    reply = response.json["reminder"]
    assert not reply["rows"] and "ticket" not in reply and "tanpa instruksi tambahan" in reply["message"]
    assert "context" not in response.json and not reminder_api.calls and not reminder_api.reminder_rows


@pytest.mark.parametrize("prompt,message", [
    ("Besok jangan ingetin gua belajar cpp jam 6 pagi", "Tidak ada pengingat yang dibuat atau dibatalkan."),
    ("Please don’t remind me to study C++ tomorrow at 6 AM", "No reminder was created or cancelled."),
])
def test_negated_reminder_reports_no_change_without_touching_existing_data(reminder_api, prompt, message):
    client, token = login_student(reminder_api)
    create(client, token, title="Private unchanged reminder")
    original = {key: dict(row) for key, row in reminder_api.reminder_rows.items()}
    response = send(client, token, {"message": prompt})
    assert response.status_code == 200
    reply = response.json["reminder"]
    assert message in reply["message"] and not reply["rows"] and "ticket" not in reply
    assert "context" not in response.json and not reminder_api.calls and not reminder_api.reminder_calls
    assert reminder_api.reminder_rows == original


def test_negated_reminder_in_saved_chat_stays_in_private_history(reminder_api, history):
    client, token = login_student(reminder_api)
    identifier = new_chat(client, token)["id"]
    response = call(client, "POST", f"{BASE}/{identifier}/messages", {
        "request_id": str(uuid4()), "message": "Jangan ingatkan saya besok jam 6 pagi.",
    }, token)
    assert response.status_code == 200
    assert "Tidak ada pengingat yang dibuat atau dibatalkan." in response.json["reminder"]["message"]
    assert not reminder_api.calls and not reminder_api.reminder_rows
    user, reply = call(client, "GET", f"{BASE}/{identifier}").json["messages"]
    assert user["kind"] == reply["kind"] == "reminder"
    assert user["content"] == "Jangan ingatkan saya besok jam 6 pagi."
    assert reply["content"] == response.json["reminder"]["message"]


@pytest.mark.parametrize("prompt", [
    '"Jangan ingatkan saya besok jam 6 pagi" adalah contoh.',
    "If I said don't remind me tomorrow, what would happen?",
    "Jangan jelaskan fitur pengingat.",
])
def test_negation_reply_is_reserved_for_direct_reminder_requests(prompt):
    assert service.reminder_chat_intent(prompt) is None


def test_server_lifecycle_requires_explicit_committed_confirmation(reminder_api):
    client, token = login_student(reminder_api)
    preview = form(client, '/preview', token, **FORM)
    assert preview.headers['X-Action-Status'] == 'awaiting_confirmation'
    assert not reminder_api.reminder_rows
    proof = review_token(preview)
    response = client.post('/reminders/confirm', base_url=HOST, json={'ticket': proof},
                           headers={'X-CSRF-Token': token})
    assert response.status_code == 200 and response.json == {'saved': True}
    assert response.headers['X-Action-Status'] == 'confirmed_and_committed'
    assert len(reminder_api.reminder_rows) == 1
    replay = client.post('/reminders/confirm', base_url=HOST, json={'ticket': proof},
                         headers={'X-CSRF-Token': token})
    assert replay.status_code == 409 and replay.headers['X-Action-Status'] == 'failed'
    assert len(reminder_api.reminder_rows) == 1
