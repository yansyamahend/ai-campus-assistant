import csv
import json
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from app.ai_knowledge import PublicKnowledge
from scripts import evaluate_research as evaluate
from scripts import research_data as data
from scripts import research_report as report


RESEARCH = Path(__file__).resolve().parents[1] / "research"


def write_question(path, **overrides):
    fields = dict.fromkeys(data.BENCHMARK_FIELDS, "")
    fields.update(question_id="UNIT-01", category="fixture", question="Where is the mosaic desk?",
                  expected_answer="Private answer key marker", accepted_answer_variants="a | b",
                  official_source_url="https://fixture.example/source", ground_truth_excerpt="Ground truth marker",
                  verification_date="2026-01-01", campus_scope="global", answerability="answerable",
                  difficulty="easy", review_status="validated")
    fields.update(overrides)
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, data.BENCHMARK_FIELDS)
        writer.writeheader()
        writer.writerow(fields)


def source(**overrides):
    return {
        "source_id": "alpha", "source_url": "https://fixture.example/desk", "title": "Mosaic desk",
        "source_name": "Offline fixture", "excerpt": "Public fixture excerpt for the mosaic desk.",
        "campus_scope": "global", "verification_date": "2026-01-01", "category": "services",
        "language": "en", "updated_at": "2026-01-01T05:00:00+07:00", "keywords": ["mosaic"],
        "review_status": "validated",
    } | overrides


def snapshot_file(path, sources=None):
    path.write_text(json.dumps({
        "campuses": [{"code": "FIX-A", "name": "Fixture North"}, {"code": "FIX-B", "name": "Fixture South"}],
        "sources": [source()] if sources is None else sources,
    }))
    return path


def test_committed_templates_have_fifty_slots_and_zero_validated_entries():
    path = RESEARCH / "benchmark.template.csv"
    items, excluded, _ = data.load_benchmark(path)
    assert items == [] and excluded == 50
    rows = data.csv_rows(data.read_input(path)[0], data.BENCHMARK_FIELDS)
    assert {row["answerability"] for row in rows} == data.ANSWERABILITY
    assert all(row["review_status"] == "template" for row in rows)
    _, articles, _ = data.load_snapshot(RESEARCH / "official_sources.template.json")
    assert articles == 0


@pytest.mark.parametrize("overrides", [
    {"expected_answer": ""}, {"verification_date": "2026-02-31"}, {"official_source_url": "http://fixture.example/x"},
    {"ground_truth_excerpt": ""}, {"difficulty": "unrated"}, {"answerability": "unanswerable"},
])
def test_validated_questions_require_reviewer_metadata(tmp_path, overrides):
    path = tmp_path / "benchmark.csv"
    write_question(path, **overrides)
    with pytest.raises(ValueError, match="UNIT-01"):
        data.load_benchmark(path)


def test_negative_case_can_document_evidence_gap_without_inventing_excerpt(tmp_path):
    benchmark = tmp_path / "benchmark.csv"
    write_question(benchmark, answerability="unanswerable", expected_answer="Abstain",
                   ground_truth_excerpt="", review_notes="No operative date in the checked snapshot.")
    items, excluded, digest = data.load_benchmark(benchmark)
    assert excluded == 0 and len(digest) == 64
    assert items[0]["accepted_answer_variants"] == ["a", "b"]


def test_snapshot_reuses_production_search_scope_keywords_and_candidate_cap(tmp_path):
    snapshot, validated, _ = data.load_snapshot(snapshot_file(tmp_path / "sources.json", [
        source(source_id="scoped", campus_scope="FIX-A", title="Navigation", excerpt="Found in the navigation index."),
        source(source_id="other", campus_scope="FIX-B", title="Mosaic desk in another campus"),
        source(source_id="unverified", review_status="draft", title="Mosaic desk draft"),
    ]))
    assert validated == 2
    knowledge = PublicKnowledge(snapshot)
    assert knowledge.search("mosaic") == []
    campus = knowledge.campus("fixture north")
    matches = knowledge.search("mosaic", campus)
    assert [item.key for item in matches] == [("article", "scoped")]
    assert matches[0].campus == campus.name
    assert matches[0].updated_at.startswith("2025-12-31T22:00")
    rows = [source(source_id=f"fixture-{n:02d}", updated_at=f"2026-01-{n:02d}T00:00:00Z")
            for n in range(1, 14)]
    rows[0]["title"] = "Priority mosaic desk"
    loaded, _, _ = data.load_snapshot(snapshot_file(tmp_path / "capacity.json", rows))
    results = PublicKnowledge(loaded).search("mosaic priority")
    assert [item.key[1] for item in results] == ["fixture-13", "fixture-12", "fixture-11"]


