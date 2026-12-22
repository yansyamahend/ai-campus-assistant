import httpx
import pytest

from scripts import ai_live_evaluation as evaluation
from scripts.ai_provider_pacing import LivePacing
from scripts.evaluate_research import Budget


def test_paced_flask_batch_stops_on_first_rate_limit(monkeypatch):
    def limit(_step, _index):
        return httpx.Response(429, headers={"retry-after": "30"}, json={"error": {"message": "fixture limit"}})

    monkeypatch.setattr(evaluation.bench, "mock_response", limit)
    cases = [
        {"id": label, "role": "guest", "turns": [
            {"message": "Explain what a tuple is.", "expect": {"http": 200, "fields": ["answer"]}},
        ]}
        for label in ("first", "second")
    ]
    budget = Budget(6, 48_000)
    with evaluation.bench.execution_boundary("mock") as connector:
        rows = evaluation.evaluate(cases, "mock", budget, "fixture", LivePacing(60), connector)
    assert rows[0]["stop_reason"] == "provider_rate_limit"
    assert rows[0]["provider_telemetry"][0]["rate_limits"]["retry-after"] == 30
    assert rows[1]["outcome"] == "not_run" and not any(value is not None for value in rows[1]["checks"].values())
    summary = evaluation.summarize(rows, budget)
    assert summary["performance"]["calls"] == summary["performance"]["provider_rate_limits"] == 1


def test_held_out_file_is_not_read_without_separate_live_authorization(tmp_path, monkeypatch):
    def unexpected(*args):
        pytest.fail("The held-out file must remain unopened.")

    monkeypatch.setattr(evaluation, "read_suite", unexpected)
    with pytest.raises(SystemExit) as error:
        evaluation.main([
            "--mode", "mock", "--stage", "held-out", "--held-out-file", str(tmp_path / "opaque.json"),
            "--max-requests", "4", "--max-tokens", "48000", "--output", str(tmp_path / "output.json"),
        ])
    assert error.value.code == 2
