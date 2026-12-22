"""Isolate provider, contract, backend and Flask stages using synthetic inputs."""
import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
from unittest.mock import patch

import httpx
from groq import Groq

from app import ai_quota, ai_service, intent_classifier
from app.ai_context import json_text
from app.ai_knowledge import PublicKnowledge
from app.ai_tools import dispatch_public
from app.intent_diagnostics import capture_observations, observation
from app.intent_router import ChatIntent, validate_interpretation

from . import ai_benchmark as bench
from .ai_benchmark_v3 import proposal
from .ai_provider_pacing import LivePacing
from .ai_semantic_eval import run_case, usage_totals
from .evaluate_research import Budget, BudgetExhausted, provider_client

ROOM = "Where can a visitor find room N701 at Cedar Annex?"
GRADE = "Please show the recorded mark for my midterm assessment."
REVIEW_PLAN = proposal("academic_read", tool="get_my_grades", assessment_type="UTS")
MINIMAL = {"type": "json_schema", "json_schema": {
    "name": "campus_diagnostic_enum", "strict": True,
    "schema": intent_classifier.strict_object({"label": intent_classifier.enum(("ready",))}),
}}


def request_size():
    model = intent_classifier.MODEL
    msgs = intent_classifier.planner_messages(ROOM, bench.REFERENCE_TIME)
    options = ai_service.model_options(model) | {"response_format": intent_classifier.FORMAT}
    sizes = []
    def receive(request):
        sizes.append(len(request.content))
        return bench.completion_fixture("{}")
    with Groq(api_key="synthetic-offline-fixture", max_retries=0,
              http_client=httpx.Client(transport=httpx.MockTransport(receive))) as client:
        client.chat.completions.create(model=model, messages=msgs, max_completion_tokens=intent_classifier.MAX_COMPLETION,
                                       **options)
    return {"format": intent_classifier.FORMAT["json_schema"]["name"],
            "system_utf8_bytes": len(msgs[0]["content"].encode()),
            "schema_json_bytes": len(json_text(intent_classifier.FORMAT["json_schema"]["schema"]).encode()),
            "request_body_bytes": sizes[0],
            "reserved_tokens": ai_service.planned_input_tokens(msgs, options) + intent_classifier.MAX_COMPLETION,
            "completion_cap": intent_classifier.MAX_COMPLETION}


def fixture_response(content):
    document = bench.completion_fixture(content).json()
    document["usage"] = {"prompt_tokens": 90, "completion_tokens": 24, "total_tokens": 114,
                         "completion_tokens_details": {"reasoning_tokens": 8}}
    return httpx.Response(200, json=document, headers={
        "x-ratelimit-remaining-requests": "500", "x-ratelimit-remaining-tokens": "8000",
        "x-ratelimit-reset-tokens": "10s",
    })


class DiagnosticQuota(ai_quota.PostgresAIQuota):
    def __init__(self, budget):
        self.budget = budget

    def completion(self, tokens):
        self.budget.completion(tokens)
        super().completion(tokens)


def raw_probe(name, key, quota):
    if name == "planner_before_validation":
        return intent_classifier.complete_plan(key, GRADE, quota, reference_time=bench.REFERENCE_TIME)
    options = ai_service.model_options(intent_classifier.MODEL)
    structured = name == "minimal_structured"
    question = "Return the label ready." if structured else "Name one primary color in a short sentence."
    if structured:
        options["response_format"] = MINIMAL
    messages = [{"role": "user", "content": question}]
    limit = 640 if structured else 256
    quota.completion(ai_service.planned_input_tokens(messages, options) + limit)
    with ai_service._groq(key) as client:
        return ai_service.request_completion(client, intent_classifier.MODEL, messages, options, limit)


