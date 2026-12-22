"""Short-lived, tab-carried context. Only server-issued typed facts may be resumed."""
from base64 import urlsafe_b64encode
from dataclasses import replace
from hmac import compare_digest, digest
import json
import re
from time import time

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app, g

from .academic_intent import academic_intent
from .academic_tools import ARGUMENTS, AcademicRequest, academic_arguments
from .ai_context import json_text
from .ai_knowledge import campus_name
from .ai_quota import subject_hash
from .ai_service import ChatError
from .ai_tools import InvalidToolCall
from .authorization import browser_session
from .intent_diagnostics import observation, record_synthetic_filters
from .intent_router import (
    AcademicFilterError, ChatIntent, PublicPlan, _FILTER_WORDS, _OTHER, _REMINDER_CUE, _SCHEDULE_RECORD, _STUDY,
    academic_filters_grounded, clarification_for, private_text_sensitive, reminder_period_unsupported,
)
from .reminder_service import ReminderDraft, ReminderEvidenceError, ReminderIntent, reminder_fragment
from .session_service import session_hash


TTL = 600
MAX_RECEIPT = 1200
_CONTINUE = re.compile(r"^(?:(?:and|for|what about|how about|dan|untuk|kalau|gimana dengan) )?", re.I)
_ASSESSMENT = {
    "uts": "UTS", "midterm": "UTS", "midterms": "UTS", "ujian tengah semester": "UTS",
    "uas": "UAS", "final": "UAS", "finals": "UAS", "ujian akhir semester": "UAS",
}
_ACKNOWLEDGMENTS = {"yes", "okay", "ok", "sure", "ya", "iya", "oke", "baik", "confirm", "setuju"}
_NO_SELECTION = _ACKNOWLEDGMENTS | {"no", "both", "either", "neither", "enggak", "tidak", "keduanya"}
_GRADE_REFERENCE = {"that grade", "those grades", "same grades", "nilai tadi", "nilai itu"}
_CLASS_CHOICE = {"classes", "class timetable", "class schedule", "kuliah", "kelas", "jadwal kuliah", "jadwal kelas"}
_REMINDER_CHOICE = {"reminders", "study reminders", "pengingat", "pengingat belajar", "pengingat pribadi"}

_SELECTION = re.compile(
    r"^(?:and|no|yes|okay|just|only|the|that|those|i (?:mean|meant|prefer|was asking)|"
    r"how about|what about|maksud(?:ku|nya)?|yang|bukan|iya|pilih|untuk|kalau)\b", re.I,
)


def looks_like_answer(question):
    return bool(_SELECTION.search(question.strip()) or len(question.split()) <= 3)


def protect_pending_selection(plan, context, question):
    previous = context.get("kind")
    if (previous not in {"schedule", "academic"} or not question
            or plan.context_used or plan.sensitive or plan.public_plan):
        return plan
    if plan.candidate:
        # A pending private selection can give meaning to unfamiliar fragments.
        # Keep it local and let the planner interpret the fragment itself.
        return replace(plan, followup=context, public_allowed=False)
    if previous == "schedule" and (plan.decision == "schedule" or not (plan.private or plan.public_allowed)):
        observation("context", "closed", reason="schedule_unresolved")
        return replace(plan, decision="schedule_options")
    if previous == "academic" and not (plan.private or plan.public_allowed):
        observation("context", "declined", reason="context_evidence_missing")
        return replace(plan, decision="context_evidence_missing")
    return plan


def _cipher():
    return Fernet(urlsafe_b64encode(digest(current_app.secret_key.encode(), b"campus-ai-followup-v1", "sha256")))


def _audience(profile, conversation_id):
    return subject_hash("chat-followup", f"{profile.id}:{session_hash(browser_session())}:{conversation_id or 'temporary'}")


