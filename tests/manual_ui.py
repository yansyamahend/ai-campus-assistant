"""Opt-in loopback browser review. See docs/BROWSER_ACCEPTANCE.md."""

from secrets import token_urlsafe

import httpx
import psycopg
import pytest
from werkzeug.serving import make_server

from test_academic_chat import academic_fixture
from test_academic_m3 import m3
from test_admin import admin_fixture
from test_ai_chat import chat_fixture
from test_auth import csrf, setup
from test_conversation_history import history
from test_pdf_tutor import make_pdf, quiz, reply
from test_reminders import reminder_api


@pytest.fixture(params=["chat", "admin", "quiz"])
def review_site(request, monkeypatch, tmp_path):
    workspace = request.param
    def offline(*args, **kwargs):
        raise AssertionError("External transport is disabled for browser review")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", offline)
    monkeypatch.setattr(psycopg, "connect", offline)
    if workspace == "chat":
        state = request.getfixturevalue("reminder_api")
        request.getfixturevalue("history")
    elif workspace == "admin":
        state = request.getfixturevalue("admin_fixture")
    else:
        state = request.getfixturevalue("chat_fixture")
        pdf = tmp_path / "momentum.pdf"
        pdf.write_bytes(make_pdf())
        reply(state, quiz(5))
        print(f"Choose five quiz questions and use the synthetic PDF at {pdf}", flush=True)

    app = state.app
    app.config.update(TESTING=False, TRUSTED_HOSTS=["127.0.0.1"], SECRET_KEY=token_urlsafe(48))
    return workspace, app


def test_fixture_pages(review_site):
    workspace, app = review_site
    client = app.test_client()
    origin = "https://127.0.0.1:8765"
    role_page = "/admin" if workspace == "admin" else "/student"
    response = client.get("/login", base_url=origin)
    def check_theme(page):
        assert b'<label class="theme-control">Theme' in page.data
        assert b'<select id="theme-choice"' in page.data
        for choice in (b"system", b"light", b"dark"):
            assert b'<option value="' + choice + b'">' in page.data
        assert b'/static/theme.js' in page.data

    check_theme(response)
    email = "admin@campus.example" if workspace == "admin" else "student01@campus.example"
    login = client.post("/login", base_url=origin, data={
        "csrf_token": csrf(response), "email": email, "password": "fixture-password",
    })
    assert login.status_code == 303 and login.location == role_page
    pages = [role_page, "/"]
    if workspace == "chat":
        pages.append("/reminders")
    if workspace == "quiz":
        pages.append("/tutor")
    for path in pages:
        page = client.get(path, base_url=origin)
        assert page.status_code == 200
        check_theme(page)
        assert b'href="#main-content"' in page.data and b'id="main-content"' in page.data
        assert page.headers["Content-Security-Policy"]


def test_preview(review_site):
    _, app = review_site
    # Use the normal HTTPS cookie and CSRF paths with a disposable local certificate.
    with make_server("127.0.0.1", 8765, app, ssl_context="adhoc") as server:
        print("Open https://127.0.0.1:8765 in the review browser. Ctrl+C ends the fixture.", flush=True)
        server.serve_forever()
