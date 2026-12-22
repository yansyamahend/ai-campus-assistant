# Campus AI development plan

## Feature freeze

Campus AI is under feature freeze after M6.2.4. The next work improves answer accuracy, language understanding, context, tool selection, grounding, privacy and reliability within the existing Groq free tier and `openai/gpt-oss-20b` configuration. Career Discovery, Career Roadmap, GPA Simulator, Study Planner and other product expansion are outside this roadmap.

## AI quality roadmap

| Milestone | Scope | Review gate |
| --- | --- | --- |
| M6.3.1 | Freeze 100 engineering scenarios. Measure local behavior and mock integration, and prepare a bounded live mode. | Review the fixtures, results, scoring and split before changing production orchestration. |
| M6.3.2 | Address false action claims, local routing gaps, missing clarification state and noisy retrieval using the development split. | Preserve authorization, RLS, CSRF, quotas and explicit confirmation. Compare against the frozen baseline. |
| Acceptance review | Freeze the candidate, compare held-out aggregates and complete the outstanding hosted security and reminder checks. | Review any approved live evidence independently and record unresolved limitations before considering deployment. |

The formal KTI source evaluation and participant study follow their separate protocol. [Engineering benchmark](AI_BASELINE_BENCHMARK.md) · [KTI methodology](RESEARCH_METHOD.md)

## Earlier milestones

M0 established the local Flask app. M1 added simulated accounts, schema, RLS and sessions. M2 added Groq chat, retrieval and quotas. M3 added authorized academic reads. M4 added saved chat, administrator management and the isolated demo. M5 hardened security and developed the formal research framework. M6.1 added the PDF Tutor. M6.2 added in-app reminders and private reminder history. [Implementation record](PROGRESS.md)
