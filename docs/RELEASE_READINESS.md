# Campus AI release readiness

**Hold public deployment.** On 11 December 2026 the operator conditionally accepted M6.4 local application security and reliability. The independent WSL build had pypdf 7.3.1, a working parser, clean pip check and 1,059 passing tests in 26.57s with no skips. All 10 reliability and six reminder/private-history checks passed on PostgreSQL 18.6 and both cleanup checks passed. The older sandbox results below remain evidence for that specific environment. Production image, hosted and human acceptance remain outstanding. [M6.5 browser review](BROWSER_ACCEPTANCE.md)

M6.5.1 implementation is conditionally accepted. Independent WSL verification reported 1,073 passes in 28.63 seconds with zero skips, 337 archive files, Python AST 86/86 and JavaScript syntax 6/6. The archive review found two new files, ten modified files and zero deletions against M6.5. It verified unchanged AI engine, migrations, dependencies and historical benchmarks. Browser scoring, the full browser matrix and PDF semantic quality remain open. [Browser acceptance](BROWSER_ACCEPTANCE.md)

M7.1 prepared the Render Blueprint, production inventory, Gunicorn configuration and an ingress-aware WSGI entry point. The local suite passed 1,090 tests in 27.60 seconds. The Blueprint parsed and the production factory passed local liveness, HTTPS and supported parser checks. A clean install of the production pins and a Gunicorn process launch remain NOT RUN because the package index was unavailable locally. [Deployment guide and operator commands](DEPLOYMENT.md)

## Release gates

| Gate | Status | Evidence and criterion for closure |
| --- | --- | --- |
| Local application security | PASS | Within the offline suite, synthetic actors, denied operations, CSRF, expiry, safe rendering, provider failures and private-history assertions passed. Patched-parser compatibility has its own dependency gate. |
| Local PostgreSQL controls | PASS | Independent PostgreSQL 18.6 multi-connection harnesses passed 10/10 and 6/6 with cleanup. Hosted checks have a separate gate. |
| AI privacy and action reliability | PASS | Within the measured development checks, no detected unauthorized disclosure or mutation. Local tests cover denied export, consent revocation, malformed proposals, reminder confirmation and replay. Human semantic quality remains open. |
| Production configuration | PARTIAL | Local production factory tests cover fail-closed startup, trusted hosts, HTTPS, cookie flags and client address handling. Actual Gunicorn startup, Render's ingress contract, deployment configuration and concurrency under the target memory budget remain open. |
| Hosted Supabase verification | PARTIAL | Historical development ACL inventory through 009 and scoped live controls exist. Expanded grants, target configuration and outstanding behavioral checks need separate operator evidence. |
| Dependency readiness | PARTIAL | Operator verified pypdf 7.3.1 locally. M7.1 pins Python 3.14.10 and production dependencies. Clean installation of the full pin set, wheel inventory and advisory review of bundled native libraries remain open. |
| Reviewed institutional knowledge | NOT RUN | The formal benchmark has 50 slots and zero validated questions. Positive live attribution requires an approved official source, a matching factual answer and human verification. |
| UI acceptance | PARTIAL | M6.5 operator observed both themes at 307 × 845 px and a rendered quiz. M6.5.1 offline checks exercise the selector, prose-only tutor, citation boundaries and error paths. Manual theme switching, full viewport and role journeys, and browser quiz scoring remain NOT RUN. [Checklist](BROWSER_ACCEPTANCE.md) |
| Candidate lock and held-out evaluation | NOT RUN | Freeze the reviewed build after the open gates and independent human review. Reserved questions were outside the execution scope. |

## What the source and tests establish

