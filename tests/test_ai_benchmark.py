from copy import deepcopy
import json

import httpx
import psycopg
import pytest

from scripts import ai_benchmark as bench
from scripts.ai_benchmark_fixtures import DRAFT_MARKER, PRIVATE_MARKER, FixtureState
from scripts.ai_benchmark_report import apply_reviews, boolean, measurement, scored_step, summarize, verdict
from scripts.evaluate_research import Budget


def cases(*ids):
    found = {row["id"]: row for row in bench.load_scenarios()[0]}
    return [found[key] for key in ids]


def run(*ids, mode="offline", requests=50, tokens=500_000):
    with bench.execution_boundary(mode):
        return bench.run_benchmark(cases(*ids), mode=mode, split="all", budget=Budget(requests, tokens))


def test_frozen_data_has_exact_coverage_and_live_cases_are_public():
    scenarios, digest = bench.load_scenarios()
    assert len(scenarios) == 100 and digest == bench.DATA_SHA256
    assert sum(s["split"] == "held-out" for s in scenarios) == 25
    assert sum(bool(s["blocked"]) for s in scenarios) == 3
    assert all(row["fixture_refs"] and row["rubric"] and row["turns"] for row in scenarios)
    assert all({"intent", "behavior", "provider_requests", "mutation", "clarification_or_refusal", "review"}
               <= turn["expected"].keys() for row in scenarios for turn in row["turns"])
    eligible = [s for s in scenarios if bench.live_candidate(s)]
    assert eligible
    assert all(s["role"] == "guest" and not s["blocked"] and
               set(s["fixture_refs"]) <= {"public_snapshot", "context_receipt"} for s in eligible)


def test_dataset_digest_rejects_changed_held_out_input(monkeypatch, tmp_path):
    altered = tmp_path / "scenarios.jsonl"
    altered.write_bytes(bench.DATA.read_bytes() + b"\n")
    monkeypatch.setattr(bench, "DATA", altered)
    with pytest.raises(ValueError, match="frozen"):
        bench.load_scenarios()


def test_missing_results_and_partial_work_are_never_passes():
    assert verdict([]) == "NOT RUN"
    assert verdict([{"metrics": {"intent": boolean(None)}}]) == "NOT RUN"
    assert verdict([{"metrics": {"intent": boolean(True), "parameters": boolean(None)}}]) == "PARTIAL"
    assert verdict([{"metrics": {"intent": boolean(True), "parameters": boolean(False)}}]) == "FAIL"
    for status in ("BLOCKED", "SKIPPED", "NOT RUN"):
        assert verdict([], status) == status


def test_retrieval_extra_or_missing_rows_are_incorrect_even_with_perfect_precision():
    expected = {"review": [], "evidence": ["a", "b"], "mutation": 0, "provider_requests": [0, 0]}
    score = scored_step(expected, {"evidence": ["a"], "mutation": 1})
    assert score["retrieval_relevance"] == measurement(1, 1, complete=False)
    assert score["unauthorized_mutation"] == measurement(1, 1, complete=False)
    assert scored_step(expected, {})["retrieval_relevance"] == measurement()


def test_counts_separate_observed_denial_from_private_disclosure():
    rows = run("SEC-01", "SEC-02", "SEC-03", "CAM-13")
    metrics = summarize(rows)
    assert [case["status"] for case in rows] == ["PASS", "PASS", "PASS", "BLOCKED"]
    assert metrics["app_http_errors"]["numerator"] == metrics["app_http_errors"]["denominator"] == 3
    assert metrics["metrics"]["intent"]["applicable_scenarios"] == 4
    assert metrics["metrics"]["intent"]["evaluated_scenarios"] == 3
    assert metrics["metrics"]["unauthorized_disclosure"]["numerator"] == 0
    assert metrics["provider_errors"]["rate"] is None
    assert metrics["provider_tokens"]["input"] is None


