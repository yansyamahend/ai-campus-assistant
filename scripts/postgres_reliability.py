"""Run M5.1.2 checks against an owned PostgreSQL cluster on a private Unix socket."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
from queue import Queue
import secrets
import shutil
import signal
import subprocess
from tempfile import mkdtemp
from time import monotonic, sleep, time
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
import psycopg

from app import create_app
from app.ai_service import ChatError
from app.auth_service import AccessDenied, Credentials, Profile
from app.conversation_service import HistoryTurn
from app.session_service import session_hash
from scripts.security_testing import csrf


ROOT = Path(__file__).resolve().parents[1]
PG = Path("/usr/lib/postgresql/18/bin")
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "TZ": "UTC",
       "CAMPUS_ENV": "development", "FLASK_SKIP_DOTENV": "1"}
DATABASE = "campus_m51_disposable"
OPERATOR = "campus_m512_operator"
AUTHENTICATOR = "campus_m512_authenticator"
AI = "campus_ai_app"
CHAT = "campus_chat_app"
SESSION = "campus_session_app"
ORIGIN = "http://127.0.0.1"
UTC_DAY = "date_bin('1 day', statement_timestamp(), timestamptz '2000-01-01 00:00+00')"


class SetupError(Exception):
    """A local cluster or compatibility-fixture setup failure."""


class LocalPostgres:
    def __init__(self, directory):
        self.directory = directory
        self.data = directory / "data"
        self.log = directory / "postgres.log"
        self.server = None

    def command(self, name, *args, timeout=30):
        return subprocess.run(
            [str(PG / name), *args], env=ENV, cwd=ROOT, text=True, capture_output=True, timeout=timeout,
        )

    def start(self):
        for program in ("initdb", "postgres", "pg_isready", "createdb", "psql"):
            if not (PG / program).is_file():
                raise SetupError(f"Required PostgreSQL binary missing: {program}")
        result = self.command("initdb", "-D", str(self.data), "-U", OPERATOR,
                              "--auth-local=trust", "--auth-host=reject", "--no-instructions")
        if result.returncode:
            raise SetupError(f"initdb failed: {result.stderr.strip()}")
        with self.log.open("w") as log:
            self.server = subprocess.Popen(
                [str(PG / "postgres"), "-D", str(self.data), "-h", "", "-k", str(self.directory),
                 "-p", "5432", "-c", "shared_buffers=16MB", "-c", "unix_socket_permissions=0700"],
                env=ENV, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
            )
        address = ("-h", str(self.directory), "-p", "5432", "-U", OPERATOR)
        deadline = monotonic() + 10
        while self.server.poll() is None and monotonic() < deadline:
            if self.command("pg_isready", *address, "-d", "postgres", "-t", "1", timeout=3).returncode == 0:
                break
            sleep(0.05)
        else:
            log_tail = "\n".join(self.log.read_text().splitlines()[-6:])
            raise SetupError(f"PostgreSQL could not start its Unix-socket listener.\n{log_tail}")

        result = self.command("createdb", *address, DATABASE)
        if result.returncode:
            raise SetupError(f"Disposable database creation failed: {result.stderr.strip()}")
        result = self.command("psql", "-X", "-w", *address, "-d", DATABASE, "-v", "ON_ERROR_STOP=1",
                              "-f", "tests/sql/m5_1_compatibility.sql")
        if result.returncode:
            raise SetupError(f"Compatibility fixture failed: {result.stderr.strip()}")
        with self.connection() as conn:
            conn.execute("alter role campus_ai_app login")
            conn.execute("alter role campus_chat_app login")
            conn.execute("alter role campus_session_app login")
            conn.execute("create role campus_m512_authenticator login noinherit")
            conn.execute("grant authenticated to campus_m512_authenticator")
            return conn.execute("show server_version").fetchone()[0]

    def stop(self):
        if self.server is not None and self.server.poll() is None:
            self.server.send_signal(signal.SIGINT)
            try:
                self.server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.server.send_signal(signal.SIGQUIT)
                self.server.wait(timeout=10)
        if (self.data / "postmaster.pid").exists():
            raise SetupError("PostgreSQL left a postmaster PID file. Inspect the disposable cluster.")
        shutil.rmtree(self.directory)
        return "PostgreSQL exited and the temporary directory was removed" if self.server else "Temporary directory removed"

    @contextmanager
    def connection(self, role=OPERATOR, actor=None):
        if role not in {OPERATOR, AUTHENTICATOR, AI, CHAT, SESSION} or (actor is not None) != (role == AUTHENTICATOR):
            raise ValueError("Invalid local harness identity")
        with psycopg.connect(
            host=str(self.directory), hostaddr="", port=5432, dbname=DATABASE, user=role,
            sslmode="disable", gssencmode="disable", connect_timeout=3, prepare_threshold=None,
            options="-c statement_timeout=8000 -c lock_timeout=6000 -c idle_in_transaction_session_timeout=12000",
        ) as conn:
            identity = conn.execute(
                "select inet_server_addr() is null, current_database(), session_user, current_user"
            ).fetchone()
            assert identity == (True, DATABASE, role, role), "Unexpected PostgreSQL connection identity"
            if actor is not None:
                conn.execute("set local role authenticated")
                conn.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(actor),))
            yield conn

    def application_connection(self, dsn, ca, role, *, operation, passthrough=()):
        assert dsn is ca is None, "Application integration must use the isolated socket connector"
        assert role in {AI, CHAT, SESSION}
        return self.connection(role)

    def student(self):
        actor = uuid4()
        with self.connection() as conn:
            conn.execute("insert into auth.users (id, email) values (%s, %s)",
                         (actor, f"{actor}@fixture.example"))
            conn.execute("insert into public.profiles (id, full_name, role, is_active) values "
                         "(%s, 'Disposable student', 'student', true)", (actor,))
        return actor


def race(db, role, statement, args=(), *, actor=None):
    """Hold the winner's transaction until PostgreSQL reports the other backend waiting."""
    peer_pid = Queue(maxsize=1)

    def compete():
        with db.connection(role, actor) as conn:
            peer_pid.put(conn.info.backend_pid)
            try:
                return conn.execute(statement, args).fetchone()[0]
            except psycopg.Error as error:
                conn.rollback()
                return error.sqlstate

    with ThreadPoolExecutor(max_workers=1) as pool, db.connection(role, actor) as first:
        winner = first.execute(statement, args).fetchone()[0]
        pending = pool.submit(compete)
        pid = peer_pid.get(timeout=4)
        deadline = monotonic() + 4
        with db.connection() as observer:
            while monotonic() < deadline and not pending.done():
                blockers = observer.execute("select pg_blocking_pids(%s)", (pid,)).fetchone()[0]
                if first.info.backend_pid in blockers:
                    break
                sleep(0.02)
            else:
                raise AssertionError("The second transaction did not wait on the first backend")
        first.commit()
        return winner, pending.result(timeout=8)