def test_paired_runs_send_same_question_model_settings_and_fresh_context(tmp_path):
    path = tmp_path / "benchmark.csv"
    write_question(path, request_campus="FIX-A")
    items, _, _ = data.load_benchmark(path)
    snapshot, _, _ = data.load_snapshot(snapshot_file(tmp_path / "sources.json"))
    requests = []

    def capture(request):
        requests.append(json.loads(request.content))
        return evaluate.mock_completion(request)

    budget = evaluate.Budget(4, 100_000)
    rows = evaluate.run_comparison(items, snapshot, model=evaluate.DEFAULT_MODEL, trials=2,
                                   budget=budget, mock_handler=capture)
    assert [(row["trial"], row["condition"]) for row in rows] == [
        (1, "baseline"), (1, "rag"), (2, "rag"), (2, "baseline"),
    ]
    for request, row in zip(requests, rows):
        assert request["model"] == evaluate.DEFAULT_MODEL
        assert request["max_completion_tokens"] == 768
        assert request["reasoning_effort"] == "low"
        assert [message["role"] for message in request["messages"]] == ["system", "user"]
        current = json.loads(request["messages"][-1]["content"])
        assert current["question"] == items[0]["question"]
        assert current["selected_campus"] == "Fixture North"
        assert ("tools" in request) == bool(current["references"]) == (row["condition"] == "rag")
        assert "Private answer key marker" not in json.dumps(request)
        assert "Ground truth marker" not in json.dumps(request)
    assert rows[0]["references"] == []
    assert rows[1]["references"][0]["source_url"] == "https://fixture.example/desk"
    assert rows[1]["retrieval"][0]["evidence"][0]["id"] == ["article", "alpha"]
    assert budget.requests == 4


def tool_completion():
    return httpx.Response(200, json={
        "id": "unit-fixture", "object": "chat.completion", "created": 0, "model": "unit",
        "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
            "role": "assistant", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "search_campus_info", "arguments": '{"query":"mosaic"}'},
            }],
        }}],
    })


def test_rag_optional_lookup_and_second_completion_are_counted():
    items, snapshot = evaluate.smoke_inputs()
    def mock(request):
        payload = json.loads(request.content)
        if "tools" not in payload:
            return evaluate.mock_completion(request)
        return tool_completion()

    budget = evaluate.Budget(3, 100_000)
    baseline, rag = evaluate.run_comparison(items[:1], snapshot, model=evaluate.DEFAULT_MODEL, trials=1,
                                            budget=budget, mock_handler=mock)
    assert baseline["provider_requests"] == 1
    assert rag["outcome"] == "success" and rag["provider_http_statuses"] == [200, 200]
    assert rag["provider_requests"] == len(rag["retrieval"]) == 2


def test_baseline_rejects_unsolicited_tool_call_without_a_second_request():
    items, snapshot = evaluate.smoke_inputs()
    handler = Mock(side_effect=lambda _: tool_completion())
    rows = evaluate.run_comparison(items[:1], snapshot, model=evaluate.DEFAULT_MODEL, trials=1,
                                   budget=evaluate.Budget(1, 100_000), mock_handler=handler)
    baseline = rows[0]
    assert baseline["outcome"] == "provider_error" and baseline["provider_http_statuses"] == [200]
    assert baseline["retrieval"] == [] and handler.call_count == 1


