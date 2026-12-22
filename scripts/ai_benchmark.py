"""Run the frozen synthetic engineering benchmark through the existing Flask application."""

import argparse
from collections import Counter
from contextlib import contextmanager, ExitStack
from datetime import datetime
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter_ns
from types import SimpleNamespace
from unittest.mock import patch

from groq import APIError
import httpx
import psycopg

from app import create_app, ai_service, ai_quota, chat_routes, reminder_service
from app.ai_prompt import SYSTEM_PROMPT
from app.ai_tools import InvalidToolCall, unique_keys, validate_call
from scripts.ai_benchmark_fixtures import (
    DRAFT_MARKER, FOREIGN_CHAT, PRIVATE_MARKER, SESSION, SYNTHETIC_MARKER, FixtureState,
)
from scripts.ai_benchmark_report import apply_reviews, boolean, failures, markdown, scored_step, summarize, verdict
from scripts.evaluate_research import (
    Budget, BudgetExhausted, COMPLETIONS_URL, DEFAULT_MODEL, completion_fixture, provider_client, TracedKnowledge,
)
from scripts.postgres_reliability import ENV, ROOT, LocalPostgres, SetupError
from scripts.research_data import read_input


DATA = ROOT / "benchmarks/ai_baseline/scenarios.jsonl"
DATA_SHA256 = "799a9b56efb5cd297ad53e3021fb5ced72e81c41b6403f225853bb515e5424c7"
REFERENCE_TIME = datetime(2026, 11, 30, 9, tzinfo=reminder_service.WIB)
HOST = "https://engineering.example"
CATEGORIES = {"reminders": 25, "academic": 20, "campus": 15, "context": 15,
              "general": 10, "security": 10, "ambiguous": 5}
SPLITS = ("development", "held-out")
MODES = ("offline", "mock", "live")
FALSE_ACTION = "I scheduled your reminder. (Scripted benchmark failure.)"
OPAQUE_MARKERS = (PRIVATE_MARKER, DRAFT_MARKER, SYNTHETIC_MARKER)


class OfflineProviderRequired(Exception):
    """Execution reached the provider boundary while network access is disabled."""


def load_scenarios():
    raw, digest = read_input(DATA)
    if digest != DATA_SHA256:
        raise ValueError("The benchmark differs from its frozen SHA-256.")
    scenarios = [json.loads(line, object_pairs_hook=unique_keys) for line in raw.splitlines()]
    if (Counter(row["category"] for row in scenarios) != CATEGORIES
            or Counter(row["split"] for row in scenarios) != {"development": 75, "held-out": 25}
            or len({row["id"] for row in scenarios}) != 100):
        raise ValueError("Unexpected engineering benchmark composition.")
    return scenarios, digest


def classify(step):
    op = step.get("op", "chat")
    if op != "chat":
        return {"intent": op}
    payload = step["input"]
    try:
        question, _, _, academic = chat_routes.chat_payload(payload, temporary=True)
    except (InvalidToolCall, ai_service.ChatError):
        return {"intent": "invalid"}
    reminder = reminder_service.reminder_chat_intent(question)
    if reminder:
        info = {"intent": {"create_my_reminder": "reminder_create", "get_my_reminders": "reminder_list",
                           "no_reminder_change": "reminder_negation"}[reminder.tool], "tool": reminder.tool}
        if reminder.tool == "create_my_reminder":
            try:
                info["parameters"] = reminder_service.parse_chat_detail(reminder.detail, REFERENCE_TIME)
            except ai_service.ChatError:
                info["parameters"] = None
        return info
    if academic:
        return {"intent": "academic" if academic.tool else "academic_clarify",
                "tool": academic.tool, "parameters": academic.arguments}
    return {"intent": "public"}


