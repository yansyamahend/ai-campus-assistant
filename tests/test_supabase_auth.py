from time import time

import httpx
import pytest

from app.auth_service import AccessDenied, SupabaseAuth
from app import create_app


USER_ID = "11111111-1111-4111-8111-111111111111"
KEY = "sb_publishable_fixture"
USER = {
    "id": USER_ID, "aud": "authenticated", "email": "student01@campus.example",
    "app_metadata": {"role": "admin"}, "user_metadata": {"role": "admin"},
    "created_at": "2026-01-01T00:00:00Z",
}


@pytest.mark.parametrize("active", [True, False, None])
def test_sdk_verifies_user_and_reads_scoped_profile(monkeypatch, active):
    httpx_client = httpx.Client
    calls = []

    def request_handler(request):
        calls.append(request.url.path)
        assert request.headers["apikey"] == KEY
        if request.url.path.endswith("/token"):
            assert "Authorization" not in request.headers
            return httpx.Response(200, json={
                "access_token": "fake-user-access", "refresh_token": "fake-user-refresh",
                "expires_at": int(time()) + 3600, "expires_in": 3600,
                "token_type": "bearer", "user": USER,
            })
        assert request.headers["Authorization"] == "Bearer fake-user-access"
        if request.url.path.endswith("/user"):
            return httpx.Response(200, json=USER)
        assert request.url.params["id"] == f"eq.{USER_ID}"
        return httpx.Response(200, json=[] if active is None else [{
            "id": USER_ID, "role": "student", "is_active": active, "full_name": "Synthetic Student",
        }])

    def client_factory(**kwargs):
        return httpx_client(transport=httpx.MockTransport(request_handler), **kwargs)

    monkeypatch.setattr("app.auth_service.httpx.Client", client_factory)
    app = create_app({"SUPABASE_URL": "https://fixture.supabase.co", "SUPABASE_PUBLISHABLE_KEY": KEY})
    service = SupabaseAuth()
    with app.test_request_context():
        first_client = service.client
        credentials = service.sign_in(USER["email"], "mock-password")
        if active:
            assert service.profile(credentials).role == "student"
        else:
            with pytest.raises(AccessDenied):
                service.profile(credentials)
        assert service.client is first_client
    with app.test_request_context():
        assert service.client is not first_client
    assert calls == ["/auth/v1/token", "/auth/v1/user", "/rest/v1/profiles"]
