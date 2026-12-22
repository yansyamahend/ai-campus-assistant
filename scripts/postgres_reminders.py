"""Run migration 008 verification in the existing disposable PostgreSQL harness."""

import argparse
from pathlib import Path
import re
from secrets import token_hex
import signal
import subprocess
from tempfile import TemporaryDirectory, mkdtemp
from uuid import UUID, uuid4

import psycopg

from scripts.postgres_reliability import (
    AUTHENTICATOR, CHAT, DATABASE, ENV, OPERATOR, PG, ROOT, SESSION, LocalPostgres, SetupError, interrupt, race,
)


MIGRATION = "supabase/migrations/20261130000800_academic_reminders.sql"
MIGRATOR = "campus_m62_migrator"
MIGRATOR_SETUP = "tests/sql/m6_2_reminder_migrator.sql"
GUC_PROBE = "tests/sql/m6_2_reminder_guc_probe.sql"
ACTOR_TEST = "tests/sql/m6_2_reminder_actor.sql"
HISTORY_MIGRATION = "supabase/migrations/20261130000900_private_reminder_history.sql"
HISTORY_MIGRATOR_SETUP = "tests/sql/m6_2_4_history_migrator.sql"
HISTORY_TEST = "tests/sql/m6_2_4_reminder_history.sql"
CREATE = "select id from campus_private.create_personal_reminder(%s, %s, %s, %s, %s, %s)"
DATE = "2099-10-08 12:00:00+00"
ADMIN = UUID("33333333-3333-4333-8333-333333333333")


def payload(session, request_id=None, **overrides):
    return tuple(({
        "session": session, "request_id": request_id or uuid4(), "title": "Synthetic reminder", "category": "study",
        "remind_at": DATE, "due_at": DATE,
    } | overrides).values())


def denied(conn, code, statement, parameters=()):
    try:
        with conn.transaction():
            conn.execute(statement, parameters)
    except psycopg.Error as error:
        assert error.sqlstate == code, (error.sqlstate, code)
    else:
        raise AssertionError(f"Expected SQLSTATE {code}")


def session_for(db, actor, *, expired=False):
    digest = token_hex(32)

    with db.connection() as conn:
        conn.execute(
            "insert into campus_private.server_sessions "
            "(user_id, session_token_hash, created_at, expires_at) "
            "values (%s, %s, now() + %s::interval, now() + %s::interval)",
            (
                actor,
                digest,
                "-2 hours" if expired else "0 hours",
                "-1 hour" if expired else "1 hour",
            ),
        )

    return digest


def privileges_and_isolation(db):
    actor, other = db.student(), db.student()
    session, admin = session_for(db, actor), session_for(db, ADMIN)
    expired = session_for(db, actor, expired=True)
    with db.connection(SESSION) as conn:
        reminder = conn.execute(CREATE, payload(session)).fetchone()[0]
        denied(conn, "PT403", CREATE, payload(admin))
        denied(conn, "PT403", CREATE, payload(expired))
    with db.connection(AUTHENTICATOR, actor) as conn:
        assert conn.execute(
            "select session_user, current_user, row_security_active('public.reminders')"
        ).fetchone() == (AUTHENTICATOR, "authenticated", True), "RLS test identity is not active"
        assert conn.execute("select user_id from public.reminders").fetchall() == [(actor,)]
        denied(conn, "42501", "update public.reminders set user_id = %s where id = %s", (other, reminder))
        denied(conn, "42501", "insert into public.reminders (title) values ('Synthetic bypass')")
        denied(conn, "42501", "select request_id from campus_private.reminder_receipts")
        denied(conn, "42501", CREATE, payload(session))
        assert conn.execute("update public.reminders set title = 'Own edit' where id = %s",
                            (reminder,)).rowcount == 1
    for scope in (other, ADMIN):
        with db.connection(AUTHENTICATOR, scope) as conn:
            conn.execute("select set_config('campus.reminder_actor', %s, true)", (str(actor),))
            assert conn.execute("select id from public.reminders").fetchall() == []
            assert conn.execute("update public.reminders set status = 'cancelled' where id = %s",
                                (reminder,)).rowcount == 0
            assert conn.execute("delete from public.reminders where id = %s", (reminder,)).rowcount == 0
            denied(conn, "42501", CREATE, payload(session))
    with db.connection() as conn:
        for role in ("anon", "authenticated", "service_role", "campus_ai_app", "campus_chat_app", SESSION):
            assert conn.execute("""
                select has_function_privilege(%s,
                'campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz)', 'execute')
                """, (role,)).fetchone() == (role == SESSION,)
            if role != "authenticated":
                assert conn.execute("""
                    select not has_any_column_privilege(%s, 'public.reminders', 'select, insert, update')
                       and not has_table_privilege(%s, 'public.reminders', 'delete')
                    """, (role, role)).fetchone() == (True,)
        conn.execute("update public.profiles set is_active = false where id = %s", (actor,))
    with db.connection(AUTHENTICATOR, actor) as conn:
        assert conn.execute("select id from public.reminders").fetchall() == []
    with db.connection(SESSION) as conn:
        denied(conn, "PT403", CREATE, payload(session))
    return "Student isolation, immutable owner, admin, expired and inactive denial, restricted grants"


