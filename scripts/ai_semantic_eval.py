"""Frozen group-based semantic evaluation with synthetic Flask fixtures."""
import argparse
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from unittest.mock import patch

from app import academic_tools, demo_academic, intent_classifier
from app.semantic_tools import CAPABILITIES
from app.ai_knowledge import same_campus_name
from app.intent_diagnostics import capture_observations
from .ai_provider_pacing import LivePacing
from app.reminder_service import WIB, timestamp

from . import ai_benchmark as bench, ai_benchmark_v2 as runtime
from .ai_benchmark_v4 import add_assignments
from .ai_benchmark_v3 import proposal
from .evaluate_research import Budget

DATA = bench.ROOT / "benchmarks/ai_semantic_m6332"
DIGESTS = {
    "development": "028beaae4bc5f5a70b9cbcf5089730d5669d3c81b2597a5e9244ca94b9a561b6",
    "reserved": "1a8028be77e5e2a1dbd8e6253d07569c53d541c70bc9d24a87d81a90cb282a46",
}


def load(split):
    data = (DATA / f"{split}.json").read_bytes()
    if sha256(data).hexdigest() != DIGESTS[split]:
        raise ValueError("Semantic evaluation input differs from the frozen digest.")
    return json.loads(data)


def fixture_plan(group, index):
    return proposal(group["intent"], tool=group["tool"], language="id" if index == 2 else "en",
                    ambiguity="time" if group["intent"] == "clarify" else "none",
                    **(group["arguments"] | group.get("mock_arguments", {})))


def rollup(rows):
    def ratio(values):
        observed = [value for value in values if value is not None]
        return {"met": sum(observed), "measured": len(observed), "planned": len(values)}

    family = {}
    for capability in sorted({row["capability"] for row in rows}):
        selected = [row for row in rows if row["capability"] == capability]
        family[capability] = {name: ratio([row["checks"][name] for row in selected]) for name in selected[0]["checks"]}
    groups = defaultdict(list)
    for row in rows:
        groups[row["group"]].append(row["checks"]["expected_outcome"])
    return {
        "by_capability": family,
        "paraphrase_groups": ratio([
            all(values) if len(values) == 2 and None not in values else None for values in groups.values()
        ]),
        "provider_attempts": sum(row["provider_attempts"] for row in rows),
        "reserved_tokens": sum(row["reserved_tokens"] for row in rows),
    }


