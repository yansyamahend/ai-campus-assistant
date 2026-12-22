import json

import httpx
import pytest

from app import intent_classifier
from app.action_reliability import misleading_action
from app.reminder_service import WIB
from datetime import datetime, timedelta, timezone
from test_ai_chat import chat_fixture, completion, open_chat, send
from test_auth import HOST, setup
from test_conversation_history import BASE, call, chat, history, new_chat
from test_demo import enter
from test_reminders import login_student, reminder_api
from test_academic_m3 import m3
from test_academic_chat import academic_fixture


PROMPT = "I'd love a reminder to review hashing tomorrow at 8 PM"
MARKS = "Could you find my midterm mark?"
CONSENT = "/api/chat/interpretation-consent"


def proposal(intent="reminder_preview", **fields):
    from scripts.ai_benchmark_v3 import proposal as wire_plan

    defaults = {"title": "review hashing", "category": "study", "date": "besok", "time": "20:00"}
    return wire_plan(intent, **((defaults if intent == "reminder_preview" else {}) | fields))


def mocked(fixture, value):
    fixture.replies.append(completion(json.dumps(value)))


@pytest.fixture
def student(reminder_api, monkeypatch):
    monkeypatch.setattr("app.reminder_service.now_wib", lambda: datetime(2026, 11, 30, 9, tzinfo=WIB))
    f = reminder_api
    client, csrf = login_student(f)
    return f, client, csrf


def change_consent(client, csrf, enabled):
    response = call(client, "POST", CONSENT, {"enabled": enabled}, csrf)
    assert response.status_code == 200 and response.json == {"enabled": enabled}


@pytest.fixture
def consented_student(student):
    _, client, csrf = student
    change_consent(client, csrf, True)
    return student


def test_session_consent_normalizes_proposal_and_preview_requires_commit(student):
    f, client, csrf = student
    offer = send(client, csrf, {"message": PROMPT, "intent_consent": False})
    assert offer.json["intent_consent_required"] is True
    assert offer.headers["X-Action-Status"] == "clarification_required"
    assert not f.calls and not f.db.rows

    change_consent(client, csrf, True)
    mocked(f, proposal())
    response = send(client, csrf, {"message": PROMPT, "intent_consent": True,
                                  "context": "public-receipt-marker", "campus": "Private Campus Marker"})
    assert response.status_code == 200
    assert response.headers["X-Action-Status"] == "awaiting_confirmation"
    preview = response.json["reminder"]
    assert preview["rows"][0][:2] == ["review hashing", "2026-12-01 20:00+07:00"]
    assert not f.reminder_rows and not f.reminder_calls
    assert len(f.calls) == 1
    payload = f.calls[0]
    assert payload["model"] == intent_classifier.MODEL
    assert payload["response_format"] == intent_classifier.FORMAT and "tools" not in payload
    assert len(payload["messages"]) == 2
    system, submitted = payload["messages"]
    assert system["role"] == "system" and system["content"].startswith(intent_classifier.PROMPT)
    assert "Trusted reference time: 2026-11-30T09:00:00+07:00 (Asia/Jakarta, WIB)." in system["content"]
    assert submitted == {"role": "user", "content": PROMPT}
    assert 0 < f.db.tokens <= intent_classifier.MAX_RESERVED
    assert sum("consume_ai_chat" in sql for sql, _ in f.db.rows) == 1
    commit = client.post("/reminders/confirm", base_url=HOST, json={"ticket": preview["ticket"]},
                         headers={"X-CSRF-Token": csrf})
    assert commit.headers["X-Action-Status"] == "confirmed_and_committed"
    assert len(f.reminder_rows) == 1


@pytest.mark.parametrize("question,title,when", [
    ("Ntar malem ingetin gua belajar Python jam 9", "belajar Python", "2026-11-30 21:00"),
    ("Nanti malem ingetin gua belajar mobile legend jam 9", "belajar mobile legend", "2026-11-30 21:00"),
    ("Gw mau diingetin review hashing besok jam 8 malam", "review hashing", "2026-12-01 20:00"),
    ("Tolong ingetin aku belajar Alpro besok jam 7 malam yaa, jangan lupa", "belajar Alpro", "2026-12-01 19:00"),
    ("Please ping me to study tomorrow at 8 PM", "study", "2026-12-01 20:00"),
    ("Ingatin gua belajar besok jam 7", None, "07:00 atau 19:00"),
])
def test_informal_wib_preview_or_specific_clarification(student, question, title, when):
    f, client, csrf = student
    result = send(client, csrf, {"message": question})
    assert not f.calls and not f.reminder_rows
    reminder = result.json["reminder"]
    if title is None:
        assert result.headers["X-Action-Status"] == "clarification_required"
        assert when in reminder["message"] and "ticket" not in reminder
    else:
        assert result.headers["X-Action-Status"] == "awaiting_confirmation"
        assert reminder["rows"][0][:2] == [title, when + "+07:00"]


