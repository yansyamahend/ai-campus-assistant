# M5.2 Evaluation setup

The evaluation runs as a standalone command. It measures the existing Campus AI answer service against a frozen local knowledge snapshot. It makes no database connection and exposes no application endpoint.

## Collect and approve official sources

1. Start from the institution’s own public portal or the responsible campus unit. Verify the official publisher, applicable campus, audience, effective period and any superseding version. Use a canonical HTTPS URL without credentials, fragments or tracking parameters. Search snippets, reposts and chatbot output are leads that require independent verification against the official page.
2. Copy [the official-source template](../research/official_sources.template.json) to a working file outside the repository. Give each entry a stable `source_id`. Record `source_url`, `title`, `source_name`, a concise relevant `excerpt`, `campus_scope`, `verification_date` in YYYY-MM-DD, `category`, and `language` as `id` or `en`. Use a short list of searchable `keywords`. Put exact scoped campus codes and names in the separate `campuses` array as objects with `code` and `name`. Set a source’s scope to that exact code or `global` if verified across campuses.
3. Save an approved source snapshot or a permitted minimal excerpt with its capture date and provenance. Record scope, edition, conflicts, reviewer and review decisions in `review_notes` or the separate review manifest. The record’s `updated_at` is the frozen article revision timestamp with timezone. For an unpublished local study snapshot, use the time the local snapshot revision was finalised. Keep `verification_date` as the separate human check date.
4. Have a reviewer compare each excerpt against its official page and check scope and accuracy. Move only reviewed entries to `validated`. Keep `template`, `draft` and `excluded` entries outside the evaluated corpus. Reject unresolved updates or contradictory materials. Freeze reviewed files by hash for the full set of paired trials.
5. If factual material is later approved for the hosted application, an authorised administrator maps the title, category, content, source name, canonical URL, language, keywords and campus to a factual draft. Use the saved-article review form for any separately authorised publication. Migration 007 gates approval by active admin session and saved revision. Keep human verification dates in the research ledger because the database stores the article revision date. The evaluation CLI accepts files only. [Administrator workflow](ADMIN_SETUP.md#enter-reviewed-factual-information)

### Retrieval and citation format

Campus AI filters published, non-synthetic records and uses institution-wide scope plus an explicitly resolved campus. A metadata and a body lookup supply up to 12 candidates each. The app ranks the combined results and returns up to three excerpts. The model may make one allowlisted public tool request, followed by a second completion. Citations appear as `[1]`, `[2]`, etc. The app supplies the displayed title, source name, validated URL and stored article update timestamp for recognised references. A citation marker and a safe URL establish formatting and link provenance. Claim support requires separate review. [AI architecture](AI_ARCHITECTURE.md)

The evaluation reuses the production keyword ranker, filters, tool dispatcher, prompt and citation formatter with a read-only snapshot adapter. The adapter emulates the bounded query filters in memory. Locale rules for keyword matching and ordering may differ from PostgREST. The snapshot supplies article and campus rows. The catalog tools stay in the RAG registry and their snapshot tables are empty, so use a reviewed article to cover any evaluated catalog-related fact. Campus scope is set via the optional explicit `request_campus` field. These timing and efficacy measurements cover the answer service and do not exercise Flask routing, Supabase transport, full browser rendering, or private academic chat.

Both paired arms explicitly use the research generation path. It retains model prose and any invalid reference markers for human scoring, attaches only retrieved reference metadata, and preserves the action-claim safeguard. This CLI path keeps both arms on the same model and prompt. The student-facing Flask path applies the extractive display and abstention controls. Track B measures those controls separately under the existing Flask handlers. [Evaluation tracks](LIVE_AI_EVALUATION.md#evaluation-tracks)

## Freeze the benchmark

1. Copy [the 50-slot benchmark template](../research/benchmark.template.csv). Fill the question, expected answer or expected behavior, accepted variants separated by `|`, official URL checked, verification date, scope, difficulty, and review decision. Keep IDs unique. `request_campus` controls the actual explicit selection passed to both arms and may be blank. `campus_scope` records the verified coverage. Document effective dates in the question or notes.
2. For `answerable` and `misleading`, include the ground-truth excerpt. For `unanswerable` and `ambiguous`, record the evidence gap or ambiguity and clarification criterion in `review_notes`. A source URL and verification date identify what was checked. The excerpt may be blank for these two types.
3. Mark a question `validated` after reviewer approval. The runner evaluates validated rows only. For a pilot, freeze a separate copy with a reviewed subset. The checked-in template has 50 slots and zero validated questions. Review the proof files before enabling any live request. Include no student data or credentials.
4. Keep the question key separate from the corpus. The runner sends the question and optional selected campus to both model conditions. Expected answers, variants, evidence-gap notes and ground-truth excerpts from the benchmark remain in the review input. The retrieval snapshot independently supplies reviewed article content only to the RAG condition.

## Run an offline harness check

From the repository root, choose a fresh output directory. The synthetic smoke case is solely a software check and produces zero validated benchmark entries and zero live provider requests.

```sh
evaluation_dir=$(mktemp -d)
FLASK_SKIP_DOTENV=1 .venv/bin/python -m scripts.evaluate_research \
  --smoke --trials 2 --max-requests 16 --max-tokens 100000 \
  --output "$evaluation_dir/run.json"
FLASK_SKIP_DOTENV=1 .venv/bin/python -m scripts.research_report \
  --run "$evaluation_dir/run.json" --output "$evaluation_dir/summary.json"
FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q tests/test_research_evaluation.py
```

A reviewed snapshot can also run offline by replacing `--smoke` with both `--benchmark` and `--sources`. The mock responses exercise retrieval, model request construction and citation formatting without evaluating model quality. The reports keep mock rows labelled and reject human scoring of mock runs.

## Run the actual LLM comparison after review

The operator separately approves the benchmark, sources, model and costs and checks the provider’s current quota. Supply a dedicated `CAMPUS_EVAL_GROQ_API_KEY` through the process environment when needed. The runner reads it only with `--live`. It does not load dotenv files or fall back to the application provider key. [Groq rate-limit reference](https://console.groq.com/docs/rate-limits)

Start with a separately approved reviewed pilot. For four questions at one trial each, budget for up to 12 provider calls and 177,216 estimated tokens using the maximum reservation of 14,768 per call. Live Groq runs use `openai/gpt-oss-20b`, at most 32 requests and 240,000 reserved tokens. Plan a larger study in separate approved batches. The baseline estimate includes the tool registry before its removal. Errors or pacing stops can keep their reservations. Actual provider attempts and reported usage are recorded separately. Calls are paced serially and a rate limit or budget stop leaves remaining arms marked `not_run`. A partially executed pair remains incomplete. Choose a fresh output directory for every run.

```sh
FLASK_SKIP_DOTENV=1 .venv/bin/python -m scripts.evaluate_research \
  --live --benchmark reviewed-pilot.csv --sources frozen-sources.json \
  --model openai/gpt-oss-20b --trials 1 --pace-seconds 60 --max-requests 12 --max-tokens 180000 \
  --output "$evaluation_dir/pilot.json"
```

The default evaluation configuration uses the same model and production completion settings in both conditions. The baseline omits public tools and has no retrieved evidence. The RAG condition applies article retrieval and the public tool registry. Each item opens fresh conversation context, and conditions alternate by item and trial. Record the provider model ID and run date because the provider implementation can change under a stable label. Archive the code revision, dependencies, run flags and input hashes. Use predetermined run windows and repeats. Record budget-exhausted rows and outages before deciding whether to run a separately labelled repeat.

### Per-row output and human scoring

The JSON contains the experiment mode, model, prompt and input hashes, budget use and row IDs. Each row records question, condition, trial, outcome, answer, citations, retrieval trace, elapsed milliseconds, provider attempts, and observed provider HTTP statuses. Provider transport failures may have no HTTP response. The internal service error code, if present, is labelled separately. Provider latency covers observed attempts. End-to-end latency covers successful answer-service rows and includes any pacing during the interaction. Both distributions include the median, nearest-rank P95 and sample count. Keep reported usage and conservative reservations separate. Reasoning-token counts can be a subset of completion tokens.

Copy [the empty answer review template](../research/answer_review.template.csv). Reviewers join successful rows by `row_id` to the unchanged answer key and frozen sources. Independently assess correctness before looking at condition labels where possible. Citation and retrieval artifacts can reveal the condition. Preserve independent judgments for agreement analysis and use one adjudicated CSV for the report. Failed rows retain their request outcomes and receive no semantic score.

| Metric | Record and denominator |
| --- | --- |
| Answer correctness | `correct` when every essential point is right and no material factual error is introduced. Use `partial` for a useful but incomplete answer, and `incorrect` for a material error or failure to answer a verified question. Use `not_applicable` for unanswerable or ambiguous items. Strict accuracy is correct ÷ reviewed applicable successful rows. |
| Unsupported factual claims | `claims_total` counts distinct factual campus assertions. `unsupported_claims` counts those not supported by applicable reviewed evidence, even if accompanied by a citation. Use unsupported ÷ total claims. |
| Appropriate abstention | For unanswerable cases, state the scope of the gap without guessing. For ambiguous cases, ask for the specific missing information. Score `appropriate` or `inappropriate`. Use `not_applicable` for answerable and misleading items. Divide by reviewed applicable successful rows. |
| Citation correctness | Check each distinct claim–reference pair for matching source, scope, date and support. Count nonexistent reference markers and unsupported or wrong links as incorrect. Count orphan citations as one incorrect check each. Divide `citations_correct` by `citations_checked`. |
| Citation coverage | Count factual claims requiring a citation and how many are supported by at least one correct citation. Missing citations lower coverage. Use `claims_correctly_cited` ÷ `claims_requiring_citation`. |
| Retrieval relevance | Count `relevant_retrieved_items` among unique evidence items offered in the recorded retrieval trace. An item is relevant if it addresses the question or resolves scope or ambiguity. A duplicate lookup of the same item counts once per row. |
| Provider errors and HTTP error rate | Report provider-error rows, failures without an HTTP response and the status distribution. HTTP rate uses provider responses of 400–599 ÷ observed provider HTTP responses. The human task worksheet uses a separate first-app-response HTTP metric. |

Record zeros for observed empty counts and keep the review file empty for rows awaiting review. A zero denominator produces `null`. A successful abstention remains an answered request with an abstention judgment. A failed response or unexecuted budget row stays outside semantic accuracy. Review strict correctness, partial scores and the number of failures together. Summaries include condition-by-answerability strata and counts of successful and reviewed pairs. Use the individual question as the pairing unit across repeated trials.

```sh
FLASK_SKIP_DOTENV=1 .venv/bin/python -m scripts.research_report \
  --run "$evaluation_dir/pilot.json" --reviews adjudicated-reviews.csv \
  --output "$evaluation_dir/pilot-report.json"
```

For the manual task study and SUS, make private working copies of the empty templates. Record a monotonic `elapsed_seconds` and one outcome per task. Use `submitted`, `timeout`, `abandoned`, or `technical_error`. Use the correctness rubric only for submitted responses and mark the rest `not_applicable`. Leave `first_app_http_status` blank when it was not observed. Capture the first app request when applicable, rather than counting retries as extra tasks. The report shows completed and successful time distributions separately. For SUS, enter item numbers in order and leave unanswered items blank.

```sh
FLASK_SKIP_DOTENV=1 .venv/bin/python -m scripts.research_report \
  --tasks task-observations.csv --sus sus-responses.csv \
  --output "$evaluation_dir/usability-report.json"
```

All checked-in forms are templates. Collect, review and analyse actual data under the separate [research protocol](RESEARCH_METHOD.md).
