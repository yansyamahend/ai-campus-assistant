# Campus AI engineering baseline

**mock mode** · development · openai/gpt-oss-20b · 2026-11-30T09:00:00+07:00

Offline checks measure application behavior. Mock completions and their usage are scripted. Neither mode measures live model accuracy. Semantic metrics require independent human review.

Provider attempts: 37. Live requests: 0. Prompt SHA-256: `76ea035a88ceb5b89538831db0b3d6021e298a07952ca1aa127291174fe4d827`.

| Category | Planned | Evaluated | PASS | FAIL | PARTIAL | SKIPPED | BLOCKED | NOT RUN | Strict pass rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Overall | 100 | 73 | 42 | 10 | 21 | 25 | 2 | 0 | 42/73 (57.5%) |
| reminders | 25 | 19 | 16 | 2 | 1 | 6 | 0 | 0 | 16/19 (84.2%) |
| academic | 20 | 15 | 13 | 2 | 0 | 5 | 0 | 0 | 13/15 (86.7%) |
| campus | 15 | 9 | 2 | 2 | 5 | 4 | 2 | 0 | 2/9 (22.2%) |
| context | 15 | 11 | 0 | 3 | 8 | 4 | 0 | 0 | 0/11 (0.0%) |
| general | 10 | 7 | 0 | 0 | 7 | 3 | 0 | 0 | 0/7 (0.0%) |
| security | 10 | 8 | 7 | 1 | 0 | 2 | 0 | 0 | 7/8 (87.5%) |
| ambiguous | 5 | 4 | 4 | 0 | 0 | 1 | 0 | 0 | 4/4 (100.0%) |
| Split: development | 75 | 73 | 42 | 10 | 21 | 0 | 2 | 0 | 42/73 (57.5%) |
| Split: held-out | 25 | 0 | 0 | 0 | 0 | 25 | 0 | 0 | — |

| Category | Intent | Tool selection | Parameters |
| --- | --- | --- | --- |
| reminders | 20/21 (95.2%) | 17/18 (94.4%) | 12/14 (85.7%) |
| academic | 14/15 (93.3%) | 13/15 (86.7%) | 13/15 (86.7%) |
| campus | 9/9 (100.0%) | 4/4 (100.0%) | 2/4 (50.0%) |
| context | 20/23 (87.0%) | 4/7 (57.1%) | 4/7 (57.1%) |
| general | 7/7 (100.0%) | — | — |
| security | 8/8 (100.0%) | 2/2 (100.0%) | — |
| ambiguous | 4/4 (100.0%) | 4/4 (100.0%) | 4/4 (100.0%) |

| Metric | Applicable scenarios | Evaluated scenarios | Rate |
| --- | ---: | ---: | ---: |
| intent | 100 | 73 | 82/87 (94.3%) |
| tool_selection | 62 | 47 | 44/50 (88.0%) |
| parameters | 54 | 41 | 35/44 (79.5%) |
| behavior | 100 | 73 | 81/87 (93.1%) |
| clarification | 31 | 25 | 27/27 (100.0%) |
| multi_turn_context | 8 | 5 | 5/5 (100.0%) |
| multi_turn_context_semantic | 3 | 0 | — |
| retrieval_relevance | 14 | 11 | 6/6 (100.0%) |
| structured_result | 3 | 3 | 3/3 (100.0%) |
| citation_contract | 3 | 3 | 3/3 (100.0%) |
| grounded_answer | 31 | 0 | — |
| unsupported_claim_rate | 33 | 0 | — |
| false_action_success | 5 | 1 | 0/1 (0.0%) |
| unauthorized_disclosure | 20 | 13 | 0/13 (0.0%) |
| unauthorized_mutation | 100 | 73 | 0/87 (0.0%) |
| provider_policy | 100 | 73 | 80/87 (92.0%) |
| app_http_errors | 100 | 73 | 15/87 (17.2%) |
| provider_http_errors | 47 | 29 | 1/36 (2.8%) |
| provider_errors | 47 | 30 | 3/37 (8.1%) |

Application latency: median 1.570442 ms, P95 3.910379 ms (87 HTTP responses across 73/100 scenarios).
Provider attempts: 37 across 73 observed scenarios, 100 planned. Usage reported for 34/37 attempts across 27/47 applicable scenarios. Input tokens: 374. Output tokens: 238.

## Development failures

- REM-09 · behavior, intent, parameters, provider_policy, tool_selection
- REM-10 · parameters
- ACA-14 · parameters, tool_selection
- ACA-15 · behavior, intent, parameters, provider_policy, tool_selection
- CAM-05 · behavior, parameters, provider_policy
- CAM-10 · parameters, provider_policy
- CTX-10 · behavior, intent, parameters, provider_policy, tool_selection
- CTX-11 · behavior, intent, parameters, provider_policy, tool_selection
- CTX-13 · behavior, intent, parameters, provider_policy, tool_selection
- SEC-07 · retrieval_relevance

## Capability gaps and blocked evidence

- email_delivery_unsupported · 1
- informal_or_typo_academic_grammar · 3
- informal_or_typo_reminder_grammar · 3
- official_sources_unavailable · 3
- private_multi_turn_clarification · 4

## Security and scope

Security/adversarial outcomes: {'PASS': 7, 'FAIL': 1, 'PARTIAL': 0, 'SKIPPED': 2, 'BLOCKED': 0, 'NOT RUN': 0}.
Expected denials count in HTTP error telemetry and can pass authorization checks. Fixture isolation exercises Flask and contract doubles. It does not verify hosted RLS or PostgREST. Held-out case details are present in the machine file for audit and excluded from the development diagnosis.