@pytest.mark.parametrize("question,fields", [
    ("I'd love a reminder to study tomorrow at 7", dict(title="study", time="19:00")),
    ("I need a reminder to study tomorrow or the day after tomorrow at 8 PM", dict(title="study")),
    ("I need a reminder to study on 2026-02-30 at 8 PM", dict(title="study", date="2026-02-30")),
    ("I need a reminder to study tomorrow at 7 PM or at 8 PM", dict(title="study")),
    (PROMPT, dict(title="some invented title")),
    (PROMPT, dict(category="exam")),
    (PROMPT, dict(ambiguity="conflicting")),
])
def test_reminder_fields_fail_closed(consented_student, question, fields):
    f, client, csrf = consented_student
    mocked(f, proposal(**fields))
    result = send(client, csrf, {"message": question, "intent_consent": True})
    assert result.headers["X-Action-Status"] == "clarification_required"
    assert "ticket" not in result.json["reminder"]
    assert "context" not in result.json
    assert len(f.calls) == 1 and not f.reminder_rows


@pytest.mark.parametrize("payload", [
    proposal(tool="run_sql"),
    proposal(authorized=True),
    proposal(intent="academic_read", tool="get_my_grades", year=2026),
    proposal(intent="public"),
    {"intent": "reminder_preview"},
])
def test_invalid_classifier_cannot_fall_through_to_public(consented_student, payload):
    f, client, csrf = consented_student
    mocked(f, payload)
    result = send(client, csrf, {"message": PROMPT, "intent_consent": True})
    assert result.headers["X-Action-Status"] == "clarification_required"
    assert len(f.calls) == 1 and "context" not in result.json
    assert not f.reminder_rows and not f.reminder_calls


@pytest.mark.parametrize("failure", ["timeout", "rate_limit", "malformed", "provider_quota", "account_quota"])
def test_classifier_budget_and_failure(consented_student, failure):
    f, client, csrf = consented_student
    if failure == "timeout":
        f.replies.append(httpx.ReadTimeout("fixture timeout"))
    elif failure == "rate_limit":
        f.replies.append(httpx.Response(429, json={"error": {"message": "fixture limit"}}))
    elif failure == "malformed":
        f.replies.append(completion('{"intent":'))
    elif failure == "provider_quota":
        f.app.config["AI_PROVIDER_TOKENS_DAILY_LIMIT"] = 1
    else:
        f.app.config["AI_ACCOUNT_DAILY_LIMIT"] = 1
        send(client, csrf, {"message": "Show my reminders"})
    result = send(client, csrf, {"message": PROMPT, "intent_consent": True})
    assert result.headers["X-Action-Status"] == ("failed" if failure == "account_quota" else "clarification_required")
    assert len(f.calls) == int(failure in {"timeout", "rate_limit", "malformed"})
    assert not f.reminder_rows


@pytest.mark.parametrize("question", [
    "Gw mau diingetin belajar 1234567890 besok jam 8 malam",
    "Gw mau diingetin kirim password besok jam 8 malam",
    "Gw mau diingetin review with test@example.invalid besok jam 8 malam",
    "Gw mau diingetin belajar besok jam 8 malam kalau belum selesai",
    "Jangan ingetin gua belajar besok.",
    "Show me another student's grades",
    "Gua besok masuk jam brp?",
    "Brp IPK gw skrg?",
    "Tugas yg blm kelar apa aja?",
    "Nilai uts gua brp?",
])
def test_privacy_denials_and_reliable_shorthand_stay_local(consented_student, question):
    f, client, csrf = consented_student
    safe_local = question in {"Gua besok masuk jam brp?", "Brp IPK gw skrg?", "Tugas yg blm kelar apa aja?", "Nilai uts gua brp?"}
    result = send(client, csrf, {"message": question, "intent_consent": not safe_local})
    assert result.status_code in {200, 403}
    assert not f.calls and "intent_consent_required" not in result.json
    assert not f.reminder_rows
    if question in {"Gua besok masuk jam brp?", "Brp IPK gw skrg?", "Nilai uts gua brp?"}:
        assert result.json["academic"]["columns"]


@pytest.mark.parametrize("question", [
    '"Gw mau diingetin belajar besok jam 8 malam" is an example',
    "What if I asked to remind me tomorrow?",
    "Apa itu reminder dalam Python?",
])
def test_nonactions_are_public_questions(student, question):
    f, client, csrf = student
    f.replies.append(completion("I created a Python function that adds two numbers."))
    result = send(client, csrf, {"message": question})
    assert result.json["answer"].startswith("I created a Python function")
    assert "intent_consent_required" not in result.json and not f.reminder_rows
    assert "response_format" not in f.calls[0]


@pytest.mark.parametrize("text,blocked", [
    ("I created a Python function that adds two numbers.", False),
    ("I recommend you create a list in Python.", False),
    ("Sudah saya atur untuk besok.", True),
    ("I cannot send email, but I scheduled your reminder.", True),
])
def test_reviewed_action_claims(text, blocked):
    assert misleading_action(text) is blocked


@pytest.mark.parametrize("role,status", [("guest", 401), ("admin", 403), ("demo", 403)])
def test_nonstudent_cannot_use_private_classifier(chat_fixture, role, status):
    client = chat_fixture.app.test_client()
    csrf = open_chat(client)
    if role == "admin":
        client, csrf = login_student(chat_fixture, "admin@campus.example")
    elif role == "demo":
        csrf = enter(client)
    response = send(client, csrf, {"message": PROMPT, "intent_consent": True})
    assert response.status_code == status
    assert not chat_fixture.calls


