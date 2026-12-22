from contextlib import contextmanager
import re
from time import time
from uuid import UUID

from cryptography.fernet import Fernet
import pytest

from app import create_app
from app.auth_service import AccessDenied, AuthUnavailable, Credentials, Profile
from app.session_service import session_hash


STUDENT_ID = UUID("11111111-1111-4111-8111-111111111111")
ADMIN_ID = UUID("22222222-2222-4222-8222-222222222222")
HOST = "https://campus.test"


class MemorySessionStore:
    def __init__(self):
        self.rows = {}
        self.attempts = {}
        self.unavailable = False

    def _check(self):
        if self.unavailable:
            raise AuthUnavailable()

    def allow_login(self, address):
        self._check()
        self.attempts[address] = self.attempts.get(address, 0) + 1
        return self.attempts[address] <= 10

    def cleanup(self):
        self._check()
        self.rows = {key: row for key, row in self.rows.items() if row[2] > time()}

    def rotate(self, old_hash, new_hash, user_id, encrypted, ttl):
        self._check()
        self.rows.pop(old_hash, None)
        self.rows[new_hash] = (user_id, encrypted, time() + ttl)

    def revoke(self, digest):
        self._check()
        self.rows.pop(digest, None)

    @contextmanager
    def locked(self, digest):
        self._check()
        row = self.rows.get(digest)

        def replace(encrypted):
            self.rows[digest] = (row[0], encrypted, row[2])

        def discard():
            self.revoke(digest)

        yield row if row and row[2] > time() else None, replace, discard


class FakeAuth:
    def __init__(self):
        self.profiles = {
            STUDENT_ID: Profile(STUDENT_ID, "Synthetic Student", "student"),
            ADMIN_ID: Profile(ADMIN_ID, "Synthetic Administrator", "admin"),
        }
        self.expiry = int(time() + 3600)
        self.refreshes = 0
        self.unavailable = False

    def sign_in(self, email, password):
        if email not in ("student01@campus.example", "admin@campus.example") or password != "fixture-password":
            raise AccessDenied()
        uid = ADMIN_ID if email.startswith("admin") else STUDENT_ID
        return Credentials(str(uid), "synthetic-refresh-token", self.expiry)

    def profile(self, credentials, expected_id=None):
        if self.unavailable:
            raise AuthUnavailable()
        uid = UUID(credentials.access_token)
        if uid not in self.profiles or (expected_id and uid != expected_id):
            raise AccessDenied()
        return self.profiles[uid]

    def refresh(self, credentials):
        self.refreshes += 1
        return Credentials(credentials.access_token, "synthetic-rotated-refresh", int(time() + 3600))


@pytest.fixture
def setup():
    store, auth = MemorySessionStore(), FakeAuth()
    app = create_app({
        "TESTING": True, "SECRET_KEY": "test-signing-key" * 3,
        "SESSION_ENCRYPTION_KEY": Fernet.generate_key(),
        "CAMPUS_AUTH_ALLOWED": True, "CAMPUS_DEVELOPMENT": False,
        "TRUSTED_HOSTS": ["campus.test"], "SESSION_COOKIE_SECURE": True,
        "SESSION_COOKIE_NAME": "__Host-campus_session", "CSRF_COOKIE_NAME": "__Host-campus_csrf",
    }, session_store=store, auth_service=auth)
    return app, store, auth


def csrf(response):
    return re.search(rb'name="csrf_token" value="([^"]+)"', response.data)[1].decode()


def sign_in(client, email="student01@campus.example", password="fixture-password", **other):
    token = csrf(client.get("/login", base_url=HOST))
    return client.post("/login?next=https://other.test/", base_url=HOST, data={
        "email": email, "password": password, "csrf_token": token, **other,
    })


def session_cookie(client):
    return client.get_cookie("__Host-campus_session", domain="campus.test")


def replay(app, token, path="/student"):
    client = app.test_client()
    client.set_cookie("__Host-campus_session", token, domain="campus.test")
    return client.get(path, base_url=HOST)