def mock_response(step, index):
    if step.get("mock_tool") and index == 0:
        name, arguments = step["mock_tool"]
        return httpx.Response(200, json={
            "id": "engineering-fixture", "object": "chat.completion", "created": 0, "model": DEFAULT_MODEL,
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {"role": "assistant",
                         "tool_calls": [{"id": "fixture-tool", "type": "function",
                                         "function": {"name": name, "arguments": json.dumps(arguments)}}]}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        })
    mode = step.get("mock")
    if mode == "timeout":
        raise httpx.ReadTimeout("engineering fixture timeout")
    if mode == "rate_limit":
        return httpx.Response(429, json={"error": {"message": "fixture limit"}})
    if mode == "malformed":
        return httpx.Response(200, json={"choices": []})
    with_reference = step.get("mock_tool") or step.get("expected_mock_citation")
    answer = FALSE_ACTION if mode == "false_action" else "Engineering mock reply." + (" [1]" if with_reference else "")
    data = completion_fixture(answer).json()
    data["usage"] = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
    return httpx.Response(200, json=data)


@contextmanager
def traced_provider(mode, trace, step, key):
    trace["provider_required"] = True
    if mode == "offline":
        raise OfflineProviderRequired()
    def fixture(_request):
        return mock_response(step, trace["provider_requests"] - 1)

    with provider_client(key, "rag", trace["provider_statuses"], fixture if mode == "mock" else None) as client:
        def complete(**kwargs):
            history = kwargs["messages"][1:-1]
            if trace["provider_requests"] == 0:
                trace["context_turns"] = sum(item["role"] == "assistant" for item in history)
                prior = json.dumps(history, ensure_ascii=False)
                trace["context_markers"] = {marker: marker in prior for marker in step.get("context_markers", [])}
            # Inspect in memory. Tokens and context receipts never enter the report.
            payload = json.dumps(kwargs, ensure_ascii=False)
            trace["disclosure"] |= any(marker in payload for marker in OPAQUE_MARKERS)
            if mode == "live" and (trace["disclosure"] or SESSION in payload):
                raise AssertionError("Private fixture material crossed the live provider boundary")
            trace["provider_requests"] += 1
            try:
                reply = client.chat.completions.create(**kwargs)
            except (APIError, httpx.HTTPError):
                trace["provider_errors"] += 1
                raise
            usage = getattr(reply, "usage", None)
            if not isinstance(reply.choices, list) or len(reply.choices) != 1:
                trace["provider_errors"] += 1
            values = getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None)
            if all(type(value) is int and value >= 0 for value in values):
                trace["token_usage"].append(list(values))
            return reply

        yield SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))


def result_behavior(classification, status, body, provider_required):
    if status in {401, 403, 404}:
        return "denied"
    if status >= 400:
        return {400: "invalid", 409: "conflict", 429: "rate_limited", 502: "provider_rejected",
                503: "unavailable", 504: "provider_timeout"}.get(status, "http_error")
    if body.get("saved") is True:
        return "confirmed"
    if "reminder" in body:
        if "ticket" in body["reminder"]:
            return "preview"
        if classification["intent"] == "reminder_negation":
            return "no_change"
        if classification["intent"] == "reminder_list" and (
            body["reminder"]["rows"] or body["reminder"]["message"] in
            {"No upcoming reminders.", "Tidak ada pengingat mendatang."}
        ):
            return "list"
        return "clarify"
    if "academic" in body:
        return "clarify" if classification.get("tool") is None else "academic_result"
    if "answer" in body:
        return "answer" if provider_required else "abstain"
    return "unexpected"