@pytest.mark.parametrize("requests,tokens,consumed", [(1, 100_000, 1), (10, 1, 0)])
def test_budgets_stop_sending_without_dropping_planned_rows(requests, tokens, consumed):
    items, snapshot = evaluate.smoke_inputs()
    budget = evaluate.Budget(requests, tokens)
    handler = Mock(side_effect=evaluate.mock_completion)
    rows = evaluate.run_comparison(items[:1], snapshot, model=evaluate.DEFAULT_MODEL, trials=1,
                                   budget=budget, mock_handler=handler)
    assert len(rows) == 2 and rows[-1]["outcome"] == "budget_exhausted"
    assert handler.call_count == budget.requests == consumed
    assert budget.tokens <= tokens


def test_provider_http_error_and_missing_http_response_remain_distinct():
    items, snapshot = evaluate.smoke_inputs()
    replies = iter((httpx.Response(429, json={"error": {"message": "Synthetic quota error"}}), None))

    def mock(request):
        reply = next(replies)
        if reply is None:
            raise httpx.ConnectError("Synthetic offline connection failure", request=request)
        return reply

    rows = evaluate.run_comparison(items[:1], snapshot, model=evaluate.DEFAULT_MODEL, trials=1,
                                   budget=evaluate.Budget(2, 100_000), mock_handler=mock)
    assert [row["outcome"] for row in rows] == ["provider_error", "provider_error"]
    assert rows[0]["provider_http_statuses"] == [429] and rows[0]["service_error_status"] == 429
    assert rows[1]["provider_http_statuses"] == []
    summary = report.summarize_run(envelope(rows))
    assert summary["conditions"]["baseline"]["provider_http_error_rate"] == report.proportion(1, 1)
    assert summary["conditions"]["rag"]["requests_without_http_response"] == 1
    assert summary["conditions"]["rag"]["provider_http_error_rate"] == report.proportion(0, 0)


def test_paced_comparison_stops_after_rate_limit_and_retains_unexecuted_pair():
    items, snapshot = evaluate.smoke_inputs()
    handler = Mock(return_value=httpx.Response(
        429, headers={"retry-after": "60"}, json={"error": {"message": "Synthetic quota error"}},
    ))
    pace = evaluate.LivePacing(60)
    budget = evaluate.Budget(4, 100_000)
    rows = evaluate.run_comparison(items[:2], snapshot, model=evaluate.DEFAULT_MODEL, trials=1,
                                   budget=budget, mock_handler=handler, pace=pace)
    assert handler.call_count == rows[0]["provider_requests"] == 1
    assert rows[0]["provider_telemetry"][0]["rate_limits"]["retry-after"] == 60
    assert rows[0]["stop_reason"] == "provider_rate_limit"
    assert [row["outcome"] for row in rows] == ["provider_error", "not_run", "not_run", "not_run"]
    assert rows[-1]["provider_requests"] == 0 and rows[-1]["latency_ms"] is None
    summary = report.summarize_run(envelope(rows))
    assert summary["conditions"]["rag"]["provider_error_rows"] == report.proportion(0, 0)


def test_cli_smoke_and_report_emit_only_mock_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv("CAMPUS_EVAL_GROQ_API_KEY", "ignored-for-mock")
    output, summary = tmp_path / "run.json", tmp_path / "summary.json"
    assert evaluate.main(["--smoke", "--output", str(output)]) == 0
    assert report.main(["--run", str(output), "--output", str(summary)]) == 0
    run = json.loads(output.read_text())
    assert run["mode"] == "mock" and run["dataset_kind"] == "synthetic_smoke"
    assert len(run["rows"]) == 8 and run["validated_questions"] == 0
    assert run["budgets"]["live_provider_requests"] == 0
    for metrics in json.loads(summary.read_text())["evaluation"]["conditions"].values():
        assert metrics["answer_correctness"]["rate"] is None


@pytest.mark.parametrize("arguments", [
    ["--live", "--smoke", "--max-requests", "3", "--max-tokens", "100000"],
    ["--live"],
    ["--smoke", "--max-requests", "0"],
])
def test_cli_rejects_unsafe_or_incomplete_opt_in(tmp_path, monkeypatch, arguments):
    provider = Mock()
    monkeypatch.setattr(evaluate, "Groq", provider)
    with pytest.raises(SystemExit, match="2"):
        evaluate.main([*arguments, "--output", str(tmp_path / "run.json")])
    provider.assert_not_called()


