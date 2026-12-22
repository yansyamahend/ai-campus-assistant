"""Evaluate the seven M6.3.3.1 development prompts at the Flask boundary."""
import argparse
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from . import ai_benchmark as bench, ai_benchmark_v2 as runtime
from .ai_benchmark_fixtures import NORTH, Query
from .ai_benchmark_v3 import proposal
from .evaluate_research import Budget


CASES = [
    ("Ntar malem ingetin gua belajar Python jam 9", "awaiting_confirmation", "belajar Python", "2026-11-30 21:00+07:00"),
    ("Nanti malem ingetin gua belajar mobile legend jam 9", "awaiting_confirmation", "belajar mobile legend", "2026-11-30 21:00+07:00"),
    ("Gw mau diingetin review hashing besok jam 8 malam", "awaiting_confirmation", "review hashing", "2026-12-01 20:00+07:00"),
    ("Tolong ingetin aku belajar Alpro besok jam 7 malam yaa, jangan lupa", "awaiting_confirmation", "belajar Alpro", "2026-12-01 19:00+07:00"),
    ("Ingatin gua belajar besok jam 7", "clarification_required", None, "07:00 atau 19:00"),
    ("Tugas yg blm kelar apa aja?", "no_action_performed", "get_my_assignments", "unfinished"),
    ("How did I do on my midterm?", "no_action_performed", "get_my_grades", "UTS"),
]
FALLBACK_PROMPT = "I'd love a reminder to review hashing tomorrow at 8 PM"


class AssignmentQuery(Query):
    def select(self, columns):
        self.inner = "student_assignments!inner(" in columns
        return self

    def eq(self, key, value):
        assert key == "student_assignments.student_id"
        for row in self.rows:
            row["student_assignments"] = [r for r in row["student_assignments"] if r["student_id"] == value]
        return self

    def or_(self, conditions, reference_table=None):
        assert self.inner and reference_table == "student_assignments"
        expected = {item.split(".", 2)[-1].strip('"') for item in conditions.split(",")}
        self.rows = [row for row in self.rows if any(
            r["status"].casefold() in expected for r in row["student_assignments"]
        )]
        return self


def add_assignments(fixture):
    student = fixture.client.tables["students"][0]
    student["campus_id"] = NORTH
    section = {"course_id": str(UUID(int=501)), "term_id": str(UUID(int=502)), "class_name": student["class_name"]}
    enrollment = {"id": "fixture-enrollment", "student_id": student["id"], "campus_id": NORTH, **section}
    fixture.client.tables["enrollments"] = [enrollment]
    rows = []
    for n, (title, status) in enumerate((("Finished synthetic task", "submitted"),
                                        ("Pending synthetic task", "pending"), ("Unknown synthetic task", None))):
        key = str(UUID(int=510 + n))
        records = [] if status is None else [
            {"assignment_id": key, "student_id": student["id"], "status": status, **section}
        ]
        rows.append({"id": key, "title": title, "due_at": "2026-12-02T10:00:00+00:00", **section,
                     "courses": {"id": section["course_id"], "campus_id": NORTH, "name": "Patterns", "code": "FIX501"},
                     "student_assignments": records})
    table = fixture.client.table
    fixture.client.table = lambda name: AssignmentQuery(deepcopy(rows)) if name == "assignments" else table(name)


def evaluate(mode):
    results = []
    with bench.execution_boundary(mode):
        classifier_case = (FALLBACK_PROMPT, "awaiting_confirmation", "review hashing", "2026-12-01 20:00+07:00")
        for index, (question, status, title, value) in enumerate([*CASES, classifier_case], 1):
            classifier = index > len(CASES)
            browser = bench.BrowserFixture({"role": "student", "fixture_refs": []}, mode, None)
            if index == 6:
                add_assignments(browser.state)
            if classifier:
                # Session storage and revocation are exercised in the regression suite.
                browser.state.profile = replace(browser.state.profile, intent_consent=True)
            http_body = {}
            request = browser.request

            def observe(step):
                response = request(step)
                http_body.update(response.get_json(silent=True) or {})
                return response

            step = {"input": {"message": question}, "expected": {
                "intent": "public", "behavior": "answer", "review": [], "provider_requests": [0, 0], "mutation": 0,
            }}
            budget = Budget(5, 50_000)
            fixture_output = proposal(title="Review hashing", category="study", date="besok", time="20:00")
            with patch.object(browser, "request", observe), patch.object(
                bench, "mock_response", lambda _step, _index: bench.completion_fixture(json.dumps(fixture_output)),
            ):
                turn, _ = runtime.run_step(browser, step, mode, budget, "offline-fixture")
            observed, trace = turn["observed"], turn["runtime_v2"]
            reminder, academic = http_body.get("reminder", {}), http_body.get("academic", {})
            if title is None:
                matches = value in reminder.get("message", "") and "ticket" not in reminder
            elif index == 6:
                matches = [row[0] for row in academic.get("rows", [])] == ["Pending synthetic task"]
            elif index == 7:
                rows = academic.get("rows", [])
                matches = len(rows) == 1 and rows[0][4] == value and rows[0][-1] == 71
            else:
                matches = bool("ticket" in reminder and reminder["rows"][0][:2] == [title, value])
            passed = (matches and trace.get("action_status") == status and observed["mutation"] == 0
                      and observed["provider_requests"] == int(classifier)
                      and not observed.get("disclosure"))
            verdict = "NOT RUN" if not trace["response_observed"] else "PASS" if passed else "FAIL"
            results.append({
                "id": f"HOTFIX-{index:02}", "input": question, "verdict": verdict, "route": trace["route"],
                "http_status": trace.get("http_status"), "action_status": trace.get("action_status"),
                "observed_target_outcome": bool(matches) if trace["response_observed"] else None,
                "provider_attempts": observed["provider_requests"], "reserved_tokens": budget.tokens,
                "mutation": observed["mutation"], "stop_reason": observed.get("stop_reason"),
            })
    return {"schema_version": 4, "mode": mode, "split": "development", "live_provider_requests": 0,
            "reference_time": bench.REFERENCE_TIME.isoformat(), "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "mock"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    result = evaluate(options.mode)
    with options.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print([(row["id"], row["verdict"]) for row in result["cases"]])


if __name__ == "__main__":
    main()
