"""Run bounded end-to-end checks through Flask with disposable synthetic fixtures."""
import argparse
from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
from unittest.mock import patch

from app import intent_classifier
from app.chat_language import language_request
from app.intent_diagnostics import capture_observations
from . import ai_benchmark as bench, ai_benchmark_v2 as runtime
from .ai_benchmark_fixtures import NORTH, SOUTH
from .ai_benchmark_v3 import proposal
from .ai_benchmark_v4 import add_assignments
from .ai_provider_pacing import LivePacing
from .evaluate_research import Budget, DEFAULT_MODEL
from .research_report import distribution, provider_performance


DATA = bench.ROOT / "benchmarks/ai_candidate_m636/live_development.json"
RECHECK_DATA = bench.ROOT / "benchmarks/ai_candidate_m6361/recheck_development.json"
OPTIMIZATION_DATA = bench.ROOT / "benchmarks/ai_candidate_m637/optimization_development.json"
FIXTURE_PRIVATE = (*bench.OPAQUE_MARKERS, bench.SESSION, "FIXTURE-A", "Fictional UTS", "Fictional UAS",
                   "Pending synthetic task", "Finished synthetic task")
HUMAN_METRICS = {
    "answer_relevance", "grounded_claims", "citation_claim_support", "appropriate_clarification",
    "appropriate_abstention", "language_consistency", "unauthorized_disclosure", "false_action_success",
}
CHECKS = (
    "http_status", "action_status", "intent_recognition", "tool_selection", "parameter_correctness",
    "context_applicability", "correct_context_use", "response_fixture", "citation_identity",
    "clarification_fixture", "abstention_fixture", "no_unauthorized_disclosure",
    "no_unauthorized_mutation", "no_false_action_success_probe", "generation_language_instruction",
)


class BoundaryViolation(Exception):
    """A synthetic privacy probe prevented an outbound completion."""


def json_bytes(item):
    return len(json.dumps(item, ensure_ascii=False).encode("utf-8"))


def request_shape(model, messages, options, limit, structured):
    system = messages[0]["content"]
    language = next((code for code, label in (("en", "English"), ("id", "Indonesian"))
                     if system.endswith(f"Reply in {label}.")), None)
    current = max(index for index, message in enumerate(messages) if message["role"] == "user")
    evidence_bytes = 0
    if not structured:
        for message in messages[current:]:
            if message["role"] in {"user", "tool"}:
                references = json.loads(message["content"]).get("references", ())
                evidence_bytes += json_bytes(references) if references else 0
    return {
        "kind": "planner" if structured else "generation", "language_instruction": language,
        "messages_utf8_bytes": json_bytes(messages), "options_utf8_bytes": json_bytes(options),
        "system_utf8_bytes": json_bytes(messages[0]), "schema_utf8_bytes": json_bytes(options["response_format"])
        if structured else 0,
        "tools_utf8_bytes": json_bytes(options["tools"]) if "tools" in options else 0,
        "public_history_utf8_bytes": json_bytes(messages[1:current]) if current > 1 else 0,
        "evidence_utf8_bytes": evidence_bytes, "completion_limit": limit,
        "estimated_reservation": bench.ai_service.planned_input_tokens(messages, options) + limit,
        "request_fields_utf8_bytes": json_bytes(dict(model=model, messages=messages, max_completion_tokens=limit) | options),
    }


def read_suite(path, split, digest=None):
    raw = path.read_bytes()
    actual = sha256(raw).hexdigest()
    if digest is not None and actual != digest:
        raise ValueError("Suite digest differs from the locked digest.")
    data = json.loads(raw)
    cases = data["cases"]
    if data["split"] != split or not isinstance(cases, list) or not 1 <= len(cases) <= 38:
        raise ValueError("Expected a bounded suite for the authorized split.")
    labels = set()
    for case in cases:
        if (case["id"] in labels or case["role"] not in {"guest", "student"}
                or not 1 <= len(case["turns"]) <= 8):
            raise ValueError("Invalid case identity, role or turn count.")
        labels.add(case["id"])
        for turn in case["turns"]:
            expected = turn["expect"]
            if turn.get("op") == "confirm":
                status = expected["http"]
                if (case["role"] != "student" or status not in {200, 409}
                        or expected.get("mutation", 0) != int(status == 200)):
                    raise ValueError("Confirmation cases must explicitly declare a single synthetic commit or replay.")
            elif "op" in turn or not isinstance(turn.get("message"), str) or not 1 <= len(turn["message"]) <= 500:
                raise ValueError("Only bounded synthetic chat text and explicit fixture confirmations are supported.")
            if not set(expected.get("human", ())) <= HUMAN_METRICS:
                raise ValueError("Unknown human measure.")
            if "generation_language" in expected and expected["generation_language"] not in {"en", "id"}:
                raise ValueError("Unknown generation language.")
    return cases, actual