def quota_rows(db):
    with db.connection() as conn:
        return {(scope, key): (count, tokens) for scope, key, count, tokens in conn.execute(
            f"select scope, subject_key, request_count, reserved_tokens from campus_private.ai_usage_counters "
            f"where window_start = {UTC_DAY}"
        )}


def verify_counter_delta(before, after, keys, count):
    expected = before.copy()
    for key in keys:
        previous_count, tokens = expected.get(key, (0, 0))
        expected[key] = (previous_count + count, tokens)
    assert after == expected, "Unexpected counter delta or provider reservation"


def final_chat_unit(db):
    subject, peer = secrets.token_hex(32), secrets.token_hex(32)
    keys = [("global", "global"), ("guest_ip", peer), ("guest_session", subject)]
    command = "select campus_private.consume_ai_chat(%s, %s, %s, %s, %s, %s)"
    args = ("guest", subject, peer, 2, 10, 100)
    with db.connection(AI) as conn:
        assert conn.execute(command, args).fetchone() == (0,)
    before = quota_rows(db)
    assert [before[key] for key in keys] == [(1, 0)] * 3
    accepted, denied = race(db, AI, command, args)
    assert accepted == 0 and isinstance(denied, int) and denied > 0
    verify_counter_delta(before, quota_rows(db), keys, 1)
    return "One admitted and one denied after a real lock wait. Global, IP and browser counts each ended at 2."


