from ipaddress import ip_address

import certifi
from cryptography.fernet import Fernet
from flask import request
import pytest

from deployment import DATABASE_ROLES, create_production_app


@pytest.fixture
def production_settings(monkeypatch):
    monkeypatch.setattr("deployment.parser_available", lambda: True)
    settings = {
        "CAMPUS_ENV": "production",
        "CAMPUS_TRUSTED_HOSTS": "demo.example",
        "CAMPUS_INGRESS_NETWORKS": "192.0.2.0/28",
        "FLASK_DEBUG": "0",
        "FLASK_SECRET_KEY": "synthetic-production-signing-key-for-tests",
        "SESSION_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
        "SESSION_DATABASE_SSLROOTCERT": certifi.where(),
        "SUPABASE_URL": "https://supabase.example",
        "SUPABASE_PUBLISHABLE_KEY": "synthetic-key",
        "GROQ_API_KEY": "synthetic-key",
    }
    for name, role in DATABASE_ROLES.items():
        settings[name] = f"postgresql://{role}.synthetic:fixture@database.example:5432/postgres"
    for name, value in settings.items():
        monkeypatch.setenv(name, value)


def test_production_startup_and_ingress(production_settings):
    app = create_production_app()
    observed = []

    @app.before_request
    def record_address():
        observed.append((ip_address(request.remote_addr), request.is_secure))

    client = app.test_client()
    response = client.get("/login", base_url="http://demo.example", environ_overrides={"REMOTE_ADDR": "192.0.2.4"},
                          headers={"X-Forwarded-Proto": "https", "True-Client-IP": "2001:db8::1",
                                   "X-Forwarded-For": "203.0.113.9", "X-Forwarded-Host": "different.example"})
    assert response.status_code == 200
    assert observed == [(ip_address("2001:db8::1"), True)]
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"
    cookie = response.headers["Set-Cookie"]
    assert cookie.startswith("__Host-campus_csrf=")
    assert all(flag in cookie for flag in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/"))

    assert client.get("/health", base_url="http://demo.example").json == {"status": "ok"}
    assert client.get("/health", base_url="http://different.example").status_code == 400
    assert client.get("/login", base_url="http://different.example",
                      environ_overrides={"REMOTE_ADDR": "192.0.2.4"},
                      headers={"X-Forwarded-Proto": "https", "True-Client-IP": "203.0.113.4",
                               "X-Forwarded-Host": "demo.example"}).status_code == 400


@pytest.mark.parametrize(("peer", "scheme", "client_ip"), [
    ("203.0.113.4", "https", "203.0.113.4"),
    ("192.0.2.4", "http", "203.0.113.4"),
    ("192.0.2.4", "http, https", "203.0.113.4"),
    ("192.0.2.4", "https", ""),
    ("192.0.2.4", "https", "203.0.113.4, 203.0.113.5"),
    ("192.0.2.4", "https", "fe80::1%fixture"),
])
def test_production_rejects_untrusted_or_malformed_ingress(production_settings, peer, scheme, client_ip):
    response = create_production_app().test_client().get(
        "/login", base_url="http://demo.example", environ_overrides={"REMOTE_ADDR": peer},
        headers={"X-Forwarded-Proto": scheme, "True-Client-IP": client_ip},
    )
    assert response.status_code == 403 and "Set-Cookie" not in response.headers


@pytest.mark.parametrize(("setting", "invalid", "error"), [
    ("CAMPUS_INGRESS_NETWORKS", "0.0.0.0/0", "CAMPUS_INGRESS_NETWORKS"),
    ("CAMPUS_INGRESS_NETWORKS", "", "CAMPUS_INGRESS_NETWORKS"),
    ("CAMPUS_TRUSTED_HOSTS", ".example", "CAMPUS_TRUSTED_HOSTS"),
    ("CAMPUS_ENV", "development", "CAMPUS_ENV"),
    ("FLASK_DEBUG", "1", "production configuration"),
    ("SESSION_DATABASE_SSLROOTCERT", "relative.pem", "SESSION_DATABASE_SSLROOTCERT"),
    ("SESSION_ENCRYPTION_KEY", "private-test-value", "SESSION_ENCRYPTION_KEY"),
    ("AI_DATABASE_URL", "postgresql://postgres:private-test-value@db.example:5432/postgres", "AI_DATABASE_URL"),
    ("CHAT_DATABASE_URL", "postgresql://bad:private-test-value@db.example:bad/postgres", "CHAT_DATABASE_URL"),
])
def test_production_boot_rejects_bad_settings_without_values(production_settings, monkeypatch, setting, invalid, error):
    monkeypatch.setenv(setting, invalid)
    with pytest.raises(RuntimeError, match=error) as failure:
        create_production_app()
    assert "private-test-value" not in str(failure.value)


def test_production_boot_requires_supported_pdf_parser(production_settings, monkeypatch):
    monkeypatch.setattr("deployment.parser_available", lambda: False)
    with pytest.raises(RuntimeError, match="supported pypdf version"):
        create_production_app()