def read_followup(token, profile, conversation_id=None):
    if not token:
        return {}
    if profile is None or profile.role != "student":
        raise ChatError("This chat context is unavailable.", 400)
    try:
        value = json.loads(_cipher().decrypt(token.encode("ascii"), ttl=TTL))
        if compare_digest(value["audience"], _audience(profile, conversation_id)) and time() < value["deadline"]:
            g.chat_incoming_context_deadline = value["deadline"]
            g.chat_context_available = value["context"]["kind"]
            observation("context", "available", operation=g.chat_context_available)
            return value["context"]
    except (InvalidToken, ValueError, UnicodeError, TypeError, KeyError):
        pass
    g.chat_followup_rejected = True
    observation("context", "rejected", reason="receipt_unavailable")
    raise ChatError("The follow-up context expired or is unavailable. Start a new request.", 400)


def with_followup(response, profile, conversation_id=None):
    context = g.get("chat_followup")
    if not context or profile is None or profile.role != "student":
        return response
    deadline = g.get("chat_followup_deadline", int(time()) + TTL)
    data = json_text({"audience": _audience(profile, conversation_id), "context": context, "deadline": deadline})
    token = _cipher().encrypt(data.encode()).decode("ascii")
    if len(token) <= MAX_RECEIPT:
        observation("context", "issued", operation=context["kind"])
        response.headers["X-Chat-Followup"] = token
    return response


def remember(kind, language, **fields):
    g.chat_followup = {"kind": kind, "language": language, **fields}


def remember_academic(call, result):
    if call.tool in {"get_my_grades", "get_my_gpa", "get_my_exams"}:
        remember("academic", call.language, tool=call.tool, arguments=call.arguments, single=len(result["rows"]) == 1)


def resolve_followup(context, question, campus, now, lookup_campus):
    if not context or not question or private_text_sensitive(question) or _OTHER.search(question):
        return None
    language = context["language"]
    kind = context["kind"]
    fragment = _CONTINUE.sub("", " ".join(question.casefold().split()).strip(" ,.!?"), count=1)
    plan = None
    if kind == "preview" and fragment in _ACKNOWLEDGMENTS:
        plan = ChatIntent(decision="preview_confirmation", language=language)
    elif kind == "reminder":
        if fragment in _ACKNOWLEDGMENTS:
            plan = ChatIntent(decision="reminder_form", language=language)
        else:
            try:
                draft = reminder_fragment(ReminderDraft(**context["draft"]), question, now)
            except ReminderEvidenceError as error:
                observation("backend_validation", "declined", reason=error.reason, tool="create_my_reminder")
                plan = ChatIntent(decision="reminder_form", language=language)
            else:
                if draft and draft.ambiguous_hour is not None:
                    remember("reminder", language, draft=context["draft"] | {"ambiguous_hour": draft.ambiguous_hour})
                    plan = ChatIntent(decision="draft_time", language=language, detail=str(draft.ambiguous_hour))
                elif draft:
                    plan = ChatIntent(reminder=ReminderIntent("create_my_reminder", language=language), draft=draft)
    elif kind == "academic":
        plan = _academic_fragment(context, fragment)
    elif kind == "schedule":
        choice = _schedule_fragment(question, fragment)
        if choice:
            plan = schedule_selection(choice, language)
    elif kind == "classroom":
        # Only a reviewed campus can satisfy a pending room lookup. The handler
        # repeats that check before dispatch. Never use this text in a prompt.
        if len(fragment.split()) <= 4:
            try:
                selection = campus_name(fragment)
            except ValueError:
                pass
            else:
                if campus is None and lookup_campus(selection) is not None:
                    plan = ChatIntent(public_plan=PublicPlan(
                        "find_classroom", {"query": context["query"], "campus": selection},
                        language, local_only=True,
                    ))
    if plan:
        mark_context_used(kind, "local")
        return replace(plan, context_used=True)
    return None


def mark_context_used(kind, route):
    g.chat_followup_deadline = g.chat_incoming_context_deadline
    g.chat_context_used = True
    observation("context", "applicable", operation=kind, route=route)
    observation("context", "used", operation=kind, route=route)


def finish_context():
    if g.get("chat_context_available") and not (g.get("chat_context_used") or g.get("chat_context_retained")):
        observation("context", "unused", operation=g.chat_context_available, reason="no_applicable_resolution")