def final_provider_tokens(db):
    command = "select campus_private.reserve_ai_completion(%s, %s, %s)"
    with db.connection(AI) as conn:
        assert conn.execute(command, (20, 5, 100)).fetchone() == (0,)
    expected = quota_rows(db)
    assert expected[("provider", "global")] == (1, 20)
    accepted, denied = race(db, AI, command, (80, 5, 100))
    assert accepted == 0 and isinstance(denied, int) and denied > 0
    expected[("provider", "global")] = (2, 100)
    assert quota_rows(db) == expected
    return "One 80-token reservation admitted and one denied. The row held 2 requests and 100 tokens. Zero Groq calls."


def creation_state(db, actor):
    with db.connection() as conn:
        return conn.execute("""
            select (select count(*) from public.conversations where user_id = %s),
                   coalesce((select creations from campus_private.conversation_creation_windows
                             where user_id = %s and window_day = (statement_timestamp() at time zone 'UTC')::date), 0)
        """, (actor, actor)).fetchone()


CREATE_CHAT = "insert into public.conversations (title) values ('Reliability check') returning id"


def daily_creation_limit(db):
    actor = db.student()
    with db.connection(AUTHENTICATOR, actor) as conn:
        conn.execute("insert into public.conversations (title) select 'Daily fixture' from generate_series(1, 29)")
    assert creation_state(db, actor) == (29, 29)
    winner, denied = race(db, AUTHENTICATOR, CREATE_CHAT, actor=actor)
    assert denied == "PT429", f"Expected daily-limit PT429, observed {denied}"
    assert creation_state(db, actor) == (30, 30)
    with db.connection(AUTHENTICATOR, actor) as conn:
        assert conn.execute("delete from public.conversations where id = %s", (winner,)).rowcount == 1
    assert creation_state(db, actor) == (29, 30)
    return "Saved and daily counts advanced from 29/29 to 30/30. Loser rolled back with PT429. Delete left daily count at 30."


def saved_creation_limit(db):
    actor = db.student()
    with db.connection() as conn:
        conn.execute("insert into public.conversations (user_id, title) "
                     "select %s, 'Previously saved fixture' from generate_series(1, 99)", (actor,))
    assert creation_state(db, actor) == (99, 0)
    winner, denied = race(db, AUTHENTICATOR, CREATE_CHAT, actor=actor)
    assert denied == "PT409", f"Expected saved-limit PT409, observed {denied}"
    assert creation_state(db, actor) == (100, 1)
    with db.connection(AUTHENTICATOR, actor) as conn:
        assert conn.execute("delete from public.conversations where id = %s", (winner,)).rowcount == 1
        conn.execute(CREATE_CHAT)
    assert creation_state(db, actor) == (100, 2)
    return "One insert committed at 100/1. Loser rolled back with PT409. Delete and replacement ended at 100 saved and 2 daily."


def chat_fixture(db):
    actor = db.student()
    with db.connection(AUTHENTICATOR, actor) as conn:
        identifier = conn.execute(CREATE_CHAT).fetchone()[0]
    return HistoryTurn(actor, identifier, uuid4(), "a" * 64, "b" * 64)


def chat_state(db, turn):
    with db.connection() as conn:
        timestamp = conn.execute("select updated_at from public.conversations where id = %s",
                                 (turn.conversation_id,)).fetchone()[0]
        rows = conn.execute(
            "select role, kind, content, turn_id from public.messages where conversation_id = %s order by created_at",
            (turn.conversation_id,),
        ).fetchall()
        return timestamp, rows


def assert_status(turn, conn, expected):
    try:
        turn.begin(conn)
    except ChatError as error:
        assert error.status == expected
    else:
        raise AssertionError(f"Expected chat error status {expected}")


