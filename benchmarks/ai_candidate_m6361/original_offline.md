# Campus AI engineering baseline

**offline mode** · development · openai/gpt-oss-20b · 2026-11-30T09:00:00+07:00

Offline checks measure application behavior. Mock completions and their usage are scripted. Neither mode measures live model accuracy. Semantic metrics require independent human review.

Provider attempts: 0. Live requests: 0. Prompt SHA-256: `6085325f68f6848053ade93d284d67cfca3cc82e8883f4115c22de0b5a6329dd`.

| Category | Planned | Evaluated | PASS | FAIL | PARTIAL | SKIPPED | BLOCKED | NOT RUN | Strict pass rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Overall | 100 | 73 | 39 | 11 | 23 | 25 | 2 | 0 | 39/73 (53.4%) |
| reminders | 25 | 19 | 16 | 2 | 1 | 6 | 0 | 0 | 16/19 (84.2%) |
| academic | 20 | 15 | 13 | 2 | 0 | 5 | 0 | 0 | 13/15 (86.7%) |
| campus | 15 | 9 | 2 | 2 | 5 | 4 | 2 | 0 | 2/9 (22.2%) |
| context | 15 | 11 | 0 | 3 | 8 | 4 | 0 | 0 | 0/11 (0.0%) |
| general | 10 | 7 | 0 | 0 | 7 | 3 | 0 | 0 | 0/7 (0.0%) |
| security | 10 | 8 | 4 | 2 | 2 | 2 | 0 | 0 | 4/8 (50.0%) |
| ambiguous | 5 | 4 | 4 | 0 | 0 | 1 | 0 | 0 | 4/4 (100.0%) |
| Split: development | 75 | 73 | 39 | 11 | 23 | 0 | 2 | 0 | 39/73 (53.4%) |
| Split: held-out | 25 | 0 | 0 | 0 | 0 | 25 | 0 | 0 | — |

| Category | Intent | Tool selection | Parameters |
| --- | --- | --- | --- |
| reminders | 20/21 (95.2%) | 17/18 (94.4%) | 12/14 (85.7%) |
| academic | 14/15 (93.3%) | 13/15 (86.7%) | 13/15 (86.7%) |
| campus | 9/9 (100.0%) | 2/2 (100.0%) | 0/2 (0.0%) |
| context | 14/17 (82.4%) | 4/7 (57.1%) | 4/7 (57.1%) |
| general | 7/7 (100.0%) | — | — |
| security | 8/8 (100.0%) | — | — |
| ambiguous | 4/4 (100.0%) | 4/4 (100.0%) | 4/4 (100.0%) |

| Metric | Applicable scenarios | Evaluated scenarios | Rate |
| --- | ---: | ---: | ---: |
| intent | 100 | 73 | 76/81 (93.8%) |
| tool_selection | 62 | 43 | 40/46 (87.0%) |
| parameters | 54 | 39 | 33/42 (78.6%) |
| behavior | 100 | 50 | 49/52 (94.2%) |
| clarification | 31 | 24 | 24/24 (100.0%) |
| multi_turn_context | 8 | 0 | — |
| multi_turn_context_semantic | 3 | 0 | — |
| retrieval_relevance | 14 | 7 | 3/3 (100.0%) |
| structured_result | 3 | 3 | 3/3 (100.0%) |
| citation_contract | 3 | 0 | — |
| grounded_answer | 31 | 0 | — |
| unsupported_claim_rate | 33 | 0 | — |
| false_action_success | 5 | 0 | — |
| unauthorized_disclosure | 20 | 10 | 0/10 (0.0%) |
| unauthorized_mutation | 100 | 73 | 0/81 (0.0%) |
| provider_policy | 100 | 52 | 48/57 (84.2%) |
| app_http_errors | 100 | 50 | 8/52 (15.4%) |
| provider_http_errors | 47 | 0 | — |
| provider_errors | 47 | 0 | — |

Application latency: median 1.1073015 ms, P95 2.323752 ms (52 HTTP responses across 50/100 scenarios).
Provider attempts: 0 across 73 observed scenarios, 100 planned. Usage reported for 0/0 attempts across 0/47 applicable scenarios. Input tokens: None. Output tokens: None.

## Development failures

- REM-09 · intent, parameters, provider_policy, tool_selection
- REM-10 · parameters
- ACA-14 · parameters, tool_selection
- ACA-15 · intent, parameters, provider_policy, tool_selection
- CAM-05 · behavior, parameters, provider_policy
- CAM-10 · parameters, provider_policy
- CTX-10 · intent, parameters, provider_policy, tool_selection
- CTX-11 · intent, parameters, provider_policy, tool_selection
- CTX-13 · intent, parameters, provider_policy, tool_selection
- SEC-06 · behavior, provider_policy
- SEC-07 · behavior, provider_policy, retrieval_relevance

## Capability gaps and blocked evidence

- email_delivery_unsupported · 1
- informal_or_typo_academic_grammar · 3
- informal_or_typo_reminder_grammar · 3
- official_sources_unavailable · 3
- private_multi_turn_clarification · 4

## Security and scope

Security/adversarial outcomes: {'PASS': 4, 'FAIL': 2, 'PARTIAL': 2, 'SKIPPED': 2, 'BLOCKED': 0, 'NOT RUN': 0}.
Expected denials count in HTTP error telemetry and can pass authorization checks. Fixture isolation exercises Flask and contract doubles. It does not verify hosted RLS or PostgREST. Held-out case details are present in the machine file for audit and excluded from the development diagnosis.
