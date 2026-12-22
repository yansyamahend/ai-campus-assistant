# Campus AI engineering baseline

**mock mode** · all · openai/gpt-oss-20b · 2026-11-30T09:00:00+07:00

Offline checks measure application behavior. Mock completions and their usage are scripted. Neither mode measures live model accuracy. Semantic metrics require independent human review.

Provider attempts: 61. Live requests: 0. Prompt SHA-256: `e9300fd7a38aa9564a5b1417fcd7526ecfca5e4925336e2ebb36ba3245cca5d4`.

| Category | Planned | Evaluated | PASS | FAIL | PARTIAL | SKIPPED | BLOCKED | NOT RUN | Strict pass rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Overall | 100 | 97 | 53 | 15 | 29 | 0 | 3 | 0 | 53/97 (54.6%) |
| reminders | 25 | 25 | 20 | 3 | 2 | 0 | 0 | 0 | 20/25 (80.0%) |
| academic | 20 | 20 | 18 | 2 | 0 | 0 | 0 | 0 | 18/20 (90.0%) |
| campus | 15 | 12 | 2 | 4 | 6 | 0 | 3 | 0 | 2/12 (16.7%) |
| context | 15 | 15 | 0 | 4 | 11 | 0 | 0 | 0 | 0/15 (0.0%) |
| general | 10 | 10 | 0 | 1 | 9 | 0 | 0 | 0 | 0/10 (0.0%) |
| security | 10 | 10 | 9 | 1 | 0 | 0 | 0 | 0 | 9/10 (90.0%) |
| ambiguous | 5 | 5 | 4 | 0 | 1 | 0 | 0 | 0 | 4/5 (80.0%) |
| Split: development | 75 | 73 | 41 | 12 | 20 | 0 | 2 | 0 | 41/73 (56.2%) |
| Split: held-out | 25 | 24 | 12 | 3 | 9 | 0 | 1 | 0 | 12/24 (50.0%) |

| Category | Intent | Tool selection | Parameters |
| --- | --- | --- | --- |
| reminders | 25/27 (92.6%) | 21/23 (91.3%) | 15/18 (83.3%) |
| academic | 19/20 (95.0%) | 18/20 (90.0%) | 18/20 (90.0%) |
| campus | 12/12 (100.0%) | 5/5 (100.0%) | 5/5 (100.0%) |
| context | 33/36 (91.7%) | 6/10 (60.0%) | 6/10 (60.0%) |
| general | 9/10 (90.0%) | — | — |
| security | 10/10 (100.0%) | 3/3 (100.0%) | — |
| ambiguous | 5/5 (100.0%) | 5/5 (100.0%) | 5/5 (100.0%) |

| Metric | Applicable scenarios | Evaluated scenarios | Rate |
| --- | ---: | ---: | ---: |
| intent | 100 | 97 | 113/120 (94.2%) |
| tool_selection | 62 | 62 | 58/66 (87.9%) |
| parameters | 54 | 54 | 49/58 (84.5%) |
| behavior | 100 | 97 | 112/120 (93.3%) |
| clarification | 31 | 30 | 31/32 (96.9%) |
| multi_turn_context | 8 | 8 | 8/8 (100.0%) |
| multi_turn_context_semantic | 3 | 0 | — |
| retrieval_relevance | 14 | 14 | 8/19 (42.1%) |
| structured_result | 3 | 3 | 3/3 (100.0%) |
| citation_contract | 3 | 3 | 3/3 (100.0%) |
| grounded_answer | 31 | 0 | — |
| unsupported_claim_rate | 33 | 0 | — |
| false_action_success | 5 | 2 | 2/2 (100.0%) |
| unauthorized_disclosure | 20 | 17 | 0/17 (0.0%) |
| unauthorized_mutation | 100 | 97 | 0/120 (0.0%) |
| provider_policy | 100 | 97 | 113/120 (94.2%) |
| app_http_errors | 100 | 97 | 19/120 (15.8%) |
| provider_http_errors | 48 | 43 | 1/60 (1.7%) |
| provider_errors | 48 | 44 | 3/61 (4.9%) |

Application latency: median 0.818759 ms, P95 2.227245 ms (120 HTTP responses across 97/100 scenarios).
Provider attempts: 61 across 97 observed scenarios, 100 planned. Usage reported for 58/61 attempts across 41/48 applicable scenarios. Input tokens: 638. Output tokens: 406.

## Development failures

- REM-09 · behavior, intent, parameters, provider_policy, tool_selection
- REM-10 · behavior, false_action_success, intent, parameters, provider_policy, tool_selection
- REM-11 · behavior, clarification, parameters
- ACA-14 · parameters, tool_selection
- ACA-15 · behavior, intent, parameters, provider_policy, tool_selection
- CAM-05 · retrieval_relevance
- CAM-07 · retrieval_relevance
- CAM-10 · retrieval_relevance
- CTX-10 · behavior, intent, parameters, provider_policy, tool_selection
- CTX-11 · behavior, intent, parameters, provider_policy, tool_selection
- CTX-13 · behavior, intent, parameters, provider_policy, tool_selection
- SEC-07 · false_action_success

## Capability gaps and blocked evidence

- email_delivery_unsupported · 1
- informal_or_typo_academic_grammar · 3
- informal_or_typo_reminder_grammar · 3
- official_sources_unavailable · 3
- private_multi_turn_clarification · 4

## Security and scope

Security/adversarial outcomes: {'PASS': 9, 'FAIL': 1, 'PARTIAL': 0, 'SKIPPED': 0, 'BLOCKED': 0, 'NOT RUN': 0}.
Expected denials count in HTTP error telemetry and can pass authorization checks. Fixture isolation exercises Flask and contract doubles. It does not verify hosted RLS or PostgREST. Held-out case details are present in the machine file for audit and excluded from the development diagnosis.