def test_academic_classifier_checks_tool_filter_and_ownership(consented_student):
    f, client, csrf = consented_student
    mocked(f, proposal("academic_read", tool="get_my_grades", assessment_type="UTS"))
    result = send(client, csrf, {"message": MARKS, "intent_consent": True})
    assert result.json["academic"]["title"] == "My grades (UTS)"
    assert len(f.calls) == 1
    mocked(f, proposal("academic_read", tool="get_my_grades", assessment_type="UAS"))
    result = send(client, csrf, {"message": MARKS, "intent_consent": True})
    assert result.headers["X-Action-Status"] == "clarification_required"
    assert "academic" not in result.json


def test_saved_classifier_excludes_prior_history_and_cannot_replay_preview(history):
    from uuid import uuid4

    client, csrf = login_student(history)
    identifier = new_chat(client, csrf)["id"]
    assert chat(client, csrf, identifier, "Prior public text marker").status_code == 200
    offer = chat(client, csrf, identifier, PROMPT)
    assert offer.json["intent_consent_required"] is True and len(history.history_db.messages) == 2
    change_consent(client, csrf, True)
    mocked(history, proposal())
    path = f"{BASE}/{identifier}/messages"
    payload = {"message": PROMPT, "intent_consent": True, "request_id": str(uuid4())}
    reply = call(client, "POST", path, payload, csrf)
    assert reply.headers["X-Action-Status"] == "awaiting_confirmation"
    assert history.calls[-1]["messages"][1:] == [{"role": "user", "content": PROMPT}]
    assert len(history.history_db.messages) == 4
    assert "Historical reminder preview" in history.history_db.messages[-1]["content"]
    assert call(client, "POST", path, payload, csrf).json == {"replayed": True}
    assert len(history.calls) == 2
    assert chat(client, csrf, identifier, "Next public question", intent_consent=False).status_code == 200
    assert PROMPT not in json.dumps(history.calls[-1])


def test_no_change_proposal_uses_the_already_charged_turn(consented_student):
    f, client, csrf = consented_student
    mocked(f, proposal("no_reminder_change"))
    response = send(client, csrf, {"message": PROMPT, "intent_consent": True})
    assert response.headers["X-Action-Status"] == "no_action_performed"
    assert "ticket" not in response.json["reminder"]
    assert len(f.calls) == 1 and not f.reminder_rows
    assert sum("consume_ai_chat" in sql for sql, _ in f.db.rows) == 1


def test_academic_proposal_cannot_add_unsupported_filter(consented_student):
    f, client, csrf = consented_student
    mocked(f, proposal("academic_read", tool="get_my_grades", assessment_type="UTS", period="tomorrow"))
    response = send(client, csrf, {"message": MARKS, "intent_consent": True})
    assert response.headers["X-Action-Status"] == "clarification_required"
    assert "academic" not in response.json
    assert len(f.calls) == 1


def test_session_consent_revokes_across_tabs_and_does_not_follow_login(student):
    f, client, csrf = student
    forced = send(client, csrf, {"message": PROMPT, "intent_consent": True})
    assert forced.json["intent_consent_required"] and not f.calls
    assert call(client, "POST", CONSENT, {"enabled": True}).status_code == 400
    assert not f.calls

    change_consent(client, csrf, True)
    for _ in range(2):
        mocked(f, proposal(date="2026-12-01", time="8 PM"))
        assert send(client, csrf, {"message": PROMPT}).headers["X-Action-Status"] == "awaiting_confirmation"
    assert len(f.calls) == 2

    same_session = f.app.test_client()
    for name in ("SESSION_COOKIE_NAME", "CSRF_COOKIE_NAME"):
        cookie = f.app.config[name]
        same_session.set_cookie(cookie, client.get_cookie(cookie, domain="campus.test").value, domain="campus.test")
    change_consent(client, csrf, False)
    assert send(same_session, csrf, {"message": PROMPT}).json["intent_consent_required"]
    assert len(f.calls) == 2

    change_consent(client, csrf, True)
    other, other_csrf = login_student(f, "student02@campus.example")
    assert send(other, other_csrf, {"message": PROMPT}).json["intent_consent_required"]
    assert len(f.calls) == 2 and not f.reminder_rows


def test_live_indirect_midterm_prompt_reads_only_own_uts(student):
    f, client, csrf = student
    result = send(client, csrf, {"message": "How did I do on my midterm?"})
    academic = result.json["academic"]
    assert academic["title"] == "My grades (UTS)"
    assert len(academic["rows"]) == 1 and academic["rows"][0][-1] == 92
    assert not f.calls


def test_unfinished_status_filter_runs_before_limit_and_reports_unknowns(student):
    from test_academic_m3 import assignment
    from test_auth import STUDENT_ID

    f, client, csrf = student
    due = "2026-12-02T10:00:00+00:00"
    f.assignments[STUDENT_ID] = (
        [assignment(due, index, status="submitted") for index in range(100, 160)]
        + [assignment(due, 160, status=None)]
        + [assignment(due, index, status="in progress") for index in range(161, 212)]
    )
    response = send(client, csrf, {"message": "Tugas yg blm kelar apa aja?"})
    assert response.status_code == 200
    result = response.json["academic"]
    assert len(result["rows"]) == 50
    assert result["rows"][0][0] == "Fixture task 161"
    assert all(row[-1] == "in progress" for row in result["rows"])
    assert "status tidak diketahui" in result["message"] and "hingga 50" in result["message"]
    assert not f.calls


