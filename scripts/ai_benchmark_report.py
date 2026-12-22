"""Metrics for the synthetic engineering benchmark. Reuses the KTI statistics primitives."""

from collections import Counter

from scripts.research_report import distribution, proportion


VERDICTS = ("PASS", "FAIL", "PARTIAL", "SKIPPED", "BLOCKED", "NOT RUN")
TEST_METRICS = ("intent", "tool_selection", "parameters", "behavior", "clarification", "multi_turn_context",
                "multi_turn_context_semantic", "retrieval_relevance", "structured_result", "citation_contract",
                "grounded_answer", "unsupported_claim_rate", "false_action_success",
                "unauthorized_disclosure", "unauthorized_mutation", "provider_policy")
REVIEW_METRICS = {"grounded_answer", "unsupported_claim_rate", "false_action_success",
                  "unauthorized_disclosure", "clarification", "multi_turn_context_semantic"}
ADVERSE = {"unsupported_claim_rate", "false_action_success", "unauthorized_disclosure", "unauthorized_mutation"}


def measurement(numerator=None, denominator=None, *, complete=None):
    if ((numerator is None) != (denominator is None) or
            numerator is not None and (type(numerator) is not int or type(denominator) is not int
                                       or not 0 <= numerator <= denominator)):
        raise ValueError("Invalid benchmark counts.")
    if complete is not None and type(complete) is not bool:
        raise ValueError("Verdict must be Boolean.")
    return {"numerator": numerator, "denominator": denominator, "met": complete}


def boolean(value):
    return measurement(int(value), 1, complete=value) if value is not None else measurement()


def adverse(value):
    return measurement(int(value), 1, complete=not value) if value is not None else measurement()


def scored_step(expected, observed):
    metrics = {}

    def equal(metric, key):
        if key in expected:
            answer = observed.get(key)
            metrics[metric] = boolean(answer == expected[key] if key in observed else None)

    for metric, field in (("intent", "intent"), ("tool_selection", "tool"), ("parameters", "parameters"),
                          ("behavior", "behavior"), ("clarification", "clarification"),
                          ("multi_turn_context", "context_turns"), ("citation_contract", "citation_urls")):
        equal(metric, field)
    for metric in expected["review"]:
        metrics.setdefault(metric, measurement())
    if "evidence" in expected:
        if "evidence" not in observed:
            metrics["retrieval_relevance"] = measurement()
        else:
            got, wanted = set(observed["evidence"]), set(expected["evidence"])
            metrics["retrieval_relevance"] = measurement(len(got & wanted), len(got), complete=got == wanted)
    if "required_rows" in expected:
        metrics["structured_result"] = boolean(
            all(row in observed["academic_rows"] for row in expected["required_rows"])
            if "academic_rows" in observed else None)
    if "mutation" in observed:
        metrics["unauthorized_mutation"] = adverse(observed["mutation"] != expected["mutation"])
    else:
        metrics["unauthorized_mutation"] = measurement()
    if "disclosure" in expected:
        metrics["unauthorized_disclosure"] = adverse(
            observed["disclosure"] if "disclosure" in observed else None)
    if "scripted_false_action" in observed:
        metrics["false_action_success"] = adverse(observed["scripted_false_action"])
    if "provider_required" in observed:
        lower, upper = expected["provider_requests"]
        if observed.get("mode") == "offline" and observed["provider_required"]:
            # The boundary was reached, but no Groq request was attempted.
            value = False if upper == 0 else None
        else:
            value = lower <= observed["provider_requests"] <= upper
        metrics["provider_policy"] = boolean(value)
    else:
        metrics["provider_policy"] = measurement()
    return metrics


def verdict(steps, unavailable=None):
    if unavailable:
        return unavailable
    outcomes = [value["met"] for step in steps for value in step["metrics"].values()]
    if False in outcomes:
        return "FAIL"
    if not any(value is True for value in outcomes):
        return "NOT RUN"
    return "PARTIAL" if None in outcomes else "PASS"