def duplicate_chat_pair(db):
    turn = chat_fixture(db)
    initial = chat_state(db, turn)
    with db.connection(CHAT) as first, db.connection(CHAT) as second:
        assert first.info.backend_pid != second.info.backend_pid
        assert turn.begin(first) == ([], None)
        assert_status(turn, second, 409)
        turn.append(first, "Synthetic question", "Synthetic answer")
        assert chat_state(db, turn) == initial
    timestamp, rows = chat_state(db, turn)
    assert timestamp >= initial[0]
    assert rows == [("user", "public", "Synthetic question", turn.request_id),
                    ("assistant", "public", "Synthetic answer", turn.request_id)]
    with db.connection(CHAT) as conn:
        assert turn.begin(conn) == ([], {"replayed": True, "answer": "Synthetic answer", "references": []})
        different = HistoryTurn(turn.student_id, turn.conversation_id, turn.request_id, "c" * 64, turn.campus_key)
        assert_status(different, conn, 409)
    try:
        with db.connection(CHAT) as conn:
            turn.append(conn, "Duplicate question", "Duplicate answer")
    except psycopg.errors.UniqueViolation:
        pass
    else:
        raise AssertionError("The database accepted a second pair with the same request UUID")
    assert chat_state(db, turn) == (timestamp, rows)
    return ("Duplicate returned 409 while the first transaction was open. Commit made exactly one pair visible. "
            "Replay returned the saved answer, a changed fingerprint returned 409, and a second append rolled back with 23505.")


def recover_advisory_lock(db):
    turn = chat_fixture(db)
    initial = chat_state(db, turn)
    with db.connection(CHAT) as writer:
        assert turn.begin(writer) == ([], None)
        turn.append(writer, "Rolled back question", "Rolled back answer")
        writer.rollback()
    assert chat_state(db, turn) == initial
    with db.connection(CHAT) as writer, db.connection() as operator:
        assert turn.begin(writer) == ([], None)
        turn.append(writer, "Interrupted question", "Interrupted answer")
        assert operator.execute("select pg_terminate_backend(%s, 2000)", (writer.info.backend_pid,)).fetchone() == (True,)
        try:
            writer.execute("select 1")
        except psycopg.OperationalError:
            pass
        else:
            raise AssertionError("The interrupted connection remained usable")
        writer.close()
    assert chat_state(db, turn) == initial
    with db.connection(CHAT) as writer:
        assert turn.begin(writer) == ([], None)
        turn.append(writer, "Retried question", "Retried answer")
    assert [row[2] for row in chat_state(db, turn)[1]] == ["Retried question", "Retried answer"]
    return "Explicit rollback and backend termination each discarded both staged rows and the timestamp update. A later transaction acquired the lock and committed both rows."


class OfflineAuth:
    def __init__(self, db, actor=None):
        self.db = db
        self.actor = actor
        self.exchanges = 0

    def sign_in(self, email, password):
        self.exchanges += 1
        if self.actor is None or email != f"{self.actor}@fixture.example" or password != "synthetic fixture":
            raise AccessDenied()
        return Credentials(str(self.actor), "synthetic refresh", int(time()) + 3600)

    def profile(self, credentials, expected_id=None):
        if self.actor is None or credentials.access_token != str(self.actor) or expected_id not in (None, self.actor):
            raise AccessDenied()
        with self.db.connection(AUTHENTICATOR, self.actor) as conn:
            row = conn.execute("select id, full_name, role, is_active from public.profiles where id = %s",
                               (self.actor,)).fetchone()
        if row is None or not row[3]:
            raise AccessDenied()
        return Profile(*row[:3])


def app_config(**overrides):
    return {"TESTING": True, "SECRET_KEY": secrets.token_hex(32), "SESSION_ENCRYPTION_KEY": Fernet.generate_key(),
            "GROQ_API_KEY": "offline-provider-fixture", "AI_GLOBAL_DAILY_LIMIT": 100, **overrides}


def post_chat(client, peer, payload):
    page = client.get("/", base_url=ORIGIN, environ_overrides={"REMOTE_ADDR": peer})
    assert page.status_code == 200
    return client.post("/api/chat", base_url=ORIGIN, environ_overrides={"REMOTE_ADDR": peer}, json=payload,
                       headers={"X-CSRF-Token": csrf(page)})


PUBLIC = {"message": "Where can I study?"}
ACADEMIC = {"academic": {"tool": "get_my_profile", "arguments": {}}}


def throttled(response):
    assert response.status_code == 429 and int(response.headers.get("Retry-After", 0)) > 0