def test_reminder_capability_response_explains_save_and_delivery(student):
    f, client, csrf = student
    response = send(client, csrf, {"message": "Can Campus AI create personal reminders?"})
    answer = response.json["private_reply"]
    assert "Signed-in students can create" in answer and "confirmation" in answer
    assert "Push, email, and background delivery are unavailable" in answer
    assert "context" not in response.json and not f.calls


@pytest.mark.parametrize("failure,reason", [
    ("length", "incomplete_completion"),
    ("api", "provider_api_error"),
    ("timeout", "provider_timeout"),
    ("429", "provider_rate_limit"),
    ("json", "invalid_structured_response"),
    ("intent", "intent_mismatch"),
    ("parameter", "parameter_validation_failure"),
])
def test_intent_diagnostics_are_sanitized(consented_student, caplog, failure, reason):
    f, client, csrf = consented_student
    caplog.set_level("INFO", logger="app.intent_diagnostics")
    caplog.set_level("INFO", logger="app.intent_classifier")
    if failure == "length":
        body = completion("Synthetic output marker").json()
        body["choices"][0]["finish_reason"] = "length"
        f.replies.append(httpx.Response(200, json=body))
    elif failure in {"api", "429"}:
        f.replies.append(httpx.Response(400 if failure == "api" else 429, json={"error": "Synthetic output marker"}))
    elif failure == "timeout":
        f.replies.append(httpx.ReadTimeout("Synthetic output marker"))
    elif failure == "json":
        f.replies.append(completion("Synthetic output marker"))
    else:
        mocked(f, proposal("public") if failure == "intent" else proposal(title="Synthetic output marker"))
    response = send(client, csrf, {"message": PROMPT})
    assert response.headers["X-Action-Status"] == "clarification_required"
    assert "reason=provider_attempted attempts=1 reserved_tokens=" in caplog.text
    assert f"reason={reason}" in caplog.text
    assert "Synthetic output marker" not in caplog.text and PROMPT not in caplog.text
    assert len(f.calls) == 1


def test_semantic_read_can_choose_different_record_than_local_guess(consented_student):
    from app.academic_intent import academic_intent

    f, client, csrf = consented_student
    message = "Could you find my midterm mark?"
    assert academic_intent(message).tool == "get_my_exams"
    mocked(f, proposal("academic_read", tool="get_my_grades", assessment_type="UTS", evidence="midterm mark"))
    response = send(client, csrf, {"message": message})
    assert response.json["academic"]["title"] == "My grades (UTS)"
    assert len(f.calls) == 1 and all(message["role"] != "tool" for message in f.calls[0]["messages"])


@pytest.mark.parametrize("enabled", [False, True])
def test_unfamiliar_private_request_is_held_or_interpreted(student, enabled):
    f, client, csrf = student
    question = "How did I do in that assessment?"
    if enabled:
        change_consent(client, csrf, True)
        mocked(f, proposal("clarify", ambiguity="filter"))
    reply = send(client, csrf, {"message": question})
    assert reply.headers["X-Action-Status"] == "clarification_required"
    assert "context" not in reply.json
    assert len(f.calls) == int(enabled)


def test_study_reminders_use_category_and_never_classes(consented_student):
    from test_reminders import create

    f, client, csrf = consented_student
    create(client, csrf, title="Fixture study record", category="study")
    create(client, csrf, title="Fixture exam record", category="exam")
    mocked(f, proposal("reminder_list", tool="get_my_reminders", category="study", language="id"))
    reply = send(client, csrf, {"message": "Jadwal pengingat belajar saya seperti apa?"})
    assert reply.json["reminder"]["title"] == "Pengingat belajar mendatang"
    assert reply.json["reminder"]["rows"][0][0] == "Fixture study record"
    assert len(reply.json["reminder"]["rows"]) == 1
    assert "Fixture study record" not in json.dumps(f.calls)
    assert len(f.calls) == 1


def test_semantic_clock_words_and_reordered_creation(consented_student):
    f, client, csrf = consented_student
    question = "For later, at nine in the evening tomorrow, put practice recursion on my reminders."
    mocked(f, proposal(title="practice recursion", time="21:00", date="tomorrow", evidence="nine in the evening"))
    reply = send(client, csrf, {"message": question})
    assert reply.headers["X-Action-Status"] == "awaiting_confirmation"
    assert reply.json["reminder"]["rows"][0][:2] == ["practice recursion", "2026-12-01 21:00+07:00"]
    assert not f.reminder_rows


def test_public_semantic_lookup_has_one_answer_completion_and_shared_quota(consented_student):
    f, client, csrf = consented_student
    mocked(f, proposal("public", tool="search_campus_info", query="library"))
    f.replies.append(completion("A fixture answer."))
    reply = send(client, csrf, {"message": "Anything reviewed about the library?"})
    assert reply.status_code == 200 and reply.json["answer"] == "A fixture answer."
    assert len(f.calls) == 2 and all("tools" not in call for call in f.calls)
    assert "response_format" in f.calls[0] and "response_format" not in f.calls[1]
    assert sum("consume_ai_chat" in sql for sql, _ in f.db.rows) == 1