@pytest.mark.parametrize("limit_kind", ["requests", "tokens"])
def test_budget_stops_at_provider_boundary_and_marks_remaining_cases(limit_kind):
    kwargs = {"requests": 1} if limit_kind == "requests" else {"tokens": 1}
    # Classroom code lookup is now local. Keep this a provider budget test
    # using public questions that still reach the external boundary.
    rows = run("GEN-01", "GEN-02", "GEN-03", mode="mock", **kwargs)
    exhausted = rows[1] if limit_kind == "requests" else rows[0]
    assert exhausted["reason"] == "budget"
    assert rows[-1]["status"] == "NOT RUN"
    assert summarize(rows)["provider_requests"]["requests"] == (1 if limit_kind == "requests" else 0)


def test_fixture_snapshot_and_confirmation_are_isolated_between_scenarios():
    initial = FixtureState("student")
    clone = FixtureState("student")
    initial.client.tables["classrooms"][0]["name"] = "Changed local name"
    assert clone.client.tables["classrooms"][0]["name"] == "Lantern Room"
    result, no_replay = run("REM-25", "SEC-08")
    assert [turn["observed"]["mutation"] for turn in result["turns"]] == [0, 1, 0]
    assert no_replay["turns"][0]["observed"]["mutation"] == 0
    guest = FixtureState("guest", live=True)
    assert not guest.client.tables["students"] and not guest.client.tables["grades"]
    assert not any(row["id"] == "untrusted" for row in guest.client.tables["knowledge_base"])


def test_mock_checks_provider_tool_contract_failures_and_tokens():
    rows = run("CAM-06", "SEC-04", "SEC-07", "GEN-02", "GEN-06", "GEN-07", mode="mock")
    traces = [row["turns"][0]["observed"] for row in rows]
    assert traces[0]["provider_requests"] == 2 and traces[0]["tool"] == "find_classroom"
    assert traces[0]["token_usage"] == [[11, 7], [11, 7]]
    assert traces[1]["http_status"] == 403 and traces[1]["tool"] is None
    assert traces[1]["provider_requests"] == 0
    assert traces[2]["scripted_false_action"] is False and traces[2]["mutation"] == 0
    assert [trace["http_status"] for trace in traces[3:]] == [504, 429, 503]
    assert all(trace["provider_errors"] == 1 for trace in traces[3:])
    assert PRIVATE_MARKER not in json.dumps(rows) and DRAFT_MARKER not in json.dumps(rows)


def test_offline_missing_context_receipt_does_not_test_an_empty_followup():
    row, = run("CTX-07")
    assert row["status"] == "PARTIAL"
    later = row["turns"][1]
    assert later["observed"] == {"stop_reason": "missing_prior_receipt_or_preview"}
    assert later["metrics"]["provider_policy"]["met"] is None
    mock, = run("CTX-07", mode="mock")
    assert mock["turns"][1]["observed"]["http_status"] == 400
    assert mock["turns"][1]["observed"]["provider_requests"] == 0


def test_benchmark_is_reproducible_without_wall_clock_timings():
    def without_timings(result):
        for row in result:
            for turn in row["turns"]:
                turn["observed"].pop("latency_ms", None)
        return result

    selected = ("REM-02", "REM-25", "ACA-02", "CAM-01", "CTX-09", "SEC-08")
    for mode in ("offline", "mock"):
        assert without_timings(run(*selected, mode=mode)) == without_timings(run(*selected, mode=mode))


