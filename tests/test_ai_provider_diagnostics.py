import json

import httpx
import pytest
from groq import Groq

from app import ai_service, intent_classifier
from app.intent_diagnostics import capture_observations, provider_response
from scripts.ai_benchmark_v3 import proposal
from scripts.ai_provider_diagnostics import fixture_response
from scripts.ai_provider_pacing import LivePacing
from scripts.evaluate_research import BudgetExhausted


@pytest.mark.parametrize("content, last_stage", [
    ("invalid-json synthetic-record-marker", "parse"),
    ('{"lang":"en","evidence":null,"plan":{"op":"get_my_grades","assessment_type":null,"owner":"synthetic-record-marker"}}',
     "schema"),
])
def test_decode_observations_distinguish_json_and_contract_failure(content, last_stage, caplog):
    caplog.set_level("INFO", logger="app.intent_diagnostics")
    with capture_observations() as events, pytest.raises(intent_classifier.ClassifierFailure):
        intent_classifier.decode(content)
    assert events[-1]["stage"] == last_stage and events[-1]["outcome"] == "failed"
    if last_stage == "schema":
        assert events[-1]["intent"] == "academic_read" and events[-1]["tool"] == "get_my_grades"
    assert "synthetic-record-marker" not in caplog.text


def test_sdk_usage_and_headers_are_measured_without_retaining_body(caplog):
    caplog.set_level("INFO", logger="app.intent_diagnostics")
    completion = fixture_response("sensitive-response-marker")
    document = completion.json()
    document["choices"][0]["finish_reason"] = "length"
    document["choices"][0]["message"]["reasoning"] = "hidden-reasoning-marker"
    transport = httpx.MockTransport(lambda _: httpx.Response(
        200, json=document, headers={**dict(completion.headers), "x-ratelimit-limit-requests": "raw-header-marker"},
    ))
    with capture_observations() as events, Groq(
        api_key="hidden-key-marker", max_retries=0,
        http_client=httpx.Client(transport=transport, event_hooks={"response": [provider_response]}),
    ) as client:
        ai_service.request_completion(client, intent_classifier.MODEL, [{"role": "user", "content": "raw-prompt-marker"}],
                                      {}, 100)
    event, = events
    assert event["http_status"] == 200 and event["finish_reason"] == "length"
    assert event["prompt_tokens"] == 90 and event["completion_tokens"] == 24 and event["reasoning_tokens"] == 8
    assert event["reserved_tokens"] > 100 and event["latency_ms"] >= 0
    assert event["rate_limits"]["x-ratelimit-remaining-tokens"] == 8000
    assert "-marker" not in caplog.text and "-marker" not in json.dumps(events)


def test_compact_args_remain_typed_and_duplicate_fields_are_denied():
    plan = proposal("academic_read", tool="get_my_gpa", year=2026, term=2, scope="semester")
    value = intent_classifier.decode(json.dumps(plan))
    assert value["year"] == 2026 and value["term"] == 2
    duplicate = json.dumps(plan).replace('"term": 2', '"term": 2, "term": 1')
    with capture_observations() as events, pytest.raises(intent_classifier.ClassifierFailure):
        intent_classifier.decode(duplicate)
    assert events[-1]["reason"] == "duplicate_parameter" and events[-1]["parameter"] == "term"


def test_rate_limit_stops_without_an_automatic_retry():
    now = [0]
    delays = []
    def wait(seconds):
        delays.append(seconds)
        now[0] += seconds
    pacing = LivePacing(15, timer=lambda: now[0], wait=wait)
    pacing(1000)
    pacing.observe({"http_status": 200, "rate_limits": {"x-ratelimit-remaining-tokens": 100,
                                                         "x-ratelimit-reset-tokens": "2s"}})
    pacing(1000)
    assert delays == [15]
    pacing.observe({"http_status": 429, "rate_limits": {"retry-after": 42}})
    with pytest.raises(BudgetExhausted):
        pacing(1000)
    assert delays == [15] and pacing.stop_reason == "provider_rate_limit"


def test_rate_limit_remaining_tokens_prevents_sending():
    now = [0]
    def wait(seconds):
        now[0] += seconds
    pacing = LivePacing(2, timer=lambda: now[0], wait=wait)
    pacing(500)
    pacing.observe({"http_status": 200, "rate_limits": {"x-ratelimit-remaining-tokens": 400,
                                                         "x-ratelimit-reset-tokens": "20s"}})
    with pytest.raises(BudgetExhausted):
        pacing(500)
    assert pacing.stop_reason == "provider_tokens_remaining"