def test_guest_surface(setup):
    client = setup[0].test_client()
    assert client.get("/", base_url=HOST).status_code == 200
    assert b'/login' in client.get("/", base_url=HOST).data
    assert client.get("/health", base_url=HOST).json == {"status": "ok"}
    assert client.get("/login", base_url=HOST).status_code == 200
    for path in ("/student", "/admin"):
        assert client.get(path, base_url=HOST).location == "/login"


def test_student_login_ignores_role_and_redirect_inputs(setup):
    app, store, _ = setup
    client = app.test_client()
    response = sign_in(client, role="admin", next="//other.test")
    assert response.status_code == 303
    assert response.location == "/student"
    token = session_cookie(client).value
    assert token not in store.rows
    assert store.rows[session_hash(token)][0] == STUDENT_ID
    assert "synthetic-refresh-token" not in store.rows[session_hash(token)][1]
    assert "synthetic-refresh-token" not in str(response.headers)
    assert client.get("/student", base_url=HOST).status_code == 200
    assert client.get("/admin?role=admin", base_url=HOST).status_code == 403


def test_admin_login_has_no_student_impersonation(setup):
    client = setup[0].test_client()
    assert sign_in(client, email="admin@campus.example").location == "/admin"
    assert client.get("/admin", base_url=HOST).status_code == 200
    assert client.get("/student?user_id=" + str(STUDENT_ID), base_url=HOST).status_code == 403


def test_authentication_failures_have_same_message(setup):
    app, store, auth = setup
    client = app.test_client()
    bad_password = sign_in(client, password="wrong")
    del auth.profiles[STUDENT_ID]
    missing_profile = sign_in(client)
    assert bad_password.status_code == missing_profile.status_code == 401
    for response in (bad_password, missing_profile):
        assert b"Unable to sign in with those credentials." in response.data
    assert not store.rows
    assert not session_cookie(client)


def test_deactivated_profile_revokes_existing_session(setup):
    app, store, auth = setup
    client = app.test_client()
    sign_in(client)
    token = session_cookie(client).value
    del auth.profiles[STUDENT_ID]
    assert replay(app, token).location == "/login"
    assert not store.rows


def test_csrf_and_post_only_logout(setup):
    client = setup[0].test_client()
    token = csrf(client.get("/login", base_url=HOST))
    assert client.post("/login", base_url=HOST).status_code == 400
    other_browser = setup[0].test_client()
    assert other_browser.post("/login", data={"csrf_token": token}, base_url=HOST).status_code == 400
    sign_in(client)
    assert client.get("/logout", base_url=HOST).status_code == 405
    assert client.post("/logout", base_url=HOST, data={"csrf_token": token}).status_code == 400
    assert client.get("/student", base_url=HOST).status_code == 200


def test_rotation_and_logout_reject_replays(setup):
    app, store, _ = setup
    client = app.test_client()
    sign_in(client)
    old = session_cookie(client).value
    sign_in(client)
    new = session_cookie(client).value
    assert old != new
    assert replay(app, old).location == "/login"
    token = csrf(client.get("/student", base_url=HOST))
    response = client.post("/logout", base_url=HOST, data={"csrf_token": token})
    assert response.location == "/"
    assert not session_cookie(client)
    assert not store.rows
    assert replay(app, new).location == "/login"


def test_expired_local_session_is_denied(setup):
    app, store, _ = setup
    client = app.test_client()
    sign_in(client)
    cookie = session_cookie(client).value
    digest = session_hash(cookie)
    uid, encrypted, _ = store.rows[digest]
    store.rows[digest] = (uid, encrypted, time() - 1)
    assert replay(app, cookie).location == "/login"


def test_access_token_refresh_replaces_encrypted_pair_once(setup):
    app, store, auth = setup
    auth.expiry = int(time() + 5)
    client = app.test_client()
    sign_in(client)
    digest = session_hash(session_cookie(client).value)
    _, initial, expires = store.rows[digest]
    for _ in range(2):
        assert client.get("/student", base_url=HOST).status_code == 200
    _, updated, new_expiry = store.rows[digest]
    assert updated != initial
    assert new_expiry == expires
    assert auth.refreshes == 1


def test_uncertain_refresh_revokes_local_session(setup):
    app, store, auth = setup
    auth.expiry = int(time() + 5)
    client = app.test_client()
    sign_in(client)
    auth.unavailable = True
    assert client.get("/student", base_url=HOST).status_code == 503
    assert not store.rows