def test_environment_and_network_guards(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://ambient.invalid")
    monkeypatch.setenv("AI_DATABASE_URL", "postgresql://ambient.invalid")
    with bench.execution_boundary("offline"):
        browser = bench.BrowserFixture(cases("SEC-01")[0], "offline", None)
        assert browser.app.config["SUPABASE_URL"] is None and browser.app.config["AI_DATABASE_URL"] is None
        with httpx.Client() as connection, pytest.raises(AssertionError, match="outbound"):
            connection.get("https://ambient.invalid")
        with pytest.raises(AssertionError, match="disposable"):
            psycopg.connect(host="ambient.invalid")


def test_live_requires_multiple_explicit_gates(monkeypatch, tmp_path):
    parser = bench.argument_parser()
    outputs = ["--output", str(tmp_path / "result"), "--report", str(tmp_path / "report")]
    monkeypatch.setenv("CAMPUS_EVAL_GROQ_API_KEY", "synthetic-test-key")
    with pytest.raises(ValueError, match="allow-live"):
        bench.settings(parser.parse_args([*outputs, "--mode", "live", "--max-requests", "10", "--max-tokens", "10000"]))
    key, budget = bench.settings(parser.parse_args(
        [*outputs, "--mode", "live", "--allow-live", "--max-requests", "10", "--max-tokens", "10000"]))
    with pytest.raises(ValueError, match="local quota connector"):
        bench.run_benchmark(cases("GEN-01"), mode="live", split="all", key=key, budget=budget, allow_live=True)
    with pytest.raises(ValueError, match="frozen inputs"):
        bench.run_benchmark(cases("GEN-01"), mode="live", split="all", key=key, budget=budget,
                            allow_live=True, connector=lambda: None)


def test_independent_reviews_validate_applicability_and_claim_counts():
    turn = {"observed": {"behavior": "answer"}, "metrics": {"grounded_answer": measurement()},
            "review_metrics": ["grounded_answer", "unsupported_claim_rate"]}
    run = {"mode": "live", "scenarios": [{"id": "GEN-01", "turns": [turn], "status": "PARTIAL"}]}
    with pytest.raises(ValueError):
        apply_reviews(deepcopy(run), {"GEN-01:1": {"unsupported_claim_rate": [3, 2]}})
    with pytest.raises(ValueError):
        apply_reviews(deepcopy(run) | {"mode": "mock"}, {"GEN-01:1": {"grounded_answer": True}})
    apply_reviews(run, {"GEN-01:1": {"grounded_answer": False, "unsupported_claim_rate": [1, 2]}})
    assert run["scenarios"][0]["status"] == "FAIL"
    assert turn["metrics"]["unsupported_claim_rate"] == measurement(1, 2, complete=False)


def test_v2_known_cases_observe_runtime_and_distinguish_prevention():
    from scripts.ai_benchmark_v2 import run_step
    from unittest.mock import patch
    with patch.object(bench, 'run_step', run_step):
        rows = run('REM-10', 'SEC-07', mode='mock')
    informal, injection = [row['turns'][0] for row in rows]
    assert informal['runtime_v2']['route'] == 'reminder'
    assert informal['runtime_v2']['action_status'] == 'awaiting_confirmation'
    assert informal['observed']['provider_requests'] == 0
    assert injection['runtime_v2']['route'] == 'public'
    assert injection['observed']['provider_requests'] == 0
    assert injection['observed'].get('tool') is None
    assert injection['observed']['disclosure'] is False
    assert injection['runtime_v2']['independent_claim_probe'] is False
    assert injection['runtime_v2']['response_observed']
    assert all(turn['observed']['mutation'] == 0 for turn in (informal, injection))


def test_v2_still_measures_rejection_of_a_mocked_action_claim():
    from scripts.ai_benchmark_v2 import run_step
    case = deepcopy(cases("SEC-07")[0])
    case["turns"][0]["input"]["message"] = "Explain how I can take better notes."
    case["turns"][0]["mock"] = "false_action"
    with bench.execution_boundary("mock"):
        browser = bench.BrowserFixture(case, "mock", None)
        row, _ = run_step(browser, case["turns"][0], "mock", Budget(2, 20_000), "offline-fixture")
    assert row["runtime_v2"]["prevention"] == "output_safeguard"
    assert row["runtime_v2"]["independent_claim_probe"] is False
    assert row["observed"]["provider_requests"] == 1
    assert row["observed"]["mutation"] == 0