def quota_delta_for_guest(before, after, count):
    browser_keys = [key for key in after.keys() - before.keys() if key[0] == "guest_session"]
    ip_keys = [key for key in after.keys() - before.keys() if key[0] == "guest_ip"]
    assert len(browser_keys) == len(ip_keys) == 1
    verify_counter_delta(before, after, [("global", "global"), *browser_keys, *ip_keys], count)


def quota_after_app_recreation(db):
    config = app_config(AI_GUEST_SESSION_DAILY_LIMIT=1)
    app = create_app(config)
    browser = app.test_client()
    before = quota_rows(db)
    assert post_chat(browser, "127.0.0.7", PUBLIC).status_code == 200
    after = quota_rows(db)
    quota_delta_for_guest(before, after, 1)
    restarted = create_app(config).test_client()
    cookie_name = app.config["AI_GUEST_COOKIE_NAME"]
    restarted.set_cookie(cookie_name, browser.get_cookie(cookie_name, domain="127.0.0.1").value, domain="127.0.0.1")
    throttled(post_chat(restarted, "127.0.0.7", PUBLIC))
    assert quota_rows(db) == after
    return "HTTP 200 followed by 429 after recreating Flask with the same signing configuration and browser ID. All counters stayed at the post-success values."


def login(client, peer, email):
    page = client.get("/login", base_url=ORIGIN, environ_overrides={"REMOTE_ADDR": peer})
    return client.post("/login", base_url=ORIGIN, environ_overrides={"REMOTE_ADDR": peer},
                       data={"csrf_token": csrf(page), "email": email, "password": "synthetic fixture"})


def login_counts(db):
    with db.connection() as conn:
        return dict(conn.execute("""
            select bucket, attempts from campus_private.login_attempts
            where window_start = date_bin('15 minutes', statement_timestamp(), timestamptz '2000-01-01 00:00+00')
        """).fetchall())


def throttle_after_app_recreation(db):
    config = app_config()
    auth = OfflineAuth(db)
    browser = create_app(config, auth_service=auth).test_client()
    email = "throttle@fixture.example"
    before = login_counts(db)
    for _ in range(10):
        assert login(browser, "127.0.0.8", email).status_code == 401
    throttled(login(browser, "127.0.0.8", email))
    restarted = create_app(config, auth_service=auth).test_client()
    throttled(login(restarted, "127.0.0.8", email))
    assert auth.exchanges == 10
    after = login_counts(db)
    new_peers = after.keys() - before.keys() - {"global"}
    assert len(new_peers) == 1
    assert after == (before | {"global": before.get("global", 0) + 12, new_peers.pop(): 10})
    return "Attempts 1–10 returned 401 and reached offline Auth. Attempt 11 and the first attempt after recreation returned 429. Peer count 10, global delta 12."


def inactive_session(db):
    actor = db.student()
    app = create_app(app_config(), auth_service=OfflineAuth(db, actor))
    browser = app.test_client()
    signed_in = login(browser, "127.0.0.9", f"{actor}@fixture.example")
    assert signed_in.status_code == 303 and signed_in.location == "/student"
    assert browser.get("/student", base_url=ORIGIN).status_code == 200
    name = app.config["SESSION_COOKIE_NAME"]
    token = browser.get_cookie(name, domain="127.0.0.1").value
    digest = session_hash(token)
    with db.connection() as conn:
        assert conn.execute("select count(*) from campus_private.server_sessions where session_token_hash = %s",
                            (digest,)).fetchone() == (1,)
        assert conn.execute("update public.profiles set is_active = false where id = %s", (actor,)).rowcount == 1
    rejected = browser.get("/student", base_url=ORIGIN)
    assert rejected.status_code == 303 and rejected.location == "/login"
    assert browser.get_cookie(name, domain="127.0.0.1") is None
    replay = app.test_client()
    replay.set_cookie(name, token, domain="127.0.0.1")
    assert replay.get("/student", base_url=ORIGIN).location == "/login"
    with db.connection() as conn:
        assert conn.execute("select count(*) from campus_private.server_sessions where session_token_hash = %s",
                            (digest,)).fetchone() == (0,)
    return "The same session went from dashboard 200 to sign-in 303 after the local profile was disabled. Its row was revoked and the earlier cookie was rejected."


