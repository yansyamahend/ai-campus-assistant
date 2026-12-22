from contextlib import ExitStack
from time import time
from unittest.mock import Mock

from cryptography.fernet import Fernet
from flask import Response
import httpx
import pytest

from app import create_app
from scripts import security_testing as runner
from test_admin import admin_fixture, article, logged, post
from test_auth import HOST, setup


def test_scoped_clients_keep_distinct_auth_and_capture_real_http_outcomes(monkeypatch):
    auth_users = {
        email: {
            "id": f"11111111-1111-4111-8111-{index:012d}", "aud": "authenticated", "email": email,
            "app_metadata": {runner.MARKER: email}, "user_metadata": {},
            "created_at": "2026-01-01T00:00:00Z",
        }
        for index, email in enumerate(runner.STUDENTS)
    }
    key = "sb_publishable_fixture"
    tokens = {f"access-for-{index}": user for index, user in enumerate(auth_users.values())}
    authorizations = []

    def handle(request):
        assert request.headers["apikey"] == key
        authorization = request.headers.get("Authorization")
        if request.url.path.endswith("/token"):
            assert authorization is None
            user = next(user for email, user in auth_users.items() if email.encode() in request.content)
            token = next(token for token, candidate in tokens.items() if candidate == user)
            return httpx.Response(200, json={
                "access_token": token, "refresh_token": f"refresh-for-{token}",
                "expires_in": 3600, "expires_at": int(time()) + 3600, "token_type": "bearer", "user": user,
            })
        if request.url.path.endswith("/logout"):
            assert request.url.params["scope"] == "local"
            assert authorization.removeprefix("Bearer ") in tokens
            return httpx.Response(204)
        authorizations.append(authorization)
        if request.headers.get("Accept-Profile") == "campus_private":
            return httpx.Response(406, json={"code": "PGRST106", "message": "Schema unavailable"})
        if authorization is None:
            return httpx.Response(401, json={"code": "42501", "message": "Permission denied"})
        user = tokens[authorization.removeprefix("Bearer ")]
        if request.url.path.endswith("/user"):
            return httpx.Response(200, json=user)
        if request.url.params["id"] == f"eq.{user['id']}":
            return httpx.Response(200, json=[{"id": user["id"], "role": "student", "is_active": True}])
        return httpx.Response(200, json=[])

    httpx_client = httpx.Client
    monkeypatch.setattr("app.auth_service.httpx.Client",
                        lambda **kwargs: httpx_client(transport=httpx.MockTransport(handle), **kwargs))
    app = create_app({"SUPABASE_URL": "https://fixture.supabase.co", "SUPABASE_PUBLISHABLE_KEY": key})
    with ExitStack() as resources:
        first, second, guest = [runner.ScopedApi(app, resources) for _ in range(3)]
        first.authenticate(runner.STUDENTS[0], "synthetic test password")
        second.authenticate(runner.STUDENTS[1], "synthetic test password")
        target = {"id": first.uid}
        runner.one(first.read("profiles", target), "own profile")
        runner.empty(second.read("profiles", target), "foreign profile")
        assert runner.denied(guest.read("profiles", target), "guest profile") == "HTTP 401 (42501)"
        private = first.read("server_sessions", {}, schema="campus_private")
        assert runner.denied(private, "private table", hidden_schema=True) == "HTTP 406 (PGRST106)"
        assert authorizations[-4:] == ["Bearer access-for-0", "Bearer access-for-1", None, "Bearer access-for-0"]
        runner.cleanup_direct([first, second, guest])


@pytest.mark.parametrize("result", [
    runner.ApiResult(401, [], "PGRST301"),
    runner.ApiResult(404, [], "PGRST205"),
    runner.ApiResult(429, []),
    runner.ApiResult(503, []),
    runner.ApiResult(200, [{"id": "visible"}]),
    runner.ApiResult(204, []),
])
def test_unexpected_responses_do_not_pass_denial_checks(result):
    with pytest.raises(runner.CheckFailed):
        runner.denied(result, "fixture write", zero_rows=True, hidden_schema=True)


def test_ambiguous_fixture_insert_still_registers_exact_cleanup_filter():
    api = Mock()
    api.read.return_value = runner.ApiResult(200, [])
    api.execute.side_effect = [OSError("synthetic connection failure"), runner.ApiResult(200, [])]
    fixtures = runner.Fixtures()
    filters = {"user_id": "fixture-user", "title": fixtures.marker}
    with pytest.raises(OSError):
        fixtures.create(api, "conversations", {"title": fixtures.marker}, filters)
    fixtures.cleanup()
    assert api.execute.call_args.args[1] == filters
    api.read.assert_called_with("conversations", filters)


def test_conversation_fixture_requires_direct_denial_and_a_flask_append():
    fixtures, browsers = Mock(), Mock()
    apis = {}
    for index, email in enumerate(runner.STUDENTS):
        api = apis[email] = Mock(uid=f"student-{index}")
        api.execute.return_value = runner.ApiResult(403, [], "42501")
        api.read.side_effect = [
            runner.ApiResult(200, []), runner.ApiResult(200, [{"id": f"conversation-{index}"}]),
            runner.ApiResult(200, [{"id": f"assistant-{index}", "kind": "academic",
                                    "content": "Use My academic records for a fresh lookup."}]),
            runner.ApiResult(200, [{"id": f"user-{index}"}]),
        ]
    fixtures.create.side_effect = [{"id": f"conversation-{index}"} for index in range(2)]
    chats = {}
    runner.create_chats(fixtures, apis, browsers, chats)
    for index, email in enumerate(runner.STUDENTS):
        assert chats[email] == (f"conversation-{index}", f"assistant-{index}")
        assert [call.args[0]["role"] for call in apis[email].client.table.return_value.insert.call_args_list] == [
            "user", "assistant",
        ]
    assert browsers.save_academic_marker.call_count == 2