* **Session and role boundary.** The browser holds an opaque session identifier. The restricted session store keeps a hash and encrypted upstream tokens. Login rotates the session. Protected requests verify identity, expiry, active profile and role. Revocation and infrastructure failures deny access. Logout clears local credentials and reports when server revocation cannot be confirmed. Upstream tokens and a copied complete set of signed demo cookies have their own expiry. Production cookie names use the host prefix, Secure, HttpOnly and SameSite=Lax. The CSRF double-submit token is signed, expires and binds to the browser session. The PDF route checks its header before parsing multipart data. See `app/authorization.py`, `auth_service.py`, `session_service.py` and `visitor_session.py`.
* **Data ownership.** Student operations use the verified user-scoped client plus RLS. Administrators manage allowed synthetic academic resources but cannot load student conversations or personal reminders. Guests lack private operations. Demo reads use local fictional records. `public_knowledge()` stores campus/search results in the current request environment. A fresh request obtains its own client. The three restricted database connections require verified TLS and exact session/current roles. The schema declares owner policies, restricted function grants and fixed search paths. ACL flags alone cannot demonstrate row isolation.
* **Private text and action execution.** The semantic proposal has a bounded schema. Backend checks role, consent and textual evidence for arguments. Private history and prior academic results are excluded from public generation. The opt-in interpretation path exports only eligible current input. Ambiguous or unfamiliar free text can defeat intent or sensitivity heuristics. The model cannot commit reminders. The preview and explicit confirmation are session-bound and expiring. The database receipt handles replay. Historical previews are read-only and do not attest to confirmation.
* **Public facts, HTML and inputs.** Candidate retrieval is distinct from evidence applicability. Publication, synthetic exclusion, campus/period and citation checks restrict display. Retrieved text remains untrusted. Lexical checks can miss indirect instructions or reject a relevant source. Language inference and factual correctness need human review. Routes use field allowlists, bounded inputs, validated IDs and parameterized database calls. Normal navigation uses fixed application endpoints. Templates escape text. Browser renderers build DOM nodes with literal text and validate public source links. The CSP restricts scripts, connections, frames and forms. Source URLs are for navigation and do not authorize fetching arbitrary content on the server.
* **PDF handling.** One consented request, at most 5,000,000 bytes and 20 pages. The filename never selects a filesystem path. Linux subprocess limits include 256 MiB address space, 3 CPU seconds, 6 seconds elapsed time and 2 concurrent parser slots per app process. Bounded temporary output closes on all exit paths. Excerpts are sent to the fixed provider after quota reservation, with no private tools. Errors use bounded reason codes. The process runs as the app OS user. Text extraction cannot reliably reconstruct diagrams or equations, and quiz semantic correctness remains imperfect.
* **Load and failures.** Chat quota applies before a completion, with separate persistent provider request/token reservations. Guest and demo share limits. Failure can consume a reservation. The chat turn budget is three calls and 37,536 reserved tokens. Groq has an eight-second timeout, a three-second connect timeout and zero SDK retries. The history writer protects paired inserts with a transaction, owner check, UUID and lock. Per-student conversation and reminder capacity also apply at the database. Connect, statement, lock and idle-transaction deadlines are 5, 5, 3 and 45 seconds respectively. Holding a transaction during provider work consumes a connection. Confirm aggregate WSGI and pool capacity under the intended worker count.
* **Configuration and logging.** Production is the default. The app rejects enabled Flask debug settings and gates protected traffic on its HTTPS and trusted-host configuration. Peer-based quotas depend on correct ingress behavior. Review which proxy can set the WSGI scheme and peer address. The SDK logging configuration and fixed diagnostics limit exposure inside the app. Reverse proxy, platform, SDK overrides and crash logging need independent inspection. The checkout excludes dotenv files via ignore rules. Archive directory listings contained no file named exactly `.env` in the 37 review ZIPs examined. Git metadata was unavailable here, so tracked-file status and repository history require an operator check. Archive name inspection does not scan content for secrets.

## Dependency review

The following inventory captures the original M6.4 sandbox. The operator subsequently verified the patched local environment described above.