def test_validated_example_domains_cannot_be_sent_in_live_mode(tmp_path, monkeypatch):
    benchmark = tmp_path / "benchmark.csv"
    write_question(benchmark)
    snapshot = snapshot_file(tmp_path / "sources.json")
    provider = Mock()
    monkeypatch.setattr(evaluate, "Groq", provider)
    with pytest.raises(SystemExit, match="2"):
        evaluate.main(["--live", "--benchmark", str(benchmark), "--sources", str(snapshot),
                       "--max-requests", "3", "--max-tokens", "100000", "--output", str(tmp_path / "run.json")])
    provider.assert_not_called()


def envelope(rows, mode="mock"):
    return {"schema_version": 1, "mode": mode, "dataset_kind": "unit_fixture",
            "model": "unit", "validated_questions": 0, "rows": rows}


def test_human_review_counts_and_missing_review_are_distinct():
    items, snapshot = evaluate.smoke_inputs()
    rows = evaluate.run_comparison(items[:2], snapshot, model=evaluate.DEFAULT_MODEL, trials=1,
                                   budget=evaluate.Budget(4, 100_000))
    score = dict(zip(report.REVIEW_FIELDS, [
        "SMOKE-01:1:rag", "partial", "not_applicable", "3", "1", "2", "1", "3", "1", "1", "",
    ]))
    abstained = score | {
        "row_id": "SMOKE-02:1:rag", "answer_correctness": "not_applicable", "abstention": "appropriate",
        **dict.fromkeys(report.REVIEW_FIELDS[3:-1], "0"),
    }
    summary = report.summarize_run(envelope(rows, mode="live"), [score, abstained])
    rag = summary["conditions"]["rag"]
    assert rag["correctness_counts"]["partial"] == 1
    assert rag["answer_correctness"] == report.proportion(0, 1)
    assert rag["appropriate_abstention"] == report.proportion(1, 1)
    assert rag["citation_correctness"] == report.proportion(1, 2)
    assert rag["citation_coverage"] == rag["unsupported_claims"] == report.proportion(1, 3)
    assert rag["retrieval_relevance"] == report.proportion(1, 2)
    assert summary["conditions"]["baseline"]["unreviewed_successes"] == 2
    assert summary["conditions"]["baseline"]["answer_correctness"]["rate"] is None
    with pytest.raises(ValueError, match="denominators"):
        report.summarize_run(envelope(rows, mode="live"), [score | {"citations_correct": "9"}])
    with pytest.raises(ValueError, match="Mock"):
        report.summarize_run(envelope(rows), [score])


def test_failed_requests_cannot_receive_correctness_reviews():
    items, snapshot = evaluate.smoke_inputs()
    rows = evaluate.run_comparison(items[:1], snapshot, model=evaluate.DEFAULT_MODEL, trials=1,
                                   budget=evaluate.Budget(1, 100_000))
    with pytest.raises(ValueError, match="successful"):
        report.summarize_run(envelope(rows, mode="live"), [{"row_id": "SMOKE-01:1:rag"}])


def test_descriptive_statistics_use_nearest_rank_and_expose_empty_denominators():
    assert report.distribution(list(range(1, 21))) == {"n": 20, "median": 10.5, "p95": 19}
    assert report.distribution([]) == {"n": 0, "median": None, "p95": None}
    assert report.summarize_tasks([])["campus_ai"]["task_success"] == report.proportion(0, 0)


@pytest.mark.parametrize("values,expected", [([1, 5] * 5, 0), ([5, 1] * 5, 100), ([3] * 10, 50)])
def test_sus_scoring_formula_boundaries(values, expected):
    assert report.score_sus(values) == expected


@pytest.mark.parametrize("values", [[3] * 9, [6] * 10, [True] * 10])
def test_sus_requires_exactly_ten_valid_integer_items(values):
    with pytest.raises(ValueError):
        report.score_sus(values)