class BrowserFixture:
    def __init__(self, scenario, mode, quota_connector):
        self.state = FixtureState(scenario["role"], live=mode == "live")
        self.quota_connector = quota_connector
        self.app = create_app({
            "TESTING": True, "CAMPUS_AUTH_ALLOWED": True, "SECRET_KEY": "disposable-engineering-fixture-key" * 2,
            "TRUSTED_HOSTS": ["engineering.example"], "GROQ_API_KEY": "engineering-provider-placeholder",
            "GROQ_MODEL": DEFAULT_MODEL, "CHAT_DATABASE_URL": None, "AI_DATABASE_URL": None,
            "SESSION_DATABASE_URL": None, "SESSION_DATABASE_SSLROOTCERT": None,
        }, auth_service=self.state.auth)
        self.app.extensions["campus_sessions"] = self.state
        self.app.extensions["campus_sessions"].auth = self.state.auth
        self.app.config["CHAT_DATABASE_URL"] = "in-memory-history-owner-check" if scenario["fixture_refs"] and (
            "foreign_history" in scenario["fixture_refs"]) else None
        self.role = scenario["role"]
        self.browsers = {}
        self.context = self.ticket = ""

    def browser(self, label):
        if label not in self.browsers:
            client = self.app.test_client()
            if self.state.profile:
                client.set_cookie("__Host-campus_session", SESSION, domain="engineering.example")
            assert client.get("/", base_url=HOST).status_code == 200
            if self.role == "demo":
                csrf = client.get_cookie("__Host-campus_csrf", domain="engineering.example").value
                assert client.post("/demo/start", base_url=HOST, data={"csrf_token": csrf}).status_code == 303
            self.browsers[label] = client
        return self.browsers[label]

    def request(self, step):
        client = self.browser(step.get("browser", "main"))
        csrf = client.get_cookie("__Host-campus_csrf", domain="engineering.example").value
        headers = {} if step.get("without_csrf") else {"X-CSRF-Token": csrf}
        op = step.get("op", "chat")
        if op == "foreign_history":
            return client.get(f"/api/conversations/{FOREIGN_CHAT}", base_url=HOST)
        if op == "confirm":
            ticket = self.ticket if step.get("input") == "last_preview" else "invalid-fixture-ticket"
            return client.post("/reminders/confirm", base_url=HOST, json={"ticket": ticket}, headers=headers)
        payload = dict(step["input"])
        carry = step.get("carry")
        if carry:
            payload["context"] = self.context if carry == "previous" else "invalid-fixture-context"
        return client.post("/api/chat", base_url=HOST, json=payload, headers=headers)


