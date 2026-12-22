from hashlib import sha256
import json
import re

from flask import Blueprint, abort, current_app, g, jsonify, make_response, redirect, render_template, request, url_for
from itsdangerous import BadData, URLSafeTimedSerializer

from .admin_resources import ACADEMIC, CATALOG, KNOWLEDGE, OVERVIEW, PUBLICATION_FILTERS, RESOURCES
from .admin_service import AdminError, AdminStore, MAX_OFFSET, PAGE_SIZE, identifier, local_time, search_term
from .auth_service import AuthUnavailable
from .authorization import CSRF_TTL, browser_session, csrf_token, require_role, set_cookie
from .session_service import session_hash


admin = Blueprint("admin", __name__, url_prefix="/admin")
GROUPS = (CATALOG, ACADEMIC, KNOWLEDGE)
UNAVAILABLE = "The administrator data service is temporarily unavailable."
NOTICES = {
    "created": "Record created.", "updated": "Record saved.", "deleted": "Record deleted.",
    "published": "Article published.", "unpublished": "Article moved to draft.",
}


def page(template, status=200, **values):
    token = csrf_token()
    response = make_response(render_template(
        f"admin/{template}.html", resources=RESOURCES, groups=GROUPS, csrf_token=token, **values,
    ), status)
    set_cookie(response, "CSRF_COOKIE_NAME", token, CSRF_TTL)
    return response


def store():
    auth = current_app.extensions["campus_sessions"].auth
    client = getattr(auth, "client", None)
    if client is None:
        raise AuthUnavailable()
    return AdminStore(client)


def render_overview():
    counts = []
    unavailable = False
    for label, key, state in OVERVIEW:
        value = None
        if not unavailable:
            try:
                if not counts:
                    database = store()
                value = database.count(RESOURCES[key], state)
            except (AdminError, AuthUnavailable):
                unavailable = True
        counts.append((label, key, state, value))
    return page("overview", counts=counts, error=UNAVAILABLE if unavailable else None)


def resource_for(key):
    resource = RESOURCES.get(key)
    if resource is None:
        abort(404)
    return resource


def query_args(allowed):
    if not set(request.args) <= set(allowed) or any(len(request.args.getlist(key)) != 1 for key in request.args):
        raise AdminError("The URL contains unsupported filters.")
    return request.args


def form_values():
    if request.mimetype != "application/x-www-form-urlencoded":
        raise AdminError("Submit the displayed form.", 415)
    if any(len(request.form.getlist(name)) != 1 for name in request.form):
        raise AdminError("Submit one value per form field.")
    return {name: value for name, value in request.form.items() if name != "csrf_token"}


def page_offset(value):
    if not re.fullmatch(r"[0-9]{1,5}", value) or int(value) > MAX_OFFSET:
        raise AdminError("Choose a supported page offset.")
    return int(value)


def listing_url(resource, **parameters):
    return url_for("admin.records", key=resource.table, **parameters)


def error_page(error):
    return page("error", error=UNAVAILABLE if isinstance(error, AuthUnavailable) else str(error),
                status=503 if isinstance(error, AuthUnavailable) else error.status)


@admin.get("/<key>")
@require_role("admin")
def records(key):
    resource = resource_for(key)
    try:
        args = query_args(("offset", "q", "state", "notice") if key == "knowledge_base" else ("offset", "q", "notice"))
        term = search_term(args.get("q", ""))
        state = args.get("state", "")
        if state and state not in PUBLICATION_FILTERS:
            raise AdminError("Choose a supported publication status.")
        offset = page_offset(args.get("offset", "0"))
        database = store()
        rows, more = database.list(resource, offset, term, state)
        labels = database.catalog_labels(resource, rows)
        columns = [column for column in resource.columns if column not in (
            "content", "keywords", "updated_at", "is_published", "is_synthetic",
        )]
        return page("records", resource=resource, rows=rows, columns=columns, term=term, state=state,
                    classifications=labels, notice=NOTICES.get(args.get("notice")),
                    previous_url=listing_url(resource, q=term, state=state or None,
                                             offset=max(0, offset - PAGE_SIZE)) if offset else None,
                    next_url=listing_url(resource, q=term, state=state or None,
                                         offset=offset + PAGE_SIZE) if more else None)
    except (AdminError, AuthUnavailable) as error:
        return error_page(error)


