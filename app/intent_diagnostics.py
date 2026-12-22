"""Content-free completion, validation and dispatch diagnostics."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import re

from flask import current_app, g, has_app_context, has_request_context
from uuid import uuid4

logger = logging.getLogger(__name__)
_events = ContextVar("campus_ai_diagnostic_events", default=None)
_current_attempt = ContextVar("campus_ai_diagnostic_attempt", default=None)
_gate = ContextVar("campus_ai_provider_gate", default=None)
_synthetic_proposals = ContextVar("campus_ai_synthetic_proposals", default=False)
_synthetic_values = ContextVar("campus_ai_synthetic_values", default=False)

_FINISH = {"stop", "length", "tool_calls", "function_call", "content_filter"}
_NUMERIC_HEADERS = {
    "retry-after", "x-ratelimit-limit-requests", "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-requests", "x-ratelimit-remaining-tokens",
}
_RESET_HEADERS = {"x-ratelimit-reset-requests", "x-ratelimit-reset-tokens"}


def browser_diagnostics():
    return (has_request_context() and current_app.config.get("CAMPUS_DEVELOPMENT")
            and current_app.config.get("CAMPUS_CHAT_ROUTING_DIAGNOSTICS"))


def configure_development_logging(app):
    if not (app.config["CAMPUS_DEVELOPMENT"] and app.config["CAMPUS_CHAT_ROUTING_DIAGNOSTICS"]):
        return
    if not any(handler.name == "campus_chat_diagnostics" for handler in logger.handlers):
        handler = logging.StreamHandler()
        handler.set_name("campus_chat_diagnostics")
        handler.addFilter(lambda record: has_app_context() and current_app.config["CAMPUS_DEVELOPMENT"]
                          and current_app.config["CAMPUS_CHAT_ROUTING_DIAGNOSTICS"])
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def routing_observed(plan, profile, consent):
    if not browser_diagnostics():
        return
    public = plan.public_plan
    outcome = ("context_resolution" if plan.context_used else "semantic_candidate" if plan.candidate
               else "public_answer" if public and not public.local_only or not (plan.private or public)
               else "local_fast_path")
    boundary = ("eligible" if plan.public_allowed else "local_only" if public
                else "denied" if plan.private else "eligible")
    observation("routing", outcome,
                consent=bool(profile and profile.role == "student" and profile.intent_consent and consent is not False),
                public_boundary=boundary, context_used=plan.context_used)


def final_routing(action):
    if browser_diagnostics():
        observation("routing_result", "returned", action_status=action,
                    attempts=g.get("routing_provider_attempts", 0), persistence=g.get("chat_persistence", "none"))


def intent_event(reason):
    logger.info("Chat intent reason=%s", reason)


def observation(stage, outcome, **fields):
    # Callers supply only fixed codes, enumerated labels and scalar telemetry.
    event = {"stage": stage, "outcome": outcome, **fields}
    bucket = _events.get()
    if bucket is not None:
        bucket.append(event)
    trace = None
    if has_request_context():
        if "ai_diagnostic_trace" not in g:
            g.ai_diagnostic_trace = uuid4().hex
        trace = g.ai_diagnostic_trace
    logger.info("AI diagnostic %s", json.dumps(event | ({"trace": trace} if trace else {}), separators=(",", ":")))


@contextmanager
def capture_observations(gate=None, *, synthetic_proposals=False, synthetic_values=False):
    events = []
    token = _events.set(events)
    limiter = _gate.set(gate)
    proposals = _synthetic_proposals.set(synthetic_proposals)
    values = _synthetic_values.set(synthetic_values)
    try:
        yield events
    finally:
        _synthetic_values.reset(values)
        _synthetic_proposals.reset(proposals)
        _gate.reset(limiter)
        _events.reset(token)


def synthetic_proposal_enabled():
    return _synthetic_proposals.get()


def record_synthetic_proposal(**shape):
    # This projection is collected only by the synthetic runner, never emitted to logs.
    bucket = _events.get()
    if synthetic_proposal_enabled() and bucket is not None:
        bucket.append({"stage": "synthetic_proposal", "outcome": "observed", **shape})


def record_synthetic_filters(phase, tool, arguments):
    bucket = _events.get()
    if not _synthetic_values.get() or bucket is None:
        return
    from .semantic_tools import CAPABILITIES, PARAMETERS

    if tool not in CAPABILITIES:
        return
    allowed = CAPABILITIES[tool].parameters & {"period", "assessment_type", "status", "scope", "category", "year", "term"}
    values = {}
    for name in sorted(allowed):
        value = arguments.get(name)
        if isinstance(value, str) and value in PARAMETERS[name].choices:
            values[name] = value
        elif type(value) is int and (name == "year" and 1900 <= value <= 9999 or name == "term" and 1 <= value <= 99):
            values[name] = value
    if values:
        bucket.append({"stage": "synthetic_filters", "outcome": phase, "tool": tool, "values": values})


def record_synthetic_temporal(phase, *, day=None, clock=None):
    bucket = _events.get()
    if not _synthetic_values.get() or bucket is None:
        return
    values = {}
    if isinstance(day, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
        values["date_wib"] = day
    if isinstance(clock, tuple) and len(clock) == 2 and all(type(part) is int for part in clock):
        hour, minute = clock
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            values["time_wib"] = f"{hour:02d}:{minute:02d}"
    if values:
        bucket.append({"stage": "synthetic_temporal", "outcome": phase, "values": values})


@contextmanager
def attempt_scope(reserved_tokens, request_kind):
    gate = _gate.get()
    if gate is not None:
        gate(reserved_tokens)
    if browser_diagnostics():
        g.routing_provider_attempts = g.get("routing_provider_attempts", 0) + 1
    record = {"reserved_tokens": reserved_tokens, "request_kind": request_kind}
    token = _current_attempt.set(record)
    try:
        yield record
    finally:
        _current_attempt.reset(token)
        observer = getattr(gate, "observe", None)
        if observer is not None:
            observer(record)


def provider_response(response):
    record = _current_attempt.get()
    if record is None:
        return
    record["http_status"] = response.status_code
    limits = {}
    for header in _NUMERIC_HEADERS:
        raw = response.headers.get(header, "")
        if re.fullmatch(r"[0-9]{1,10}", raw):
            limits[header] = int(raw)
    for header in _RESET_HEADERS:
        raw = response.headers.get(header, "")
        if len(raw) <= 32 and re.fullmatch(r"(?:[0-9]+(?:\.[0-9]+)?[dhms])+", raw):
            limits[header] = raw
    if limits:
        record["rate_limits"] = limits


def completion_metadata(record, result):
    choices = getattr(result, "choices", None)
    finish = getattr(choices[0], "finish_reason", None) if isinstance(choices, list) and len(choices) == 1 else None
    record["finish_reason"] = finish if isinstance(finish, str) and finish in _FINISH else None
    usage = getattr(result, "usage", None)
    details = getattr(usage, "completion_tokens_details", None)
    for name, source in (("prompt_tokens", usage), ("completion_tokens", usage), ("reasoning_tokens", details)):
        value = getattr(source, name, None)
        record[name] = value if type(value) is int and value >= 0 else None


@contextmanager
def dispatch_observed(tool):
    observation("dispatch", "started", tool=tool)
    try:
        yield
    except Exception:
        observation("dispatch", "failed", tool=tool, reason="execution_failure")
        raise
    else:
        observation("dispatch", "executed", tool=tool)
