"""Summarize evaluation rows and optional human research records."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
from statistics import median

from scripts.research_data import ANSWERABILITY, csv_rows, read_input


REVIEW_FIELDS = (
    "row_id", "answer_correctness", "abstention", "claims_total", "unsupported_claims",
    "citations_checked", "citations_correct", "claims_requiring_citation", "claims_correctly_cited",
    "relevant_retrieved_items", "review_notes",
)
TASK_FIELDS = ("participant_code", "sequence", "period", "condition", "task_id", "outcome",
               "elapsed_seconds", "answer_correctness", "first_app_http_status", "notes")
SUS_FIELDS = ("participant_code", "condition", *(f"sus_{n:02d}" for n in range(1, 11)))
CONDITIONS = ("baseline", "rag")
OUTCOMES = {"success", "budget_exhausted", "provider_error", "service_error", "not_run"}
CORRECTNESS = {"correct", "partial", "incorrect", "not_applicable"}
ABSTENTION = {"appropriate", "inappropriate", "not_applicable"}


def proportion(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "rate": numerator / denominator if denominator else None}


def distribution(values):
    if any(type(value) not in {int, float} or not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("Times or scores must be finite nonnegative numbers.")
    ordered = sorted(values)
    return {"n": len(ordered), "median": median(ordered) if ordered else None,
            "p95": ordered[math.ceil(len(ordered) * 0.95) - 1] if ordered else None}


def provider_performance(attempts, end_to_end, reserved_tokens):
    usage = {}
    for key in ("prompt_tokens", "completion_tokens", "reasoning_tokens"):
        measured = [attempt[key] for attempt in attempts if attempt.get(key) is not None]
        usage[key] = {"total": sum(measured) if measured else None, "measured": len(measured)}
    return {
        "calls": len(attempts), "reservations": reserved_tokens, "usage": usage,
        "provider_latency_ms": distribution([item["latency_ms"] for item in attempts if item.get("latency_ms") is not None]),
        "end_to_end_latency_ms": distribution(end_to_end),
        "provider_failures": sum(item.get("outcome") == "failed" for item in attempts),
        "incomplete_completions": sum(item.get("finish_reason") in {"length", "content_filter"} for item in attempts),
        "provider_rate_limits": sum(item.get("http_status") == 429 for item in attempts),
    }


def count(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 7:
        return int(value)
    if type(value) is int and value >= 0:
        return value
    raise ValueError("Counts must be nonnegative integers.")


def validate_rows(run):
    if run["schema_version"] != 1 or run["mode"] not in {"mock", "live"}:
        raise ValueError("Unsupported evaluation output.")
    found = {}
    for row in run["rows"]:
        identifier = row["row_id"]
        if (identifier != f'{row["question_id"]}:{row["trial"]}:{row["condition"]}' or identifier in found
                or row["condition"] not in CONDITIONS or row["outcome"] not in OUTCOMES
                or row["answerability"] not in ANSWERABILITY or type(row["trial"]) is not int or row["trial"] < 1):
            raise ValueError("Unexpected or duplicate evaluation row.")
        statuses = row["provider_http_statuses"]
        attempts = row["provider_requests"]
        if (type(attempts) is not int or attempts < len(statuses)
                or any(type(status) is not int or not 100 <= status <= 599 for status in statuses)):
            raise ValueError("HTTP status list is inconsistent with provider attempts.")
        if row["outcome"] == "not_run" and (attempts or row["latency_ms"] is not None):
            raise ValueError("Unexecuted rows cannot claim attempts or latency.")
        found[identifier] = row
    distribution([row["latency_ms"] for row in found.values() if row["outcome"] != "not_run"])
    return found


def review_rows(rows, reviews):
    result = {}
    for review in reviews:
        identifier = review["row_id"]
        if identifier in result or identifier not in rows or rows[identifier]["outcome"] != "success":
            raise ValueError("Every review must identify a unique successful evaluation row.")
        score, abstention = review["answer_correctness"], review["abstention"]
        if score not in CORRECTNESS or abstention not in ABSTENTION:
            raise ValueError("Unknown human review decision.")
        needs_answer = rows[identifier]["answerability"] in {"answerable", "misleading"}
        if (score == "not_applicable") == needs_answer or (abstention == "not_applicable") != needs_answer:
            raise ValueError("Review decisions must match benchmark answerability.")
        values = {field: count(review[field]) for field in REVIEW_FIELDS[3:-1]}
        retrieved = {tuple(item["id"]) for call in rows[identifier]["retrieval"] for item in call["evidence"]}
        checks = [
            (values["unsupported_claims"], values["claims_total"]),
            (values["citations_correct"], values["citations_checked"]),
            (values["claims_correctly_cited"], values["claims_requiring_citation"]),
            (values["claims_requiring_citation"], values["claims_total"]),
            (values["claims_correctly_cited"], values["citations_correct"]),
            (values["relevant_retrieved_items"], len(retrieved)),
        ]
        if any(numerator > denominator for numerator, denominator in checks):
            raise ValueError("Human review counts exceed their denominators.")
        result[identifier] = {**values, "answer_correctness": score, "abstention": abstention,
                              "retrieved_items": len(retrieved)}
    return result


def arm_summary(rows, reviews):
    statuses = [status for row in rows for status in row["provider_http_statuses"]]
    attempts = sum(row["provider_requests"] for row in rows)
    successful = [row for row in rows if row["outcome"] == "success"]
    outcomes = Counter(row["outcome"] for row in rows)
    reviewed = [reviews[row["row_id"]] for row in rows if row["row_id"] in reviews]
    correctness = Counter(row["answer_correctness"] for row in reviewed)
    abstention = Counter(row["abstention"] for row in reviewed)
    return {
        "planned": len(rows), "outcomes": dict(sorted(outcomes.items())),
        "provider_error_rows": proportion(outcomes["provider_error"], len(rows) - outcomes["budget_exhausted"] - outcomes["not_run"]),
        "provider_requests": attempts, "requests_without_http_response": attempts - len(statuses),
        "provider_http_status_counts": dict(sorted(Counter(statuses).items())),
        "provider_http_error_rate": proportion(sum(status >= 400 for status in statuses), len(statuses)),
        "successful_latency_ms": distribution([row["latency_ms"] for row in successful]),
        "reviewed_successes": len(reviewed), "unreviewed_successes": len(successful) - len(reviewed),
        "correctness_counts": dict(sorted(correctness.items())), "abstention_counts": dict(sorted(abstention.items())),
        "answer_correctness": proportion(correctness["correct"], len(reviewed) - correctness["not_applicable"]),
        "appropriate_abstention": proportion(abstention["appropriate"], len(reviewed) - abstention["not_applicable"]),
        **{
            metric: proportion(sum(row[numerator] for row in reviewed), sum(row[denominator] for row in reviewed))
            for metric, numerator, denominator in (
                ("unsupported_claims", "unsupported_claims", "claims_total"),
                ("citation_correctness", "citations_correct", "citations_checked"),
                ("citation_coverage", "claims_correctly_cited", "claims_requiring_citation"),
                ("retrieval_relevance", "relevant_retrieved_items", "retrieved_items"),
            )
        },
    }


def summarize_run(run, reviews=()):
    rows = validate_rows(run)
    if run["mode"] == "mock" and reviews:
        raise ValueError("Mock runs are harness checks and have no human research scores.")
    decisions = review_rows(rows, reviews)
    pairs = {}
    for row in rows.values():
        key = row["question_id"], row["trial"]
        pairs.setdefault(key, {})[row["condition"]] = row
    paired_successes = [
        pair for pair in pairs.values()
        if pair.keys() == set(CONDITIONS) and all(row["outcome"] == "success" for row in pair.values())
    ]
    return {
        "mode": run["mode"], "dataset_kind": run["dataset_kind"], "model": run["model"],
        "validated_questions": run["validated_questions"], "question_trial_pairs": len(pairs),
        "paired_successes": len(paired_successes),
        "paired_reviewed": sum(all(row["row_id"] in decisions for row in pair.values()) for pair in paired_successes),
        "conditions": {
            condition: {
                **arm_summary([row for row in rows.values() if row["condition"] == condition], decisions),
                "by_answerability": {
                    kind: arm_summary([row for row in rows.values()
                                      if row["condition"] == condition and row["answerability"] == kind], decisions)
                    for kind in sorted(ANSWERABILITY)
                },
            }
            for condition in CONDITIONS
        },
    }


def score_sus(responses):
    if len(responses) != 10 or any(type(value) is not int or not 1 <= value <= 5 for value in responses):
        raise ValueError("SUS scoring requires ten integer responses from 1 through 5.")
    return 2.5 * sum(value - 1 if index % 2 == 0 else 5 - value for index, value in enumerate(responses))


def summarize_sus(rows):
    values = {"manual": [], "campus_ai": []}
    incomplete = Counter()
    seen = set()
    for row in rows:
        pair = row["participant_code"], row["condition"]
        if not pair[0] or pair[1] not in values or pair in seen:
            raise ValueError("Unexpected or duplicate SUS respondent and condition.")
        seen.add(pair)
        responses = [row[field] for field in SUS_FIELDS[2:]]
        if any(value not in {"", "1", "2", "3", "4", "5"} for value in responses):
            raise ValueError("SUS responses must be blank or integers from 1 through 5.")
        if "" in responses:
            incomplete[pair[1]] += 1
        else:
            values[pair[1]].append(score_sus([int(value) for value in responses]))
    return {condition: {"complete": len(scores), "incomplete": incomplete[condition],
                        "mean": sum(scores) / len(scores) if scores else None, **distribution(scores)}
            for condition, scores in values.items()}


def summarize_tasks(rows):
    summaries = {}
    seen = set()
    conditions = ("manual", "campus_ai")
    for row in rows:
        identity = row["participant_code"], row["condition"], row["task_id"]
        if (not identity[0] or identity[1] not in conditions or not identity[2] or identity in seen
                or row["outcome"] not in {"submitted", "timeout", "abandoned", "technical_error"}
                or row["answer_correctness"] not in CORRECTNESS
                or (row["outcome"] == "submitted") == (row["answer_correctness"] == "not_applicable")):
            raise ValueError("Invalid or duplicate task observation.")
        seen.add(identity)
    for condition in conditions:
        group = [row for row in rows if row["condition"] == condition]
        statuses = [count(row["first_app_http_status"]) for row in group if row["first_app_http_status"]]
        if any(not 100 <= status <= 599 for status in statuses):
            raise ValueError("An app HTTP status must be a three-digit status.")
        completed = [row for row in group if row["outcome"] == "submitted"]
        success = [row for row in completed if row["answer_correctness"] == "correct"]
        distribution([float(row["elapsed_seconds"]) for row in group])
        summaries[condition] = {
            "attempts": len(group), "outcomes": dict(Counter(row["outcome"] for row in group)),
            "correct_submissions": proportion(len(success), len(completed)),
            "task_success": proportion(len(success), len(group)),
            "successful_task_seconds": distribution([float(row["elapsed_seconds"]) for row in success]),
            "completed_task_seconds": distribution([float(row["elapsed_seconds"]) for row in completed]),
            "first_response_http_error_rate": proportion(sum(status >= 400 for status in statuses), len(statuses)),
        }
    return summaries


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("--tasks", type=Path)
    parser.add_argument("--sus", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    report = {"schema_version": 1}
    try:
        if not (args.run or args.tasks or args.sus) or (args.reviews and not args.run):
            raise ValueError("Supply a run, task observations, or SUS responses. Reviews require an evaluation run.")
        if args.run:
            reviews = csv_rows(read_input(args.reviews)[0], REVIEW_FIELDS) if args.reviews else ()
            report["evaluation"] = summarize_run(json.loads(read_input(args.run, max_bytes=64_000_000)[0]), reviews)
        if args.tasks:
            report["manual_comparison"] = summarize_tasks(csv_rows(read_input(args.tasks)[0], TASK_FIELDS))
        if args.sus:
            report["sus"] = summarize_sus(csv_rows(read_input(args.sus)[0], SUS_FIELDS))
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
    except (ValueError, TypeError, KeyError, OSError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