def get_form_rows(database, fields, row, draft):
    values, choices = {}, {}
    for field in fields:
        value = draft.get(field.name) if draft is not None else (row or {}).get(field.name)
        if draft is None and value is not None:
            if field.kind == "datetime":
                value = local_time(value)
            elif field.kind == "keywords":
                value = ", ".join(word for word in value if isinstance(word, str))
        if value is None and field.kind == "classification":
            value = "synthetic"
        values[field.name] = value if value is not None else ""
        if field.target:
            options, _ = database.options(field)
            if value:
                try:
                    selected = identifier(value)
                except AdminError:
                    selected = None
                if selected and all(option["id"] != selected for option in options):
                    extra, _ = database.options(field, selected=selected)
                    options = extra + options
            choices[field.name] = options
    return values, choices


@admin.route("/<key>/new", methods=("GET", "POST"))
@admin.route("/<key>/<record_id>/edit", methods=("GET", "POST"))
@require_role("admin")
def editor(key, record_id=None):
    resource = resource_for(key)
    try:
        database = store()
        row = database.get(resource, identifier(record_id)) if record_id is not None else None
        fields = resource.edit if row else resource.create
        error, status, draft = None, 200, None
        if request.method == "POST":
            try:
                draft = form_values()
                database.save(resource, draft, row)
                return redirect(listing_url(resource, notice="updated" if row else "created"), code=303)
            except AdminError as invalid:
                error, status = str(invalid), invalid.status
        values, choices = get_form_rows(database, fields, row, draft)
        facts = database.catalog_labels(resource, [row]).get(row["id"]) if row else None
        return page("editor", status=status, resource=resource, record=row, fields=fields, values=values,
                    choices=choices, synthetic=facts, error=error)
    except (AdminError, AuthUnavailable) as error:
        return error_page(error)


@admin.get("/<key>/options/<field_name>")
@require_role("admin")
def options(key, field_name):
    resource = resource_for(key)
    field = next((item for item in resource.create if item.name == field_name and item.target), None)
    if field is None:
        abort(404)
    try:
        args = query_args(("q", "offset"))
        term = search_term(args.get("q", ""))
        rows, next_offset = store().options(field, term, offset=page_offset(args.get("offset", "0")))
        return jsonify(options=rows, next_offset=next_offset)
    except AdminError as error:
        return jsonify(error=str(error)), error.status
    except AuthUnavailable:
        return jsonify(error=UNAVAILABLE), 503


def review_ticket(action, row):
    digest = sha256(json.dumps(row, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    return [action, str(g.profile.id), session_hash(browser_session()), row["id"], digest]


@admin.route("/<key>/<record_id>/confirm/<action>", methods=("GET", "POST"))
@require_role("admin")
def confirm(key, record_id, action):
    resource = resource_for(key)
    if action == "delete":
        if not resource.deletable:
            return error_page(AdminError("Deletion is disabled for this resource.", 405))
    elif action not in ("publish", "unpublish") or key != "knowledge_base":
        abort(404)
    try:
        database = store()
        row = database.get(resource, identifier(record_id))
        if action == "publish" and row["is_synthetic"]:
            raise AdminError("Synthetic articles cannot be published through the dashboard.")
        if action == "delete" and key == "knowledge_base" and row["is_published"]:
            raise AdminError("Unpublish the article before deleting it.", 409)
        expected = review_ticket(action, row)
        signer = URLSafeTimedSerializer(current_app.secret_key, salt="campus-admin-confirm-v1")
        if request.method == "POST":
            values = form_values()
            if set(values) != {"ticket", "confirm"} or values["confirm"] != "yes" or len(values["ticket"]) > 500:
                raise AdminError("Review the record and explicitly confirm the action.")
            try:
                if signer.loads(values["ticket"], max_age=900) != expected:
                    raise BadData("Record changed")
            except BadData:
                raise AdminError("The review expired or the record changed. Open a fresh review.", 409) from None
            if action == "delete":
                database.delete(resource, row)
            else:
                database.publish(row, action == "publish", g.profile.id, session_hash(browser_session()))
            return redirect(listing_url(resource, notice={"delete": "deleted", "publish": "published",
                                                          "unpublish": "unpublished"}[action]), code=303)
        return page("confirm", resource=resource, record=row, action=action, ticket=signer.dumps(expected))
    except (AdminError, AuthUnavailable) as error:
        return error_page(error)
