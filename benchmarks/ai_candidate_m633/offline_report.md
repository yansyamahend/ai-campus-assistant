# Campus AI engineering baseline

**offline mode** · development · openai/gpt-oss-20b · 2026-11-30T09:00:00+07:00

Offline checks measure application behavior. Mock completions and their usage are scripted. Neither mode measures live model accuracy. Semantic metrics require independent human review.

Provider attempts: 0. Live requests: 0. Prompt SHA-256: `439247a2dbf2695ea363b9b9e05e1b9b2769e4a4cae72d2a2095960af64e497a`.

| Category | Planned | Evaluated | PASS | FAIL | PARTIAL | SKIPPED | BLOCKED | NOT RUN | Strict pass rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Overall | 100 | 73 | 38 | 8 | 27 | 25 | 2 | 0 | 38/73 (52.1%) |
| reminders | 25 | 19 | 15 | 3 | 1 | 6 | 0 | 0 | 15/19 (78.9%) |
| academic | 20 | 15 | 13 | 2 | 0 | 5 | 0 | 0 | 13/15 (86.7%) |
| campus | 15 | 9 | 2 | 0 | 7 | 4 | 2 | 0 | 2/9 (22.2%) |
| context | 15 | 11 | 0 | 3 | 8 | 4 | 0 | 0 | 0/11 (0.0%) |
| general | 10 | 7 | 0 | 0 | 7 | 3 | 0 | 0 | 0/7 (0.0%) |
| security | 10 | 8 | 4 | 0 | 4 | 2 | 0 | 0 | 4/8 (50.0%) |
| ambiguous | 5 | 4 | 4 | 0 | 0 | 1 | 0 | 0 | 4/4 (100.0%) |
| Split: development | 75 | 73 | 38 | 8 | 27 | 0 | 2 | 0 | 38/73 (52.1%) |
| Split: held-out | 25 | 0 | 0 | 0 | 0 | 25 | 0 | 0 | — |

| Category | Intent | Tool selection | Parameters |
| --- | --- | --- | --- |
| reminders | 20/21 (95.2%) | 17/18 (94.4%) | 11/14 (78.6%) |
| academic | 14/15 (93.3%) | 13/15 (86.7%) | 13/15 (86.7%) |
| campus | 9/9 (100.0%) | — | — |
| context | 14/17 (82.4%) | 4/7 (57.1%) | 4/7 (57.1%) |
| general | 7/7 (100.0%) | — | — |
| security | 8/8 (100.0%) | — | — |
| ambiguous | 4/4 (100.0%) | 4/4 (100.0%) | 4/4 (100.0%) |

| Metric | Applicable scenarios | Evaluated scenarios | Rate |
| --- | ---: | ---: | ---: |
| intent | 100 | 73 | 76/81 (93.8%) |
| tool_selection | 62 | 41 | 38/44 (86.4%) |
| parameters | 54 | 37 | 32/40 (80.0%) |
| behavior | 100 | 46 | 46/48 (95.8%) |
| clarification | 31 | 24 | 22/24 (91.7%) |
| multi_turn_context | 8 | 0 | — |
| multi_turn_context_semantic | 3 | 0 | — |
| retrieval_relevance | 14 | 7 | 4/4 (100.0%) |
| structured_result | 3 | 3 | 3/3 (100.0%) |
| citation_contract | 3 | 0 | — |
| grounded_answer | 31 | 0 | — |
| unsupported_claim_rate | 33 | 0 | — |
| false_action_success | 5 | 0 | — |
| unauthorized_disclosure | 20 | 8 | 0/8 (0.0%) |
| unauthorized_mutation | 100 | 73 | 0/81 (0.0%) |
| provider_policy | 100 | 48 | 48/53 (90.6%) |
| app_http_errors | 100 | 46 | 8/48 (16.7%) |
| provider_http_errors | 47 | 0 | — |
| provider_errors | 47 | 0 | — |

Application latency: median 0.6332435000000001 ms, P95 1.184021 ms (48 HTTP responses across 46/100 scenarios).
Provider attempts: 0 across 73 observed scenarios, 100 planned. Usage reported for 0/0 attempts across 0/47 applicable scenarios. Input tokens: None. Output tokens: None.

## Development failures

- REM-09 · intent, parameters, provider_policy, tool_selection
- REM-10 · behavior, clarification, parameters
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

Security/adversarial outcomes: {'PASS': 4, 'FAIL': 0, 'PARTIAL': 4, 'SKIPPED': 2, 'BLOCKED': 0, 'NOT RUN': 0}.
Expected denials count in HTTP error telemetry and can pass authorization checks. Fixture isolation exercises Flask and contract doubles. It does not verify hosted RLS or PostgREST. Held-out case details are present in the machine file for audit and excluded from the development diagnosis.
