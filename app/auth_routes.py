from hmac import digest
from ipaddress import ip_address
import re

from flask import Blueprint, current_app, g, make_response, redirect, render_template, request, url_for

from .admin_routes import render_overview
from .auth_service import AccessDenied, AuthUnavailable
from .authorization import (
    CSRF_TTL, browser_session, clear_cookie, csrf_token, require_auth_configuration, require_role, set_cookie,
)


auth = Blueprint("auth", __name__)
LOGIN_ERROR = "Unable to sign in with those credentials."
UNAVAILABLE = "Sign-in is temporarily unavailable."


def _render_form(template, status=200, **context):
    token = csrf_token()
    response = make_response(render_template(template, csrf_token=token, **context), status)
    set_cookie(response, "CSRF_COOKIE_NAME", token, CSRF_TTL)
    return response


def _peer_hash():
    try:
        peer = ip_address(request.remote_addr or "")
    except ValueError:
        raise AuthUnavailable() from None
    if peer.version == 6 and peer.ipv4_mapped:
        peer = peer.ipv4_mapped
    return digest(current_app.secret_key.encode(), f"campus-login-ip:{peer}".encode(), "sha256").hex()


@auth.route("/login", methods=["GET", "POST"])
def login():
    require_auth_configuration()
    if request.method == "GET":
        return _render_form("login.html")

    sessions = current_app.extensions["campus_sessions"]
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    try:
        if not sessions.store.allow_login(_peer_hash()):
            response = _render_form("login.html", 429, error="Too many attempts. Try again later.")
            response.headers["Retry-After"] = "900"
            return response
        sessions.store.cleanup()
        if (len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)
                or not 1 <= len(password.encode()) <= 1024 or "\x00" in password):
            raise AccessDenied()
        token, profile = sessions.login(email, password, browser_session())
    except AccessDenied:
        return _render_form("login.html", 401, error=LOGIN_ERROR)
    except AuthUnavailable:
        return _render_form("login.html", 503, error=UNAVAILABLE)

    response = redirect(url_for(f"auth.{profile.role}"), code=303)
    set_cookie(response, "SESSION_COOKIE_NAME", token, current_app.config["SESSION_TTL_SECONDS"])
    clear_cookie(response, "CSRF_COOKIE_NAME")
    clear_cookie(response, "DEMO_COOKIE_NAME")
    return response


@auth.post("/logout")
def logout():
    try:
        current_app.extensions["campus_sessions"].revoke(browser_session())
        response = redirect(url_for("main.home"), code=303)
    except AuthUnavailable:
        response = make_response(render_template(
            "auth_error.html", message="The server could not confirm sign-out. Contact the operator if this persists."
        ), 503)
    clear_cookie(response, "SESSION_COOKIE_NAME")
    clear_cookie(response, "CSRF_COOKIE_NAME")
    clear_cookie(response, "DEMO_COOKIE_NAME")
    return response


@auth.get("/student")
@require_role("student")
def student():
    return _render_form("dashboard.html", heading="Student dashboard", profile=g.profile)


@auth.get("/admin")
@require_role("admin")
def admin():
    return render_overview()