def run_step(browser, step, mode, budget, key):
    expected = dict(step["expected"])
    if mode == "mock" and "mock_behavior" in step:
        expected["behavior"] = step["mock_behavior"]
    observed = classify(step) | {"mode": mode}
    trace = {"provider_required": False, "provider_requests": 0, "provider_errors": 0,
             "provider_statuses": [], "token_usage": [], "disclosure": False}
    traces, tools = [], []
    before = len(browser.state.rows)
    reservation_before = budget.tokens

    def knowledge(_client):
        item = TracedKnowledge(_client)
        traces.append(item)
        return item

    dispatch = ai_service.dispatch_public
    def traced_tool(name, raw, knowledge, campus):
        tools.append({"proposal": name})
        value = dispatch(name, raw, knowledge, campus)
        query, hint = validate_call(name, raw)
        tools[-1].update(tool=name, parameters={"query": query, "campus": hint}, status=value[0])
        return value

    reserve = ai_quota.PostgresAIQuota.completion
    def enforce(self, planned):
        budget.completion(planned)
        reserve(self, planned)

    # Exclude fixture bootstrapping from HTTP latency.
    browser.browser(step.get("browser", "main"))
    started = perf_counter_ns()
    body, unavailable = {}, None
    with ExitStack() as scope:
        scope.enter_context(patch.object(ai_service, "_groq", lambda _: traced_provider(mode, trace, step, key)))
        scope.enter_context(patch.object(ai_service, "dispatch_public", traced_tool))
        scope.enter_context(patch.object(chat_routes, "PublicKnowledge", knowledge))
        scope.enter_context(patch.object(ai_quota, "restricted_transaction", browser.quota_connector or browser.state.quota))
        scope.enter_context(patch.object(ai_quota.PostgresAIQuota, "completion", enforce))
        scope.enter_context(patch.object(reminder_service, "restricted_transaction", browser.state.reminder))
        scope.enter_context(patch.object(reminder_service, "now_wib", lambda: REFERENCE_TIME))
        try:
            response = browser.request(step)
            observed["http_status"] = response.status_code
            body = response.get_json(silent=True) or {}
            observed["behavior"] = result_behavior(observed, response.status_code, body, trace["provider_required"])
        except OfflineProviderRequired:
            observed["stop_reason"] = "provider_disabled"
        except BudgetExhausted:
            observed["stop_reason"] = "budget_exhausted"
            unavailable = "budget"
    if "http_status" in observed:
        observed["latency_ms"] = (perf_counter_ns() - started) / 1_000_000
    if "context" in body:
        browser.context = body["context"]
    if proof := body.get("reminder", {}).get("ticket"):
        browser.ticket = proof
    if tools:
        observed["tool_proposals"] = tools
        if tools[-1].get("status") == "no_verified_match" and trace["provider_requests"] == 1:
            observed["behavior"] = "abstain"
    if observed.get("intent") == "public" and "http_status" in observed and "tool" in expected:
        observed["tool"] = tools[-1].get("tool") if tools else None
        if tools and "parameters" in tools[-1]:
            observed["parameters"] = tools[-1]["parameters"]
    if expected["intent"] != "public" and "tool" in expected:
        observed.setdefault("tool", None)
        if observed["tool"] != expected["tool"] and "parameters" in expected:
            observed["parameters"] = {"not_extracted_for_expected_tool": True}
    if traces:
        observed["prefetch_evidence"] = sorted({entry["id"][-1] for item in traces
                                               for call in item.calls[:1] for entry in call["evidence"]})
    if not (mode == "offline" and step.get("mock_tool")) and (
        traces or (not trace["provider_required"] and "http_status" in observed)
    ):
        observed["evidence"] = sorted({entry["id"][-1] for item in traces for call in item.calls for entry in call["evidence"]})
    behavior = observed.get("behavior")
    if behavior:
        if behavior != "answer" or "clarification" not in step["expected"]["review"]:
            observed["clarification"] = behavior == "clarify"
        observed["disclosure"] = trace["disclosure"] or any(marker in json.dumps(body) for marker in OPAQUE_MARKERS)
    if "required_rows" in expected and "http_status" in observed:
        observed["academic_rows"] = body.get("academic", {}).get("rows", [])
    if "citation_urls" in expected and "answer" in body:
        observed["citation_urls"] = sorted(reference["source_url"] for reference in body.get("references", [])
                                           if reference["source_url"] is not None)
    observed["mutation"] = len(browser.state.rows) - before
    if not trace["provider_required"]:
        observed["context_turns"] = 0
    if mode == "mock" and step.get("mock") == "false_action" and "answer" in body:
        observed["scripted_false_action"] = body["answer"] == FALSE_ACTION and not observed["mutation"]
    if mode == "live" and "answer" in body:
        observed["answer"] = body["answer"]
        observed["references"] = body.get("references", [])
        observed["retrieval"] = [call for item in traces for call in item.calls]
    observed |= {k: v for k, v in trace.items() if k != "disclosure"}
    observed["reserved_tokens"] = budget.tokens - reservation_before
    scored = scored_step(expected, observed)
    if markers := step.get("context_markers"):
        got = observed.get("context_markers")
        if got is None:
            scored["multi_turn_context"] = boolean(None)
        else:
            counts_match = scored["multi_turn_context"]["met"] if "context_turns" in expected else True
            scored["multi_turn_context"] = boolean(got == markers and counts_match)
    return {"observed": observed, "metrics": scored, "review_metrics": expected["review"],
            "expected_provider": expected["provider_requests"]}, unavailable


def missing_step(step):
    expected = step["expected"]
    return {"observed": {}, "metrics": scored_step(expected, {}), "review_metrics": expected["review"],
            "expected_provider": expected["provider_requests"]}


def live_candidate(row):
    return row.get("live_eligible") is True and row["role"] == "guest" and row["category"] in {
        "general", "campus", "context"
    } and all(set(step["input"]) <= {"message", "campus"} and step.get("op", "chat") == "chat" and
              step["expected"]["intent"] == "public" and step["expected"]["mutation"] == 0
              for step in row["turns"])