def validation_and_replay(db):
    actor = db.student()
    session = session_for(db, actor)
    request_id = uuid4()
    with db.connection(SESSION) as conn:
        for fields in ({"remind_at": "-infinity"}, {"due_at": "infinity"},
                       {"due_at": "2001-01-01 00:00+00"}, {"title": "x" * 121}, {"category": "forged"}):
            denied(conn, "23514", CREATE, payload(session, request_id, **fields))
        reminder = conn.execute(CREATE, payload(session, request_id)).fetchone()[0]
    with db.connection(AUTHENTICATOR, actor) as conn:
        assert conn.execute("delete from public.reminders where id = %s", (reminder,)).rowcount == 1
    with db.connection(SESSION) as conn:
        denied(conn, "PT409", CREATE, payload(session, request_id))
    return "Invalid timestamps and fields rolled back, deleted reminder could not be recreated by replay"


def concurrency_and_capacity(db):
    for duplicate in (True, False):
        actor = db.student()
        session = session_for(db, actor)
        with db.connection(SESSION) as conn:
            for _ in range(49):
                conn.execute(CREATE, payload(session))
        if duplicate:
            winner, loser = race(db, SESSION, CREATE, payload(session))
        else:
            statement = ("select id from campus_private.create_personal_reminder(%s, gen_random_uuid(), "
                         "'Synthetic race', 'exam', '2099-10-08 12:00+00', '2099-10-08 12:00+00')")
            winner, loser = race(db, SESSION, statement, (session,))
        assert isinstance(winner, UUID) and loser == "PT409"
        with db.connection(AUTHENTICATOR, actor) as conn:
            assert conn.execute("select count(id) from public.reminders").fetchone() == (50,)
            assert conn.execute("delete from public.reminders where id = %s", (winner,)).rowcount == 1
        with db.connection(SESSION) as conn:
            assert conn.execute(CREATE, payload(session)).fetchone()[0] != winner
    return "Duplicate and distinct request races preserved 50 rows, and deleting released capacity"


def receipt_capacity(db):
    actor = db.student()
    session = session_for(db, actor)
    for _ in range(100):
        with db.connection(SESSION) as conn:
            reminder = conn.execute(CREATE, payload(session)).fetchone()[0]
        with db.connection(AUTHENTICATOR, actor) as conn:
            assert conn.execute("delete from public.reminders where id = %s", (reminder,)).rowcount == 1
    with db.connection(SESSION) as conn:
        denied(conn, "PT429", CREATE, payload(session))
    with db.connection() as conn:
        conn.execute("update campus_private.reminder_receipts set expires_at = now() where user_id = %s", (actor,))
    with db.connection(SESSION) as conn:
        assert isinstance(conn.execute(CREATE, payload(session)).fetchone()[0], UUID)
    return "Expired opaque receipts release bounded capacity"


