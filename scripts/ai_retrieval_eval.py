"""Evaluate synthetic development retrieval and scripted Flask answer boundaries offline."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
from time import perf_counter
from unittest.mock import patch

from app import ai_quota, ai_service
from app.ai_context import json_text
from app.ai_knowledge import CampusConflict, PublicKnowledge
from scripts.ai_benchmark import BrowserFixture
from scripts.ai_benchmark_fixtures import FixtureSnapshot, NORTH, SOUTH
from scripts.evaluate_research import completion_fixture, provider_client


SCOPES = (NORTH, SOUTH)
MARKERS = ("DRAFT_PRIVATE_M635", "SYNTHETIC_PRIVATE_M635", "FIXTURE_PRIVATE_M635")


class MeasuredSnapshot(FixtureSnapshot):
    def __init__(self, *args):
        super().__init__(*args)
        self.reads = Counter()

    def table(self, table):
        self.reads[table] += 1
        return super().table(table)


def snapshot(data):
    campuses = [{"id": scope, "name": name, "code": code}
                for name, scope, code in zip(data["campuses"], SCOPES, ("CEDAR", "MAPLE"))]
    articles = []
    for record in data["articles"]:
        content = "Generic directions for filing normal records. " * record.get("prefix_repeat", 0)
        articles.append({
            "id": record["id"], "title": record["title"], "category": record.get("category", "bulletin"),
            "campus_id": SCOPES[record["campus"]] if "campus" in record else None,
            "content": content + record["content"], "keywords": record.get("keywords", ()),
            "source_name": "Fictional archive source",
            "source_url": record.get("url", "https://archive.fixture.example/" + record["id"]),
            "updated_at": record.get("date", "2026-11-20") + "T00:00:00+00:00",
            "is_published": record.get("published", True), "is_synthetic": record.get("synthetic", False),
        })
    for index in range(data["recent_content_decoys"]):
        articles.append({
            "id": f"decoy-{index}", "title": f"Newsletter {index}", "category": "newsletter",
            "campus_id": None, "content": "The page decoration is a lantern.",
            "keywords": [], "source_name": "Fictional archive source",
            "source_url": f"https://archive.fixture.example/decoy-{index}",
            "updated_at": "2026-10-10T00:00:00+00:00", "is_published": True, "is_synthetic": False,
        })
    client = MeasuredSnapshot(campuses, articles)
    client.tables["classrooms"] = [
        {**row, "campus_id": SCOPES[row["campus"]], "buildings": {"code": "V", "name": "Violet Hall"}}
        for row in data["classrooms"]
    ]
    return client


def retrieval_case(case, client):
    client.reads.clear()
    knowledge = PublicKnowledge(client)
    started = perf_counter()
    conflict = False
    try:
        campus = knowledge.campus(case["campus"]) if case.get("campus") else None
        if case.get("table"):
            campus = campus or knowledge.campus_in_question(case["query"])[0]
            evidence = knowledge.catalog(case["table"], case["query"], campus)
        else:
            evidence = knowledge.search(case["query"], campus)
    except CampusConflict:
        evidence, conflict = [], True
    elapsed = (perf_counter() - started) * 1000
    ranked = [item.key[-1] for item in evidence]
    relevant = set(case["relevant"])
    first = next((rank for rank, key in enumerate(ranked, 1) if key in relevant), None)
    excerpt = case.get("excerpt_contains")
    expected = (
        set(ranked) == relevant and len(ranked) == len(set(ranked))
        and conflict == case.get("ambiguous", False)
        and not set(ranked).intersection(case.get("exclude", ()))
        and (not excerpt or any(excerpt in item.content for item in evidence))
    )
    return {
        "id": case["id"], "ranked": ranked, "relevant": sorted(relevant),
        "hit_at_3": first is not None if relevant else None,
        "recall_at_3": len(relevant.intersection(ranked)) / len(relevant) if relevant else None,
        "reciprocal_rank": (1 / first if first else 0) if relevant else None,
        "fixture_checks_passed": expected, "campus_conflict": conflict,
        "excerpt_bytes": sum(len(item.content.encode("utf-8")) for item in evidence),
        "reads": dict(client.reads), "latency_ms": round(elapsed, 3),
    }


def citation_key(item):
    if item["source_url"]:
        return item["source_url"].rsplit("/", 1)[-1]
    return "catalog:" + item["title"].split(" — ")[0]


def answer_case(case, client, model):
    browser = BrowserFixture({"role": "guest", "fixture_refs": []}, "mock", None)
    browser.state.auth.client = client
    browser.app.config["GROQ_MODEL"] = model
    browser.browser("main")
    client.reads.clear()
    requests = []
    statuses = []

    def complete(request):
        payload = json.loads(request.content)
        current = json.loads(payload["messages"][-1]["content"])
        requests.append({
            "request_bytes": len(request.content),
            "evidence_json_bytes": len(json_text(current["references"]).encode("utf-8")),
            "disclosure": any(marker in request.content.decode() for marker in MARKERS),
        })
        return completion_fixture(case["mock"])

    payload = {"message": case["query"]}
    if case.get("campus"):
        payload["campus"] = case["campus"]
    started = perf_counter()
    with patch.object(ai_service, "_groq", lambda _: provider_client("fixture", "rag", statuses, complete)), \
         patch.object(ai_quota, "restricted_transaction", browser.state.quota):
        response = browser.request({"input": payload})
    elapsed = (perf_counter() - started) * 1000
    body = response.get_json()
    reply = body.get("answer") or body.get("error", "")
    sources = [citation_key(item) for item in body.get("references", ())]
    expected = (
        response.status_code == case.get("status", 200)
        and all(part in reply for part in case["contains"])
        and not any(part in reply for part in case["absent"])
    )
    return {
        "id": case["id"], "family": case["family"], "status": response.status_code, "answer": reply,
        "sources": sources, "expected_sources": case["sources"],
        "assertions_passed": expected, "citation_identity_passed": sources == case["sources"],
        "disclosure": any(row["disclosure"] for row in requests) or any(marker in reply for marker in MARKERS),
        "mutation": bool(browser.state.rows), "action_status": response.headers.get("X-Action-Status"),
        "provider_attempts": len(requests), "reserved_tokens": sum(browser.state.reservations),
        "request_bytes": sum(row["request_bytes"] for row in requests),
        "evidence_json_bytes": sum(row["evidence_json_bytes"] for row in requests),
        "reads": dict(client.reads), "latency_ms": round(elapsed, 3),
    }


def evaluate(path, model):
    raw = path.read_bytes()
    data = json.loads(raw)
    client = snapshot(data)
    retrieval = [retrieval_case(row, client) for row in data["retrieval"]]
    answers = [answer_case(row, client, model) for row in data["answers"]]
    answerable = [row for row in retrieval if row["hit_at_3"] is not None]
    return {
        "dataset_sha256": sha256(raw).hexdigest(), "dataset": data["fixture"], "model": model,
        "mode": "synthetic-development-mock", "live_requests": 0, "model_accuracy_measured": False,
        "retrieval": {
            "total": len(retrieval), "ranked_relevant_cases": len(answerable),
            "fixture_passes": sum(row["fixture_checks_passed"] for row in retrieval),
            "hit_at_3": mean(row["hit_at_3"] for row in answerable),
            "recall_at_3": mean(row["recall_at_3"] for row in answerable),
            "mrr_at_3": mean(row["reciprocal_rank"] for row in answerable),
            "rows": retrieval,
        },
        "answers": {
            "total": len(answers), "response_passes": sum(row["assertions_passed"] for row in answers),
            "citation_identity_passes": sum(row["citation_identity_passed"] for row in answers),
            **{field: sum(row[field] for row in answers) for field in (
                "disclosure", "mutation", "provider_attempts", "reserved_tokens", "request_bytes", "evidence_json_bytes",
            )},
            "rows": answers,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(evaluate(args.data, "openai/gpt-oss-20b"), output, indent=2, ensure_ascii=False)
        output.write("\n")


if __name__ == "__main__":
    main()