def test_storage_failure_fails_closed(setup):
    app, store, _ = setup
    client = app.test_client()
    sign_in(client)
    token = csrf(client.get("/student", base_url=HOST))
    store.unavailable = True
    assert client.get("/student", base_url=HOST).status_code == 503
    assert sign_in(client).status_code == 503
    assert client.post("/logout", base_url=HOST, data={"csrf_token": token}).status_code == 503
    assert not session_cookie(client)


def test_cookie_security_attributes(setup):
    client = setup[0].test_client()
    login_page = client.get("/login", base_url=HOST)
    response = sign_in(client)
    for header in (login_page.headers["Set-Cookie"], response.headers.getlist("Set-Cookie")[0]):
        assert "Secure" in header
        assert "HttpOnly" in header
        assert "SameSite=Lax" in header
        assert "Path=/" in header
        assert "Domain=" not in header
    assert response.headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert client.get("/login", base_url="http://campus.test",
                      headers={"X-Forwarded-Proto": "https"}).status_code == 403


def test_login_rate_limit_ignores_forwarding_headers(setup):
    app, store, _ = setup
    first = app.test_client()
    token = csrf(first.get("/login", base_url=HOST))
    for i in range(10):
        assert first.post("/login", base_url=HOST, headers={"X-Forwarded-For": f"192.0.2.{i}"}, data={
            "email": "student01@campus.example", "password": "wrong", "csrf_token": token,
        }).status_code == 401
    second = app.test_client()
    assert sign_in(second).status_code == 429
    assert len(store.attempts) == 1


def test_development_requires_loopback(monkeypatch):
    monkeypatch.setenv("CAMPUS_ENV", "development")
    monkeypatch.setenv("FLASK_SECRET_KEY", "loopback-tests" * 4)
    client = create_app().test_client()
    local = client.get("/login", base_url="http://127.0.0.1:5000")
    assert local.status_code == 200
    assert "Secure" not in local.headers["Set-Cookie"]
    assert client.get("/login", base_url="http://127.0.0.1:5000",
                      environ_overrides={"REMOTE_ADDR": "192.0.2.2"}).status_code == 403
    assert client.get("/login", base_url="http://other.test").status_code == 400


def test_production_security_defaults_and_required_configuration(monkeypatch):
    monkeypatch.setenv("CAMPUS_ENV", "production")
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.delenv("CAMPUS_TRUSTED_HOSTS", raising=False)
    monkeypatch.setenv("FLASK_SECRET_KEY", "production-fixture" * 3)
    unconfigured = create_app()
    assert unconfigured.debug is False
    assert unconfigured.test_client().get("/login", base_url=HOST).status_code == 503

    monkeypatch.setenv("CAMPUS_TRUSTED_HOSTS", "campus.test")
    client = create_app().test_client()
    response = client.get("/login", base_url=HOST)
    assert response.status_code == 200
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"
    assert response.headers["Set-Cookie"].startswith("__Host-campus_csrf=")
    assert "; Secure" in response.headers["Set-Cookie"]
    assert client.get("/login", base_url="https://other.test").status_code == 400
    assert client.get("/login", base_url="http://campus.test").status_code == 403

    monkeypatch.setenv("FLASK_SECRET_KEY", "short")
    assert create_app().test_client().get("/login", base_url=HOST).status_code == 503
    monkeypatch.setenv("FLASK_DEBUG", "1")
    with pytest.raises(ValueError, match="debug mode must be disabled"):
        create_app()


def test_throttle_rejects_before_auth_exchange(setup, monkeypatch):
    app, _, auth = setup
    calls = []

    def sign_in(*args):
        calls.append(args)
        raise AssertionError("Sign-in should not reach Supabase")

    monkeypatch.setattr(auth, "sign_in", sign_in)
    client = app.test_client()
    token = csrf(client.get("/login", base_url=HOST))
    for _ in range(10):
        result = client.post("/login", base_url=HOST, data={"csrf_token": token, "email": "invalid"})
        assert result.status_code == 401
    blocked = client.post("/login", base_url=HOST, data={
        "csrf_token": token, "email": "student01@campus.example", "password": "fixture-password",
    })
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"] == "900"
    assert calls == []