@pytest.mark.parametrize("responses, fixtures_requested, writes_confirmed, expected_exit", [
    (["DECLINE"], False, False, 2),
    (["TEST fixture"], False, False, 0),
    (["TEST fixture", "DECLINE"], True, False, 0),
    (["TEST fixture", "WRITE FIXTURES"], True, True, 0),
])
def test_confirmation_precedes_passwords_and_live_requests(
    monkeypatch, capsys, responses, fixtures_requested, writes_confirmed, expected_exit,
):
    monkeypatch.setattr(runner.logging, "disable", Mock())
    monkeypatch.setattr(runner.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(runner, "live_project", lambda _: "fixture")
    prompts = iter(responses)
    monkeypatch.setattr("builtins.input", lambda _: next(prompts))
    password_prompt = Mock(return_value="synthetic hidden password")
    execute = Mock()
    monkeypatch.setattr(runner, "getpass", password_prompt)
    monkeypatch.setattr(runner, "run_live", execute)
    assert runner.main(["--fixtures"] if fixtures_requested else []) == expected_exit
    if expected_exit == 2:
        password_prompt.assert_not_called()
        execute.assert_not_called()
    else:
        assert password_prompt.call_count == 3
        assert isinstance(execute.call_args.args[2], runner.Fixtures) is writes_confirmed
    output = capsys.readouterr()
    assert "synthetic hidden password" not in output.out + output.err


def test_report_suppresses_exception_details_and_fails_closed(capsys):
    report = runner.Report()

    def fail():
        raise OSError("synthetic sensitive diagnostic")

    assert not report.run("API-01", fail)
    assert report.finish() == 1
    output = capsys.readouterr().out
    assert "synthetic sensitive diagnostic" not in output
    assert "Unexpected operation failure (details suppressed) | FAIL" in output
    assert "Run stopped before this check | SKIPPED" in output


def test_live_preflight_rejects_mismatched_project_and_privileged_key():
    app = create_app({
        "CAMPUS_DEVELOPMENT": True,
        "SECRET_KEY": "test-signing-key" * 3,
        "SUPABASE_URL": "https://fixture.supabase.co",
        "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_fixture",
        "SESSION_DATABASE_URL": "postgresql://campus_session_app.fixture:mock@region.pooler.supabase.com:5432/postgres",
        "SESSION_DATABASE_SSLROOTCERT": "/fixture/ca.pem",
        "SESSION_ENCRYPTION_KEY": Fernet.generate_key(),
    })
    assert runner.live_project(app) == "fixture"
    app.config["SUPABASE_URL"] = "https://otherproject.supabase.co"
    with pytest.raises(runner.CheckFailed, match="same project's dedicated session database"):
        runner.live_project(app)
    app.config["SUPABASE_PUBLISHABLE_KEY"] = "sb_secret_fixture"
    with pytest.raises(runner.CheckFailed, match="publishable key"):
        runner.live_project(app)


@pytest.mark.parametrize("field", ["csrf_token", "ticket"])
def test_form_token_accepts_different_attribute_orders_and_matching_repeats(field):
    page = Response(f"""
        <!-- <input name="{field}" value="comment"> -->
        <form><input name="{field}" type="hidden" value="fixture&amp;token"></form>
        <form><input value='fixture&amp;token' name='{field}' type='hidden' /></form>
    """, mimetype="text/html")
    assert runner._form_token(page, field, "test form token") == "fixture&token"


@pytest.mark.parametrize("field", ["csrf_token", "ticket"])
@pytest.mark.parametrize("markup", [
    '<div name="{field}" value="fixture"></div>',
    '<input name="{field}" type="hidden">',
    '<input name="{field}" type="hidden" value="">',
    '<input name="{field}" type="hidden" value="   ">',
    '<input name="{field}" value="fixture"><input value="different" name="{field}">',
    '<input name="{field}" value="fixture"><input name="{field}" value="">',
    '<input name="{field}" type="hidden" value="fixture" value="different">',
    '<input name="{field}" name="other" value="fixture">',
])
def test_form_token_rejects_missing_empty_or_conflicting_values(field, markup):
    page = Response(f"<form>{markup.format(field=field)}</form>", mimetype="text/html")
    with pytest.raises(runner.CheckFailed, match=r"^Expected a valid test form token in HTTP 200$"):
        runner._form_token(page, field, "test form token")


def test_runner_publishes_and_unpublishes_from_actual_admin_confirmation_forms(admin_fixture, monkeypatch):
    monkeypatch.setattr(runner, "ORIGIN", HOST)
    admin, token = logged(admin_fixture)
    path = "/admin/knowledge_base"
    before = set(admin_fixture.data["knowledge_base"])
    assert post(admin, f"{path}/new", token, **article()).status_code == 303
    identifier, = set(admin_fixture.data["knowledge_base"]) - before
    row = admin_fixture.data["knowledge_base"][identifier]
    browsers = runner.BrowserSessions(admin_fixture.app)
    browsers.clients[runner.ADMIN] = admin

    assert row["is_published"] is False
    browsers.change_publication(identifier, "publish")
    assert row["is_published"] is True
    browsers.change_publication(identifier, "unpublish")
    assert row["is_published"] is False
    assert [call[-1] for call in admin_fixture.publication_calls] == [True, False]