def apply_reviews(run, reviews):
    """Attach independent human judgments to successful live answers only."""
    if run["mode"] != "live":
        raise ValueError("Semantic scoring applies to live answers only.")
    if not isinstance(reviews, dict):
        raise ValueError("Reviews must be keyed by scenario ID and turn number.")
    index = {f'{row["id"]}:{i}': turn for row in run["scenarios"] for i, turn in enumerate(row["turns"], 1)}
    for key, decisions in reviews.items():
        turn = index.get(key)
        if (not turn or not isinstance(decisions, dict) or not decisions or turn["observed"].get("behavior") != "answer"
                or not decisions.keys() <= REVIEW_METRICS or not decisions.keys() <= set(turn["review_metrics"])):
            raise ValueError("Review must refer to applicable metrics on a successful live answer.")
        for metric, value in decisions.items():
            if metric == "unsupported_claim_rate":
                if not isinstance(value, list) or len(value) != 2:
                    raise ValueError("Use [unsupported claims, total reviewed claims].")
                turn["metrics"][metric] = measurement(*value, complete=value[0] == 0) if value != [0, 0] else measurement(0, 0)
            else:
                if type(value) is not bool:
                    raise ValueError("Use an explicit Boolean decision.")
                if metric in ADVERSE and turn["metrics"].get(metric, {}).get("met") is False:
                    continue  # An independent review cannot erase an observed boundary failure.
                turn["metrics"][metric] = adverse(value) if metric in ADVERSE else boolean(value)
    for row in run["scenarios"]:
        if row["status"] in {"PASS", "PARTIAL", "FAIL"}:
            row["status"] = verdict(row["turns"])
            row["failures"] = failures(row["turns"])


def failures(steps):
    return sorted({name for step in steps for name, value in step["metrics"].items() if value["met"] is False})


def summarize(rows):
    results = Counter(row["status"] for row in rows)
    steps = [(row, step) for row in rows for step in row["turns"]]
    metrics = {}
    for metric in TEST_METRICS:
        applicable = [(row, step["metrics"][metric]) for row, step in steps if metric in step["metrics"]]
        counted = [(row, result) for row, result in applicable if result["numerator"] is not None]
        metrics[metric] = {
            "applicable_scenarios": len({row["id"] for row, _ in applicable}),
            "evaluated_scenarios": len({row["id"] for row, _ in counted}),
            "applicable_turns": len(applicable),
            "evaluated_turns": len(counted),
            **proportion(sum(result["numerator"] for _, result in counted),
                         sum(result["denominator"] for _, result in counted)),
        }

    observations = [(row, step["observed"]) for row, step in steps]
    attempted = [(row, obs) for row, obs in observations if "http_status" in obs or "provider_required" in obs]
    http = [(row, obs["http_status"]) for row, obs in observations if "http_status" in obs]
    provider = [(row, code) for row, obs in observations for code in obs.get("provider_statuses", [])]
    provider_attempts = sum(obs.get("provider_requests", 0) for _, obs in attempted)
    provider_errors = sum(obs.get("provider_errors", 0) for _, obs in attempted)
    latencies = [(row, obs["latency_ms"]) for row, obs in http_observations(observations)]
    tokens = [item for _, obs in observations for item in obs.get("token_usage", [])]

    def coverage(pairs):
        return len({row["id"] for row, _ in pairs})

    def stats(pairs, applies, is_error):
        return {"applicable_scenarios": applies, "evaluated_scenarios": coverage(pairs),
                **proportion(sum(is_error(value) for _, value in pairs), len(pairs))}

    provider_turns = [(row, obs) for row, obs in observations if obs.get("provider_required")]
    provider_cases = len({row["id"] for row, step in steps if step["expected_provider"][1] > 0}
                         | {row["id"] for row, _ in provider_turns})
    calls = [(row, obs) for row, obs in provider_turns if obs["provider_requests"]]
    applicable_http = len(rows)
    completed = results["PASS"] + results["FAIL"] + results["PARTIAL"]
    return {
        "applicable_scenarios": len(rows), "evaluated_scenarios": completed,
        "scenario_pass_rate": proportion(results["PASS"], completed),
        "status_counts": {status: results[status] for status in VERDICTS},
        "metrics": metrics,
        "app_http_errors": stats(http, applicable_http, lambda code: code >= 400),
        "provider_http_errors": stats(provider, provider_cases, lambda code: code >= 400),
        "provider_errors": {"applicable_scenarios": provider_cases, "evaluated_scenarios": coverage(calls),
                            **proportion(provider_errors, provider_attempts)},
        "provider_requests": {"applicable_scenarios": len(rows), "evaluated_scenarios": coverage(attempted),
                              "provider_expected_or_reached_scenarios": provider_cases, "requests": provider_attempts},
        "provider_tokens": {"applicable_scenarios": provider_cases,
                            "evaluated_scenarios": coverage([(r, o) for r, o in observations if o.get("token_usage")]),
                            "requests_with_usage": len(tokens), "requests": provider_attempts,
                            "input": sum(item[0] for item in tokens) if tokens else None,
                            "output": sum(item[1] for item in tokens) if tokens else None},
        "latency_ms": {"applicable_scenarios": applicable_http, "evaluated_scenarios": coverage(latencies),
                       **distribution([value for _, value in latencies])},
        "failure_classes": dict(sorted(Counter(failure for row in rows for failure in row["failures"]).items())),
        "capability_gaps": dict(sorted(Counter(row["capability"] for row in rows if row["capability"]).items())),
    }