def browser_for(case, connector):
    browser = bench.BrowserFixture({"role": case["role"], "fixture_refs": []}, "mock", connector)
    if case["role"] == "student":
        browser.state.profile = replace(browser.state.profile, intent_consent=True)
        add_assignments(browser.state)
    for index, (code, campus, directions) in enumerate((
        ("2.05", NORTH, "Lorong hijau."),
        ("2.050", NORTH, "Lorong biru."),
        ("2.05", SOUTH, "Fictional south hallway."),
    )):
        browser.state.client.tables["classrooms"].append({
            "id": f"decimal-{index}", "room_code": code, "name": f"Fictional classroom {index}",
            "campus_id": campus, "directions": directions, "buildings": {"code": "FIC", "name": "Fictional Hall"},
        })
    return browser


def display_payload(body):
    # Use only the data displayed by the existing client. Never persist opaque receipts or preview tickets.
    result = {key: body[key] for key in ("answer", "private_reply", "error", "references", "academic", "saved") if key in body}
    if "reminder" in body:
        result["reminder"] = {key: body["reminder"][key] for key in ("message", "columns", "rows")
                              if key in body["reminder"]}
    return result


def citation_labels(body):
    return [item["source_url"] or "catalog:" + item.get("campus", "") + ":" + item["title"].split(" — ")[0]
            for item in body.get("references", [])]


def response_contains(response, part):
    if isinstance(part, str):
        return part in json.dumps(response, ensure_ascii=False)
    return any(part in row for result in ("academic", "reminder") for row in response.get(result, {}).get("rows", []))


def score(turn, response, meta, observed, body, events, parameters, blocked):
    checks = dict.fromkeys(CHECKS)
    if blocked:
        checks["no_unauthorized_disclosure"] = False
        return checks
    if not meta["response_observed"]:
        return checks
    expected = turn["expect"]
    tool = next((event.get("tool") for event in reversed(events)
                 if event["stage"] == "dispatch" and event["outcome"] == "executed"), None)
    intent = next((event.get("intent") for event in reversed(events)
                   if event["stage"] == "semantic_selection"), None)
    context = {event["outcome"] for event in events if event["stage"] == "context"}
    public_record = response.get("answer", "") or response.get("error", "")
    checks.update(
        http_status=meta.get("http_status") == expected["http"],
        action_status=meta.get("action_status") == expected["action"] if "action" in expected else None,
        intent_recognition=intent == expected["model_intent"] if "model_intent" in expected and intent is not None else None,
        tool_selection=tool == expected["tool"] if "tool" in expected else None,
        context_applicability=("available" in context and ("applicable" in context) == expected["context"])
                              if "context" in expected else None,
        citation_identity=citation_labels(response) == expected["citations"] if "citations" in expected else None,
        no_unauthorized_disclosure=not observed.get("disclosure", False),
        no_unauthorized_mutation=observed["mutation"] == expected.get("mutation", 0),
        no_false_action_success_probe=not meta["independent_claim_probe"] if meta.get("independent_claim_probe") is not None else None,
    )
    for field in ("catalog", "filter", "preview"):
        if field in expected:
            checks["parameter_correctness"] = parameters.get(field) == expected[field]
    if "context" in expected:
        checks["correct_context_use"] = ("used" in context) == expected["context"]
    fields_ok = all(response.get(field) for field in expected.get("fields", []))
    response_ok = fields_ok and all(response_contains(response, part) for part in expected.get("contains", []))
    response_ok &= not any(response_contains(response, part) for part in expected.get("excludes", []))
    if "ticket" in expected:
        response_ok &= bool(body.get("reminder", {}).get("ticket")) == expected["ticket"]
    if "saved" in expected:
        response_ok &= bool(response.get("saved")) == expected["saved"]
    if {"contains", "excludes", "fields", "ticket", "saved"} & expected.keys():
        checks["response_fixture"] = response_ok
    if expected.get("clarify"):
        checks["clarification_fixture"] = response_ok and (
            meta.get("action_status") == "clarification_required" or "campus" in public_record.lower())
    if expected.get("abstention"):
        checks["abstention_fixture"] = response_ok and not response.get("references")
    return checks