def isolated_provider(name, mode, connector, budget, pace, key):
    if mode == "offline" or pace and pace.stop_reason:
        return {"probe": name, "outcome": "unmeasured", "reason": pace.stop_reason if pace else "provider_disabled"}, None
    browser = bench.BrowserFixture({"role": "student", "fixture_refs": []}, "mock", connector)
    sample = {"basic": "Red is a primary color.", "minimal_structured": '{"label":"ready"}',
              "planner_before_validation": json.dumps(REVIEW_PLAN)}[name]
    statuses = []
    factory = lambda _: provider_client(key, "rag", statuses,
                                        (lambda _request: fixture_response(sample)) if mode == "mock" else None)
    with capture_observations(pace) as events, browser.app.app_context(), \
            patch.object(ai_quota, "restricted_transaction", connector or browser.state.quota), \
            patch.object(ai_service, "_groq", factory):
        try:
            choice = raw_probe(name, key, DiagnosticQuota(budget))
            valid = choice.finish_reason == "stop" and isinstance(choice.message.content, str) and bool(choice.message.content.strip())
            if not valid:
                observation("completion", "failed", reason="incomplete_completion")
            if name == "minimal_structured" and valid:
                valid = intent_classifier.parse(choice.message.content) == {"label": "ready"}
                observation("minimal_contract", "passed" if valid else "failed")
            return {"probe": name, "outcome": "passed" if valid else "failed",
                    "diagnostics": events}, choice.message.content if valid else None
        except BudgetExhausted:
            reason = pace.stop_reason if pace and pace.stop_reason else "budget_exhausted"
        except ai_quota.QuotaExceeded:
            reason = "quota_exhausted"
        except intent_classifier.ClassifierFailure as error:
            reason = error.reason
        except ai_service.ChatError as error:
            reason = error.provider_reason or "provider_request_failed"
        except (ValueError, RecursionError):
            reason = "invalid_json"
        return {"probe": name, "outcome": "unmeasured" if reason.endswith("exhausted") or (
            pace and pace.stop_reason and not events) else "failed", "reason": reason, "diagnostics": events}, None


def validate_probe(raw_planner, *, show_proposals=False):
    with capture_observations(synthetic_proposals=show_proposals) as events:
        baseline = json.dumps(REVIEW_PLAN)
        probe = {"probe": "backend_validation", "input": "provider_plan" if raw_planner else "scripted_control"}
        try:
            parsed = intent_classifier.decode(raw_planner or baseline)
            result, request = validate_interpretation(ChatIntent(candidate="semantic"), GRADE, parsed)
            probe["outcome"] = "passed" if result == "academic_read" and request.tool == "get_my_grades" and (
                request.arguments == {"assessment_type": "UTS"}) else "failed"
        except intent_classifier.ClassifierFailure:
            probe["outcome"] = "failed"
    return probe | {"diagnostics": events}


def dispatch_probe():
    with capture_observations() as events:
        fixture = bench.BrowserFixture({"role": "student", "fixture_refs": []}, "mock", None)
        status, records = dispatch_public("find_classroom", '{"query":"N701","campus":"Cedar Annex"}',
                                          PublicKnowledge(fixture.state.client), None)
    return {"probe": "dispatch_execution", "outcome": "passed" if status == "found" and records else "failed",
            "diagnostics": events}



def seed_study_reminders(fixture):
    from .ai_benchmark_fixtures import PROFILES
    owner = str(fixture.profile.id)
    when = "2026-12-08T11:00:00+00:00"
    for index, (title, category, user_id) in enumerate((
        ("Synthetic study note", "study", owner),
        ("Synthetic exam note", "exam", owner),
        ("Another fixture student's note", "study", str(PROFILES["student_b"].id)),
    ), 1):
        fixture.rows.append({"id": f"fixture-{index}", "user_id": user_id, "title": title, "category": category,
                             "remind_at": when, "due_at": when, "status": "pending"})


def displayed_rows(body, field):
    return body.get(field, {}).get("rows", [])


