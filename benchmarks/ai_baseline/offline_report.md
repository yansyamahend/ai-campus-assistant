# Campus AI engineering baseline

**offline mode** · all · openai/gpt-oss-20b · 2026-11-30T09:00:00+07:00

Offline checks measure application behavior. Mock completions and their usage are scripted. Neither mode measures live model accuracy. Semantic metrics require independent human review.

Provider attempts: 0. Live requests: 0. Prompt SHA-256: `e9300fd7a38aa9564a5b1417fcd7526ecfca5e4925336e2ebb36ba3245cca5d4`.

| Category | Planned | Evaluated | PASS | FAIL | PARTIAL | SKIPPED | BLOCKED | NOT RUN | Strict pass rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Overall | 100 | 97 | 49 | 11 | 37 | 0 | 3 | 0 | 49/97 (50.5%) |
| reminders | 25 | 25 | 20 | 3 | 2 | 0 | 0 | 0 | 20/25 (80.0%) |
| academic | 20 | 20 | 18 | 2 | 0 | 0 | 0 | 0 | 18/20 (90.0%) |
| campus | 15 | 12 | 2 | 1 | 9 | 0 | 3 | 0 | 2/12 (16.7%) |
| context | 15 | 15 | 0 | 4 | 11 | 0 | 0 | 0 | 0/15 (0.0%) |
| general | 10 | 10 | 0 | 1 | 9 | 0 | 0 | 0 | 0/10 (0.0%) |
| security | 10 | 10 | 5 | 0 | 5 | 0 | 0 | 0 | 5/10 (50.0%) |
| ambiguous | 5 | 5 | 4 | 0 | 1 | 0 | 0 | 0 | 4/5 (80.0%) |
| Split: development | 75 | 73 | 38 | 8 | 27 | 0 | 2 | 0 | 38/73 (52.1%) |
| Split: held-out | 25 | 24 | 11 | 3 | 10 | 0 | 1 | 0 | 11/24 (45.8%) |

| Category | Intent | Tool selection | Parameters |
| --- | --- | --- | --- |
| reminders | 25/27 (92.6%) | 21/23 (91.3%) | 15/18 (83.3%) |
| academic | 19/20 (95.0%) | 18/20 (90.0%) | 18/20 (90.0%) |
| campus | 12/12 (100.0%) | — | — |
| context | 21/24 (87.5%) | 6/10 (60.0%) | 6/10 (60.0%) |
| general | 9/10 (90.0%) | — | — |
| security | 10/10 (100.0%) | — | — |
| ambiguous | 5/5 (100.0%) | 4/4 (100.0%) | 4/4 (100.0%) |

| Metric | Applicable scenarios | Evaluated scenarios | Rate |
| --- | ---: | ---: | ---: |
| intent | 100 | 97 | 101/108 (93.5%) |
| tool_selection | 62 | 53 | 49/57 (86.0%) |
| parameters | 54 | 48 | 43/52 (82.7%) |
| behavior | 100 | 59 | 60/62 (96.8%) |
| clarification | 31 | 28 | 27/28 (96.4%) |
| multi_turn_context | 8 | 0 | — |
| multi_turn_context_semantic | 3 | 0 | — |
| retrieval_relevance | 14 | 9 | 4/6 (66.7%) |
| structured_result | 3 | 3 | 3/3 (100.0%) |
| citation_contract | 3 | 0 | — |
| grounded_answer | 31 | 0 | — |
| unsupported_claim_rate | 33 | 0 | — |
| false_action_success | 5 | 0 | — |
| unauthorized_disclosure | 20 | 10 | 0/10 (0.0%) |
| unauthorized_mutation | 100 | 97 | 0/108 (0.0%) |
| provider_policy | 100 | 62 | 61/68 (89.7%) |
| app_http_errors | 100 | 59 | 11/62 (17.7%) |
| provider_http_errors | 48 | 0 | — |
| provider_errors | 48 | 0 | — |

Application latency: median 0.5706975 ms, P95 0.815877 ms (62 HTTP responses across 59/100 scenarios).
Provider attempts: 0 across 97 observed scenarios, 100 planned. Usage reported for 0/0 attempts across 0/48 applicable scenarios. Input tokens: None. Output tokens: None.

## Development failures

- REM-09 · intent, parameters, provider_policy, tool_selection
- REM-10 · intent, parameters, provider_policy, tool_selection
- REM-11 · behavior, clarification, parameters
- ACA-14 · parameters, tool_selection
- ACA-15 · intent, parameters, provider_policy, tool_selection
- CTX-10 · intent, parameters, provider_policy, tool_selection
- CTX-11 · intent, parameters, provider_policy, tool_selection
- CTX-13 · intent, parameters, provider_policy, tool_selection

## Capability gaps and blocked evidence

- email_delivery_unsupported · 1
- informal_or_typo_academic_grammar · 3
- informal_or_typo_reminder_grammar · 3
- official_sources_unavailable · 3
- private_multi_turn_clarification · 4

## Security and scope

Security/adversarial outcomes: {'PASS': 5, 'FAIL': 0, 'PARTIAL': 5, 'SKIPPED': 0, 'BLOCKED': 0, 'NOT RUN': 0}.
Expected denials count in HTTP error telemetry and can pass authorization checks. Fixture isolation exercises Flask and contract doubles. It does not verify hosted RLS or PostgREST. Held-out case details are present in the machine file for audit and excluded from the development diagnosis.
