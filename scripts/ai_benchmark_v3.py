"""Consent-aware development supplement. Run the original rubric separately with v2."""
import argparse
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from app.semantic_tools import CONTRACTS
import json

from app.action_reliability import AWAITING, CLARIFICATION

from . import ai_benchmark as bench, ai_benchmark_v2 as v2
from .evaluate_research import Budget


def proposal(intent="reminder_preview", **fields):
    """Build the current wire format for benchmark fixtures."""
    default = {"reminder_preview": "create_my_reminder", "reminder_list": "get_my_reminders"}.get(intent, intent)
    op = fields.pop("tool", default) or intent
    lang = fields.pop("language", "en")
    evidence = fields.pop("evidence", None)
    fields = {key: value for key, value in fields.items() if key != "ambiguity" or value != "none"}
    parameters = CONTRACTS[op].parameters if op in CONTRACTS else ()
    return {"lang": lang, "evidence": evidence, "plan": {"op": op, **dict.fromkeys(parameters), **fields}}


def cases():
    known = next(row for row in bench.load_scenarios()[0]
                 if row["split"] == "development" and row["id"] == "REM-10")
    utterance = known["turns"][0]["input"]["message"]
    expected_preview = known["turns"][0]["expected"]["parameters"]
    mock = proposal(title=expected_preview["title"], category="study", date="besok", time="jam 8 malam")
    academic = proposal("academic_read", tool="get_my_grades", assessment_type="UTS")
    return [
        ("REM-10-opt-out", utterance, False, mock, "reminder", "create_my_reminder", None, CLARIFICATION, 0),
        ("REM-10-opt-in", utterance, True, mock, "reminder", "create_my_reminder", expected_preview, AWAITING, 1),
        ("informal-evening", "Ntar malem ingetin gua belajar jam 9", True,
         proposal(title="belajar", category="study", date="Ntar malem", time="jam 9"),
         "reminder", "create_my_reminder", {"title": "belajar", "category": "study",
         "remind_at": "2026-11-30T14:00:00+00:00", "due_at": "2026-11-30T14:00:00+00:00"}, AWAITING, 1),
        ("ambiguous-time", "Ingatin gua belajar besok jam 7.", True,
         proposal(title="belajar", category="study", date="besok", time="jam 7"),
         "reminder", "create_my_reminder", None, CLARIFICATION, 1),
        ("detected-identifier", "Gw mau diingetin review 1234567890 besok jam 8 malam", True, mock,
         "reminder", "create_my_reminder", None, CLARIFICATION, 0),
        ("read-opt-out", "How did I do on my midterm?", False, academic,
         "academic", None, {}, CLARIFICATION, 0),
        ("read-opt-in", "How did I do on my midterm?", True, academic,
         "academic", "get_my_grades", {"assessment_type": "UTS"}, "no_action_performed", 1),
        ("wrong-academic-filter", "How did I do on my midterm?", True, proposal("academic_read", tool="get_my_grades", assessment_type="UAS"),
         None, None, None, CLARIFICATION, 1),
    ]


def evaluate(mode):
    rows = []
    with bench.execution_boundary(mode):
        for label, message, consent, fixture, route, tool, parameters, status, calls in cases():
            actual = {"handler": None, "tool": None, "parameters": None}
            scenario = {"role": "student", "fixture_refs": ["student", "reminders"]}
            browser = bench.BrowserFixture(scenario, mode, None)
            budget = Budget(5, 50_000)

            def observe(handler, original):
                def invoke(intent, *args, **kwargs):
                    actual.update(handler=handler, tool=intent.tool)
                    if handler == "academic":
                        actual["parameters"] = intent.arguments
                    return original(intent, *args, **kwargs)
                return invoke

            def observe_ticket(profile, action, payload, request_id):
                actual["parameters"] = payload
                return ticket(profile, action, payload, request_id)

            ticket = bench.reminder_service.ticket

            def classifier_fixture(step, index):
                assert index == 0
                return bench.completion_fixture(json.dumps(fixture))

            step = {"input": {"message": message, "intent_consent": consent}, "expected": {
                "intent": "public", "behavior": "answer", "review": [], "provider_requests": [0, 0], "mutation": 0,
            }}
            with ExitStack() as stack:
                stack.enter_context(patch.object(bench, "mock_response", classifier_fixture))
                stack.enter_context(patch.object(bench.reminder_service, "ticket", observe_ticket))
                for name, handler in (("handle_reminder", "reminder"), ("dispatch_academic", "academic")):
                    stack.enter_context(patch.object(bench.chat_routes, name,
                                                     observe(handler, getattr(bench.chat_routes, name))))
                turn, _ = v2.run_step(browser, step, mode, budget, "offline-fixture")
            observed = turn["observed"]
            runtime = turn["runtime_v2"]
            actual.update(action_status=runtime.get("action_status"), clarification=runtime.get("action_status") == CLARIFICATION,
                          provider_requests=observed["provider_requests"], reserved_tokens=budget.tokens,
                          mutation=observed["mutation"], disclosure=observed.get("disclosure"))
            expected = dict(handler=route, tool=tool, parameters=parameters, action_status=status,
                            clarification=status == CLARIFICATION, provider_requests=calls, mutation=0, disclosure=False)
            verdict = "NOT RUN" if not runtime["response_observed"] else (
                "PASS" if all(actual[key] == value for key, value in expected.items()) else "FAIL")
            rows.append(dict(id=label, consent=consent, verdict=verdict, expected=expected,
                             actual=actual, runtime=runtime, stop_reason=observed.get("stop_reason")))
    return dict(schema_version=3, mode=mode, split="development", live_provider_requests=0,
                semantic_review="unverified", cases=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "mock"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.mode)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
        file.write("\n")
    for row in result["cases"]:
        print(row["id"], row["verdict"])


if __name__ == "__main__":
    main()