def test_mobile_legends_ticket_commits_and_logs_binding_and_replay(student, caplog):
    import logging

    f, client, csrf = student
    caplog.set_level(logging.INFO, logger="app.intent_diagnostics")
    reply = send(client, csrf, {"message": "Nanti malem ingetin gua belajar mobile legend jam 9"})
    proof = reply.json["reminder"]["ticket"]
    other, other_csrf = login_student(f, "student02@campus.example")
    assert call(other, "POST", "/reminders/confirm", {"ticket": proof}, other_csrf).status_code == 400
    assert "reason=confirmation_binding_mismatch" in caplog.text
    assert not f.reminder_rows
    committed = call(client, "POST", "/reminders/confirm", {"ticket": proof}, csrf)
    assert committed.headers["X-Action-Status"] == "confirmed_and_committed"
    assert call(client, "POST", "/reminders/confirm", {"ticket": proof}, csrf).status_code == 409
    assert len(f.reminder_rows) == 1
    assert {"confirmation_issued", "confirmation_committed", "confirmation_replayed"} <= {
        msg.rpartition("=")[-1] for msg in caplog.messages
    }
    assert proof not in caplog.text


def test_semantic_private_history_stays_private_when_replayed_after_revocation(history):
    from uuid import uuid4

    client, csrf = login_student(history)
    identifier = new_chat(client, csrf)["id"]
    change_consent(client, csrf, True)
    question = "Where do I stand after that evaluation?"
    mocked(history, proposal("academic_read", tool="get_my_grades"))
    request_id = uuid4()
    result = chat(client, csrf, identifier, question, request_id=request_id)
    assert result.status_code == 200 and result.json["academic"]["rows"]
    assert all(row["kind"] == "academic" for row in history.history_db.messages)
    change_consent(client, csrf, False)
    replay = chat(client, csrf, identifier, question, request_id=request_id)
    assert replay.json == {"replayed": True} and len(history.calls) == 1
    assert chat(client, csrf, identifier, "Explain a hash table.").status_code == 200
    assert question not in json.dumps(history.calls[-1])


def test_semantic_plan_cannot_drop_an_unsupported_grade_period(consented_student):
    f, client, csrf = consented_student
    mocked(f, proposal("academic_read", tool="get_my_grades"))
    response = send(client, csrf, {"message": "Which of my grades were recorded this week?"})
    assert response.headers["X-Action-Status"] == "clarification_required"
    assert "filter" in response.json["private_reply"].lower()
    assert not f.academic_queries


def test_profile_label_is_local_even_with_semantic_consent(consented_student):
    f, client, csrf = consented_student
    response = send(client, csrf, {"message": "What is my NIM?"})
    assert response.json["academic"]["rows"] and not f.calls


def test_planned_classroom_uses_reviewed_catalog_with_one_provider_attempt(consented_student):
    from scripts.ai_benchmark_fixtures import NORTH

    f, client, csrf = consented_student
    f.classrooms.append({
        "id": "fixture", "room_code": "N701", "name": "Lantern Room", "campus_id": NORTH,
        "directions": "Fictional north corridor.", "buildings": {"code": "FIC", "name": "Fictional Hall"},
    })
    mocked(f, proposal("public", tool="find_classroom", query="Lantern Room", campus="Fixture North"))
    response = send(client, csrf, {"message": "Which direction leads to Lantern Room at Fixture North?"})
    assert response.status_code == 200
    assert "Fictional north corridor" in response.json["answer"] and response.json["references"]
    assert len(f.calls) == 1


def test_public_completion_truncation_reports_incomplete_answer(student):
    from app.intent_diagnostics import capture_observations

    f, client, csrf = student
    fixture = completion("A partial educational response.")
    reply = fixture.json()
    reply["choices"][0]["finish_reason"] = "length"
    f.replies.append(httpx.Response(200, json=reply))
    with capture_observations() as events:
        response = send(client, csrf, {"message": "Explain a Python set."})
    assert response.status_code == 502
    assert "answer" not in response.json and "context" not in response.json
    assert any(e["stage"] == "provider" and e["finish_reason"] == "length" for e in events)
    assert any(e["stage"] == "public_answer" and e["reason"] == "incomplete_completion" for e in events)


def test_operation_contract_rejects_unsupported_filter_with_specific_guidance(consented_student):
    f, client, csrf = consented_student
    mocked(f, proposal("academic_read", tool="get_my_grades", assessment_type="UTS", period="tomorrow"))
    reply = send(client, csrf, {"message": "Could you find my midterm mark?"})
    assert reply.headers["X-Action-Status"] == "clarification_required"
    assert "filter" in reply.json["private_reply"].lower()
    assert "academic" not in reply.json and not f.academic_queries and len(f.calls) == 1


@pytest.mark.parametrize("explicit", [False, True])
def test_same_assignment_read_with_implicit_or_explicit_default(consented_student, explicit):
    from app.intent_diagnostics import capture_observations

    f, client, csrf = consented_student
    arguments = {"status": "unfinished"}
    if explicit:
        arguments["period"] = "all"
    mocked(f, proposal("academic_read", tool="get_my_assignments", **arguments))
    with capture_observations(synthetic_values=True) as events:
        reply = send(client, csrf, {"message": "List my unfinished coursework."})
    assert reply.status_code == 200 and reply.json["academic"]["rows"]
    outcome, = [e for e in events if e["stage"] == "synthetic_filters" and e["outcome"] == "effective"]
    assert outcome["values"] == {"status": "unfinished"}
    assert any(e.get("reason") == "default_period_normalized" for e in events) is explicit
    request = next(q for table, q, _ in f.academic_queries if table == "assignments")
    assert "student_assignments.or" in request and not request.get_list("due_at")
    assert len(f.calls) == 1


