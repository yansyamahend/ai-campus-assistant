import json

from .ai_knowledge import campus_name, same_campus_name
from .intent_diagnostics import dispatch_observed, observation


class InvalidToolCall(Exception):
    """A tool request did not match the applicable registry."""


# Only this public registry is visible to the provider.
PUBLIC_TOOLS = {
    "search_campus_info": ("Search reviewed public campus articles.", None),
    "find_classroom": ("Look up a public room by room code or name. Requires its campus.", "classrooms"),
    "get_courses": ("Search the public course catalog by course name or code. Requires its campus.", "courses"),
}

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 160},
                    "campus": {"type": "string", "maxLength": 100, "description": "Exact campus name or code"},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }
    for name, (description, _) in PUBLIC_TOOLS.items()
]


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


def validate_call(name, raw):
    if (not isinstance(name, str) or name not in PUBLIC_TOOLS
            or not isinstance(raw, str) or len(raw) > 1024):
        raise InvalidToolCall()
    try:
        args = json.loads(raw, object_pairs_hook=unique_keys)
        if not isinstance(args, dict) or not args.keys() <= {"query", "campus"}:
            raise ValueError()
        query = args.get("query")
        if (not isinstance(query, str) or not 1 <= len(query) <= 160 or not query.strip()
                or "\x00" in query):
            raise ValueError()
        query.encode("utf-8")
        return query.strip(), campus_name(args["campus"]) if "campus" in args else None
    except (ValueError, RecursionError):
        raise InvalidToolCall() from None


def dispatch_public(name, raw, knowledge, selected_campus):
    try:
        query, campus_hint = validate_call(name, raw)
    except InvalidToolCall:
        observation("backend_validation", "failed", reason="invalid_public_arguments")
        raise
    with dispatch_observed(name):
        status, results = _lookup(PUBLIC_TOOLS[name][1], query, campus_hint, knowledge, selected_campus)
    observation("lookup", status, tool=name)
    return status, results


def _lookup(table, query, campus_hint, knowledge, selected_campus):
    # A read uses only the selected reviewed campus and the validated query.
    if selected_campus:
        if campus_hint and not any(same_campus_name(campus_hint, name)
                                   for name in (selected_campus.code, selected_campus.name)):
            return "selected_campus_conflict", []
    elif campus_hint:
        selected_campus = knowledge.campus(campus_hint)
        if selected_campus is None:
            return "campus_unavailable", []
    if table and selected_campus is None:
        return "campus_required", []
    results = (knowledge.catalog(table, query, selected_campus) if table
               else knowledge.search(query, selected_campus))
    return ("found" if results else "no_verified_match"), results