@pytest.mark.parametrize("payload,reason,parameter", [
    ([], "invalid_envelope", None),
    ({"lang": "en", "evidence": None, "plan": {"op": "proprietary-marker"}}, "unknown_operation", "op"),
    (proposal("academic_read", tool="get_my_grades", period="today"), "unsupported_parameter", "period"),
    (proposal("academic_read", tool="get_my_grades", private_key_marker="private-value-marker"),
     "unsupported_parameter", None),
    (proposal("academic_read", tool="get_my_grades", assessment_type=False), "invalid_parameter_type", "assessment_type"),
    (proposal("academic_read", tool="get_my_grades", assessment_type="examination-marker"),
     "invalid_enum_value", "assessment_type"),
    (proposal("academic_read", tool="get_my_gpa", year="20.26", term=2), "invalid_numeric_parameter", "year"),
    (proposal("academic_read", tool="get_my_gpa", year=2026, term=0), "invalid_numeric_parameter", "term"),
    (proposal("academic_read", tool="get_my_gpa", year=2026), "missing_required_parameter", "term"),
    (proposal("public", tool="find_classroom"), "missing_required_parameter", "query"),
    (proposal("reminder_preview", title="x" * 121, time="18:00", date="tomorrow", category="study"),
     "invalid_parameter_length", "title"),
    (proposal("reminder_list", evidence=["raw-evidence-marker"]), "invalid_evidence_format", "evidence"),
])
def test_precise_plan_rejection_reasons(payload, reason, parameter, caplog):
    caplog.set_level("INFO", logger="app.intent_diagnostics")
    with capture_observations(synthetic_proposals=True) as events, pytest.raises(intent_classifier.ClassifierFailure):
        intent_classifier.decode(json.dumps(payload))
    assert events[-1]["stage"] == "schema"
    assert events[-1]["reason"] == reason and events[-1]["parameter"] == parameter
    for forbidden in ("proprietary-marker", "private_key_marker", "private-value-marker",
                      "examination-marker", "raw-evidence-marker"):
        assert forbidden not in caplog.text and forbidden not in json.dumps(events)


def test_operation_specific_schema_has_no_global_argument_bucket():
    from app.semantic_tools import CONTRACTS

    schema = intent_classifier.FORMAT["json_schema"]["schema"]
    assert schema["additionalProperties"] is False
    branches = schema["properties"]["plan"]["anyOf"]
    seen = set()
    for branch in branches:
        fields = branch["properties"]
        assert branch["additionalProperties"] is False and set(branch["required"]) == fields.keys()
        for operation in fields["op"]["enum"]:
            assert operation not in seen
            seen.add(operation)
            assert fields.keys() - {"op"} == CONTRACTS[operation].parameters
            for name in CONTRACTS[operation].required:
                assert isinstance(fields[name]["type"], str)
    assert seen == CONTRACTS.keys()


@pytest.mark.parametrize("wire,key,expected", [
    (proposal("academic_read", tool="get_my_grades", assessment_type=" midterm "), "assessment_type", "UTS"),
    (proposal("academic_read", tool="get_my_gpa", year=" 2026 ", term=2, scope="SEMESTER"), "year", 2026),
    (proposal("academic_read", tool="get_my_assignments", period="this week", status="Unfinished"),
     "period", "this_week"),
    (proposal("reminder_list", category=" STUDY "), "category", "study"),
])
def test_lossless_plan_normalization(wire, key, expected):
    assert intent_classifier.decode(json.dumps(wire))[key] == expected


def test_synthetic_projection_contains_only_known_labels_and_types(caplog):
    caplog.set_level("INFO", logger="app.intent_diagnostics")
    wire = json.dumps(proposal("academic_read", tool="get_my_grades", assessment_type="UTS",
                               evidence="never-persist-evidence-marker"))
    with capture_observations() as ordinary:
        intent_classifier.decode(wire)
    with capture_observations(synthetic_proposals=True) as synthetic:
        intent_classifier.decode(wire)
    assert all(event["stage"] != "synthetic_proposal" for event in ordinary)
    shape, = [event for event in synthetic if event["stage"] == "synthetic_proposal"]
    assert shape["operation"] == "get_my_grades" and shape["parameters"] == {"assessment_type": "string"}
    assert "UTS" not in json.dumps(shape) and "never-persist-evidence-marker" not in json.dumps(synthetic)
    assert "synthetic_proposal" not in caplog.text


def test_flask_cli_emits_development_diagnostics_without_duplicates():
    import os
    import subprocess
    import sys

    command = [sys.executable, "-m", "flask", "--app", "app", "shell"]
    code = (
        "from app import create_app\n"
        "other = create_app()\n"
        "r = other.test_client().post('/api/chat', base_url='http://localhost', "
        "json={'message':'fixture-private-logging-probe'})\n"
        "assert r.status_code in {400, 403, 503}\n"
    )
    for mode in ("development", "production"):
        completed = subprocess.run(command, input=code, text=True, capture_output=True, check=True, timeout=15, env={
            "PATH": os.environ["PATH"], "FLASK_SKIP_DOTENV": "1", "CAMPUS_ENV": mode,
            "CAMPUS_CHAT_ROUTING_DIAGNOSTICS": "1",
        })
        assert "Traceback" not in completed.stderr
        events = [json.loads(line.split("AI diagnostic ", 1)[1]) for line in completed.stderr.splitlines()
                  if "AI diagnostic " in line]
        if mode == "development":
            assert [event["stage"] for event in events] == ["http", "routing_result"]
        else:
            assert not events
        assert "fixture-private-logging-probe" not in completed.stdout + completed.stderr
