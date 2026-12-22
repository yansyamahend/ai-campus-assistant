"""Run a standalone paired Campus AI comparison with an offline default."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
from time import perf_counter_ns
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from groq import Groq
import httpx

from app import ai_service
from app.ai_knowledge import PublicKnowledge
from app.ai_prompt import SYSTEM_PROMPT
from app.intent_diagnostics import capture_observations
from scripts.ai_provider_pacing import BudgetExhausted, LivePacing
from scripts.research_data import Snapshot, load_benchmark, load_snapshot
from scripts.research_report import provider_performance


DEFAULT_MODEL = "openai/gpt-oss-20b"
PROVIDER_URL = "https://api.groq.com"
COMPLETIONS_URL = PROVIDER_URL + "/openai/v1/chat/completions"
CONDITIONS = ("baseline", "rag")


@dataclass
class Budget:
    max_requests: int
    max_tokens: int
    requests: int = 0
    tokens: int = 0

    def completion(self, planned_tokens):
        if self.requests >= self.max_requests or self.tokens + planned_tokens > self.max_tokens:
            raise BudgetExhausted()
        self.requests += 1
        self.tokens += planned_tokens


class EmptyKnowledge:
    def search(self, query, campus):
        return []


class TracedKnowledge(PublicKnowledge):
    def __init__(self, snapshot):
        super().__init__(snapshot)
        self.calls = []

    def record(self, tool, query, results):
        self.calls.append({
            "lookup": tool, "query": query,
            "evidence": [{
                "id": list(item.key), "title": item.title, "excerpt": item.content,
                "url": item.source_url, "campus": item.campus, "updated_at": item.updated_at,
            } for item in results],
        })
        return results

    def search(self, query, campus=None):
        return self.record("articles", query, super().search(query, campus))

    def catalog(self, table, query, campus):
        return self.record(table, query, super().catalog(table, query, campus))


def completion_fixture(content):
    return httpx.Response(200, json={
        "id": "offline-fixture", "object": "chat.completion", "created": 0, "model": "offline-fixture",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
    })


def mock_completion(request):
    payload = json.loads(request.content)
    current = json.loads(next(message["content"] for message in payload["messages"] if message["role"] == "user"))
    text = ("Offline harness fixture with evidence [1]." if current["references"]
            else "Offline harness fixture without evidence.")
    return completion_fixture(text)


@contextmanager
def provider_client(key, condition, statuses, mock_handler):
    def restrict_request(request):
        if request.method != "POST" or str(request.url) != COMPLETIONS_URL:
            raise ai_service.ChatError("Unexpected provider destination.", 502)

    def record_response(response):
        statuses.append(response.status_code)
        ai_service.provider_response(response)

    timeout = httpx.Timeout(8, connect=3)
    transport = httpx.MockTransport(mock_handler) if mock_handler is not None else None
    hooks = {"request": [restrict_request], "response": [record_response]}
    with Groq(api_key=key, base_url=PROVIDER_URL, max_retries=0, timeout=timeout,
              http_client=httpx.Client(transport=transport, timeout=timeout, trust_env=False,
                                       follow_redirects=False, event_hooks=hooks)) as client:
        # Both arms use the application completion/validation path. Remove the
        # registry before serializing the baseline call and forbid tool results.
        def complete(**kwargs):
            if condition == "baseline":
                kwargs.pop("tools", None)
                kwargs.pop("tool_choice", None)
            reply = client.chat.completions.create(**kwargs)
            if condition == "baseline" and any(choice.message.tool_calls for choice in reply.choices):
                raise ai_service.ChatError("Unexpected tool call in baseline.", 502)
            return reply

        yield SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))


def arm_identity(item, trial, condition):
    return {
        "row_id": f'{item["question_id"]}:{trial}:{condition}',
        "question_id": item["question_id"], "trial": trial, "condition": condition,
        "category": item["category"], "answerability": item["answerability"], "difficulty": item["difficulty"],
        "question": item["question"], "request_campus": item["request_campus"] or None,
    }


def run_arm(item, trial, condition, snapshot, campus, model, budget, key, mock_handler, pace=None):
    knowledge = TracedKnowledge(snapshot) if condition == "rag" else EmptyKnowledge()
    statuses = []
    before = budget.requests, budget.tokens
    started = perf_counter_ns()
    answer, references, service_status = None, [], None
    with (capture_observations(pace) as observations,
          patch.object(ai_service, "_groq", lambda _: provider_client(key, condition, statuses, mock_handler))):
        try:
            answer, references = ai_service.answer_chat(
                key, model, item["question"], [], knowledge, campus, budget, research_trial=True,
            )
            outcome = "success"
        except BudgetExhausted:
            outcome = "budget_exhausted"
        except ai_service.ChatError as error:
            outcome = "provider_error" if observations else "service_error"
            service_status = error.status
    attempts = [item for item in observations if item["stage"] == "provider"]
    return {
        **arm_identity(item, trial, condition),
        "outcome": outcome, "answer": answer, "references": references,
        "retrieval": knowledge.calls if condition == "rag" else [],
        "latency_ms": (perf_counter_ns() - started) / 1_000_000,
        "provider_requests": len(attempts), "reservation_calls": budget.requests - before[0],
        "reserved_tokens": budget.tokens - before[1], "provider_telemetry": attempts,
        "provider_http_statuses": statuses, "service_error_status": service_status,
    }


def run_comparison(items, snapshot, *, model, trials, budget, key="offline-fixture", mock_handler=mock_completion, pace=None):
    scoped_items = []
    for item in items:
        scope = item["request_campus"]
        campus = PublicKnowledge(snapshot).campus(scope) if scope else None
        if scope and campus is None:
            raise ValueError(f"{item['question_id']}: request campus is absent from the snapshot.")
        scoped_items.append((item, campus))
    rows = []
    stop = None
    for trial in range(1, trials + 1):
        for index, (item, campus) in enumerate(scoped_items):
            arms = CONDITIONS if (index + trial) % 2 else reversed(CONDITIONS)
            for condition in arms:
                if stop:
                    rows.append(arm_identity(item, trial, condition) | {
                        "outcome": "not_run", "stop_reason": stop, "answer": None, "references": [],
                        "retrieval": [], "latency_ms": None, "provider_requests": 0, "reservation_calls": 0,
                        "reserved_tokens": 0, "provider_telemetry": [], "provider_http_statuses": [],
                        "service_error_status": None,
                    })
                    continue
                row = run_arm(item, trial, condition, snapshot, campus, model, budget, key, mock_handler, pace)
                if pace is not None:
                    stop = pace.stop_reason or ("budget_exhausted" if row["outcome"] == "budget_exhausted" else None)
                    row["stop_reason"] = stop
                rows.append(row)
    return rows


def smoke_inputs():
    questions = [
        ("SMOKE-01", "answerable", "What does the fictional mosaic desk handle?"),
        ("SMOKE-02", "unanswerable", "What time does the fictional aurora shuttle leave?"),
        ("SMOKE-03", "ambiguous", "Where is the fictional help desk?"),
        ("SMOKE-04", "misleading", "Does the fictional mosaic desk issue travel permits?"),
    ]
    items = [{"question_id": identifier, "question": question, "request_campus": "",
              "category": "harness_fixture", "difficulty": "easy", "answerability": kind}
             for identifier, kind, question in questions]
    articles = [{
        "id": "offline-mosaic", "campus_id": None, "title": "Fictional mosaic desk",
        "category": "harness fixture", "content": "Synthetic text for retrieval and citation plumbing.",
        "source_name": "Offline fixture", "source_url": "https://fixture.example/mosaic",
        "updated_at": "2000-01-01T00:00:00+00:00", "keywords": ["mosaic"],
        "is_published": True, "is_synthetic": False,
    }]
    return items, Snapshot([], articles)


def check_live_sources(items, snapshot):
    urls = [row["official_source_url"] for row in items]
    urls += [row["source_url"] for row in snapshot.tables["knowledge_base"]]
    for url in urls:
        host = urlsplit(url).hostname
        reserved = ("example.com", "example.net", "example.org")
        if (host.rsplit(".", 1)[-1] in {"example", "invalid", "test", "localhost"}
                or any(host == name or host.endswith("." + name) for name in reserved)):
            raise ValueError("Live evaluation requires reviewed official URLs.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", type=Path)
    parser.add_argument("--sources", type=Path)
    parser.add_argument("--smoke", action="store_true", help="run the built-in synthetic offline fixture")
    parser.add_argument("--live", action="store_true", help="explicitly enable Groq requests")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--trials", type=int, default=1, choices=range(1, 11))
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--pace-seconds", type=float, default=15)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}", args.model):
            raise ValueError("A valid model ID is required.")
        if args.live and (args.smoke or args.max_requests is None or args.max_tokens is None):
            raise ValueError("Live runs require reviewed input files and both explicit budgets.")
        if not 1 <= args.pace_seconds <= 60:
            raise ValueError("Use pacing between 1 and 60 seconds.")
        if args.live and (args.model != DEFAULT_MODEL or args.max_requests > 32 or args.max_tokens > 240_000):
            raise ValueError("Use the existing model and at most 32 live requests and 240,000 reserved tokens.")
        if any(limit is not None and limit < 1 for limit in (args.max_requests, args.max_tokens)):
            raise ValueError("Budgets must be positive.")
        if args.output.exists() or args.output.is_symlink() or not args.output.parent.is_dir():
            raise ValueError("Choose a new output file in an existing directory.")
        benchmark_digest = source_digest = None
        validated_count = excluded_count = source_count = 0
        if args.smoke:
            if args.benchmark or args.sources:
                raise ValueError("Choose the smoke fixture or supply both input files.")
            items, snapshot = smoke_inputs()
        else:
            if not args.benchmark or not args.sources:
                raise ValueError("Supply both input files or choose --smoke.")
            items, excluded_count, benchmark_digest = load_benchmark(args.benchmark)
            if not items:
                raise ValueError("The benchmark has zero validated items.")
            snapshot, source_count, source_digest = load_snapshot(args.sources)
            if not source_count:
                raise ValueError("The source collection has zero validated articles.")
            validated_count = len(items)

        key, mock_handler = "offline-fixture", mock_completion
        if args.live:
            check_live_sources(items, snapshot)
            key = os.environ.get("CAMPUS_EVAL_GROQ_API_KEY", "").strip()
            if not key:
                raise ValueError("Set the dedicated CAMPUS_EVAL_GROQ_API_KEY environment variable.")
            mock_handler = None

        budget = Budget(args.max_requests or 150, args.max_tokens or 2_500_000)
        pace = LivePacing(args.pace_seconds) if args.live else None
        for name in ("groq", "httpx", "httpcore"):
            logging.getLogger(name).setLevel(logging.WARNING)
        with args.output.open("x", encoding="utf-8") as file:
            rows = run_comparison(items, snapshot, model=args.model, trials=args.trials, budget=budget,
                                  key=key, mock_handler=mock_handler, pace=pace)
            attempts = [attempt for row in rows for attempt in row["provider_telemetry"]]
            json.dump({
                "schema_version": 1, "mode": "live" if args.live else "mock",
                "dataset_kind": "synthetic_smoke" if args.smoke else "reviewed_snapshot",
                "recorded_at": datetime.now(timezone.utc).isoformat(), "model": args.model, "trials": args.trials,
                "completion_settings": {"max_input_token_estimate": ai_service.MAX_INPUT_TOKENS,
                                        "max_completion_tokens": ai_service.MAX_COMPLETION_TOKENS,
                                        "max_attempts_per_baseline": 1, "max_attempts_per_rag": 2},
                "system_prompt_sha256": sha256(SYSTEM_PROMPT.encode()).hexdigest(),
                "benchmark_sha256": benchmark_digest, "sources_sha256": source_digest,
                "validated_questions": validated_count, "excluded_questions": excluded_count,
                "validated_sources": source_count,
                "pace_seconds": args.pace_seconds if pace else None,
                "performance": provider_performance(
                    attempts, [row["latency_ms"] for row in rows if row["outcome"] == "success"], budget.tokens,
                ),
                "budgets": {"max_requests": budget.max_requests, "max_tokens": budget.max_tokens,
                            "requests": budget.requests, "reserved_tokens": budget.tokens,
                            "live_provider_requests": len(attempts) if args.live else 0},
                "rows": rows,
            }, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
    except (ValueError, TypeError, KeyError, OSError) as error:
        # Input diagnostics contain no secret values or provider response bodies.
        parser.error(str(error))

    print(f"Recorded {len(rows)} evaluations in {'live' if args.live else 'mock'} mode.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