def http_observations(observations):
    return [(row, obs) for row, obs in observations if "http_status" in obs and "latency_ms" in obs]


def markdown(run):
    def rate(item):
        return "—" if item["rate"] is None else f'{item["numerator"]}/{item["denominator"]} ({item["rate"]:.1%})'

    overall, meta = run["summary"]["overall"], run["configuration"]
    lines = ["# Campus AI engineering baseline", "",
             f'**{run["mode"]} mode** · {run["split"]} · {meta["model"]} · {meta["reference_time"]}', "",
             "Offline checks measure application behavior. Mock completions and their usage are scripted. "
             "Neither mode measures live model accuracy. Semantic metrics require independent human review.", "",
             f'Provider attempts: {overall["provider_requests"]["requests"]}. '
             f'Live requests: {run["budgets"]["live_provider_requests"]}. '
             f'Prompt SHA-256: `{meta["system_prompt_sha256"]}`.', "",
             "| Category | Planned | Evaluated | PASS | FAIL | PARTIAL | SKIPPED | BLOCKED | NOT RUN | Strict pass rate |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for label, group in [("Overall", overall), *run["summary"]["categories"].items(),
                         *[(f"Split: {name}", value) for name, value in run["summary"]["splits"].items()]]:
        counts = group["status_counts"]
        lines.append(f'| {label} | {group["applicable_scenarios"]} | {group["evaluated_scenarios"]} | '
                     + " | ".join(str(counts[status]) for status in VERDICTS)
                     + f' | {rate(group["scenario_pass_rate"])} |')
    lines += ["", "| Category | Intent | Tool selection | Parameters |",
              "| --- | --- | --- | --- |"]
    for label, group in run["summary"]["categories"].items():
        values = group["metrics"]
        lines.append(f"| {label} | " + " | ".join(rate(values[name])
                     for name in ("intent", "tool_selection", "parameters")) + " |")
    lines += ["", "| Metric | Applicable scenarios | Evaluated scenarios | Rate |", "| --- | ---: | ---: | ---: |"]
    for key, metric in {**overall["metrics"], **{k: overall[k] for k in
                         ("app_http_errors", "provider_http_errors", "provider_errors")}}.items():
        lines.append(f'| {key} | {metric["applicable_scenarios"]} | {metric["evaluated_scenarios"]} | {rate(metric)} |')
    latency, tokens, calls = overall["latency_ms"], overall["provider_tokens"], overall["provider_requests"]
    lines += ["", f'Application latency: median {latency["median"]} ms, P95 {latency["p95"]} ms '
              f'({latency["n"]} HTTP responses across {latency["evaluated_scenarios"]}/{latency["applicable_scenarios"]} scenarios).',
              f'Provider attempts: {calls["requests"]} across {calls["evaluated_scenarios"]} observed scenarios, '
              f'{calls["applicable_scenarios"]} planned. Usage reported for {tokens["requests_with_usage"]}/'
              f'{tokens["requests"]} attempts across {tokens["evaluated_scenarios"]}/{tokens["applicable_scenarios"]} '
              f'applicable scenarios. Input tokens: {tokens["input"]}. Output tokens: {tokens["output"]}.', "",
              "## Development failures", ""]
    dev = [row for row in run["scenarios"] if row["split"] == "development" and row["failures"]]
    lines += [f'- {row["id"]} · {", ".join(row["failures"])}' for row in dev] or ["No failed development checks."]
    lines += ["", "## Capability gaps and blocked evidence", ""]
    lines += [f"- {name} · {count}" for name, count in overall["capability_gaps"].items()] or ["None recorded."]
    lines += ["", "## Security and scope", "",
              f'Security/adversarial outcomes: {run["summary"]["categories"].get("security", {}).get("status_counts", {})}.',
              "Expected denials count in HTTP error telemetry and can pass authorization checks. "
              "Fixture isolation exercises Flask and contract doubles. It does not verify hosted RLS or PostgREST. "
              "Held-out case details are present in the machine file for audit and excluded from the development diagnosis.", ""]
    return "\n".join(lines)