_SAME_SELECTION = re.compile(
    r"\b(?:same (?:period|dates?|week|semester|term)|(?:periode|tanggal|semester) (?:tadi|yang sama))\b", re.I,
)
_ALL_RECORDS = re.compile(
    r"\b(?:all|semua|seluruh)\s+(?:(?:of )?(?:my|saya|aku)\s+)?(?:grades?|exams?|nilai|ujian)\b", re.I,
)
_FILTER_CONNECTORS = frozenset(
    "and how what about for on in the only instead please then dan kalau gimana dengan untuk saja aja tolong".split()
)


def _filter_only(question, patch):
    """Accept ellipsis consisting of supported filter values and connective words."""
    remainder = question
    for field, value in patch.items():
        pattern = _FILTER_WORDS.get(field, {}).get(value)
        if pattern:
            remainder = re.sub(pattern, " ", remainder, flags=re.I)
    return len(remainder) != len(question) and not (
        set(re.findall(r"[^\W_]+", remainder.casefold())) - _FILTER_CONNECTORS
    )


def _local_academic_patch(tool, fragment):
    options = {}
    for field in ARGUMENTS[tool] & {"assessment_type", "period"}:
        values = {value for value, pattern in _FILTER_WORDS[field].items()
                  if re.search(pattern, fragment, re.I)}
        if len(values) > 1:
            return {}
        if values:
            options[field], = values
    return options if _filter_only(fragment, options) else {}


def _merged_academic(context, question, tool, patch, evidence):
    patch = academic_filters_grounded(question, tool, patch, evidence, partial=True)
    options = context["arguments"] | patch
    if tool == "get_my_gpa":
        if patch.get("scope") == "cumulative":
            options.pop("year", None)
            options.pop("term", None)
        elif {"year", "term"} & patch.keys():
            options["scope"] = "semester"
    return options


def inherit_academic_filters(context, question, tool, args, language, evidence):
    # Repeating an operation carries no context authority. A reference to the
    # prior window or a filter-only fragment can reuse its typed selection.
    if (not context or context["kind"] != "academic" or context["tool"] != tool
            or _ALL_RECORDS.search(question)
            or not (_SAME_SELECTION.search(question) or _filter_only(question, args))):
        return None
    try:
        options = _merged_academic(context, question, tool, args, evidence)
        options = academic_arguments(tool, options)
    except (AcademicFilterError, InvalidToolCall) as error:
        reason = error.reason if isinstance(error, AcademicFilterError) else "filter_unsupported"
        observation("backend_validation", "declined", reason=reason, tool=tool)
        return "clarify", clarification_for(reason, language)
    mark_context_used("academic", "semantic")
    record_synthetic_filters("effective", tool, options)
    observation("backend_validation", "passed", reason="previous_selection_applied", tool=tool)
    return "academic_read", AcademicRequest(tool, options, language)


def _schedule_fragment(question, fragment):
    if fragment in _CLASS_CHOICE:
        return "classes"
    if fragment in _REMINDER_CHOICE:
        return "study"
    if not looks_like_answer(question) or reminder_period_unsupported(question):
        return None
    # Match named options within a clarification reply. Conflicting choices
    # go to the consented planner or the terminal local options message.
    classes = _SCHEDULE_RECORD.search(fragment)
    study = _REMINDER_CUE.search(fragment) and _STUDY.search(fragment)
    if study and not classes:
        return "study"
    if classes and not _REMINDER_CUE.search(fragment) and not _STUDY.search(fragment):
        if re.search(r"\b(?:class(?:es)?|lectures?|kuliah|kelas|perkuliahan)\b", fragment, re.I):
            return "classes"
    return None


def schedule_selection(choice, language):
    if choice == "classes":
        return ChatIntent(academic=AcademicRequest("get_my_schedule", language=language))
    return ChatIntent(reminder=ReminderIntent("get_my_reminders", language=language, category="study"))