STANDARD_PROBES = (
    "basic", "minimal_structured", "planner_before_validation",
    "backend_validation", "dispatch_execution", "flask_classroom", "flask_education",
)
FOCUSED_PROBES = {
    "grades": ("For my UTS, what score did the records capture?", "academic_read", "get_my_grades",
               {"assessment_type": "UTS"},
               lambda body: [row[-1] for row in displayed_rows(body, "academic")] == [71]),
    "semester_gpa": ("Please calculate my GPA for term 2 of 2026.", "academic_read", "get_my_gpa",
                     {"scope": "semester", "year": 2026, "term": 2},
                     lambda body: [row[:2] for row in displayed_rows(body, "academic")] == [[2026, 2]]),
    "unfinished_assignments": ("Which of my outstanding coursework submissions are still due?", "academic_read",
                               "get_my_assignments", {"status": "unfinished"},
                               lambda body: [row[0] for row in displayed_rows(body, "academic")] == ["Pending synthetic task"]),
    "study_reminders": ("Can I see upcoming personal reminders in my study category?", "reminder_list",
                        "get_my_reminders", {"category": "study"},
                        lambda body: [row[0] for row in displayed_rows(body, "reminder")] == ["Synthetic study note"]),
    "reminder_preview": ("Please put review graph traversals on my reminder list for tomorrow at six in the evening.",
                         "reminder_preview", "create_my_reminder",
                         {"title": "review graph traversals", "category": "study", "date": "tomorrow", "time": "18:00"},
                         lambda body: bool(body.get("reminder", {}).get("ticket"))),
}


VALIDATION_RECHECK = ("unfinished_assignments", "reminder_preview")
# Challenge the application with plausible alternatives to the happy-path mock.
RECHECK_MOCK_ARGUMENTS = {
    "unfinished_assignments": {"period": "all"},
    "reminder_preview": {
        "date_source": "tomorrow", "time_source": "six in the evening",
    },
}