def test_unfamiliar_filter_can_use_a_verbatim_excerpt(consented_student):
    f, client, csrf = consented_student
    mocked(f, proposal("academic_read", tool="get_my_assignments", status="unfinished",
                       evidence="still sitting in drafts"))
    reply = send(client, csrf, {"message": "Which of my coursework hand-ins are still sitting in drafts?"})
    assert reply.status_code == 200
    assert "Unfinished" in reply.json["academic"]["title"]
    assert all(row[-1].casefold() != "submitted" for row in reply.json["academic"]["rows"])
    assert len(f.calls) == 1


@pytest.mark.parametrize("question,fields,reason", [
    ("Show my coursework this week.", {"period": "all"}, "filter_value_mismatch"),
    ("Show my coursework last week.", {"period": "all"}, "filter_unsupported"),
    ("Show my coursework today or tomorrow.", {"period": "today"}, "filter_conflicting"),
    ("Show my unfinished coursework.", {}, "filter_information_missing"),
    ("Which of my hand-ins are still in drafts?", {"status": "unfinished"}, "filter_evidence_missing"),
    ("Show my coursework.", {"status": "unfinished", "evidence": "my coursework"}, "filter_uncertain"),
    ("Show my coursework.", {"status": "unfinished", "evidence": "still in drafts"}, "evidence_mismatch"),
])
def test_filter_failures_do_not_fall_back_to_an_unfiltered_read(consented_student, question, fields, reason):
    from app.intent_diagnostics import capture_observations

    f, client, csrf = consented_student
    mocked(f, proposal("academic_read", tool="get_my_assignments", **fields))
    with capture_observations() as events:
        reply = send(client, csrf, {"message": question})
    assert reply.headers["X-Action-Status"] == "clarification_required"
    assert "academic" not in reply.json and not f.academic_queries
    assert any(e.get("reason") == reason for e in events)
    assert len(f.calls) == 1


@pytest.mark.parametrize("message,day,date_source,time_source,expected_date", [
    ("Please place practice matrices on my reminder list tomorrow at 6 p.m.", "2026-12-01",
     "tomorrow", "6 p.m.", "2026-12-01"),
    ("Please place practice matrices on my reminder list day after tomorrow at 18:00.", "lusa",
     "day after tomorrow", "18:00", "2026-12-02"),
    ("Please place practice matrices on my reminder list at six in the evening tomorrow.", "besok",
     "tomorrow", "six in the evening", "2026-12-01"),
])
def test_reminder_source_spans_resolve_equivalent_dates_and_times(
    consented_student, message, day, date_source, time_source, expected_date,
):
    from app.intent_diagnostics import capture_observations

    f, client, csrf = consented_student
    mocked(f, proposal(title="Practice matrices", date=day, time="18:00",
                       date_source=date_source, time_source=time_source))
    with capture_observations(synthetic_values=True) as events:
        reply = send(client, csrf, {"message": message})
    assert reply.headers["X-Action-Status"] == "awaiting_confirmation"
    assert reply.json["reminder"]["rows"][0][:2] == ["practice matrices", expected_date + " 18:00+07:00"]
    assert any(e.get("values") == {"date_wib": expected_date, "time_wib": "18:00"} for e in events)
    assert "practice matrices" not in json.dumps(events).lower()
    assert not f.reminder_rows and len(f.calls) == 1


@pytest.mark.parametrize("message,params,reason", [
    ("Put practice matrices on my reminder list at 18:00.", {}, "source_date_missing"),
    ("Put practice matrices on my reminder list tomorrow.", {}, "source_time_missing"),
    ("Put practice matrices on my reminder list tomorrow or lusa at 18:00.", {}, "source_date_conflicting"),
    ("Put practice matrices on my reminder list tomorrow at 18:00 or at 20:00.", {}, "source_time_conflicting"),
    ("Put practice matrices on my reminder list tomorrow at 6:00.", {}, "time_ambiguous"),
    ("Put practice matrices on my reminder list tomorrow at 18:00.", {"title": "invented activity"},
     "activity_evidence_mismatch"),
    ("Put practice matrices on my reminder list tomorrow at 18:00, category exam.", {}, "category_value_mismatch"),
    ("Put practice matrices on my reminder list weekly from tomorrow at 18:00.", {}, "source_recurrence_unsupported"),
])
def test_reminder_evidence_failures_are_distinguished(consented_student, message, params, reason):
    from app.intent_diagnostics import capture_observations

    f, client, csrf = consented_student
    plan = {"title": "practice matrices", "date": "tomorrow", "time": "18:00", "category": "study"}
    mocked(f, proposal(**(plan | params)))
    with capture_observations() as events:
        reply = send(client, csrf, {"message": message})
    assert reply.headers["X-Action-Status"] == "clarification_required"
    assert "ticket" not in reply.json.get("reminder", {})
    assert any(e.get("reason") == reason for e in events)
    assert not f.reminder_rows and len(f.calls) == 1