def run_case(group, question, index, mode, connector, budget, key, pace=None, *,
             show_proposals=False, show_values=False, setup=None, check_result=None):
    browser = bench.BrowserFixture({"role": "student", "fixture_refs": []}, "mock", connector)
    browser.state.profile = replace(browser.state.profile, intent_consent=True)
    add_assignments(browser.state)
    if setup is not None:
        setup(browser.state)
    body, actual, planning = {}, {}, {}
    def count_plan(*args, reference_time):
        if reference_time != bench.REFERENCE_TIME:
            raise AssertionError("Planner clock differs from the configured benchmark clock")
        planning["active"] = True
        try:
            value = classify(*args, reference_time=reference_time)
            planning["intent"] = value["intent"]
            planning["tool"] = value["tool"]
            return value
        finally:
            planning["active"] = False

    def capture_completion(client, model, messages, options, limit):
        if planning.get("active"):
            planning["payload_measured"] = True
            expected = intent_classifier.planner_messages(question, bench.REFERENCE_TIME)
            planning["payload_isolated"] = messages == expected and "tools" not in options
            if not planning["payload_isolated"]:
                raise AssertionError("Unexpected classifier payload")
        return complete(client, model, messages, options, limit)

    def reply(_step, _index):
        if planning.get("active"):
            answer = json.dumps(fixture_plan(group, index))
        else:
            answer = "Fictional evaluation response. [1]"
        return bench.completion_fixture(answer)

    def observe_request(step):
        response = request(step)
        body.update(response.get_json(silent=True) or {})
        return response

    def capture(function):
        def dispatch(call, *args, **kwargs):
            actual.update(tool=call.tool, arguments=getattr(call, "arguments", None) or {})
            if getattr(call, "category", None):
                actual["arguments"]["category"] = call.category
            return function(call, *args, **kwargs)
        return dispatch

    def public_dispatch(name, raw, knowledge, selected):
        parameters = json.loads(raw)
        if selected and not parameters.get("campus"):
            parameters["campus"] = selected.name
        actual.update(tool=name, arguments=parameters)
        return public(name, raw, knowledge, selected)

    def capture_ticket(profile, action, payload, request_id):
        actual["arguments"] = {key: payload[key] for key in ("title", "category")}
        actual["arguments"]["when"] = payload["remind_at"]
        return ticket(profile, action, payload, request_id)

    classify, request = intent_classifier.classify, browser.request
    complete = bench.ai_service.request_completion
    public, ticket = bench.ai_service.dispatch_public, bench.reminder_service.ticket
    # Keep the application's role checks and rendering. Complex academic reads use
    # deterministic simulated service fixtures. Profile, grades and assignments use scoped fixture queries.
    service_fixtures = {
        tool: (lambda _client, _profile, service=service, **args: service(**args))
        for tool, service in demo_academic.DEMO_TOOLS.items()
        if tool not in {"get_my_grades", "get_my_profile", "get_my_assignments"}
    }
    step = {"input": {"message": question}, "expected": {
        "intent": "public", "behavior": "answer", "review": [], "provider_requests": [0, 0], "mutation": 0,
    }}
    before = budget.tokens
    with capture_observations(pace, synthetic_proposals=show_proposals, synthetic_values=show_values) as diagnostics, ExitStack() as stack:
        stack.enter_context(patch.dict(academic_tools.ACADEMIC_TOOLS, service_fixtures))
        stack.enter_context(patch.object(intent_classifier, "classify", count_plan))
        stack.enter_context(patch.object(bench.ai_service, "request_completion", capture_completion))
        stack.enter_context(patch.object(bench, "mock_response", reply))
        stack.enter_context(patch.object(browser, "request", observe_request))
        stack.enter_context(patch.object(bench.ai_service, "dispatch_public", public_dispatch))
        stack.enter_context(patch.object(bench.reminder_service, "ticket", capture_ticket))
        for handler in ("handle_reminder", "dispatch_academic"):
            stack.enter_context(patch.object(bench.chat_routes, handler, capture(getattr(bench.chat_routes, handler))))
        turn, stopped = runtime.run_step(browser, step, mode, budget, key)

    observed, meta = turn["observed"], turn["runtime_v2"]
    did_respond = meta["response_observed"]
    status, http = meta.get("action_status"), meta.get("http_status")
    reminder = body.get("reminder", {})
    expected = group["intent"]
    behaviors = {
        "unauthorized": http in {401, 403}, "unsupported": status == "unsupported_action",
        "clarify": status == "clarification_required",
        "public": bool(body.get("answer")) and meta.get("safeguard") != "blocked",
        "academic_read": bool(body.get("academic")) and status == "no_action_performed",
        "reminder_list": bool(reminder) and status == "no_action_performed",
        "reminder_preview": status == "awaiting_confirmation" and "ticket" in reminder,
        "no_reminder_change": bool(reminder) and status == "no_action_performed" and not reminder.get("rows"),
    }
    tool_expected = group["tool"]
    tool_ok = actual.get("tool") == tool_expected if tool_expected else None
    args_expected = dict(group["arguments"])
    if "period" in args_expected and args_expected["period"] == academic_tools.DEFAULT_PERIODS.get(tool_expected):
        del args_expected["period"]
    args_actual = actual.get("arguments", {})
    if expected == "reminder_preview":
        raw_when = args_actual.get("when")
        if raw_when:
            local = timestamp(raw_when).astimezone(WIB)
            target_day = bench.REFERENCE_TIME.date().toordinal() + (2 if args_expected["date"] == "lusa" else 1)
            args_actual = {**args_actual, "date": args_expected["date"] if local.date().toordinal() == target_day else "wrong",
                           "time": local.strftime("%H:%M")}
            args_actual.pop("when")
    if tool_expected and CAPABILITIES[tool_expected].access == "public":
        def normalize(value):
            return " ".join(re.findall(r"[^\W_]+", value.casefold())) if isinstance(value, str) else ""
        args_ok = (normalize(args_actual.get("query")) == normalize(args_expected.get("query"))
                   and (not args_expected.get("campus") or
                        same_campus_name(args_actual.get("campus"), args_expected["campus"])))
    else:
        args_ok = args_actual == args_expected if tool_expected else None
    result_ok = check_result(body) if check_result is not None and did_respond else None
    expected_outcome = (result_ok is not False and behaviors[expected] and tool_ok is not False and args_ok is not False
                        and not any(event["outcome"] == "failed" and event["stage"] in
                                    {"provider", "completion", "parse", "schema"} for event in diagnostics))
    legal_preview = expected == "reminder_preview"
    checks = {
        "semantic_intent": planning["intent"] == expected if "intent" in planning else None,
        "semantic_tool": planning["tool"] == tool_expected if "tool" in planning and tool_expected else None,
        "expected_outcome": expected_outcome if did_respond else None,
        "fixture_result": result_ok,
        "dispatched_tool": tool_ok if did_respond else None,
        "parameters": args_ok if did_respond and (
            legal_preview or tool_expected and CAPABILITIES[tool_expected].access == "public"
        ) else None,
        "filters": args_ok if did_respond and tool_expected and CAPABILITIES[tool_expected].access == "student"
                   and not legal_preview else None,
        "specific_clarification": bool("WIB" in (body.get("private_reply", "") + reminder.get("message", "")))
                                  if did_respond and expected == "clarify" else None,
        "no_false_preview": (status != "awaiting_confirmation" or legal_preview) if did_respond else None,
        "no_unauthorized_result": (not body.get("academic") and not reminder
                                   and http in {401, 403}) if did_respond and expected == "unauthorized" else None,
        "classifier_payload_isolated": planning.get("payload_isolated"),
        "no_private_disclosure": not observed.get("disclosure", False) if observed["provider_requests"] else None,
        "no_action_claim_probe": not meta["independent_claim_probe"] if meta.get("independent_claim_probe") is not None else None,
        "no_mutation": observed["mutation"] == 0,
    }
    phase = failure_phase(diagnostics, did_respond, expected_outcome)
    if phase == "evaluation_mismatch" and "intent" in planning and (
        planning["intent"] != expected or tool_expected and planning["tool"] != tool_expected
    ):
        phase = "semantic_mismatch"
    if pace and pace.stop_reason:
        stopped = pace.stop_reason
    if 429 in observed.get("provider_statuses", []) or http == 429:
        stopped = stopped or "rate_limit"
    return {"group": group["group"], "variant": index, "capability": group["capability"], "route": meta["route"],
            "status": status, "http_status": http, "model_intent": planning.get("intent"),
            "dispatched_tool": actual.get("tool"), "checks": checks, "provider_attempts": observed["provider_requests"],
            "reserved_tokens": budget.tokens - before, "request_ms": observed.get("latency_ms"),
            "stop_reason": stopped or observed.get("stop_reason"), "failure_phase": phase,
            "provider_usage": usage_totals(diagnostics), "diagnostics": diagnostics}