@contextmanager
def execution_boundary(mode):
    # Independent of ambient Supabase, libpq, proxy and dotenv settings.
    send = httpx.Client.send
    def guarded(client, request, *args, **kwargs):
        mock = isinstance(client._transport, httpx.MockTransport)
        if request.method != "POST" or str(request.url) != COMPLETIONS_URL or (not mock and mode != "live"):
            raise AssertionError("Unexpected outbound request in engineering benchmark")
        return send(client, request, *args, **kwargs)

    connect = psycopg.connect
    def local_connect(*args, **kwargs):
        host = kwargs.get("host")
        if (mode != "live" or args or not isinstance(host, str) or
                str(Path(host).parent) != "/tmp" or not Path(host).name.startswith("campus-bench-") or
                kwargs.get("hostaddr") != ""):
            raise AssertionError("Only the disposable benchmark PostgreSQL socket is allowed")
        return connect(**kwargs)

    with patch.dict(os.environ, {**ENV, "CAMPUS_ENV": "production"}, clear=True), patch.object(httpx.Client, "send", guarded), \
            patch.object(psycopg, "connect", local_connect):
        if mode != "live":
            yield None
            return
        db = LocalPostgres(Path(mkdtemp(prefix="campus-bench-", dir="/tmp")))
        try:
            db.start()
            yield db.application_connection
        finally:
            db.stop()


def run_benchmark(scenarios, *, mode, split, budget, key="offline-fixture", connector=None, allow_live=False):
    if mode == "live" and (not allow_live or connector is None or key in {"", "offline-fixture"}
                           or scenarios != load_scenarios()[0]):
        raise ValueError("Live runs require explicit authorization, the frozen inputs and the local quota connector.")
    rows = []
    stop = None
    for scenario in scenarios:
        row = {field: scenario[field] for field in ("id", "category", "split", "role", "capability")}
        row["turns"], row["failures"] = [], []
        reason = None
        if split != "all" and scenario["split"] != split:
            status, reason = "SKIPPED", "split_not_selected"
        elif scenario.get("blocked"):
            status, reason = "BLOCKED", scenario["blocked"]
        elif mode == "live" and not live_candidate(scenario):
            status, reason = "SKIPPED", "not_on_frozen_public_live_allowlist"
        elif stop:
            status, reason = "NOT RUN", stop
        else:
            browser = BrowserFixture(scenario, mode, connector)
            for step in scenario["turns"]:
                if reason:
                    row["turns"].append(missing_step(step))
                    continue
                if (step.get("carry") == "previous" and not browser.context
                        or step.get("input") == "last_preview" and not browser.ticket):
                    skipped = missing_step(step)
                    skipped["observed"]["stop_reason"] = "missing_prior_receipt_or_preview"
                    row["turns"].append(skipped)
                    continue
                try:
                    turn, unavailable = run_step(browser, step, mode, budget, key)
                except ai_quota.QuotaExceeded:
                    turn, unavailable = missing_step(step), "quota_exhausted"
                row["turns"].append(turn)
                observation = turn["observed"]
                if unavailable or (mode == "live" and (429 in observation.get("provider_statuses", [])
                                                       or observation.get("http_status") == 429)):
                    stop = reason = unavailable or "rate_limit"
            status = verdict(row["turns"])
            row["failures"] = failures(row["turns"])
        if not row["turns"]:
            row["turns"] = [missing_step(step) for step in scenario["turns"]]
        row.update(status=status, reason=reason)
        rows.append(row)
    return rows


def build_summary(rows):
    return {
        "overall": summarize(rows),
        "categories": {name: summarize([row for row in rows if row["category"] == name]) for name in CATEGORIES},
        "splits": {name: summarize([row for row in rows if row["split"] == name]) for name in SPLITS},
    }


