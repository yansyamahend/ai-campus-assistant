"""Development-only regressions for evidence applicability, private filtering and language."""
from hashlib import sha256

import pytest

from app.ai_grounding import applicable_evidence
from app.ai_knowledge import Evidence
from scripts import ai_live_evaluation as evaluation
from scripts.evaluate_research import Budget


def article(title, excerpt, keywords=""):
    return Evidence(("article", title), title, excerpt, "Synthetic source", "https://fixture.example/source",
                    keywords=keywords)


@pytest.mark.parametrize("question", [
    "What does the fictional Sable registration cost?",
    "What is the campus registration fee for the Reed workshop?",
    "Summarize the fictional Reed bulletin.",
    "What is the campus opening fee for the Sable workshop?",
    "What is the contact phone for the Sable workshop?",
    "What is the fee for the Sable library?",
])
def test_candidates_do_not_support_unrelated_subjects_or_information_types(question):
    item = article("Sable workshop registration", "The fictional Sable workshop opens at 10:30 WIB.",
                   keywords="reed bulletin phone fee registration")
    assert applicable_evidence(question, [item], None) == ([], False)


@pytest.mark.parametrize("question", [
    "When does Sable registration close and what is the fee?",
    "Kapan tenggat pendaftaran Sable?",
    "Sable deadline?",
])
def test_real_partial_or_short_support_is_citable(question):
    item = article("Sable registration", "Registration for Sable closes on 13 September.")
    assert applicable_evidence(question, [item], None) == ([item], False)


def test_development_recheck_runs_with_synthetic_mocks_and_measures_only_language_instruction():
    cases, digest = evaluation.read_suite(evaluation.RECHECK_DATA, "development")
    assert digest == sha256(evaluation.RECHECK_DATA.read_bytes()).hexdigest()
    budget = Budget(8, 55_000)
    with evaluation.bench.execution_boundary("mock") as connector:
        rows = evaluation.evaluate(cases, "mock", budget, "offline-fixture", None, connector)
    summaries = evaluation.summarize(rows, budget)
    assert summaries["outcomes"] == {"observed": len(cases)}
    assert summaries["automated_checks"]["generation_language_instruction"] == {"met": 4, "measured": 4}
    assert summaries["human_review"]["scored"] == 0
    assert summaries["performance"]["calls"] == 7