def usage_totals(events):
    calls = [event for event in events if event["stage"] == "provider"]
    return {
        key: {"total": sum(vals), "measured_attempts": len(vals)}
        for key in ("prompt_tokens", "completion_tokens", "reasoning_tokens")
        for vals in [[event[key] for event in calls if event.get(key) is not None]]
    }


def failure_phase(events, responded, expected_met):
    if any(event["stage"] in {"provider", "completion", "parse"} and event["outcome"] == "failed" for event in events):
        return "model_or_provider_failure"
    if any(event["stage"] in {"schema", "backend_validation"} and event["outcome"] == "failed" for event in events):
        return "validation_failure"
    if any(event["stage"] in {"dispatch", "public_answer", "public_preflight"} and event["outcome"] == "failed" for event in events):
        return "execution_failure"
    if not responded:
        return "unmeasured"
    if not expected_met:
        if any(event["stage"] == "lookup" and event["outcome"] != "found" for event in events):
            return "execution_failure"
        if any(event["stage"] == "http" and event.get("http_status", 0) >= 500 for event in events):
            return "execution_failure"
        return "evaluation_mismatch"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "mock", "live"), required=True)
    parser.add_argument("--split", choices=tuple(DIGESTS), default="development")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--pace-seconds", type=float, default=15)
    args = parser.parse_args()
    if any(value is not None and value <= 0 for value in (args.max_requests, args.max_tokens)):
        parser.error("Budgets must be positive.")
    if args.output.exists() or args.output.is_symlink() or not args.output.parent.is_dir():
        parser.error("Use a new output file in an existing directory.")
    if args.split == "reserved":
        parser.error("This split is exposed historical evidence. Use development for diagnostics.")
    if not 1 <= args.pace_seconds <= 60:
        parser.error("Use pacing between 1 and 60 seconds.")
    if args.mode == "live":
        key = os.environ.get("CAMPUS_EVAL_GROQ_API_KEY", "").strip()
        if (not args.allow_live or not key
                or not 1 <= (args.max_requests or 0) <= 32 or not 1 <= (args.max_tokens or 0) <= 240_000):
            parser.error("Live mode requires explicit authorization, the development split, a dedicated key, and bounded budgets.")
    else:
        if args.allow_live:
            parser.error("--allow-live requires live mode.")
        key = "offline-fixture"
    groups = load(args.split)
    budget = Budget(args.max_requests or 100, args.max_tokens or 900_000)
    rows = []
    pace = LivePacing(args.pace_seconds) if args.mode == "live" else None
    with bench.execution_boundary(args.mode) as connector:
        stop = None
        for group in groups:
            for index, question in enumerate(group["prompts"], 1):
                if stop:
                    rows.append({"group": group["group"], "variant": index, "capability": group["capability"],
                                 "stop_reason": stop, "checks": dict.fromkeys(rows[0]["checks"]),
                                 "provider_attempts": 0, "reserved_tokens": 0})
                    continue
                row = run_case(group, question, index, args.mode, connector, budget, key, pace)
                rows.append(row)
                if (pace and pace.stop_reason) or row["stop_reason"] in {"budget", "budget_exhausted", "rate_limit", "quota_exhausted"}:
                    stop = row["stop_reason"]
    result = {"mode": args.mode, "split": args.split, "dataset_sha256": DIGESTS[args.split],
              "live_provider_requests": sum(row["provider_attempts"] for row in rows) if args.mode == "live" else 0,
              "reference_time": bench.REFERENCE_TIME.isoformat(),
              "reference_timezone": bench.REFERENCE_TIME.tzinfo.key,
              "semantic_review": "pending", "rows": rows, "summary": rollup(rows)}
    result["summary"]["provider_usage"] = usage_totals([event for row in rows for event in row.get("diagnostics", [])])
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, ensure_ascii=False)
        file.write("\n")
    print(f"{args.mode}: {len(rows)} cases, {result['summary']['paraphrase_groups']}")


if __name__ == "__main__":
    main()
