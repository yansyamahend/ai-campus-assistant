from flask import Blueprint, abort, redirect, request, url_for

from .authorization import CSRF_TTL, browser_session, clear_cookie, csrf_token, set_cookie
from .chat_routes import render_chat_page
from .visitor_session import guest_id, start_demo

main = Blueprint("main", __name__)


@main.get("/")
def home():
    return render_chat_page()


def _demo_transition():
    if browser_session() is not None:
        abort(403)
    if request.args or set(request.form) != {"csrf_token"} or len(request.form.getlist("csrf_token")) != 1:
        abort(400)
    token = csrf_token(rotate=True)
    response = redirect(url_for("main.home"), code=303)
    set_cookie(response, "CSRF_COOKIE_NAME", token, CSRF_TTL)
    return response, token


@main.post("/demo/start")
def enter_demo():
    response, token = _demo_transition()
    guest = guest_id()
    if guest is None:
        abort(400, "Open the homepage to start a browser session.")
    start_demo(response, guest, token)
    return response


@main.post("/demo/exit")
def exit_demo():
    response, _ = _demo_transition()
    clear_cookie(response, "DEMO_COOKIE_NAME")
    return response


@main.get("/health")
def health():
    return {"status": "ok"}
