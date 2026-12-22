# M1.3 authentication setup

## Database changes after review

The user reports that the two core migrations and public campus seed are already applied to the development project. Apply only [the new session migration](../supabase/migrations/20261130000400_auth_sessions.sql) in SQL Editor using a database administrator that owns the core tables and can create database roles. Keep `campus_private` outside the exposed Data API schemas. The optional Web Push migration is independent and may stay unapplied. The student seed follows provisioning.

For a fresh development project, use this order: core schema, core access, public campus seed, M1.3 session migration, dedicated login credentials, synthetic account provisioning, then the student seed. See the [core setup guide](DATABASE_SETUP.md) for the original files.

The migration creates `campus_session_app` with `NOLOGIN` and no password. After it succeeds, connect administratively using `psql` and the project's host, database, TLS settings and administrator username. Let `psql` prompt for the administrative password or use an approved local credential store. Run these in the interactive `psql` session.

```sql
\password campus_session_app
alter role campus_session_app login;
```

Supply a new dedicated random password at the hidden prompt. `\password` is a `psql` command. Keep the password out of SQL Editor, SQL files, shell command arguments and history. Only the setup operator uses the administrative credential. The runtime verifies that both PostgreSQL session and effective identity are `campus_session_app`.

Use either the project's direct endpoint on port 5432 where reachable, or its exact **Session pooler** hostname and port 5432 from the Connect dialog. Use `campus_session_app` on the direct endpoint and `campus_session_app.<project-ref>` on the shared pooler. The application enforces libpq `verify-full` using the project CA certificate downloaded from the database settings. [Supabase connection formats](https://supabase.com/docs/guides/database/connecting-to-postgres) · [Supabase TLS configuration](https://supabase.com/docs/guides/platform/ssl-enforcement)

## Environment

Set the following locally using the existing ignored `.env`, or supply them through the hosting environment. Keep actual values private. The WSGI application reads environment variables. The Flask CLI can load `.env` via python-dotenv.

| Variable | Manual setting |
| --- | --- |
| `FLASK_SECRET_KEY` | Independent, random secret of at least 32 characters for signing CSRF tokens and hashing throttle keys. Use the same value across workers. |
| `SUPABASE_URL` | Development project's HTTPS API origin. |
| `SUPABASE_PUBLISHABLE_KEY` | Development project's `sb_publishable_` key for request-scoped API clients. |
| `SUPABASE_SECRET_KEY` | Development project's `sb_secret_` key, needed only in the local provisioning process. Keep it out of the hosted web process. |
| `GROQ_API_KEY` | Optional for authentication. See [M2.1 AI chat setup](AI_SETUP.md) to enable chat. |
| `SESSION_DATABASE_URL` | Dedicated role URI, including hostname, port, database and URL-encoded password. Omit URI options. Direct form is `postgresql://campus_session_app:<password>@<direct-host>:5432/postgres`. Shared pooler form is `postgresql://campus_session_app.<project-ref>:<password>@<pooler-host>:5432/postgres`. |
| `SESSION_DATABASE_SSLROOTCERT` | Absolute path to the trusted project CA certificate for the selected connection. |
| `SESSION_ENCRYPTION_KEY` | An independent Fernet key. Generate locally with `.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` in a private terminal. Use the same key across workers. Changing it invalidates existing app sessions. |
| `SESSION_TTL_SECONDS` | Absolute maximum app session age. Defaults to 28800 seconds, with allowed values from 60 to 86400. |
| `CAMPUS_ENV` | Set `development` only for loopback Flask use. Defaults to `production`, which requires HTTPS on auth routes and uses Secure, host-only cookies. |
| `CAMPUS_TRUSTED_HOSTS` | Comma-separated hostnames for production. Development fixes the allowed hosts to loopback. |

Run from the project directory after configuring the values.

```sh
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m flask --app app run --host 127.0.0.1 --no-debug
```

Browse to `http://127.0.0.1:5000/login` in development. For production, use a WSGI server with debug off and HTTPS. If TLS terminates upstream, configure the WSGI server to accept HTTPS scheme information only from the known ingress, and restrict direct ingress. The app does not apply forwarded-header middleware. Login limits use the socket peer. Behind a reverse proxy, all requests from one proxy address share that peer's budget.