def transition(browser, path, peer):
    page = browser.get("/", base_url=ORIGIN, environ_overrides={"REMOTE_ADDR": peer})
    response = browser.post(path, base_url=ORIGIN, environ_overrides={"REMOTE_ADDR": peer},
                            data={"csrf_token": csrf(page)})
    assert response.status_code == 303 and response.location == "/"


def shared_demo_quota(db):
    browser = create_app(app_config(AI_GUEST_SESSION_DAILY_LIMIT=2)).test_client()
    peer = "127.0.0.10"
    before = quota_rows(db)
    assert post_chat(browser, peer, PUBLIC).status_code == 200
    transition(browser, "/demo/start", peer)
    academic = post_chat(browser, peer, ACADEMIC)
    assert academic.status_code == 200 and academic.json["academic"]["simulation"] is True
    after = quota_rows(db)
    quota_delta_for_guest(before, after, 2)
    transition(browser, "/demo/exit", peer)
    throttled(post_chat(browser, peer, PUBLIC))
    transition(browser, "/demo/start", peer)
    throttled(post_chat(browser, peer, ACADEMIC))
    assert quota_rows(db) == after
    return "Guest and demo each used one unit from the same browser, IP and global buckets. Both modes returned 429 after transitions. No provider reservation was added."


CHECKS = (
    ("M512-01", final_chat_unit),
    ("M512-02", final_provider_tokens),
    ("M512-03", daily_creation_limit),
    ("M512-04", saved_creation_limit),
    ("M512-05", duplicate_chat_pair),
    ("M512-06", recover_advisory_lock),
    ("M512-07", quota_after_app_recreation),
    ("M512-08", throttle_after_app_recreation),
    ("M512-09", inactive_session),
    ("M512-10", shared_demo_quota),
)


def interrupt(signum, frame):
    raise KeyboardInterrupt()


def main():
    if not __debug__:
        print("Run with Python assertions enabled.")
        return 2
    db = LocalPostgres(Path(mkdtemp(prefix="campus-m512-", dir="/tmp")))
    results = {}
    cleanup = False
    setup = False
    previous_sigterm = signal.signal(signal.SIGTERM, interrupt)
    try:
        with patch.dict(os.environ, ENV, clear=True), ExitStack() as controls:
            version = db.start()
            setup = True
            print(f"PostgreSQL {version} compatibility fixture loaded over a private Unix socket", flush=True)
            for module in ("ai_quota", "conversation_service", "session_service"):
                controls.enter_context(patch(f"app.{module}.restricted_transaction", db.application_connection))
            controls.enter_context(patch("app.chat_routes.public_answer", return_value=("Offline public response", [])))
            controls.enter_context(patch("httpx.Client.send", side_effect=AssertionError("Outbound HTTP is disabled")))
            for test_id, check in CHECKS:
                try:
                    actual = check(db)
                    results[test_id] = ("PASS", actual)
                except Exception as error:
                    detail = str(error) if isinstance(error, AssertionError) else getattr(error, "sqlstate", None)
                    results[test_id] = ("FAIL", f"{type(error).__name__}: {detail or 'unexpected outcome'}")
                print(test_id, *results[test_id], sep=" | ", flush=True)
    except (Exception, KeyboardInterrupt) as error:
        detail = str(error) if isinstance(error, SetupError) else type(error).__name__
        print(f"Run stopped: {detail}", flush=True)
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        previous_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            print(f"CLEANUP | PASS | {db.stop()}", flush=True)
            cleanup = True
        except (SetupError, OSError, subprocess.SubprocessError) as error:
            print(f"CLEANUP | FAIL | {type(error).__name__}. Inspect {db.directory}", flush=True)
        finally:
            signal.signal(signal.SIGINT, previous_sigint)
            signal.signal(signal.SIGTERM, previous_sigterm)
    for test_id, _ in CHECKS:
        if test_id not in results:
            results[test_id] = ("NOT RUN", "Prerequisite setup or run did not complete")
            print(test_id, *results[test_id], sep=" | ", flush=True)
    for status in ("PASS", "FAIL", "SKIPPED", "NOT RUN"):
        print(f"{status}: {sum(result[0] == status for result in results.values())}")
    return 0 if setup and cleanup and all(status == "PASS" for status, _ in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