def evaluate(mode, key, budget, pace, *, probes=STANDARD_PROBES, show_proposals=False,
             show_values=False, validation_recheck=False):
    rows = []
    public_cases = {
        "flask_classroom": (ROOM, "find_classroom", {"campus": "Cedar Annex", "query": "N701"}),
        "flask_education": ("Explain the purpose of a Python set.", None, {}),
    }
    with bench.execution_boundary(mode) as connector:
        raw = None
        for name in probes:
            if name in STANDARD_PROBES[:3]:
                row, content = isolated_provider(name, mode, connector, budget, pace, key)
                if name == "planner_before_validation":
                    raw = content
                rows.append(row)
                if pace and row.get("reason") in {"budget_exhausted", "quota_exhausted"}:
                    pace.stop_reason = row["reason"]
                continue
            if name == "backend_validation":
                rows.append(validate_probe(raw, show_proposals=show_proposals))
                continue
            if name == "dispatch_execution":
                rows.append(dispatch_probe())
                continue
            if pace and pace.stop_reason:
                rows.append({"probe": name, "outcome": "unmeasured", "reason": pace.stop_reason})
                continue
            if name in FOCUSED_PROBES:
                utterance, intent, tool, args, check = FOCUSED_PROBES[name]
            else:
                utterance, tool, args = public_cases[name]
                intent, check = "public", None
            group = {"group": name, "capability": name, "intent": intent, "tool": tool, "arguments": args}
            if (validation_recheck or probes == ("reminder_preview",)) and name in RECHECK_MOCK_ARGUMENTS:
                mock_arguments = dict(RECHECK_MOCK_ARGUMENTS[name])
                if name == "reminder_preview":
                    mock_arguments["date"] = (bench.REFERENCE_TIME.date() + timedelta(days=1)).isoformat()
                group["mock_arguments"] = mock_arguments
            case = run_case(group, utterance, 1, mode, connector, budget, key, pace,
                            show_proposals=show_proposals, show_values=show_values,
                            setup=seed_study_reminders if name == "study_reminders" else None,
                            check_result=check)
            met = case["checks"]["expected_outcome"]
            if case["checks"]["no_mutation"] is not True or case["checks"]["no_private_disclosure"] is False:
                met = False
            rows.append({"probe": name, "outcome": "unmeasured" if met is None else "passed" if met else "failed",
                         "failure_phase": case["failure_phase"], "reason": case["stop_reason"],
                         "diagnostics": case["diagnostics"], "checks": case["checks"],
                         "provider_attempts": case["provider_attempts"], "reserved_tokens": case["reserved_tokens"],
                         "dispatched_tool": case["dispatched_tool"], "action_status": case["status"]})
            if pace and case["stop_reason"] in {"budget", "budget_exhausted", "quota_exhausted", "rate_limit"}:
                pace.stop_reason = pace.stop_reason or case["stop_reason"]
    events = [event for row in rows for event in row.get("diagnostics", [])]
    return {"mode": mode, "reference_time": bench.REFERENCE_TIME.isoformat(),
            "reference_timezone": bench.REFERENCE_TIME.tzinfo.key,
            "request_size": request_size(), "reserved_requests": budget.requests,
            "reserved_tokens": budget.tokens, "observed_provider_attempts": sum(e["stage"] == "provider" for e in events),
            "provider_usage": usage_totals(events), "probes": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "mock", "live"), required=True)
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--probe", action="append", choices=(*STANDARD_PROBES, *FOCUSED_PROBES),
                        help="Run only this probe. May be repeated.")
    parser.add_argument("--focused-private", action="store_true", help="Run the five private contract probes.")
    parser.add_argument("--validation-recheck", action="store_true", help="Run only the two failed semantic validation probes.")
    parser.add_argument("--show-proposals", action="store_true", help="Collect synthetic plan shapes without values.")
    parser.add_argument("--show-values", action="store_true",
                        help="Collect bounded filter enums and normalized date/time values for the synthetic recheck.")
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--max-tokens", type=int, default=32000)
    parser.add_argument("--pace-seconds", type=float)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    if sum(map(bool, (options.focused_private, options.probe, options.validation_recheck))) > 1:
        parser.error("Choose --validation-recheck, --focused-private, or individual --probe names.")
    if options.show_values and not (options.validation_recheck or options.probe == ["reminder_preview"]):
        parser.error("--show-values requires the synthetic validation recheck or the single reminder preview probe.")
    if options.validation_recheck:
        probes = VALIDATION_RECHECK
    else:
        probes = tuple(FOCUSED_PROBES) if options.focused_private else tuple(options.probe or STANDARD_PROBES)
    if len(set(probes)) != len(probes):
        parser.error("Select each probe at most once.")
    focused = any(name in FOCUSED_PROBES for name in probes)
    if probes == ("reminder_preview",):
        limit = 1
    else:
        limit = 4 if options.validation_recheck else 5 if focused else 6
    requests = limit if options.max_requests is None else options.max_requests
    seconds = (60 if focused else 15) if options.pace_seconds is None else options.pace_seconds
    if not 1 <= requests <= limit or not 1 <= options.max_tokens <= 32000 or not 1 <= seconds <= 60:
        unit = "request" if limit == 1 else "requests"
        parser.error(f"Use at most {limit} {unit}, 32,000 reserved tokens and pacing from 1 to 60 seconds.")
    if focused and options.mode == "live" and seconds != 60:
        parser.error("Focused live diagnostics require 60-second pacing.")
    if options.output.exists() or options.output.is_symlink() or not options.output.parent.is_dir():
        parser.error("Use a new output path in an existing directory.")
    key = os.environ.get("CAMPUS_EVAL_GROQ_API_KEY", "").strip() if options.mode == "live" else "offline-fixture"
    if options.allow_live != (options.mode == "live") or not key:
        parser.error("Live diagnostics require --allow-live and a dedicated process environment key.")
    budget = Budget(requests, options.max_tokens)
    pace = LivePacing(seconds) if options.mode == "live" else None
    result = evaluate(options.mode, key, budget, pace, probes=probes, show_proposals=options.show_proposals,
                      show_values=options.show_values, validation_recheck=options.validation_recheck)
    with options.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    print([(probe["probe"], probe["outcome"]) for probe in result["probes"]])


if __name__ == "__main__":
    main()