def semantic_followup(context, question, proposal):
    language = proposal["language"]
    kind = proposal["intent"]
    expected = "schedule" if kind == "choose_schedule" else "academic"
    evidence = proposal["evidence"]
    if (not context or context["kind"] != expected or not evidence
            or question.casefold().strip(" ,.!?") in _NO_SELECTION
            or evidence.casefold().strip(" ,.!?") in _NO_SELECTION):
        observation("backend_validation", "declined", reason="context_evidence_missing", intent=kind)
        return "clarify", clarification_for("context_evidence_missing", language)
    explicit = academic_intent(question)
    if expected == "schedule":
        if explicit and explicit.tool and explicit.tool != "get_my_schedule":
            observation("backend_validation", "declined", reason="context_new_operation", intent=kind)
            return "clarify", clarification_for("context_evidence_missing", language)
        if reminder_period_unsupported(question):
            return "study_period" if proposal["schedule_choice"] == "study" else "schedule_options", language
        selection = schedule_selection(proposal["schedule_choice"], language)
        mark_context_used(expected, "semantic")
        observation("backend_validation", "passed", intent=kind)
        return ("academic_read", selection.academic) if selection.academic else ("reminder_list", selection.reminder)

    tool = context["tool"]
    if explicit and explicit.tool and explicit.tool != tool and not looks_like_answer(question):
        observation("backend_validation", "declined", reason="context_new_operation", intent=kind)
        return "clarify", clarification_for("context_evidence_missing", language)
    patch = {key: proposal[key] for key in ("assessment_type", "period", "year", "term") if proposal[key] is not None}
    record_synthetic_filters("proposed", tool, patch)
    try:
        if patch.keys() - (ARGUMENTS[tool] - {"scope"}):
            raise AcademicFilterError("filter_unsupported")
        options = _merged_academic(context, question, tool, patch, evidence)
        if ("year" in options) != ("term" in options):
            remember("academic", language, tool=tool, arguments=options)
            mark_context_used(expected, "semantic")
            return ("gpa_term" if "year" in options else "gpa_year"), language
        options = academic_arguments(tool, options)
    except (AcademicFilterError, InvalidToolCall) as error:
        reason = error.reason if isinstance(error, AcademicFilterError) else "filter_unsupported"
        observation("backend_validation", "declined", reason=reason, intent=kind, tool=tool)
        return "clarify", clarification_for(reason, language)
    mark_context_used(expected, "semantic")
    record_synthetic_filters("effective", tool, options)
    observation("backend_validation", "passed", intent=kind, tool=tool)
    return "academic_read", AcademicRequest(tool, options, language)


def _academic_fragment(context, fragment):
    language = context["language"]
    tool = context["tool"]
    args = dict(context["arguments"])
    if tool in {"get_my_grades", "get_my_exams"} and fragment in _ASSESSMENT:
        args["assessment_type"] = _ASSESSMENT[fragment]
    elif tool == "get_my_grades" and fragment in _GRADE_REFERENCE:
        if fragment in {"that grade", "nilai itu"} and not context.get("single"):
            return ChatIntent(decision="grade_selection", language=language)
        # Re-run the prior selection without retaining any rows.
    elif tool == "get_my_gpa":
        term = re.fullmatch(r"(?:semester|term) (\d{1,2})(?: (?:of )?(\d{4}))?", fragment)
        year = re.fullmatch(r"(?:year |tahun )?(\d{4})", fragment)
        if term:
            args.update(scope="semester", term=int(term[1]))
            if term[2]:
                args["year"] = int(term[2])
        elif year:
            args.update(scope="semester", year=int(year[1]))
        else:
            return None
        if ("year" in args) != ("term" in args):
            remember("academic", language, tool=tool, arguments=args)
            return ChatIntent(decision="gpa_year" if "term" in args else "gpa_term", language=language)
    else:
        patch = _local_academic_patch(tool, fragment)
        if not patch:
            return None
        args.update(patch)
    try:
        options = academic_arguments(tool, args)
        record_synthetic_filters("effective", tool, options)
        return ChatIntent(academic=AcademicRequest(tool, options, language))
    except InvalidToolCall:
        return ChatIntent(decision="clarify", language=language)