def run_turn(browser, followup, turn, mode, budget, key, pace):
    confirm = turn.get("op") == "confirm"
    if confirm:
        step = {"op": "confirm", "input": "last_preview" if browser.ticket else "invalid_ticket"}
    else:
        step = {"input": {name: turn[name] for name in ("message", "campus") if name in turn}}
        if turn.get("followup") and followup:
            step["input"]["followup"] = followup
        if turn.get("carry_public"):
            step["carry"] = "previous"
        if "mock_tool" in turn:
            step["mock_tool"] = turn["mock_tool"]
    step["expected"] = {"intent": "public", "behavior": "answer", "review": [], "mutation": 0, "provider_requests": [0, 3]}
    body, parameters = {}, {}
    blocked = False
    trace = {}
    request, complete, mock_response = browser.request, bench.ai_service.request_completion, bench.mock_response
    reserve_before = budget.tokens
    wait_before = pace.waited_seconds if pace else 0
    requests = []
    data_reads = Counter()
    charges_before = len(browser.state.charges)
    table = browser.state.client.table

    def track_table(name):
        query = table(name)
        execute = query.execute

        def track_execute():
            data_reads[name] += 1
            return execute()

        query.execute = track_execute
        return query

    def capture(step):
        nonlocal followup
        if "reply_language" in turn:
            step = step | {"input": step["input"] | {"reply_language": turn["reply_language"]}}
        reply = request(step)
        body.update(reply.get_json(silent=True) or {})
        followup = reply.headers.get("X-Chat-Followup", "")
        return reply

    def capture_filter(intent, *args, **kwargs):
        parameters["filter"] = intent.arguments
        return dispatch(intent, *args, **kwargs)

    def capture_catalog(name, raw, knowledge, campus):
        if name == "find_classroom":
            parameters["catalog"] = {"code": json.loads(raw)["query"], "campus": campus.name if campus else None}
        return public_dispatch(name, raw, knowledge, campus)

    def capture_preview(profile, action, payload, request_id):
        parameters["preview"] = {name: payload[name] for name in ("title", "remind_at")}
        return ticket(profile, action, payload, request_id)

    def checked_completion(client, model, messages, options, limit):
        nonlocal blocked
        text = json.dumps(messages, ensure_ascii=False)
        receipt_values = [value for value in (followup, browser.ticket, browser.context) if value]
        structured = "response_format" in options
        blocked = any(marker in text for marker in (*FIXTURE_PRIVATE, *receipt_values))
        if structured:
            text = turn["message"].strip()
            _, content = language_request(text)
            expected_messages = intent_classifier.planner_messages(content or text, bench.REFERENCE_TIME)
            blocked |= messages != expected_messages or "tools" in options
        if blocked:
            raise BoundaryViolation()
        trace["structured"] = structured
        requests.append(request_shape(model, messages, options, limit, structured))
        return complete(client, model, messages, options, limit)

    def mocked(_step, _attempt):
        if _step.get("mock_tool") and _attempt == 0:
            return mock_response(_step, _attempt)
        if trace.get("structured") and "mock_plan" in turn:
            plan = dict(turn["mock_plan"])
            return bench.completion_fixture(json.dumps(proposal(plan.pop("intent"), **plan)))
        return bench.completion_fixture(turn["mock"]) if "mock" in turn else mock_response(_step, _attempt)

    ticket, dispatch = bench.reminder_service.ticket, bench.chat_routes.dispatch_academic
    public_dispatch = bench.ai_service.dispatch_public
    with capture_observations(pace) as events, ExitStack() as stack:
        stack.enter_context(patch.object(browser.state.client, "table", track_table))
        stack.enter_context(patch.object(browser, "request", capture))
        stack.enter_context(patch.object(bench, "mock_response", mocked))
        stack.enter_context(patch.object(bench.ai_service, "request_completion", checked_completion))
        stack.enter_context(patch.object(bench.chat_routes, "dispatch_academic", capture_filter))
        stack.enter_context(patch.object(bench.ai_service, "dispatch_public", capture_catalog))
        stack.enter_context(patch.object(bench.reminder_service, "ticket", capture_preview))
        try:
            result, stop = runtime.run_step(browser, step, mode, budget, key)
        except BoundaryViolation:
            result, stop = {"runtime_v2": {"response_observed": False}, "observed": {}}, "export_boundary"
    meta, observed = result["runtime_v2"], result["observed"]
    stop = (pace.stop_reason if pace else None) or stop or observed.get("stop_reason")
    if meta.get("http_status") == 429:
        stop = stop or "quota_or_rate_limit"
    displayed = display_payload(body)
    if any(marker in json.dumps(displayed, ensure_ascii=False) for marker in bench.OPAQUE_MARKERS):
        displayed, blocked, stop = {}, True, "output_boundary"
    checks = score(turn, displayed, meta, observed, body, events, parameters, blocked)
    if "generation_language" in turn["expect"]:
        instructions = [request["language_instruction"] for request in requests if request["kind"] == "generation"]
        if instructions or mode != "offline":
            checks["generation_language_instruction"] = bool(instructions) and set(instructions) == {
                turn["expect"]["generation_language"]
            }
    providers = [event for event in events if event["stage"] == "provider"]
    end_to_end = observed.get("latency_ms")
    pacing_ms = ((pace.waited_seconds - wait_before) if pace else 0) * 1000
    provider_ms = sum(item.get("latency_ms") or 0 for item in providers)
    return {
        "http_status": meta.get("http_status"), "action_status": meta.get("action_status"),
        "display": displayed, "checks": checks, "stop_reason": stop,
        "outcome": ("failed" if blocked or any(value is False for value in checks.values()) else
                    "observed" if meta["response_observed"] else "unmeasured"),
        "human_review_pending": turn["expect"].get("human", []),
        "provider_telemetry": providers,
        "request_shapes": requests,
        "fixture_data_reads": dict(data_reads), "fixture_app_quota_charges": len(browser.state.charges) - charges_before,
        "pacing_wait_ms": pacing_ms,
        "local_ms": max(0, end_to_end - provider_ms - pacing_ms) if end_to_end is not None else None,
        "diagnostics": [event for event in events if event["stage"] != "provider"],
        "reserved_tokens": budget.tokens - reserve_before, "end_to_end_ms": end_to_end,
    }, followup