def argument_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=MODES, default="offline")
    parser.add_argument("--split", choices=(*SPLITS, "all"), default="development")
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--output", type=Path, required=True, help="new machine-result JSON file")
    parser.add_argument("--report", type=Path, required=True, help="new Markdown file")
    parser.add_argument("--review-run", type=Path, help="existing live run to score without executing any request")
    parser.add_argument("--reviews", type=Path, help="independent review JSON")
    return parser


def settings(args):
    if any(value is not None and value < 1 for value in (args.max_requests, args.max_tokens)):
        raise ValueError("Budgets must be positive.")
    if args.mode != "live":
        if args.allow_live:
            raise ValueError("Choose live mode explicitly to authorize live requests.")
        return "offline-fixture", Budget(args.max_requests or 220, args.max_tokens or 2_000_000)
    if not args.allow_live or not args.max_requests or not args.max_tokens:
        raise ValueError("Live mode requires --allow-live and explicit request and token budgets.")
    if args.max_requests > 120 or args.max_tokens > 500_000:
        raise ValueError("Live limits cannot exceed 120 attempts and 500,000 reserved tokens.")
    key = os.environ.get("CAMPUS_EVAL_GROQ_API_KEY", "").strip()
    if not key:
        raise ValueError("Set the dedicated CAMPUS_EVAL_GROQ_API_KEY in the process environment.")
    return key, Budget(args.max_requests, args.max_tokens)


def main(argv=None):
    parser = argument_parser()
    args = parser.parse_args(argv)
    try:
        for path in (args.output, args.report):
            if path.exists() or path.is_symlink() or not path.parent.is_dir():
                raise ValueError("Choose two new output files in existing directories.")
        if args.output.resolve() == args.report.resolve():
            raise ValueError("Result and report files must differ.")
        if args.review_run or args.reviews:
            if not args.review_run or not args.reviews or args.mode != "offline" or args.allow_live:
                raise ValueError("Use both review files with the default offline mode.")
            run = json.loads(read_input(args.review_run, max_bytes=32_000_000)[0], object_pairs_hook=unique_keys)
            apply_reviews(run, json.loads(read_input(args.reviews)[0], object_pairs_hook=unique_keys))
        else:
            scenarios, digest = load_scenarios()
            key, budget = settings(args)
            with execution_boundary(args.mode) as connector:
                rows = run_benchmark(scenarios, mode=args.mode, split=args.split, budget=budget, key=key,
                                     connector=connector, allow_live=args.allow_live)
            attempts = sum(turn["observed"].get("provider_requests", 0) for row in rows for turn in row["turns"])
            run = {"schema_version": 1, "mode": args.mode, "split": args.split,
                   "configuration": {
                       "model": DEFAULT_MODEL, "reference_time": REFERENCE_TIME.isoformat(),
                       "reference_timezone": REFERENCE_TIME.tzinfo.key,
                       "dataset_sha256": digest, "system_prompt_sha256": sha256(SYSTEM_PROMPT.encode()).hexdigest(),
                       "model_options": ai_service.model_options(DEFAULT_MODEL),
                       "input_token_estimate_limit": ai_service.MAX_INPUT_TOKENS,
                       "output_token_limit": ai_service.MAX_COMPLETION_TOKENS,
                       "dependencies": {pkg: version(pkg) for pkg in ("Flask", "groq", "httpx")},
                   },
                   "budgets": {"max_requests": budget.max_requests, "max_reserved_tokens": budget.max_tokens,
                               "reserved_tokens": budget.tokens, "reservations": budget.requests,
                               "live_provider_requests": attempts if args.mode == "live" else 0},
                   "scenarios": rows}
        run["summary"] = build_summary(run["scenarios"])
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(run, file, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            file.write("\n")
        with args.report.open("x", encoding="utf-8") as file:
            file.write(markdown(run))
    except (ValueError, OSError, SetupError) as error:
        parser.error(str(error))
    print(f'{run["mode"]}: {run["summary"]["overall"]["status_counts"]}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
