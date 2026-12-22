"""Compact Groq contract. Decode to the existing typed orchestration fields."""
import json
import logging
import re

from . import ai_service
from .intent_diagnostics import observation, synthetic_proposal_enabled, record_synthetic_proposal, record_synthetic_filters
from .reminder_service import WIB
from .semantic_tools import CAPABILITIES, CONTRACTS, CONTROLS, PARAMETERS, describe_capabilities

MODEL = "openai/gpt-oss-20b"
MAX_UTTERANCE_BYTES = 480
MAX_COMPLETION = 640
MAX_RESERVED = 8000

def strict_object(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def enum(values):
    return {"type": "string", "enum": list(values)}


def parameter_schema(name, required):
    parameter = PARAMETERS[name]
    kind = "integer" if parameter.bounds else "string"
    schema = {"type": kind if required else [kind, "null"]}
    if parameter.choices:
        schema["enum"] = list(parameter.choices) + ([] if required else [None])
    return schema


def operation_branches():
    groups = {}
    for name, contract in CONTRACTS.items():
        groups.setdefault((contract.parameters, contract.required), []).append(name)
    return [
        strict_object({"op": enum(names)} | {
            key: parameter_schema(key, key in required) for key in sorted(parameters)
        })
        for (parameters, required), names in groups.items()
    ]


FIELDS = {
    "lang": enum(("en", "id")),
    "evidence": parameter_schema("evidence", False),
    "plan": {"anyOf": operation_branches()},
}
FORMAT = {"type": "json_schema", "json_schema": {
    "name": "campus_semantic_plan_v10", "strict": True, "schema": strict_object(FIELDS),
}}
PROMPT = """Plan only. Pick the message language. Never guess. Use null for unused fields.
explain: learning/advice. campus_policy: official rules. public: other questions.
clarify(schedule): unclear schedule type. choose_schedule: choice reply.
continue_academic: reference or filter change to a prior read.
Own records only. Other owners: unauthorized. Unavailable action/filter: unsupported.
unfinished: still needs submission. Completed-only is unsupported.
Quote evidence for choices, changed filters and the clause requesting a reminder. Quote catalog query/campus.
Preview only explicit requests. Negated reminder: no_reminder_change. Quote activity as title and any
date_source/time_source verbatim. Leave date/time null for WIB resolution. Default preview category: study.
""" + describe_capabilities()



class ClassifierFailure(Exception):
    def __init__(self, reason, clarification=None):
        self.reason = reason
        self.clarification = clarification


class PlanContractError(ValueError):
    def __init__(self, reason, parameter=None):
        self.reason = reason
        # The caller may pass unknown keys. Only declared names may cross the diagnostic boundary.
        self.parameter = parameter if parameter in PARAMETERS or parameter in {"lang", "op"} else None
        super().__init__(reason)


def _unique_plan_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PlanContractError("duplicate_parameter", key)
        result[key] = value
    return result


def parse(content):
    if not isinstance(content, str):
        raise PlanContractError("invalid_envelope")
    if len(content) > 2400:
        raise PlanContractError("invalid_parameter_length")
    return json.loads(content, object_pairs_hook=_unique_plan_keys)


def intent_for(op):
    if op in CONTROLS:
        return op
    if op == "create_my_reminder":
        return "reminder_preview"
    if op == "get_my_reminders":
        return "reminder_list"
    return "public" if CAPABILITIES[op].access == "public" else "academic_read"


def _argument(name, value):
    parameter = PARAMETERS[name]
    if parameter.bounds:
        # Accept a lossless decimal representation for defensive normalization.
        if isinstance(value, str):
            if len(value) > parameter.length:
                raise PlanContractError("invalid_parameter_length", name)
            if not re.fullmatch(r"[0-9]{1,10}", value.strip()):
                raise PlanContractError("invalid_numeric_parameter", name)
            value = int(value.strip())
        elif type(value) is not int:
            raise PlanContractError("invalid_parameter_type", name)
        if not parameter.bounds[0] <= value <= parameter.bounds[1]:
            raise PlanContractError("invalid_numeric_parameter", name)
        return value
    if name == "evidence" and (not isinstance(value, str) or not value.strip() or not value.isprintable()):
        raise PlanContractError("invalid_evidence_format", name)
    if not isinstance(value, str):
        raise PlanContractError("invalid_parameter_type", name)
    if len(value) > parameter.length or not value.strip():
        raise PlanContractError("invalid_parameter_length", name)
    if not value.isprintable():
        raise PlanContractError("invalid_parameter_type", name)
    value = value.strip()
    if parameter.choices:
        value = value.casefold()
        if name == "period":
            value = {"this week": "this_week", "this-week": "this_week"}.get(value, value)
        if name == "assessment_type":
            value = {"midterm": "UTS", "final": "UAS"}.get(value, value.upper())
        if value not in parameter.choices:
            raise PlanContractError("invalid_enum_value", name)
    return value


def _label(value):
    if not isinstance(value, dict) or not isinstance(value.get("plan"), dict):
        return None
    candidate = value["plan"].get("op")
    return candidate if isinstance(candidate, str) and candidate in CONTRACTS else None


def validate(value):
    if not isinstance(value, dict) or value.keys() != FIELDS.keys() or not isinstance(value["plan"], dict):
        raise PlanContractError("invalid_envelope")
    raw, lang = value["plan"], value["lang"]
    if "op" not in raw:
        raise PlanContractError("missing_required_parameter", "op")
    op = raw["op"]
    if not isinstance(op, str):
        raise PlanContractError("invalid_parameter_type", "op")
    if op not in CONTRACTS:
        raise PlanContractError("unknown_operation", "op")
    if not isinstance(lang, str):
        raise PlanContractError("invalid_parameter_type", "lang")
    if lang not in ("en", "id"):
        raise PlanContractError("invalid_enum_value", "lang")
    contract = CONTRACTS[op]
    unknown = raw.keys() - contract.parameters - {"op"}
    if unknown:
        raise PlanContractError("unsupported_parameter", min(unknown))
    missing = contract.parameters - raw.keys()
    if missing:
        raise PlanContractError("missing_required_parameter", min(missing))
    args = {}
    for name in sorted(contract.parameters):
        if raw[name] is None:
            if name in contract.required:
                raise PlanContractError("missing_required_parameter", name)
        else:
            args[name] = _argument(name, raw[name])
    if op == "get_my_gpa":
        if ("year" in args) != ("term" in args):
            raise PlanContractError("missing_required_parameter", "term" if "year" in args else "year")
        if "year" in args and args.get("scope") == "cumulative":
            raise PlanContractError("unsupported_parameter", "scope")
    evidence = None if value["evidence"] is None else _argument("evidence", value["evidence"])
    return dict.fromkeys(PARAMETERS) | {"intent": intent_for(op), "tool": op if op in CAPABILITIES else None,
                                       "language": lang, "evidence": evidence} | args


def decode(content):
    try:
        value = parse(content)
    except PlanContractError as error:
        # Duplicate JSON object members can only be detected during decoding.
        observation("schema", "failed", reason=error.reason, parameter=error.parameter)
        raise ClassifierFailure("invalid_structured_response", "invalid_plan") from None
    except (ValueError, RecursionError):
        observation("parse", "failed", reason="invalid_json")
        raise ClassifierFailure("invalid_structured_response", "invalid_plan") from None
    observation("parse", "passed")
    label = _label(value)
    labels = {"operation": label, "intent": intent_for(label) if label else None,
              "tool": label if label in CAPABILITIES else None}
    if synthetic_proposal_enabled():
        raw = value.get("plan") if isinstance(value, dict) else None
        if isinstance(raw, dict):
            types = {str: "string", int: "integer", bool: "boolean", type(None): "null", list: "array", dict: "object"}
            record_synthetic_proposal(**labels, parameters={
                key: types.get(type(raw[key]), "other") for key in sorted(raw.keys() & PARAMETERS.keys())
            }, evidence_type=types.get(type(value.get("evidence")), "other"),
                unknown_parameter_count=len(raw.keys() - PARAMETERS.keys() - {"op"}))
        else:
            record_synthetic_proposal(**labels, parameters={}, unknown_parameter_count=0)
    try:
        result = validate(value)
    except PlanContractError as error:
        observation("schema", "failed", reason=error.reason, parameter=error.parameter, **labels)
        clarification = error.parameter if error.parameter in {"date", "time", "campus"} else None
        if error.parameter == "title":
            clarification = "activity"
        if error.parameter in {"assessment_type", "period", "status", "scope", "year", "term", "category"}:
            clarification = "filter"
        raise ClassifierFailure("invalid_structured_response", clarification or "invalid_plan") from None
    observation("schema", "passed", **labels)
    record_synthetic_filters("proposed", labels["tool"], result)
    return result


def planner_messages(utterance, reference_time):
    if reference_time.utcoffset() is None:
        raise ValueError("The planner reference time must be timezone-aware.")
    stamp = reference_time.astimezone(WIB).isoformat()
    clock = (
        f"Trusted reference time: {stamp} (Asia/Jakarta, WIB)."
    )
    return [{"role": "system", "content": f"{PROMPT}\n\n{clock}"}, {"role": "user", "content": utterance}]


def complete_plan(key, utterance, quota, *, reference_time):
    messages = planner_messages(utterance, reference_time)
    options = {**ai_service.model_options(MODEL), "response_format": FORMAT}
    reserved = ai_service.planned_input_tokens(messages, options) + MAX_COMPLETION
    if len(utterance.encode("utf-8")) > MAX_UTTERANCE_BYTES or reserved > MAX_RESERVED:
        observation("admission", "failed", reason="eligibility_rejected")
        raise ClassifierFailure("eligibility_rejected")
    quota.completion(reserved)
    with ai_service._groq(key) as client:
        logging.getLogger(__name__).info("Chat intent reason=provider_attempted attempts=1 reserved_tokens=%d", reserved)
        try:
            choice = ai_service.request_completion(client, MODEL, messages, options, MAX_COMPLETION)
        except ai_service.ChatError as error:
            raise ClassifierFailure(error.provider_reason or "provider_api_error") from None
    if (choice.finish_reason != "stop" or choice.message.tool_calls or getattr(choice.message, "refusal", None)
            or getattr(choice.message, "function_call", None)):
        observation("completion", "failed", reason="incomplete_completion")
        raise ClassifierFailure("incomplete_completion")
    return choice


def classify(key, utterance, quota, *, reference_time):
    return decode(complete_plan(key, utterance, quota, reference_time=reference_time).message.content)