## Provision the three synthetic accounts

After review, from the project root, run the following in an interactive terminal.

```sh
.venv/bin/python -m scripts.provision_synthetic_accounts
```

Confirm the three displayed addresses by typing `PROVISION SYNTHETIC`. For each new account, use a distinct strong password at the hidden prompts. The script confirms the synthetic email through the Admin API and creates the matching active profile. Existing accounts must carry the expected server-set metadata marker. The script uses that marker only for provisioning recovery. Application authorization comes from `profiles`.

A failed profile insert can leave a marked Auth account with no profile. The web app denies login for it. Rerun to finish that profile without disturbing its password. If an account lacks the marker, or its profile has a different role or is inactive, review it manually. The CLI reports successful Auth UUIDs and leaves existing accounts and profiles intact. After review, substitute the UUIDs for `student01@campus.example` and `student02@campus.example` into `student_a_user_id` and `student_b_user_id` in a local copy of [the student seed](../supabase/seeds/02_students_existing_accounts.sql). Apply the seed only when ready for the academic RLS tests.

## Security and manual integration checklist

- Confirm `campus_session_app` has execute access to the six session/throttle functions and, after migration 007, the reviewed knowledge publication function. The role should have no direct access to private tables, should have no role memberships and should lack schema creation. Confirm the function owners are non-login roles without `BYPASSRLS` and that API roles cannot call those functions or read private tables. [Read-only grant review](SECURITY_TESTING.md#read-only-grant-review-for-all-three-runtime-roles)
- As a guest, confirm the homepage, health and login pages open. Check that `/student` and `/admin` redirect to login. Confirm missing or mismatched CSRF tokens reject login and logout, and GET logout returns 405.
- Sign in as each synthetic student and as the administrator. Each account reaches its own dashboard and gets 403 on the other dashboard. Verify disabling a synthetic profile blocks protected requests and sign-in uses the same generic failure as a bad password.
- Inspect cookies under HTTPS. Confirm `Secure`, `HttpOnly`, host-only scope, `SameSite=Lax`, and the `__Host-` prefix. Sign in again and replay the old local token in a separate browser. Then sign out and replay the last token. Both should redirect to login. Inspect private test rows as the setup operator and confirm the token hash and encrypted payload are stored. Keep test tokens out of logs or shared evidence.
- Test a short local TTL and expiration. With a short **Supabase access token** lifetime in a disposable project, keep the app session alive through refresh and make two near-simultaneous protected requests. Confirm refresh updates the encrypted payload without extending the local session lifetime. Simulate a session database outage and verify login and protected requests fail with 503. Failed logout clears the browser cookies and returns 503 because the server could not confirm revocation.
- In a fresh 15-minute window, make 10 login attempts from the same peer and verify the 11th is throttled. Restart Flask and confirm that the database retains the counter. Test that arbitrary `X-Forwarded-For` does not change the bucket. The global allowance is 300 submissions per window, including submissions blocked by a peer bucket. There is no AI quota dependency.
- After the student seed, run the [direct Supabase RLS and academic checks](DATABASE_SETUP.md#verify-in-a-disposable-project-with-synthetic-data). In particular, verify that students cannot read each other's private rows and the admin account cannot read student conversations.

Supabase refresh exchanges rotate the upstream token pair. The app holds a row lock during the exchange and writes the new encrypted pair before unlocking. It revokes the local session when a failed exchange may have consumed a refresh token and the database is still available. If the database loses the transaction after Supabase issued refreshed tokens, continued access may require signing in again. Logout revokes the local session only. [Supabase session and refresh behavior](https://supabase.com/docs/guides/auth/sessions)

Expired session rows are cleaned in batches of up to 100 during login traffic. Expiration applies to reads even before cleanup. If the session database is unavailable during logout, the browser drops its cookie but a previously copied token may still work when storage recovers, until it expires or is revoked. Flask's login throttle applies to Flask submissions. Direct use of the Supabase Auth API remains subject to the project's separate Auth rate limits.
