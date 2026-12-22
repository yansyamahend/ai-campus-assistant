from hmac import compare_digest
import secrets

from flask import current_app, request
from itsdangerous import BadData, URLSafeTimedSerializer

from .ai_quota import subject_hash
from .authorization import CSRF_TTL, browser_session, set_cookie
from .session_service import session_hash


GUEST_TTL = 7 * 86400
# The demo is bound to the CSRF token issued on entry.
DEMO_TTL = CSRF_TTL


def _serializer(salt):
    return URLSafeTimedSerializer(current_app.secret_key, salt=salt)


def guest_id():
    value = request.cookies.get(current_app.config["AI_GUEST_COOKIE_NAME"], "")
    if value and len(value) <= 160:
        try:
            token = _serializer("campus-ai-guest-v1").loads(value, max_age=GUEST_TTL)
            if isinstance(token, str) and session_hash(token):
                return token
        except BadData:
            pass
    return None


def start_guest(response):
    token = _serializer("campus-ai-guest-v1").dumps(secrets.token_urlsafe(32))
    set_cookie(response, "AI_GUEST_COOKIE_NAME", token, None)


def demo_cookie():
    return request.cookies.get(current_app.config["DEMO_COOKIE_NAME"])


def _demo_binding(guest, csrf):
    return subject_hash("demo-browser", f"{guest}:{csrf}")


def active_demo(guest, csrf):
    token = demo_cookie()
    if browser_session() is not None or not guest or not csrf or not token or len(token) > 192:
        return None
    try:
        signed = _serializer("campus-demo-v1").loads(token, max_age=DEMO_TTL)
        binding = _demo_binding(guest, csrf)
        if isinstance(signed, str) and signed.isascii() and compare_digest(signed, binding):
            return binding
    except BadData:
        pass
    return None


def start_demo(response, guest, csrf):
    token = _serializer("campus-demo-v1").dumps(_demo_binding(guest, csrf))
    set_cookie(response, "DEMO_COOKIE_NAME", token, DEMO_TTL)
