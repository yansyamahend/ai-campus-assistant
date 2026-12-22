import sys
from types import ModuleType
from unittest.mock import MagicMock, Mock

import pytest

from app import create_app
from app.ai_service import ChatError
from app.auth_service import AuthUnavailable
from app.session_service import PostgresSessionStore, restricted_transaction


@pytest.fixture
def driver(monkeypatch):
    psycopg = ModuleType("psycopg")
    psycopg.connect = MagicMock()
    conninfo = ModuleType("psycopg.conninfo")
    conninfo.conninfo_to_dict = Mock(return_value={
        "user": "campus_session_app.project", "password": "fixture", "port": "5432",
        "host": "fixture.pooler.supabase.com", "dbname": "postgres",
    })
    monkeypatch.setitem(sys.modules, "psycopg", psycopg)
    monkeypatch.setitem(sys.modules, "psycopg.conninfo", conninfo)
    return psycopg.connect, conninfo.conninfo_to_dict


@pytest.fixture
def app():
    return create_app({
        "SESSION_DATABASE_URL": "postgresql://fixture",
        "SESSION_DATABASE_SSLROOTCERT": "/fixture/ca.pem",
    })


def test_session_database_uses_verified_tls_and_parameterized_rpc(driver, app):
    connect, _ = driver
    connection = connect.return_value.__enter__.return_value
    connection.execute.return_value.fetchone.side_effect = [
        ("campus_session_app", "campus_session_app"), (True,),
    ]
    with app.app_context():
        assert PostgresSessionStore().allow_login("a" * 64) is True
    assert connect.call_args.kwargs["sslmode"] == "verify-full"
    assert connect.call_args.kwargs["sslrootcert"] == "/fixture/ca.pem"
    connection.execute.assert_any_call("set local idle_in_transaction_session_timeout = '45s'")
    assert connection.execute.call_args.args == (
        "select campus_private.consume_login_attempt(%s)", ("a" * 64,),
    )


def test_session_database_rejects_privileged_credentials_or_identity(driver, app):
    connect, parse = driver
    parse.return_value["user"] = "postgres"
    with app.app_context(), pytest.raises(AuthUnavailable):
        PostgresSessionStore().revoke("a" * 64)
    connect.assert_not_called()

    parse.return_value["user"] = "campus_session_app"
    connection = connect.return_value.__enter__.return_value
    connection.execute.return_value.fetchone.return_value = ("postgres", "postgres")
    with app.app_context(), pytest.raises(AuthUnavailable):
        PostgresSessionStore().revoke("a" * 64)
    assert connection.execute.call_args.args == ("select session_user, current_user",)


def test_session_database_logs_only_operation_and_sqlstate(driver, app, caplog):
    class DriverFailure(Exception):
        sqlstate = "55P03"

    connect, _ = driver
    connection = connect.return_value.__enter__.return_value
    identity = Mock()
    identity.fetchone.return_value = ("campus_session_app", "campus_session_app")
    connection.execute.side_effect = [
        Mock(), Mock(), Mock(), identity,
        DriverFailure("postgresql://private-fixture:synthetic-password@fixture.invalid/fixture"),
    ]
    with app.app_context(), pytest.raises(AuthUnavailable):
        PostgresSessionStore().revoke("a" * 64)
    assert caplog.messages == ["Database operation failed operation=session.revoke phase=statement "
                               "reason=lock_timeout_or_unavailable code=55P03"]
    assert caplog.records[0].exc_info is None


def test_restricted_transaction_preserves_declared_application_errors(driver, caplog):
    connect, _ = driver
    connection = connect.return_value.__enter__.return_value
    connection.execute.return_value.fetchone.return_value = ("campus_session_app", "campus_session_app")
    with pytest.raises(ChatError, match="Synthetic conflict"):
        with restricted_transaction(
            "postgresql://fixture", "/fixture/ca.pem", "campus_session_app",
            operation="fixture.transaction", passthrough=(ChatError,),
        ):
            raise ChatError("Synthetic conflict", 409)
    assert not caplog.messages


@pytest.mark.parametrize("phase,code,reason", [
    ("connection", None, "connection_failure"),
    ("connection", "08006", "connection_failure"),
    ("statement", "57014", "statement_timeout_or_cancel"),
    ("commit", "40001", "transaction_failure"),
])
def test_session_resolve_database_failure_diagnostics(driver, app, caplog, phase, code, reason):
    class DriverFailure(Exception):
        sqlstate = code

    connect, _ = driver
    connection = connect.return_value.__enter__.return_value
    connection.execute.return_value.fetchone.return_value = ("campus_session_app", "campus_session_app")
    error = DriverFailure("private host, DSN and SQL diagnostic")
    if phase == "connection":
        connect.side_effect = error
    elif phase == "commit":
        connect.return_value.__exit__.side_effect = error

    with app.app_context(), pytest.raises(AuthUnavailable):
        with PostgresSessionStore().transaction("session.resolve"):
            if phase == "statement":
                raise error
    assert caplog.messages == [
        f"Database operation failed operation=session.resolve phase={phase} reason={reason} code={code or 'unavailable'}"
    ]
    assert connect.call_count == 1 and "private host" not in caplog.text
