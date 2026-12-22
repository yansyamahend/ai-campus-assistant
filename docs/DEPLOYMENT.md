# M7.1 deployment preparation

Campus AI is an independent research prototype. Use the existing synthetic student records and restricted roles in the approved Supabase project. This configuration targets a single Render Free Linux web service in Singapore and keeps the existing Groq model. Operator approval and the release gates are required before public use. [Release readiness](RELEASE_READINESS.md)

## Hosting and commands

Render Free provides 512 MB RAM, a single instance and 750 included instance-hours per workspace each calendar month. After 15 idle minutes the service can sleep and take about a minute to wake. Local storage is ephemeral. Outbound traffic and build minutes are metered, and high service-initiated traffic can also trigger suspension. Check workspace allowances and billing settings before accepting traffic. Free service rollbacks are limited to the two most recent previous deploys. [Render Free service limits](https://render.com/docs/free) · [Render pricing](https://render.com/pricing)

Use the checked-in Blueprint or the same settings in the dashboard. Keep automatic deploys off. Select Linux CPython **3.14.10** from `.python-version` and remove any dashboard `PYTHON_VERSION` override. Render routes inbound traffic to `0.0.0.0:$PORT` and terminates HTTPS at its edge. The HTTP liveness path is `/health`. Add the exact service hostname and any approved custom hostname to the allowlist because Render uses its assigned hostname or a verified custom domain for probes. [Python version precedence](https://render.com/docs/python-version) · [Web service networking](https://render.com/docs/web-services) · [Health checks](https://render.com/docs/health-checks) · [Blueprint reference](https://render.com/docs/blueprint-spec)

```sh
# Build
python -m pip install --only-binary=:all: -r requirements-production.txt
python -m pip check

# Start
python -m gunicorn -c gunicorn.conf.py 'deployment:create_production_app()'
```

The production inventory pins packages separately from the development test environment. Gunicorn 27.0.1 is distributed as a universal Python wheel and requires Python 3.10 or later. The production cryptography wheel is pinned to 46.0.7, incorporating the buffer and X.509 fixes previously checked against the local distro build. Audit the exact resolved wheels, their bundled native libraries and the platform runtime before promotion. Capture `python -VV`, `python -m pip freeze`, `python -m pip check` and wheel hashes on the reviewed build. [Gunicorn package](https://pypi.org/project/gunicorn/27.0.1/) · [Cryptography changelog](https://cryptography.io/en/46.0.7/changelog/)

One sync worker, a 32-connection listen backlog, a 60-second worker timeout and a 25-second graceful shutdown bound the host footprint. Gunicorn request access logging is disabled. One worker permits one active PDF parse. A saved chat can hold a history transaction while taking a quota connection, so budget for two simultaneous restricted runtime database connections per serving instance, overlap during a rollout, and any separate operator or Data API activity. Keep the existing database and provider deadlines. Verify memory headroom, health check latency under slow requests and connection usage on the actual plan. The worker handles health and application requests serially. Linux PDF extraction needs a writable temporary directory and POSIX resource limits. `/health` checks process liveness only. Startup checks configuration and parser availability locally without querying external services. [Gunicorn settings](https://gunicorn.org/reference/settings/) · [PDF Tutor setup](PDF_TUTOR_SETUP.md)

## Environment inventory

| Names | Values and provisioning |
| --- | --- |
| `CAMPUS_ENV`, `FLASK_DEBUG`, `FLASK_SKIP_DOTENV`, `PYTHON_DOTENV_DISABLED` | production, debug off or unset, and both dotenv switches set to 1. Keep SDK debug logging disabled. |
| `PORT` | Provided by Render. Let the service bind the assigned port. |
| `CAMPUS_TRUSTED_HOSTS` | Comma-separated exact hostnames with no protocol, port, path or wildcard. |
| `CAMPUS_INGRESS_NETWORKS` | Comma-separated, platform-verified immediate ingress IPs or CIDRs. Confirm these for this service before entering them. |
| `FLASK_SECRET_KEY`, `SESSION_ENCRYPTION_KEY` | Stable signing secret of at least 32 characters and a separate Fernet key. Use managed runtime settings and retain continuity across restarts. |
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` | Approved project's HTTPS origin and publishable key. Keep the service-role/secret key out of this web service. |
| `SESSION_DATABASE_URL`, `AI_DATABASE_URL`, `CHAT_DATABASE_URL` | Separate PostgreSQL URLs for `campus_session_app`, `campus_ai_app` and `campus_chat_app`. Include host, port, database and role credentials. Use the approved direct or pooler endpoint. Runtime enforces `verify-full` and exact PostgreSQL identities. |
| `SESSION_DATABASE_SSLROOTCERT` | Absolute path to the dedicated CA file. Upload the verified database CA as the Render secret file `supabase-db-ca.pem`. The Blueprint references `/etc/secrets/supabase-db-ca.pem`. |
| `GROQ_API_KEY`, `GROQ_MODEL` | Runtime key. Leave the optional model unset to use the existing `openai/gpt-oss-20b` default. |
| `SESSION_TTL_SECONDS`, `AI_GUEST_SESSION_DAILY_LIMIT`, `AI_GUEST_IP_DAILY_LIMIT`, `AI_ACCOUNT_DAILY_LIMIT`, `AI_GLOBAL_DAILY_LIMIT`, `AI_PROVIDER_REQUESTS_DAILY_LIMIT`, `AI_PROVIDER_TOKENS_DAILY_LIMIT` | Leave unset to use existing policy, or preserve the operator's approved settings. |

[Render secret files](https://render.com/docs/configure-environment-variables#secret-files) · [Application defaults](../app/config.py)

## Verify ingress before opening the demo

The WSGI wrapper uses the actual socket peer to authorize a proxy and requires one exact `X-Forwarded-Proto: https` and a single valid `True-Client-IP`. It ignores forwarded host and IP chains. The existing authorization and quota code receives the normalized client IP through WSGI. Gunicorn's own scheme and WSGI forwarding overrides are disabled. The only probe exception is GET/HEAD `/health`, which still uses the application's host allowlist.

Render documents public HTTPS termination. Its published example reports `True-Client-IP` for a static-site rewrite, so the operator must verify both header overwrite behavior and stable immediate peer ranges for this native web service. Treat unknown ranges, arbitrary clients reaching Gunicorn, or spoofable scheme or client headers as release blockers. Ask Render support if the service's ingress contract is unclear. A deployment test must check public HTTP-to-HTTPS redirect, trusted and invalid hosts, and secure CSRF/session cookie attributes. For an approved synthetic smoke test, confirm with two controlled connections that the genuine client IP is used for throttling even when the client submits a forwarded address header. Record assertions and omit addresses, cookies and header values from shared logs. [Render TLS forwarding](https://render.com/docs/web-services#connecting-from-the-public-internet) · [Render example and header trust guidance](https://render.com/articles/how-to-proxy-analytics-through-your-own-domain#forwarding-the-headers-your-vendor-needs)

## Build context

Use a reviewed deployment branch or repository containing only the runtime export. From a real Git checkout, export the approved revision below. Inspect the listing and scan the tracked snapshot and history for secrets before sharing. Use runtime settings for keys and certificate files. Review ZIPs, diagnostics, benchmarks, research data, local virtual environments and database scripts are kept in the review checkout.

```sh
git ls-files -- .env '.env.*'
git check-ignore --no-index .env
git archive --format=tar --output=campus-render.tar HEAD \
  app .python-version requirements-production.txt render.yaml gunicorn.conf.py deployment.py
tar -tf campus-render.tar
sha256sum campus-render.tar
```

Only the empty `.env.example` may appear in the tracked dotenv listing. Use the reviewed artifact and verify the linked revision before authorizing any build.

## Local production startup smoke test

Use a fresh Linux virtual environment created with the pinned interpreter. An outbound package mirror or verified wheelhouse is required for installation. The values below are synthetic, and the Supabase and database names use the reserved `.example` suffix. Run under Bash from the repository root.

```bash
python3.14 -c 'import sys; assert sys.version_info[:3] == (3, 14, 10), sys.version'
python3.14 -m venv /tmp/campus-wsgi
campus_python=/tmp/campus-wsgi/bin/python
"$campus_python" -m pip install --only-binary=:all: -r requirements-production.txt
"$campus_python" -m pip check
export FLASK_SKIP_DOTENV=1 PYTHON_DOTENV_DISABLED=1 CAMPUS_ENV=production FLASK_DEBUG=0
export CAMPUS_TRUSTED_HOSTS=demo.example CAMPUS_INGRESS_NETWORKS=127.0.0.1/32
export FLASK_SECRET_KEY=synthetic-production-signing-key-for-tests
export SESSION_ENCRYPTION_KEY=$("$campus_python" -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')
export SESSION_DATABASE_SSLROOTCERT=$("$campus_python" -c 'import certifi; print(certifi.where())')
export SUPABASE_URL=https://supabase.example SUPABASE_PUBLISHABLE_KEY=fixture GROQ_API_KEY=fixture
export SESSION_DATABASE_URL=postgresql://campus_session_app:fixture@database.example:5432/postgres
export AI_DATABASE_URL=postgresql://campus_ai_app:fixture@database.example:5432/postgres
export CHAT_DATABASE_URL=postgresql://campus_chat_app:fixture@database.example:5432/postgres
unset GUNICORN_CMD_ARGS
"$campus_python" -m gunicorn -c gunicorn.conf.py --check-config 'deployment:create_production_app()'
"$campus_python" -m gunicorn -c gunicorn.conf.py --bind 127.0.0.1:8766 'deployment:create_production_app()'
```

From a second local terminal, expect health 200, bad host 400, direct HTTP login 403 and synthetic proxy login 200. Stop the loopback service when done.

```sh
curl -s -o /dev/null -w '%{http_code}\n' -H 'Host: demo.example' http://127.0.0.1:8766/health
curl -s -o /dev/null -w '%{http_code}\n' -H 'Host: wrong.example' http://127.0.0.1:8766/health
curl -s -o /dev/null -w '%{http_code}\n' -H 'Host: demo.example' http://127.0.0.1:8766/login
curl -s -o /dev/null -w '%{http_code}\n' -H 'Host: demo.example' \
  -H 'X-Forwarded-Proto: https' -H 'True-Client-IP: 192.0.2.10' http://127.0.0.1:8766/login
```

## Release sequence after separate approval

1. Run local WSGI startup on the pinned stack and record artifact and package versions. Complete ingress verification on the owned target before routing visitors.
2. Run the read-only target inventory with `psql -X -v ON_ERROR_STOP=1 'service=campus_review' -f scripts/security_acl.sql`. Review the 13 authorized function signatures, 26 RLS-enabled relations, expected owners and zero direct runtime table privileges against the intended migrations. Verify project signup policy, schema exposure and TLS from the target. [Hosted security procedures](SECURITY_TESTING.md)
3. Use separately authorized existing synthetic accounts for login/logout, public chat, guest/demo quota continuity, student isolation, administrator denial, saved history and one-write reminder confirmation. New or disposable remote writes require separate approval. Check manual theme persistence across routes and PDF consent, prose-only and formula abstentions, citation display and quiz scoring on harmless content. [Browser acceptance](BROWSER_ACCEPTANCE.md)
4. Prepare institutional knowledge using approved official sources. Verify scope, date, evidence and citation with a reviewer before any authorized publication. Lock the reviewed candidate artifact, dependency inventory, corpus and evaluation protocol. Have an independent operator run the held-out evaluation only under the agreed budget and approvals. [Source preparation](LIVE_AI_EVALUATION.md#official-knowledge-readiness) · [Candidate lock](LIVE_AI_EVALUATION.md#stage-4-candidate-lock-and-separately-approved-held-out-evaluation)
5. With explicit deployment approval, link the runtime export and enter settings in Render. Deploy the locked revision manually. Recheck liveness and the target smoke matrix before announcing the demo URL. Keep the previous known-good artifact and configuration record. If acceptance fails, suspend the demo or roll back through the Render dashboard to a verified compatible deployment. Recheck runtime settings, TLS and health afterward. Database state and counters persist across an application rollback. Coordinate keys separately and never restore a revoked credential. [Render rollbacks](https://render.com/docs/rollbacks)