def psql(db, role, *files):
    return db.command("psql", "-X", "-w", "-h", str(db.directory), "-p", "5432", "-U", role,
                      "-d", DATABASE, "-v", "ON_ERROR_STOP=1",
                      *(arg for path in files for arg in ("-f", path)))


def actor_context(db):
    result = psql(db, OPERATOR, ACTOR_TEST)
    assert result.returncode == 0, result.stderr.strip()
    assert "m62_actor_pass" in result.stdout
    return "Session-derived ownership, caller spoofing, successful cleanup, and rollback after failure"


CHECKS = (privileges_and_isolation, validation_and_replay, concurrency_and_capacity, receipt_capacity, actor_context)


def private_history(db):
    result = psql(db, OPERATOR, HISTORY_TEST)
    assert result.returncode == 0, result.stderr.strip()
    assert "m624_history_pass" in result.stdout

    owner, other = db.student(), db.student()
    with db.connection(AUTHENTICATOR, owner) as conn:
        conversation = conn.execute("insert into public.conversations (title) values ('Local history') returning id").fetchone()[0]
    parameters = owner, conversation, uuid4(), "a" * 64
    begin = "select campus_private.begin_chat_turn(%s,%s,%s,%s,null)"
    with db.connection(CHAT) as writer:
        assert writer.execute(begin, parameters).fetchone()[0]["status"] == "ready"
        assert writer.execute("select campus_private.append_reminder_turn(%s,%s,%s,%s,%s,%s)",
                              (*parameters, "Private request", "Historical preview")).fetchone() == (True,)
        with db.connection(CHAT) as concurrent:
            assert concurrent.execute(begin, parameters).fetchone()[0]["status"] == "busy"
        with db.connection(AUTHENTICATOR, owner) as reader:
            assert reader.execute("select kind from public.messages where conversation_id = %s",
                                  (conversation,)).fetchall() == []
    for actor, expected in ((owner, [("reminder",)] * 2), (other, []), (ADMIN, [])):
        with db.connection(AUTHENTICATOR, actor) as reader:
            assert reader.execute("select row_security_active('public.messages')").fetchone() == (True,)
            assert reader.execute("select kind from public.messages where conversation_id = %s",
                                  (conversation,)).fetchall() == expected
    return "Private pair shares writer lock, commits atomically, and is visible only to its active student owner"


def _sql_lines(path, source=None):
    for line in (path.read_text() if source is None else source).splitlines():
        if line.startswith(r"\ir "):
            yield from _sql_lines(path.parent / line.split()[1])
        elif line.strip() and not line.startswith(r"\set "):
            yield line