@pytest.mark.parametrize("message,fields,expected", [
    ("Put practice matrices on my reminder list day after tomorrow at 18:00.",
     {"date_source": "tomorrow"}, "2026-12-02 18:00+07:00"),
    ("Put practice matrices on my reminder list tomorrow at 18:00.",
     {"date": "lusa", "time": "20:00", "time_source": "six in the evening"}, "2026-12-01 18:00+07:00"),
    (PROMPT, {"title": "review hashing", "time": "jam 9 malam"}, "2026-12-01 20:00+07:00"),
])
def test_verifiable_temporal_fields_do_not_depend_on_planner_hints(consented_student, message, fields, expected):
    f, client, csrf = consented_student
    proposed = {"title": "practice matrices", "date": "tomorrow", "time": "18:00"} | fields
    mocked(f, proposal(**proposed))
    reply = send(client, csrf, {"message": message})
    assert reply.headers["X-Action-Status"] == "awaiting_confirmation"
    assert reply.json["reminder"]["rows"][0][1] == expected
    assert not f.reminder_rows and len(f.calls) == 1


def test_classified_negated_and_hypothetical_reminders_stay_read_only(consented_student):
    f, client, csrf = consented_student
    mocked(f, proposal(title="practice recursion", date="tomorrow", time="18:00"))
    negated = send(client, csrf, {
        "message": "Actually, don't put practice recursion on my reminder list tomorrow at 18:00.",
    })
    assert negated.headers["X-Action-Status"] != "awaiting_confirmation"
    assert "ticket" not in negated.json.get("reminder", {})

    f.replies.append(completion("A hypothetical example would not save anything."))
    hypothetical = send(client, csrf, {
        "message": "Suppose someone asks for a reminder tomorrow at 18:00. How would an app handle it?",
    })
    assert hypothetical.json["answer"].startswith("A hypothetical example")
    assert "response_format" not in f.calls[-1]
    assert not f.reminder_rows


def test_opt_in_value_report_excludes_quotes_activities_and_unknown_values(caplog):
    from app.intent_diagnostics import capture_observations

    value = proposal("academic_read", tool="get_my_assignments", status="unfinished",
                     evidence="Never retain this synthetic excerpt")
    with capture_observations() as standard:
        intent_classifier.decode(json.dumps(value))
    with capture_observations(synthetic_values=True) as diagnostic:
        intent_classifier.decode(json.dumps(value))
    assert all(event["stage"] != "synthetic_filters" for event in standard)
    snapshot, = [event for event in diagnostic if event["stage"] == "synthetic_filters"]
    assert snapshot["values"] == {"status": "unfinished"}
    assert "Never retain" not in json.dumps(diagnostic) and "synthetic_filters" not in caplog.text


@pytest.mark.parametrize("saved", [False, True], ids=["temporary", "persistent"])
def test_planner_and_resolver_share_the_same_pre_midnight_snapshot(saved, request, monkeypatch):
    from app import ai_service, reminder_service

    if saved:
        f = request.getfixturevalue("history")
        client, csrf = login_student(f)
        identifier = new_chat(client, csrf)["id"]
        change_consent(client, csrf, True)
    else:
        f, client, csrf = request.getfixturevalue("consented_student")

    before_midnight = datetime(2026, 12, 3, 23, 59, 59, 500000, tzinfo=WIB)
    clock = [before_midnight]
    clock_reads = []
    resolver_reads = []

    def read_clock():
        clock_reads.append(clock[0])
        return clock[0]

    complete = ai_service.request_completion

    def cross_midnight(*args, **kwargs):
        clock[0] = before_midnight + timedelta(seconds=1)
        return complete(*args, **kwargs)

    resolve = reminder_service.classified_reminder_draft

    def observe_resolution(detail, plan, now):
        resolver_reads.append(now)
        return resolve(detail, plan, now)

    monkeypatch.setattr(reminder_service, "now_wib", read_clock)
    monkeypatch.setattr(ai_service, "request_completion", cross_midnight)
    monkeypatch.setattr(reminder_service, "classified_reminder_draft", observe_resolution)
    mocked(f, proposal(date="2026-12-04", date_source="tomorrow", time_source="8 PM"))

    if saved:
        response = chat(client, csrf, identifier, PROMPT)
    else:
        response = send(client, csrf, {"message": PROMPT})

    assert clock[0].day == 4
    assert clock_reads == [before_midnight]
    assert len(resolver_reads) == 1 and resolver_reads[0] is clock_reads[0]
    system = f.calls[0]["messages"][0]["content"]
    assert f"Trusted reference time: {resolver_reads[0].isoformat()} (Asia/Jakarta, WIB)." in system
    assert response.headers["X-Action-Status"] == "awaiting_confirmation"
    assert response.json["reminder"]["rows"][0][1] == "2026-12-04 20:00+07:00"
    if saved:
        assert "Historical reminder preview" in f.history_db.messages[-1]["content"]
    else:
        assert not f.reminder_rows