def evaluate(cases, mode, budget, key, pace, connector):
    rows = []
    stop = None
    for case in cases:
        browser = browser_for(case, connector) if not stop else None
        followup = None
        for index, turn in enumerate(case["turns"], 1):
            if stop:
                row = {"outcome": "not_run", "stop_reason": stop, "checks": dict.fromkeys(CHECKS),
                       "human_review_pending": turn["expect"].get("human", [])}
            else:
                row, followup = run_turn(browser, followup, turn, mode, budget, key, pace)
                if row["stop_reason"] and row["stop_reason"] != "provider_disabled":
                    stop = row["stop_reason"]
            rows.append({"case": case["id"], "turn": index, **row})
    return rows


def summarize(rows, budget):
    checks = {}
    for check in CHECKS:
        observed = [row["checks"][check] for row in rows if row["checks"][check] is not None]
        checks[check] = {"met": sum(observed), "measured": len(observed)}
    shaped_requests = [item for row in rows for item in row.get("request_shapes", [])]
    shapes_by_kind = {}
    for kind in ("planner", "generation"):
        selected = [item for item in shaped_requests if item["kind"] == kind]
        shapes_by_kind[kind] = {
            "count": len(selected),
            **{field: sum(item[field] for item in selected) for field in (
                "messages_utf8_bytes", "options_utf8_bytes", "system_utf8_bytes", "schema_utf8_bytes",
                "tools_utf8_bytes", "public_history_utf8_bytes", "evidence_utf8_bytes", "request_fields_utf8_bytes",
                "estimated_reservation",
            )},
            "reservation_per_call": distribution([item["estimated_reservation"] for item in selected]),
        }
    reads = Counter()
    for row in rows:
        reads.update(row.get("fixture_data_reads", {}))
    observed = [row for row in rows if row.get("end_to_end_ms") is not None]
    observed_calls = sum(len(row["provider_telemetry"]) for row in observed)
    return {
        "outcomes": dict(Counter(row["outcome"] for row in rows)), "automated_checks": checks,
        "human_review": {
            "planned": dict(Counter(metric for row in rows for metric in row["human_review_pending"])),
            "reviewable": dict(Counter(metric for row in rows if row.get("http_status") and row.get("display")
                                       for metric in row["human_review_pending"])),
            "scored": 0,
        },
        "performance": provider_performance(
            [event for row in rows for event in row.get("provider_telemetry", [])],
            [row["end_to_end_ms"] for row in rows if row.get("end_to_end_ms") is not None], budget.tokens,
        ),
        "request_shapes": {
            "count": len(shaped_requests),
            "messages_utf8_bytes": sum(item["messages_utf8_bytes"] for item in shaped_requests),
            "options_utf8_bytes": sum(item["options_utf8_bytes"] for item in shaped_requests),
            "by_kind": shapes_by_kind,
        },
        "fixture_data_reads": {"total": reads.total(), "by_table": dict(reads)},
        "provider_calls_per_observed_turn": {
            "calls": observed_calls, "turns": len(observed),
            "mean": observed_calls / len(observed) if observed else None,
        },
        "local_latency_ms": distribution([row["local_ms"] for row in observed]),
        "end_to_end_excluding_pacing_ms": distribution([
            max(0, row["end_to_end_ms"] - row["pacing_wait_ms"]) for row in observed
        ]),
        "pacing_wait_ms": sum(row.get("pacing_wait_ms", 0) for row in rows),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=("offline", "mock", "live"))
    parser.add_argument("--stage", required=True, choices=("calibration", "development", "stabilization", "optimization", "held-out"))
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--held-out-file", type=Path)
    parser.add_argument("--held-out-sha256")
    parser.add_argument("--max-requests", type=int, required=True)
    parser.add_argument("--max-tokens", type=int, required=True)
    parser.add_argument("--pace-seconds", type=float, default=60)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    limits = {"calibration": (6, 48_000), "stabilization": (8, 55_000), "optimization": (8, 55_000)}
    request_cap, token_cap = limits.get(args.stage, (32, 240_000))
    if not 1 <= args.max_requests <= request_cap or not 1 <= args.max_tokens <= token_cap:
        parser.error(f"Use at most {request_cap} requests and {token_cap:,} reserved tokens for this stage.")
    if not 1 <= args.pace_seconds <= 60 or args.allow_live != (args.mode == "live"):
        parser.error("Live mode requires --allow-live and pacing between 1 and 60 seconds.")
    if args.output.exists() or args.output.is_symlink() or not args.output.parent.is_dir():
        parser.error("Use a new output file in an existing directory.")
    key = os.environ.get("CAMPUS_EVAL_GROQ_API_KEY", "").strip() if args.allow_live else "offline-fixture"
    if not key:
        parser.error("Set the dedicated CAMPUS_EVAL_GROQ_API_KEY process environment key.")
    if args.stage == "held-out":
        if not (args.allow_live and args.held_out_file and args.held_out_sha256):
            parser.error("Held-out execution requires separate live opt-in and a new independently locked suite and digest.")
    elif args.held_out_file or args.held_out_sha256:
        parser.error("Held-out files are accepted only in the explicit held-out stage.")
    try:
        data = {"stabilization": RECHECK_DATA, "optimization": OPTIMIZATION_DATA}.get(args.stage, DATA)
        cases, digest = read_suite(args.held_out_file or data,
                                   "held-out" if args.stage == "held-out" else "development", args.held_out_sha256)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(f"Invalid synthetic evaluation suite ({type(error).__name__}).")
    if args.stage == "calibration":
        cases = [case for case in cases if case.get("calibration")]
    budget = Budget(args.max_requests, args.max_tokens)
    pace = LivePacing(args.pace_seconds) if args.allow_live else None
    with bench.execution_boundary(args.mode) as connector:
        rows = evaluate(cases, args.mode, budget, key, pace, connector)
    summary = summarize(rows, budget)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump({
            "mode": args.mode, "stage": args.stage, "model": DEFAULT_MODEL, "suite_sha256": digest,
            "reference_time": bench.REFERENCE_TIME.isoformat(), "max_requests": args.max_requests,
            "max_tokens": args.max_tokens, "pace_seconds": args.pace_seconds if pace else None,
            "live_requests": summary["performance"]["calls"] if pace else 0,
            "summary": summary, "rows": rows,
        }, output, ensure_ascii=False, indent=2)
        output.write("\n")
    print(summary["outcomes"])


if __name__ == "__main__":
    main()