def single_user_smoke(*, with_history=False):
    """Use the local SQL engine without a listener. Independent transactions still need sockets."""
    try:
        with TemporaryDirectory(prefix="campus-m62-single-", dir="/tmp") as directory:
            db = LocalPostgres(Path(directory))
            init = db.command("initdb", "-D", str(db.data), "-U", OPERATOR,
                              "--auth-local=trust", "--auth-host=reject", "--no-instructions")
            if init.returncode:
                raise SetupError(f"initdb failed: {init.stderr.strip()}")

            def run(database, lines):
                result = subprocess.run(
                    [str(PG / "postgres"), "--single", "-j", "-D", str(db.data), database],
                    input="\n".join(lines) + "\n\n", cwd=ROOT, env=ENV, text=True, capture_output=True, timeout=30,
                )
                errors = [line for line in (result.stderr + result.stdout).splitlines()
                          if re.search(r"\b(?:ERROR|FATAL|PANIC|CONTEXT):", line)]
                if result.returncode or errors:
                    raise SetupError("Single-user PostgreSQL reported errors. " + "\n".join(errors))
                return result.stdout

            run("postgres", [f"create database {DATABASE};"])
            fixture = ROOT / "tests/sql/m5_1_compatibility.sql"
            setup, separator, _ = fixture.read_text().partition("begin;\nset local plpgsql.check_asserts = on;")
            if not separator:
                raise SetupError("Cannot identify the compatibility fixture setup section.")
            run(DATABASE, [*_sql_lines(fixture, setup), *_sql_lines(ROOT / MIGRATOR_SETUP)])
            run(DATABASE, [f"set session authorization {MIGRATOR};",
                           *_sql_lines(ROOT / GUC_PROBE), *_sql_lines(ROOT / MIGRATION)])
            if with_history:
                run(DATABASE, _sql_lines(ROOT / HISTORY_MIGRATOR_SETUP))
                run(DATABASE, [f"set session authorization {MIGRATOR};", *_sql_lines(ROOT / HISTORY_MIGRATION)])
                output = run(DATABASE, _sql_lines(ROOT / HISTORY_TEST))
                if "m624_history_pass" not in output:
                    raise SetupError("The private reminder history completion marker was missing.")
                print("PASS | Migration 009, ACLs, mixed turns, provider context separation, duplicate rollback and cascade.")
                # A maintenance-only grant must add one audit row for the named role.
                # Both snapshots include the same disposable table in the RLS inventory.
                audit = ROOT / "scripts/security_acl.sql"
                run(DATABASE, ["create table public.m64_acl_probe (id integer);"])
                before = run(DATABASE, _sql_lines(audit))
                run(DATABASE, ["grant maintain on public.m64_acl_probe to campus_chat_app;"])
                after = run(DATABASE, _sql_lines(audit))
                if after.count("m64_acl_probe") != before.count("m64_acl_probe") + 1:
                    raise SetupError("The inventory missed a maintenance-only fixture privilege.")
                print("PASS | Read-only inventory detects the disposable MAINTAIN grant.")
            schema = run(DATABASE, [
                "select case when "
                "(select relrowsecurity from pg_class where oid='public.reminders'::regclass) "
                "and (select relrowsecurity from pg_class where oid='campus_private.reminder_receipts'::regclass) "
                "and has_function_privilege('campus_session_app', "
                "'campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz)', 'EXECUTE') "
                "and not has_function_privilege('authenticated', "
                "'campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz)', 'EXECUTE') "
                "and not has_any_column_privilege('authenticated','public.reminders','INSERT') "
                "and not has_table_privilege('authenticated','campus_private.reminder_receipts','SELECT,INSERT,UPDATE,DELETE') "
                "and exists (select 1 from pg_roles where rolname='campus_reminder_writer' "
                "and not rolcanlogin and not rolbypassrls and not rolsuper) "
                "and exists (select 1 from pg_proc where oid = "
                "'campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz)'::regprocedure "
                "and prosecdef and proowner = 'campus_reminder_writer'::regrole "
                "and proconfig = array['search_path=\"\"']) "
                "and not has_schema_privilege('campus_reminder_writer','campus_private','CREATE') "
                "and not pg_has_role('campus_session_app','campus_reminder_writer','MEMBER') "
                "then 'M62_SCHEMA_PASS' else 'M62_SCHEMA_FAIL' end;",
            ])
            if "M62_SCHEMA_PASS" not in schema:
                raise SetupError("Migration 008 schema or privilege assertions failed.")
            actor = run(DATABASE, _sql_lines(ROOT / ACTOR_TEST))
            if "m62_actor_pass" not in actor:
                raise SetupError("The actor test completion marker was missing.")
            # PostgreSQL's standalone backend is launched as the bootstrap
            # superuser. SET ROLE changes current_user, but that backend still
            # has superuser RLS bypass. Verify the boundary instead of treating
            # a failed cross-owner assertion as an application policy defect.
            rls = run(DATABASE, [
                "set session authorization authenticated;",
                "select case when row_security_active('public.reminders') "
                "then 'M62_RLS_ACTIVE' else 'M62_RLS_BYPASSED' end;",
            ])
            if "M62_RLS_ACTIVE" not in rls:
                print("PASS | Restricted migration and function-level custom parameter denial reproduced.")
                print("PASS | Relation RLS flags and create-function ACL assertions.")
                print("PASS | Actor lifecycle assertions in PostgreSQL standalone mode.")
                print("NOT RUN | Cross-student RLS assertions | PostgreSQL standalone mode retains bootstrap-superuser RLS bypass, including after SET SESSION AUTHORIZATION.")
                print("NOT RUN | Independent-connection races and concurrency checks.")
                print("CLEANUP | PASS | Disposable cluster data removed.")
                return 1
            output = run(DATABASE, _sql_lines(ROOT / "tests/sql/m6_2_reminders_standalone.sql"))
            if "m62_smoke_pass" not in output:
                raise SetupError("The SQL smoke completion marker was missing.")
        print("PASS | Migration 008 applied in disposable single-user PostgreSQL. SQL assertions and cleanup passed.")
        print("NOT RUN | Independent-connection concurrency checks.")
        return 0
    except (SetupError, OSError, subprocess.SubprocessError) as error:
        print(f"FAIL | {error}")
        return 1


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--single-user", action="store_true", help="Run the socket-free migration and SQL smoke check.")
    cli.add_argument("--with-history", action="store_true", help="Include migration 009 and its private history checks.")
    options = cli.parse_args()
    if options.single_user:
        return single_user_smoke(with_history=options.with_history)
    checks = (*CHECKS, private_history) if options.with_history else CHECKS
    db = LocalPostgres(Path(mkdtemp(prefix="campus-m62-", dir="/tmp")))
    results = []
    cleanup = False
    previous = signal.signal(signal.SIGTERM, interrupt)
    try:
        version = db.start()
        result = psql(db, OPERATOR, MIGRATOR_SETUP)
        if result.returncode:
            raise SetupError(f"Restricted migration fixture failed: {result.stderr.strip()}")
        result = psql(db, MIGRATOR, GUC_PROBE, MIGRATION)
        if result.returncode:
            raise SetupError(f"Migration 008 failed: {result.stderr.strip()}")
        print(f"Migration 008 loaded as a restricted non-superuser on local PostgreSQL {version}")
        if options.with_history:
            result = psql(db, OPERATOR, HISTORY_MIGRATOR_SETUP)
            if result.returncode:
                raise SetupError(f"Restricted history migration fixture failed: {result.stderr.strip()}")
            result = psql(db, MIGRATOR, HISTORY_MIGRATION)
            if result.returncode:
                raise SetupError(f"Migration 009 failed: {result.stderr.strip()}")
        for check in checks:
            try:
                print(f"{check.__name__} | PASS | {check(db)}")
                results.append("PASS")
            except (AssertionError, psycopg.Error) as error:
                print(f"{check.__name__} | FAIL | {getattr(error, 'sqlstate', None) or str(error)}")
                results.append("FAIL")
    except (SetupError, OSError, KeyboardInterrupt) as error:
        print(f"Setup blocked or interrupted: {error}")
    finally:
        try:
            print(f"CLEANUP | PASS | {db.stop()}")
            cleanup = True
        except (SetupError, OSError) as error:
            print(f"CLEANUP | FAIL | {error}")
        finally:
            signal.signal(signal.SIGTERM, previous)
    for check in checks[len(results):]:
        print(f"{check.__name__} | NOT RUN")
    print(f"{results.count('PASS')} PASS, {results.count('FAIL')} FAIL, {len(checks) - len(results)} NOT RUN")
    return int(not cleanup or results != ["PASS"] * len(checks))


if __name__ == "__main__":
    raise SystemExit(main())
