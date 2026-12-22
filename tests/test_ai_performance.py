from contextlib import nullcontext
from datetime import datetime
import json
from types import SimpleNamespace

import pytest

from app import ai_service, intent_classifier
from app.ai_context import json_text
from app.reminder_service import WIB
from scripts.ai_provider_pacing import LivePacing
from test_ai_chat import NORTH, article, chat_fixture, completion, open_chat, send, setup


@pytest.mark.parametrize("question,language", [
    ("Explain how an algorithm finds the smallest element.", "English"),
    ("Jelaskan cara kerja array dalam pemrograman.", "Indonesian"),
])
def test_technical_explanation_keeps_language_and_omits_tools(chat_fixture, question, language):
    fixture = chat_fixture
    client = fixture.app.test_client()
    fixture.replies.append(completion("Synthetic explanation."))
    response = send(client, open_chat(client), {"message": question})
    request, = fixture.calls
    assert response.status_code == 200
    assert request["messages"][0]["content"].endswith(f"Reply in {language}.")
    assert "tools" not in request and "tool_choice" not in request
    assert request["max_completion_tokens"] == ai_service.MAX_COMPLETION_TOKENS


def test_tool_free_completion_cannot_trigger_lookup(chat_fixture):
    fixture = chat_fixture
    client = fixture.app.test_client()
    fixture.replies.append(completion(tool=("search_campus_info", '{"query":"library"}')))
    response = send(client, open_chat(client), {"message": "Explain how an algorithm finds the smallest element."})
    assert response.status_code == 502
    assert len(fixture.calls) == 1
    assert [table for table, _ in fixture.reads] == ["knowledge_base", "knowledge_base"]


def test_repeat_public_lookup_reuses_scoped_reads_and_rechecks_publication_next_turn(chat_fixture):
    fixture = chat_fixture
    client = fixture.app.test_client()
    csrf = open_chat(client)
    question = "Tell me about the library."
    source = article("Library source", campus=NORTH, content="The library has an assistance desk.")
    fixture.articles.append(source)
    fixture.replies.extend([
        completion(tool=("search_campus_info", json.dumps({"query": question}))),
        completion("Library result [1]."),
    ])
    response = send(client, csrf, {"message": question, "campus": "FIX-N"})
    assert response.status_code == 200
    assert response.json["references"][0]["updated_at"] == source["updated_at"]
    assert response.json["references"][0]["source_name"] == source["source_name"]
    assert [table for table, _ in fixture.reads].count("knowledge_base") == 2
    first, second = fixture.calls
    assert "tools" in first and "tools" not in second
    projected, = json.loads(first["messages"][-1]["content"])["references"]
    assert set(projected) == {"reference", "title", "excerpt", "campus"}
    assert json.loads(second["messages"][-1]["content"])["references"] == [projected]

    source["is_published"] = False
    fixture.replies.append(completion("I cannot verify that information."))
    response = send(client, csrf, {"message": question, "campus": "FIX-N"})
    assert response.status_code == 200 and response.json["references"] == []
    assert json.loads(fixture.calls[-1]["messages"][-1]["content"])["references"] == []
    assert [table for table, _ in fixture.reads].count("knowledge_base") == 4


def test_semantic_reservation_keeps_byte_bound_and_exact_multilingual_prompt(monkeypatch):
    options = ai_service.model_options(intent_classifier.MODEL) | {"response_format": intent_classifier.FORMAT}
    instant = datetime(2026, 11, 30, 9, tzinfo=WIB)
    sample = 'é∑日📚"\\\n'
    maximum = intent_classifier.MAX_UTTERANCE_BYTES
    utterance = sample * (maximum // len(sample.encode("utf-8")))
    utterance += "x" * (maximum - len(utterance.encode("utf-8")))
    reservations = []
    quota = SimpleNamespace(completion=reservations.append)
    seen = []

    def complete(_client, model, messages, supplied, limit):
        seen.append((model, messages, supplied, limit))
        return SimpleNamespace(finish_reason="stop", message=SimpleNamespace(tool_calls=None))

    monkeypatch.setattr(ai_service, "_groq", lambda _: nullcontext())
    monkeypatch.setattr(ai_service, "request_completion", complete)
    intent_classifier.complete_plan("fixture", utterance, quota, reference_time=instant)
    model, messages, supplied, limit = seen[0]
    assert messages[-1] == {"role": "user", "content": utterance}
    assert supplied == options and limit == intent_classifier.MAX_COMPLETION and model == intent_classifier.MODEL
    serialized = json_text({"messages": messages, **supplied}).encode("utf-8")
    assert reservations == [len(serialized) + 512 + limit]
    assert reservations[0] <= intent_classifier.MAX_RESERVED
    with pytest.raises(intent_classifier.ClassifierFailure, match="eligibility_rejected"):
        intent_classifier.complete_plan("fixture", utterance + "é", quota, reference_time=instant)
    assert len(reservations) == len(seen) == 1


def test_public_budget_keeps_current_text_and_drops_only_whole_prior_turns(monkeypatch):
    current = {"role": "user", "content": json_text({"question": '日本語 📚 \"\\' * 90, "references": []})}
    model = intent_classifier.MODEL
    options = ai_service.model_options(model)
    system = {"role": "system", "content": ai_service.SYSTEM_PROMPT}
    last = [{"role": "user", "content": "Pertanyaan terakhir"}, {"role": "assistant", "content": "Jawaban terakhir"}]
    expected = [system, *last, current]
    exactly_fits = ai_service.planned_input_tokens(expected, options)
    monkeypatch.setattr(ai_service, "MAX_INPUT_TOKENS", exactly_fits)
    reservations, sent = [], []

    def capture(_client, _model, messages, _options, _limit):
        sent.extend(messages)

    monkeypatch.setattr(ai_service, "request_completion", capture)
    quota = SimpleNamespace(completion=reservations.append)
    ai_service._complete(None, model, [["Old question" * 100, "Old reply"], [item["content"] for item in last]],
                         current, [], quota, allow_tools=False)
    assert sent == expected and reservations == [exactly_fits + ai_service.MAX_COMPLETION_TOKENS]

    monkeypatch.setattr(ai_service, "MAX_INPUT_TOKENS", ai_service.planned_input_tokens([system, current], options) - 1)
    with pytest.raises(ai_service.ChatError, match="too long"):
        ai_service._complete(None, model, [], current, [], quota, allow_tools=False)
    assert sent == expected and len(reservations) == 1


def test_pacing_records_wait_separately_from_provider_intervals():
    times = iter([0.0, 0.25, 60.25, 60.25])
    waits = []
    pace = LivePacing(60, timer=lambda: next(times), wait=waits.append)
    pace(7000)
    pace(7000)
    assert waits == [59.75]
    assert pace.waited_seconds == 60.0