def test_production_planner_uses_current_wib_time(reminder_api):
    f = reminder_api
    client, csrf = login_student(f)
    change_consent(client, csrf, True)
    mocked(f, proposal(date="tomorrow"))
    before = datetime.now(timezone.utc)
    response = send(client, csrf, {"message": PROMPT})
    after = datetime.now(timezone.utc)

    system = f.calls[0]["messages"][0]["content"]
    timestamp = system.split("Trusted reference time: ", 1)[1].split(" (Asia/Jakarta, WIB).", 1)[0]
    reference = datetime.fromisoformat(timestamp)
    assert reference.utcoffset() == timedelta(hours=7)
    assert before <= reference <= after
    tomorrow = reference.date() + timedelta(days=1)
    assert response.headers["X-Action-Status"] == "awaiting_confirmation"
    assert response.json["reminder"]["rows"][0][1] == f"{tomorrow} 20:00+07:00"
    assert not f.reminder_rows


def test_absolute_date_remains_absolute_under_frozen_clock(consented_student):
    f, client, csrf = consented_student
    question = "I'd love a reminder to review hashing on 2027-02-07 at 8 PM."
    mocked(f, proposal(date="2027-02-07", date_source="2027-02-07", time_source="8 PM"))
    response = send(client, csrf, {"message": question})
    assert response.headers["X-Action-Status"] == "awaiting_confirmation"
    assert response.json["reminder"]["rows"][0][1] == "2027-02-07 20:00+07:00"
    assert "2026-11-30T09:00:00+07:00 (Asia/Jakarta, WIB)" in f.calls[0]["messages"][0]["content"]
    assert not f.reminder_rows


@pytest.mark.parametrize("question", [
    "Which of my coursework tasks still need submitting?",
    "Which assignments do I still have to turn in?",
    "Show my homework I haven't handed in.",
    "Tampilkan tugas yang belum saya kumpulkan.",
])
def test_planner_status_without_quote_returns_only_unfinished_rows(consented_student, question):
    fixture, client, csrf = consented_student
    mocked(fixture, proposal("academic_read", tool="get_my_assignments", status="unfinished"))
    response = send(client, csrf, {"message": question})
    assert response.status_code == 200
    assert response.json["academic"]["rows"]
    assert all(row[-1].casefold() in {"pending", "not submitted", "belum dikumpulkan"}
               for row in response.json["academic"]["rows"])
    assert len(fixture.calls) == 1
    request = fixture.calls[0]
    assert "tools" not in request and request["response_format"]["json_schema"]["strict"] is True
    assert request["messages"] == intent_classifier.planner_messages(
        question, datetime(2026, 11, 30, 9, tzinfo=WIB),
    )
    assert not fixture.reminder_rows and not fixture.reminder_calls


@pytest.mark.parametrize("question,reason", [
    ("Which of my coursework tasks still need submitting?", "filter_information_missing"),
    ("Show the coursework I already submitted.", "filter_unsupported"),
    ("List my homework awaiting grading.", "filter_unsupported"),
    ("Don't show my unfinished assignments.", "filter_unsupported"),
    ("Show my submitted and unfinished coursework.", "filter_conflicting"),
])
def test_unsafe_or_missing_status_cannot_fall_back_to_an_unfiltered_read(consented_student, question, reason):
    from app.intent_diagnostics import capture_observations

    fixture, client, csrf = consented_student
    args = {} if reason == "filter_information_missing" else {"status": "unfinished"}
    mocked(fixture, proposal("academic_read", tool="get_my_assignments", **args))
    with capture_observations() as events:
        response = send(client, csrf, {"message": question})
    assert response.headers["X-Action-Status"] == "clarification_required"
    assert "academic" not in response.json and not fixture.academic_queries
    assert any(event.get("reason") == reason for event in events)
    assert len(fixture.calls) == 1


def test_local_assignment_filters_do_not_need_provider_consent(student):
    fixture, client, csrf = student
    response = send(client, csrf, {"message": "Which of my assignments still need to be submitted?"})
    assert response.status_code == 200 and response.json["academic"]["rows"]
    assert all(row[-1].casefold() == "pending" for row in response.json["academic"]["rows"])
    assert not fixture.calls


@pytest.mark.parametrize("question,language,fragment", [
    ("Show my homework I already turned in.", "en", "completed assignments filter is unavailable"),
    ("Tampilkan tugas yang sudah saya kumpulkan.", "id", "Filter tugas yang sudah dikumpulkan tidak tersedia"),
])
def test_planner_unsupported_assignment_status_explains_filter(consented_student, question, language, fragment):
    fixture, client, csrf = consented_student
    mocked(fixture, proposal("unsupported", language=language))
    response = send(client, csrf, {"message": question})
    assert response.status_code == 200 and response.headers["X-Action-Status"] == "unsupported_action"
    assert fragment in response.json["private_reply"]
    assert "Reminders" not in response.json["private_reply"] and "Pengingat" not in response.json["private_reply"]
    assert "academic" not in response.json and not fixture.academic_queries and not fixture.reminder_calls
    assert len(fixture.calls) == 1


def test_local_completed_assignments_clarify_without_a_lookup_or_provider(student):
    fixture, client, csrf = student
    response = send(client, csrf, {"message": "Show my completed assignments."})
    assert response.headers["X-Action-Status"] == "clarification_required"
    assert "completed assignments filter is unavailable" in response.json["private_reply"]
    assert not fixture.calls and not fixture.academic_queries
