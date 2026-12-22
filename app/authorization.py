from functools import wraps
from hmac import compare_digest
from ipaddress import ip_address
import secrets

from flask import abort, current_app, g, redirect, request, url_for
from itsdangerous import BadData, URLSafeTimedSerializer

from .auth_service import AccessDenied, AuthUnavailable
from .session_service import session_hash


CSRF_TTL = 1800


def browser_session():
    return request.cookies.get(current_app.config["SESSION_COOKIE_NAME"])


def require_auth_configuration():
    config = current_app.config
    if config["CAMPUS_DEVELOPMENT"]:
        try:
            loopback = ip_address(request.remote_addr or "").is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            abort(403)
    elif not request.is_secure:
        abort(403, "Sign-in requires HTTPS.")
    secret = config["SECRET_KEY"]
    if not config["CAMPUS_AUTH_ALLOWED"] or not secret or len(secret) < 32:
        abort(503, "Sign-in is temporarily unavailable.")


def _csrf_serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="campus-form-csrf-v1")


def _csrf_valid(token):
    if not token or len(token) > 512:
        return False
    try:
        payload = _csrf_serializer().loads(token, max_age=CSRF_TTL)
        return isinstance(payload, dict) and payload.get("session") == session_hash(browser_session())
    except BadData:
        return False


def csrf_token(*, rotate=False):
    require_auth_configuration()
    token = request.cookies.get(current_app.config["CSRF_COOKIE_NAME"])
    if not rotate and _csrf_valid(token):
        return token
    return _csrf_serializer().dumps({
        "nonce": secrets.token_urlsafe(32), "session": session_hash(browser_session()),
    })


def set_cookie(response, name, value, max_age):
    response.set_cookie(
        current_app.config[name], value, max_age=max_age, secure=current_app.config["SESSION_COOKIE_SECURE"],
        httponly=True, samesite="Lax", path="/",
    )


def clear_cookie(response, name):
    set_cookie(response, name, "", 0)


def protect_unsafe_requests():
    if request.method in {"GET", "HEAD", "OPTIONS", "TRACE"}:
        return
    require_auth_configuration()
    cookie = request.cookies.get(current_app.config["CSRF_COOKIE_NAME"])
    # Authenticate tutor uploads before parsing the larger multipart body.
    supplied = request.headers.get("X-CSRF-Token", "")
    if not request.is_json and request.endpoint != "tutor.process":
        supplied = request.form.get("csrf_token", "") or supplied
    if not _csrf_valid(cookie) or not compare_digest(cookie.encode(), supplied.encode()):
        abort(400, "The form expired or could not be verified. Reload the page and try again.")


def require_role(role):
    def decorate(view):
        @wraps(view)
        def authorized(*args, **kwargs):
            token = browser_session()
            if not session_hash(token):
                return redirect(url_for("auth.login"), code=303)
            require_auth_configuration()
            try:
                g.profile = current_app.extensions["campus_sessions"].resolve(token)
            except AccessDenied:
                response = redirect(url_for("auth.login"), code=303)
                clear_cookie(response, "SESSION_COOKIE_NAME")
                clear_cookie(response, "CSRF_COOKIE_NAME")
                return response
            except AuthUnavailable:
                abort(503, "Sign-in is temporarily unavailable.")
            if g.profile.role != role:
                abort(403)
            return view(*args, **kwargs)
        return authorized
    return decorate