| Direct dependency | Requirement | Installed for this review |
| --- | --- | --- |
| Flask | >=3.1,<4 | 3.1.3 |
| pytest | >=8,<10 | 9.0.2, system package |
| supabase | ==2.34.1 | 2.34.1 |
| python-dotenv | ==1.2.4 | 1.2.4 |
| httpx | >=0.27,<0.29 | 0.28.1 |
| cryptography | >=46,<48 | 46.0.5, Ubuntu 46.0.5-1ubuntu2.2 |
| psycopg with binary distribution | >=3.3,<4 | 3.3.9 for both |
| groq | ==1.7.0 | 1.7.0 |
| pypdf | >=7.3.1,<8 | 7.2.0 |

The December 8 maintainer CMap advisory affects the font-decoding path in PDF text extraction. The first patched release supports Python >=3.10 and lists Python 3.14, the interpreter used here. The existing synthetic tests exercise parser behavior under worker limits. Some use a test-only version substitute for older offline workstations. A separate installed-parser test and an unmocked setup assertion distinguish actual wheel compatibility. The isolated package resolver could not supply a patched wheel here. [Maintainer advisory](https://github.com/py-pdf/pypdf/security/advisories/GHSA-q6rc-4jr6-xr5p) · [7.3.1 distribution metadata](https://pypi.org/project/pypdf/7.3.1/)

PyPI's version-specific metadata returned an empty vulnerabilities list for the observed Flask, HTTPX, psycopg, Supabase, python-dotenv and Groq releases. This check covers those distributions only. Transitive and bundled native libraries still require review on the target. This interpreter uses Werkzeug 3.1.9, Jinja2 3.1.6, PyJWT 2.15.1 and h11 0.16.0. The Ubuntu cryptography changelog records backports for CVE-2026-34073 and CVE-2026-39892. Reassess the actual wheel or distro build used in production. The app uses Fernet on bytes. Upstream version alone cannot establish the status of distro backports. [PyPI JSON metadata](https://docs.pypi.org/api/json/) · [PyCA security advisories](https://github.com/pyca/cryptography/security/advisories)

**Medium, local test tooling only.** Upstream pytest 9.0.2 is in the affected range of CVE-2025-71176 concerning predictable temporary directories on shared Unix hosts. The Ubuntu package's patch status for that issue was not established. Use a private test temp directory and review a patched test runner for the release build. Flask does not run pytest on requests. Dependency consistency via pip check cannot attest to security patches or project-manifest compliance. [Ubuntu advisory](https://ubuntu.com/security/CVE-2025-71176)

## Reproducible local checks

Run from the checkout under Linux/WSL with Node, the project virtual environment and a normal non-root account. The database harnesses require PostgreSQL binaries under `/usr/lib/postgresql/18/bin`, writable temporary storage, private Unix-socket binding and independent connections. They create and remove their own clusters. Leave existing databases and counters untouched.

```sh
export FLASK_SKIP_DOTENV=1 PYTHON_DOTENV_DISABLED=1
umask 077
out=$(mktemp -d)
export TMPDIR="$out"
.venv/bin/python -m pytest -q -rs
.venv/bin/python -m compileall -q app scripts tests
for f in app/static/*.js; do node --check "$f" || exit 1; done
.venv/bin/python -m flask --app app:create_app routes
.venv/bin/python -m pip check
.venv/bin/python -m scripts.postgres_reliability
.venv/bin/python -m scripts.postgres_reminders --with-history
.venv/bin/python -m scripts.postgres_reminders --single-user --with-history
```

For patched-library acceptance, in an isolated candidate environment stage the approved wheel from the verified PyPI release in a local wheel directory. Set `WHEELHOUSE` to that directory. Verify its digest against the published wheel metadata before installing. Then run the unmocked preflight, fixture tests and full suite on that build.

```sh
.venv/bin/python -m pip install --no-index --no-deps --find-links "$WHEELHOUSE" 'pypdf==7.3.1'
.venv/bin/python -c 'from app.tutor_pdf import parser_available; assert parser_available(), "Unsupported installed PDF parser"'
.venv/bin/python -m pytest -q tests/test_pdf_tutor.py::test_installed_parser_extracts_synthetic_pdf
.venv/bin/python -m pytest -q -rs
```

### Frozen development comparison

All 11 reports reproduced the M6.3.7 per-case verdicts. Counts below retain the unmeasured cases. Comparisons use the frozen reference reports, with timings excluded. No provider call was made in either replay mode. [Archived M6.3.7 reports](../benchmarks/ai_candidate_m637/)

| Workload | Offline | Mock |
| --- | --- | --- |
| Track B development | 12/19 measured and passed | 19/19 |
| Stabilization | 4/11 measured and passed | 11/11 |
| Optimization | 0/7 measured | 7/7 |
| Semantic development | 4/38 measured and passed | 38/38 |
| Original development, 75 selected | 39 PASS, 23 PARTIAL, 11 FAIL, 2 BLOCKED | 41 PASS, 21 PARTIAL, 11 FAIL, 2 BLOCKED |
| Retrieval replay | 18/18 retrieval, 18/18 responses, 18/18 citation identities. All 11 applicable ranked cases hit at 3. | One shared synthetic replay |

The original report marks 25 out-of-split slots SKIPPED. Previously failing verdicts, including SEC-06 and SEC-07, remain in the historical rubric. The engineering fixtures do not supply a human measure of semantic correctness or the formal KTI result.

```sh
.venv/bin/python -m scripts.ai_retrieval_eval --data benchmarks/ai_candidate_m635/development.json --output "$out/retrieval.json"
for mode in offline mock; do
  .venv/bin/python -m scripts.ai_benchmark_v2 --mode "$mode" --split development --output "$out/original-$mode.json" --report "$out/original-$mode.md"
  .venv/bin/python -m scripts.ai_semantic_eval --mode "$mode" --split development --output "$out/semantic-$mode.json"
  for stage in development stabilization optimization; do
    case "$stage" in development) calls=32; tokens=240000 ;; *) calls=8; tokens=55000 ;; esac
    .venv/bin/python -m scripts.ai_live_evaluation --mode "$mode" --stage "$stage" --max-requests "$calls" --max-tokens "$tokens" --output "$out/$stage-$mode.json"
  done
done
```

### Outstanding operator evidence

1. Record the candidate revision, immutable artifact digest, Python/WSGI versions and resolved dependency inventory. In a checkout with Git history, run `git ls-files -- .env` (expect empty) and `git check-ignore --no-index .env` (expect the filename). Review tracked files, build context and history for secret exclusion. Inspect TLS termination, proxy trust, peer-based throttling, host allowlist, cookie flags, production error logging and upstream signup/revocation settings. Exercise startup using the production WSGI server.
2. Following separate target authorization, run the read-only inventory on an operator-configured development service with `psql -X -v ON_ERROR_STOP=1 'service=campus_review' -f scripts/security_acl.sql`. Check each role, exact function signature, owner, search path, grants and membership, including MAINTAIN, plus RLS/policy and exposed-schema configuration. The prior inventory recorded 8 session, 2 quota and 3 history functions, zero reported direct runtime table grants and 26 RLS-enabled relations. Keep credentials outside command arguments and reports.
3. Repeat hosted WEB-07 with an isolated throttle window and API-05 with an explicitly approved disposable account. Confirm owner and foreign-student outcomes on reminders/history, administrator denial, restart, one-write confirmation, expiry and replay. Preserve the existing counters and histories. Record fixture selectors and cleanup after separately authorized writes. [Security procedures](SECURITY_TESTING.md#isolated-throttle-deactivation-and-concurrency-procedures)
4. Verify demo exit and stale-tab behavior, guest/demo quota continuity, mixed saved-turn reload and historical preview immutability. Exercise the patched PDF upload, consent and browser quiz score using harmless documents. Validate a reviewed campus source and citation against its official content. Obtain independent human review before candidate lock. Archive only sanitized outcomes, versions and timestamps.
