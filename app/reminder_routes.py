from .action_reliability import set_status, COMMITTED, AWAITING
from functools import wraps
import re

from flask import Blueprint, abort, current_app, g, jsonify, make_response, redirect, render_template, request, url_for

from .academic_service import EnrollmentLimit
from .ai_service import ChatError
from .intent_diagnostics import intent_event
from .auth_service import AuthUnavailable
from .authorization import CSRF_TTL, browser_session, csrf_token, require_role, set_cookie
from .chat_routes import json_payload
from .conversation_service import read_id
from .reminder_service import (
    CAPACITY, CATEGORIES, FIELDS, WIB, ReminderConflict, ReminderStore, automatic_reminders, confirmed, create_personal_reminder,
    display, form_payload, indicators, now_wib, ticket, timestamp,
)
from .visitor_session import active_demo, guest_id


reminders = Blueprint("reminders", __name__, url_prefix="/reminders")


def _store():
    return ReminderStore(current_app.extensions["campus_sessions"].auth.client, g.profile)


def _page(template, token=None, **context):
    token = token or csrf_token()
    response = make_response(render_template(template, csrf_token=token, **context))
    set_cookie(response, "CSRF_COOKIE_NAME", token, CSRF_TTL)
    return response


def _fields(expected):
    form = request.form
    if request.args or set(form) != expected | {"csrf_token"} or any(len(form.getlist(key)) != 1 for key in form):
        raise ChatError("Use the reminder form and submit only its fields.", 400)
    return {key: form[key] for key in expected}


def student_only(view):
    @wraps(view)
    @require_role("student")
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except ChatError as error:
            if request.endpoint == "reminders.create" and request.is_json:
                return jsonify(error=error.message), error.status
            abort(error.status, error.message)
        except AuthUnavailable:
            if request.endpoint == "reminders.create" and request.is_json:
                return jsonify(error="Reminders are temporarily unavailable."), 503
            abort(503, "Reminders are temporarily unavailable.")
    return wrapped


def _academic(*, demo):
    try:
        if demo:
            rows, more = automatic_reminders(demo=True)
        else:
            rows, more = automatic_reminders(current_app.extensions["campus_sessions"].auth.client, g.profile)
        return {"academic_rows": rows, "academic_more": more}
    except (AuthUnavailable, EnrollmentLimit):
        return {"academic_error": "Automatic academic reminders are temporarily unavailable."}


@reminders.get("")
def index():
    if browser_session() is None:
        token = csrf_token()
        if active_demo(guest_id(), token):
            if request.args:
                abort(400)
            return _page("reminders/index.html", token, demo_mode=True, **_academic(demo=True))
    return student_index()


@student_only
def student_index():
    values = request.args.getlist("page")
    if set(request.args) - {"page"} or (values and (
        len(values) != 1 or not re.fullmatch(r"[1-5]", values[0])
    )):
        abort(400, "Choose a valid reminders page.")
    page = int(values[0]) if values else 1
    store = _store()
    rows, more = store.list(page)
    now = now_wib()
    return _page("reminders/index.html", rows=rows, page=page, more=more,
                 capacity=CAPACITY, categories=CATEGORIES, display=display,
                 status=lambda row: indicators(row, now), **_academic(demo=False))


@reminders.post("/preview")
@student_only
def preview():
    payload = form_payload(_fields(FIELDS))
    set_status(AWAITING)
    return _page("reminders/confirm.html", reminder=payload, ticket=ticket(g.profile, "create", payload),
                 action="create", display=display)


@reminders.post("/confirm")
@student_only
def create():
    if request.is_json:
        fields = json_payload()
        if request.args or not isinstance(fields, dict) or fields.keys() != {"ticket"}:
            raise ChatError("Send only the reminder confirmation ticket.", 400)
    else:
        fields = _fields({"ticket"})
    request_id, payload = confirmed(g.profile, "create", fields["ticket"])
    try:
        create_personal_reminder(request_id, payload)
    except ReminderConflict as error:
        intent_event(error.reason)
        if request.is_json:
            return jsonify(error=error.message), 409
        return render_template("reminders/confirm.html", conflict=error.message), 409
    intent_event("confirmation_committed")
    set_status(COMMITTED)
    if request.is_json:
        return jsonify(saved=True)
    return redirect(url_for("reminders.index", _anchor="personal-reminders"), code=303)


@reminders.route("/<identifier>/edit", methods=["GET", "POST"])
@student_only
def edit(identifier):
    target = read_id(identifier, "reminder ID")
    store = _store()
    if request.method == "POST":
        store.update(target, form_payload(_fields(FIELDS)), pending=True)
        return redirect(url_for("reminders.index", _anchor="personal-reminders"), code=303)
    row = store.get(target)
    if row["status"] == "cancelled":
        abort(409, "Cancelled reminders can be deleted.")
    return _page("reminders/edit.html", row=row, categories=CATEGORIES,
                 local=lambda value: timestamp(value).astimezone(WIB).isoformat(timespec="minutes")[:16])


@reminders.post("/<identifier>/cancel")
@student_only
def cancel(identifier):
    _fields(set())
    _store().update(read_id(identifier, "reminder ID"), {"status": "cancelled"}, pending=True)
    return redirect(url_for("reminders.index", _anchor="personal-reminders"), code=303)


@reminders.get("/<identifier>/delete")
@student_only
def review_delete(identifier):
    target = read_id(identifier, "reminder ID")
    row = _store().get(target)
    return _page("reminders/confirm.html", reminder=row, action="delete", display=display,
                 ticket=ticket(g.profile, "delete", str(target)))


@reminders.post("/delete")
@student_only
def delete():
    _, target = confirmed(g.profile, "delete", _fields({"ticket"})["ticket"])
    _store().delete(read_id(target, "reminder ID"))
    return redirect(url_for("reminders.index", _anchor="personal-reminders"), code=303)
