"""Local routing and validation of optional private intent proposals."""
from dataclasses import dataclass, replace
import re

from flask import current_app

from . import intent_classifier
from .academic_intent import academic_intent
from .academic_tools import ARGUMENTS, DEFAULT_PERIODS, AcademicRequest, academic_arguments
from .ai_quota import QuotaExceeded
from .ai_service import ChatError
from .intent_diagnostics import intent_event, observation, record_synthetic_filters
from .ai_tools import InvalidToolCall, validate_call
from .ai_context import json_text
from .ai_knowledge import STOP_WORDS
from .semantic_tools import CAPABILITIES
from .auth_service import AuthUnavailable
from .public_boundaries import (
    academic_concept, campus_facts, campus_policy, catalog_grounded, local_graduation_advice, navigation_code,
    navigation_request,
    normalize_question_particles,
)
from .reminder_service import (
    AmbiguousReminderTime, ReminderDraft, ReminderIntent, _CREDENTIAL_LIKE, normalize_reminder_detail,
    parse_chat_detail, reminder_chat_intent, source_span,
)

_CLARIFY = {
    "en": "Please rephrase or use My academic records or the Reminders form. No action was taken.",
    "id": "Tulis ulang permintaan atau buka menu akademik atau formulir Pengingat. Tidak ada tindakan yang dilakukan.",
}
_OTHER = re.compile(
    r"\b(?:another student|other student|someone else['’]s|student [a-z0-9]+(?:'s)?|"
    r"(?:mahasiswa|orang|siswa) lain|(?:nilai|ipk|jadwal|tugas) (?:dia|mereka|teman(?:ku| saya)?))\b", re.I,
)
_SENSITIVE = re.compile(
    r"\b(?:nim|student (?:id|number)|nik|telepon|phone|whatsapp|alamat|address|nama lengkap|full name|"
    r"username|my name is|nama saya|jwt|otp)\b|\d{5,}|\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.I,
)
_NON_ACTION = re.compile(
    r"""^(?:[>"'“‘]|(?:please |tolong )?(?:if|suppose|imagine|what if|for example|"""
    r"jika|kalau|seandainya|misalnya|contoh|apa itu|what is|what does|how (?:to|do|does)|"
    r"bagaimana|cara|explain)\b)", re.I,
)
_INFORMAL_REMINDER = re.compile(
    r"^(?P<lead>(?:ntar mal[ae]m|nanti mal[ae]m|tonight),? )?(?:tolong |please )?"
    r"(?:(?:gw|gue|gua|aku|saya) (?:mau|pengen|ingin) (?:diingetin|diingatkan)|"
    r"(?:ingatin|ingetin|ingatkan)(?: (?:gua|gue|gw|aku|saya))?|ping me|notify me)"
    r"\s+(?P<detail>.+)$", re.I,
)
_POLITE_TAIL = re.compile(r"(?:,?\s+(?:yaa?|dong|jangan lupa|please|makasih))+$", re.I)
_UNSUPPORTED_REQUEST = re.compile(
    r"^(?:please |tolong )?(?:(?:e-?mail|text|notify) me (?:when|every)|"
    r"(?:send|schedule|kirim|jadwalkan) (?:me |saya )?(?:an? |a push )?(?:e-?mail|push notification|notifikasi)|"
    r"(?:cancel|edit|delete|reschedule|batalkan|ubah|hapus) (?:my |(?:the|this|an?) )?(?:reminder|pengingat))\b",
    re.I,
)
_REMINDER_CUE = re.compile(r"\b(?:remind|reminders?|pengingat|ingetin|ingatin|ingatkan|diingetin|diingatkan)\b", re.I)
_REQUEST_CUE = re.compile(r"\b(?:i|my|me|gue|gua|gw|aku|saya|please|tolong|bisa|mau|ingin)\b", re.I)
_CAPABILITY = re.compile(
    r"^(?:(?:can|does|do) (?:you|campus ai)|(?:apakah )?(?:kamu|campus ai) (?:bisa|mendukung)|"
    r"(?:apakah )?bisa) .{0,65}\b(?:personal reminders?|reminders?|pengingat|notifikasi)\b$",
    re.I,
)
_CONDITIONAL = re.compile(r"\b(?:jangan|do not|don['’]t|unless|jika|kalau|seandainya)\b", re.I)
_UNFINISHED = re.compile(r"^(?:tugas (?:yg|yang) (?:blm|belum) (?:kelar|selesai)|(?:my )?unfinished assignments)\b", re.I)
_ASSIGNMENT_RECORD = re.compile(r"\b(?:assignments?|coursework|homework|hand-ins?|tugas)\b", re.I)


@dataclass(frozen=True)
class ChatIntent:
    reminder: ReminderIntent | None = None
    academic: AcademicRequest | None = None
    candidate: str | None = None
    detail: str = ""
    language: str = "en"
    decision: str | None = None
    sensitive: bool = False
    public_allowed: bool = False  # Authorization to export the original wording as public text.
    public_plan: "PublicPlan | None" = None
    draft: ReminderDraft | None = None
    context_used: bool = False
    reply_language: str | None = None
    followup: dict | None = None

    @property
    def private(self):
        return bool(self.reminder or self.academic or self.candidate or self.decision)


def plan_intent(question, academic, *, reference_time):
    if question is None:
        return ChatIntent(academic=academic)
    text = " ".join(question.split()).rstrip(" .!?")
    reminder = reminder_chat_intent(question)
    language = "id" if re.search(r"\b(?:gua|gue|gw|saya|aku|besok|tugas|tolong|ingat\w*|inget\w*)\b", text, re.I) else "en"
    if (reminder or academic or _ASSIGNMENT_RECORD.search(text)
            or re.search(r"\b(?:grades?|gpa|ipk|nilai|jadwal|reminders?|pengingat)\b", text, re.I)) and _OTHER.search(text):
        return ChatIntent(decision="unauthorized", language=language, sensitive=True)
    if _NON_ACTION.match(text) and not (academic and text.casefold().startswith("what is my ")):
        if academic:
            return ChatIntent(academic=AcademicRequest(None, language=academic.language))
        return ChatIntent()
    if _CAPABILITY.fullmatch(text):
        return ChatIntent(decision="capability", language=language)
    if _UNSUPPORTED_REQUEST.match(text):
        return ChatIntent(decision="unsupported", language=language)
    if academic and _UNSUPPORTED_FILTER.search(text):
        return ChatIntent(academic=AcademicRequest(None, language=academic.language))
    if re.match(r"^(?:tolong )?(?:jangan|gak usah|nggak usah) ingatin\b", text, re.I):
        return ChatIntent(reminder=ReminderIntent("no_reminder_change", language="id"))

    if re.match(r"^(?:please )?(?:don['’]t|do not|never) (?:ping|notify) me\b", text, re.I):
        return ChatIntent(reminder=ReminderIntent("no_reminder_change"))

    # Transparent shorthand normalization for deterministic academic reads.
    normalized = re.sub(r"\b(?:gua|gue|gw|aku|saya) ((?:besok|hari ini) masuk jam (?:brp|berapa))$",
                        r"\1", text, flags=re.I)
    normalized = re.sub(r"\bbrp\b", "berapa", normalized, flags=re.I)
    academic = academic or academic_intent(normalized)
    if reminder and reminder.tool == "create_my_reminder" and private_text_sensitive(question):
        intent_event("eligibility_rejected")
        return ChatIntent(reminder=ReminderIntent(reminder.tool, language=language), sensitive=True)
    if reminder and reminder.tool != "create_my_reminder":
        return ChatIntent(reminder=reminder)
    informal = _INFORMAL_REMINDER.fullmatch(text)
    if informal and not (reminder and reminder.detail and not informal["lead"]
                         and not _POLITE_TAIL.search(informal["detail"])):
        lead = (informal["lead"] or "").rstrip(", ")
        detail = " ".join(filter(None, (lead, _POLITE_TAIL.sub("", informal["detail"]))))
        if _CONDITIONAL.search(detail) or private_text_sensitive(question):
            intent_event("eligibility_rejected")
            return ChatIntent(reminder=ReminderIntent("create_my_reminder", language=language), sensitive=True)
        try:
            detail = normalize_reminder_detail(detail)
            parse_chat_detail(detail, reference_time)
        except AmbiguousReminderTime:
            pass  # Keep the local intent so the handler can ask about the two hours.
        except ChatError:
            return reminder_candidate(question, language)
        return ChatIntent(reminder=ReminderIntent("create_my_reminder", detail, language))
    if reminder:
        return ChatIntent(reminder=reminder)
    # An indirect question about a mark still needs an own-record anchor and a known assessment.
    mark = re.fullmatch(r"how did i do (?:on|in) my (midterm|final)(?: exam)?", text, re.I)
    if mark:
        expected = academic_intent(f"my {mark[1]} grades")
        return ChatIntent(academic=expected, language="en")
    mark = re.search(r"\bmy (midterm|final) marks?\b", text, re.I)
    if mark and (not academic or academic.tool == "get_my_exams"
                 and set(academic.arguments) == {"assessment_type"}):
        expected = academic_intent(f"my {mark[1]} grades")
        intent_event("local_routing_miss")
        return ChatIntent(academic=expected, candidate="academic")
    if (_UNFINISHED.match(text) or academic and academic.tool == "get_my_assignments"
            or _OWN.search(text) and _ASSIGNMENT_RECORD.search(text) and assignment_status(text)):
        status = assignment_status(text)
        if status == "unfinished":
            params = dict(academic.arguments) if academic and academic.tool == "get_my_assignments" else {}
            return ChatIntent(academic=AcademicRequest("get_my_assignments", params | {"status": status}, language))
        if status:
            return ChatIntent(academic=AcademicRequest(None, language=language))
    if academic:
        return ChatIntent(academic=academic)
    if _REMINDER_CUE.search(text) and _REQUEST_CUE.search(text):
        if _CONDITIONAL.search(text):
            return ChatIntent(reminder=ReminderIntent("create_my_reminder", language=language),
                              sensitive=private_text_sensitive(question))
        return reminder_candidate(question, language)
    return ChatIntent()


def reminder_candidate(question, language):
    intent_event("local_routing_miss")
    return ChatIntent(
        reminder=ReminderIntent("create_my_reminder", language=language),
        candidate="reminder", detail=question, language=language,
        sensitive=private_text_sensitive(question),
    )


def private_text_sensitive(question):
    return bool(_CREDENTIAL_LIKE.search(question) or _SENSITIVE.search(question))


def consent_available(plan, question):
    return bool(plan.candidate and not plan.sensitive and not private_text_sensitive(question)
                and len(question.encode("utf-8")) <= intent_classifier.MAX_UTTERANCE_BYTES
                and current_app.config["GROQ_MODEL"] == intent_classifier.MODEL
                and (current_app.config["GROQ_API_KEY"] or "").strip())


def interpret(plan, question, quota, *, reference_time):
    """Interpret once and validate without requiring agreement with the local router."""
    try:
        proposal = intent_classifier.classify(
            current_app.config["GROQ_API_KEY"].strip(), question, quota, reference_time=reference_time,
        )
    except intent_classifier.ClassifierFailure as error:
        intent_event(error.reason)
        return "clarify", clarification_for(error.clarification or "failure", plan.language)
    except QuotaExceeded:
        intent_event("provider_quota_denied")
        observation("admission", "failed", reason="provider_quota_denied")
        return "clarify", clarification_for("failure", plan.language)
    except (AuthUnavailable, ChatError):
        intent_event("provider_quota_unavailable")
        observation("admission", "failed", reason="provider_quota_unavailable")
        return "clarify", clarification_for("failure", plan.language)
    else:
        return validate_interpretation(plan, question, proposal)


def validate_interpretation(plan, question, proposal):
    """Validate a decoded plan before execution, without contacting the provider."""
    try:
        if plan.reply_language:
            proposal = proposal | {"language": plan.reply_language}
        kind, tool, language = proposal["intent"], proposal["tool"], proposal["language"]
        observation("semantic_selection", "proposed", intent=kind, tool=tool)
        evidence = proposal["evidence"]
        if evidence and source_span(" ".join(question.split()), evidence) is None:
            if kind == "reminder_preview" and explicit_reminder_creation(question):
                # Discard the quote only when the current wording independently
                # establishes the action. Novel action wording still needs its span.
                observation("backend_validation", "normalized", reason="reminder_action_quote_ignored", tool=tool)
                evidence = None
            else:
                observation("backend_validation", "failed", reason="evidence_mismatch", intent=kind, tool=tool)
                reason = "filter_uncertain" if kind == "academic_read" else "activity" if kind == "reminder_preview" else "invalid_plan"
                return "clarify", clarification_for(reason, language)
        if kind in {"choose_schedule", "continue_academic"}:
            from .followup_context import semantic_followup
            return semantic_followup(plan.followup, question, proposal)
        if kind in {"explain", "campus_policy"}:
            adaptive = kind == "explain" and plan.public_allowed
            observation("backend_validation", "passed", intent=kind)
            observation("public_boundary", "export_eligible" if adaptive else "local_only", reason=kind)
            return "public", PublicPlan(language=language, local_only=not adaptive, concept=proposal["concept"],
                                        policy=kind == "campus_policy", educational=adaptive)
        if kind in {"unauthorized", "unsupported"}:
            observation("backend_validation", "declined", reason=kind)
            message = unsupported_assignment_filter(question, language) if kind == "unsupported" else None
            return kind, message
        if kind == "clarify" and proposal["ambiguity"] != "schedule":
            observation("backend_validation", "clarification", reason=proposal["ambiguity"])
            return kind, clarification_for(proposal["ambiguity"], language)
        if kind == "no_reminder_change":
            return kind, ReminderIntent("no_reminder_change", language=language)
        args = {key: proposal[key] for key in CAPABILITIES[tool].parameters if proposal[key] is not None} if tool else {}
        if kind == "public":
            if tool:
                validate_call(tool, json_text(args))
                classroom = tool == "find_classroom"
                if (classroom or not plan.public_allowed) and not catalog_grounded(question, args, classroom=classroom):
                    raise ValueError("Restricted catalog arguments must be grounded")
                observation("backend_validation", "passed", intent=kind, tool=tool)
                local_only = not plan.public_allowed or tool == "find_classroom"
                observation("public_boundary", "local_only" if local_only else "export_eligible", tool=tool)
                return kind, PublicPlan(tool, args, language, local_only=local_only)
            if plan.public_allowed:
                observation("backend_validation", "passed", intent=kind, tool=tool)
                return kind, PublicPlan(tool, args, language)
        if kind == "clarify" and proposal["ambiguity"] == "schedule":
            fallback = fallback_schedule(question, language)
            if fallback and fallback.reminder:
                observation("backend_validation", "passed", reason="explicit_study_schedule")
                return "reminder_list", fallback.reminder
            if fallback and fallback.decision == "study_period":
                return "study_period", language
            observation("backend_validation", "clarification", reason="schedule")
            return "schedule", language
        # Private semantics never receive authority or ownership from the model.
        if kind in {"reminder_preview", "reminder_list"} and _DECLINED.search(
            re.sub(r"\bjangan lupa\b", "", question, flags=re.I)
        ):
            return "no_reminder_change", ReminderIntent("no_reminder_change", language=language)
        if kind == "reminder_preview":
            if not explicit_reminder_creation(question, evidence):
                observation("backend_validation", "declined", reason="creation_evidence_missing", tool=tool)
                advice = "graduation_planning" if local_graduation_advice(question) else (
                    "study_planning" if _ADVICE_REQUEST.match(question) and _STUDY.search(question) else None
                )
                if advice:
                    observation("public_boundary", "local_only", reason="advice_fallback")
                    return "public", PublicPlan(language=language, local_only=True,
                                                concept=advice)
                return "clarify", clarification_for("creation_evidence_missing", language)
            observation("backend_validation", "deferred", reason="reminder_source_check", intent=kind, tool=tool)
            return kind, (ReminderIntent(tool, question, language), proposal)
        if kind == "reminder_list":
            category = args.get("category")
            if _personal_schedule(question) and _STUDY.search(question) and reminder_period_unsupported(question):
                raise AcademicFilterError("filter_unsupported", "period")
            if _STUDY.search(question) and category is None:
                raise ValueError("Study filter omitted")
            if category and not (re.search(rf"\b{category}\b", question, re.I)
                                 or category == "study" and _STUDY.search(question)):
                raise ValueError("Category not grounded")
            observation("backend_validation", "passed", intent=kind, tool=tool)
            return kind, ReminderIntent(tool, language=language, category=category)
        if kind == "academic_read":
            if _NON_ACTION.match(question) and not question.casefold().startswith("what is my "):
                return "clarify", clarification_for("record", language)
            from .followup_context import inherit_academic_filters
            contextual = inherit_academic_filters(plan.followup, question, tool, args, language, evidence)
            if contextual is not None:
                return contextual
            try:
                args = academic_filters_grounded(question, tool, academic_arguments(tool, args), evidence)
            except AcademicFilterError as error:
                observation("backend_validation", "failed", reason=error.reason, parameter=error.parameter, tool=tool)
                message = unsupported_assignment_filter(question, language) if error.parameter == "status" else None
                return "clarify", message or clarification_for(error.reason, language)
            record_synthetic_filters("effective", tool, args)
            observation("backend_validation", "passed", intent=kind, tool=tool)
            return kind, AcademicRequest(tool, args, language)
        intent_event("intent_mismatch")
        observation("backend_validation", "failed", reason="public_boundary" if kind == "public" else "intent_mismatch")
    except AcademicFilterError as error:
        observation("backend_validation", "failed", reason=error.reason, parameter=error.parameter)
        return "clarify", clarification_for(error.reason, language)
    except (InvalidToolCall, ValueError, RecursionError):
        intent_event("parameter_validation_failure")
        observation("backend_validation", "failed", reason="parameter_validation_failure")
    return "clarify", None


_FILTER_WORDS = {
    "assessment_type": {"UTS": r"\b(?:uts|midterms?)\b", "UAS": r"\b(?:uas|finals?)\b"},
    "period": {"today": r"\b(?:today|hari ini)\b", "tomorrow": r"\b(?:tomorrow|besok|day after today)\b",
               "this_week": r"\b(?:this week|minggu ini|week ends)\b",
               "upcoming": r"\b(?:upcoming|mendatang|berikutnya)\b",
               "all": r"\b(?:all|semua|seluruh)\b"},
    "scope": {"semester": r"\b(?:ips|term|semester)\b", "cumulative": r"\b(?:ipk|cumulative|overall|gabungan|every term)\b"},
}
_UNSUPPORTED_FILTER = re.compile(
    r"\b(?:last week|next week|minggu (?:lalu|depan)|specific course|lecturer|dosen|"
    r"day after tomorrow)\b", re.I,
)
_NOT_SUBMITTED = re.compile(
    r"\b(?:not(?: yet)?|haven['’]t|hasn['’]t|have not|has not|yet to) (?:been )?"
    r"(?:submit(?:ted)?|turn(?:ed)? in|hand(?:ed)? in|finish(?:ed)?|complet(?:e|ed))\b"
    r"|\b(?:belum|blm)\s+(?:(?:saya|aku|gue|gua|gw)\s+)?"
    r"(?:di\s*)?(?:kumpul\w*|kukumpul\w*|selesai|kelar|kirim\w*|submit\w*)\b", re.I,
)
_PENDING_SUBMISSION = re.compile(
    r"\b(?:unfinished|unsubmitted|outstanding|pending)\b"
    r"|\b(?:still (?:need(?:s)?|have) |(?:left|yet) )"
    r"(?:submitting|to (?:be submitted|submit|hand in|turn in))\b"
    r"|\b(?:awaiting|waiting for) submission\b", re.I,
)
_SUBMITTED = re.compile(
    r"\b(?:submitted|turned in|handed in|finished|completed|graded|complete|"
    r"(?:sudah|udah)\s+(?:(?:saya|aku|gue|gua|gw)\s+)?"
    r"(?:di\s*)?(?:kumpul\w*|kukumpul\w*|selesai|kelar|kirim\w*|submit\w*))\b", re.I,
)
_STATUS_AMBIGUOUS = re.compile(
    r"\b(?:pending|waiting for|awaiting) (?:grading|feedback|(?:my |the )?grades?|review)\b"
    r"|\b(?:not|except|excluding|anything but|other than|kecuali|selain|bukan) "
    r"(?:the )?(?:unfinished|outstanding|unsubmitted|pending)\b"
    r"|\b(?:don['’]t|do not|never|jangan|nggak|gak|tidak) "
    r"(?:show|list|include|need|have|tampilkan|lihat|perlu)\b"
    r"|\b(?:still waiting(?! for submission\b)|belum|blm)\b", re.I,
)


def assignment_status(question):
    """Recognize submission constraints and decline states the read tool cannot represent."""
    text = " ".join(question.split())
    remainder = _NOT_SUBMITTED.sub(" ", text)
    unqualified = _PENDING_SUBMISSION.sub(" ", remainder)
    # A passive future obligation is unfinished, not an assertion of completed work.
    pending = remainder != unqualified or remainder != text
    completed = bool(_SUBMITTED.search(unqualified))
    if pending and completed:
        return "conflicting"
    if _STATUS_AMBIGUOUS.search(remainder):
        return "unsupported"
    if completed:
        return "completed"
    return "unfinished" if pending else None


def unsupported_assignment_filter(question, language):
    if _ASSIGNMENT_RECORD.search(question) and assignment_status(question) == "completed":
        return ("Filter tugas yang sudah dikumpulkan tidak tersedia. Chat dapat memfilter tugas yang belum dikumpulkan."
                if language == "id" else
                "The completed assignments filter is unavailable. Chat can filter for assignments still awaiting submission.")
    return None


class AcademicFilterError(ValueError):
    def __init__(self, reason, parameter=None):
        self.reason = reason
        self.parameter = parameter
        super().__init__(reason)


def academic_filters_grounded(question, tool, args, evidence=None, *, partial=False):
    """Check supported constraints, without asking the backend to reselect the intent."""
    question = re.sub(r"\b(?:the )?day after today\b", "tomorrow", question, flags=re.I)
    args = dict(args)
    if _UNSUPPORTED_FILTER.search(question):
        raise AcademicFilterError("filter_unsupported")
    allowed = ARGUMENTS[tool]
    if tool == "get_my_assignments" or _ASSIGNMENT_RECORD.search(question):
        status = assignment_status(question)
        if status in {"conflicting", "unsupported", "completed"}:
            raise AcademicFilterError("filter_conflicting" if status == "conflicting" else "filter_unsupported", "status")
        if status and tool != "get_my_assignments":
            raise AcademicFilterError("filter_unsupported", "status")
        if status and args.get("status") != status:
            raise AcademicFilterError("filter_information_missing", "status")
        if not status and args.get("status") and (
            not evidence or not re.search(r"\b(?:still (?:sitting )?in drafts?|masih (?:di )?draf)\b", evidence, re.I)
            or source_span(" ".join(question.split()), evidence) is None
        ):
            raise AcademicFilterError("filter_evidence_missing" if not evidence else "filter_uncertain", "status")
    period_default = DEFAULT_PERIODS.get(tool)
    uncertain = []
    for field, mapping in _FILTER_WORDS.items():
        present = {value for value, expression in mapping.items() if re.search(expression, question, re.I)}
        proposed = args.get(field)
        if field == "scope":
            if tool == "get_my_gpa":
                # A general reference to courses/terms is not itself a scope selector.
                if proposed == "cumulative" and present == {"semester"}:
                    raise AcademicFilterError("filter_value_mismatch", field)
                if proposed == "semester" and "semester" not in present:
                    uncertain.append(field)
            continue
        if field == "period" and (period_default == "all" or present - {"all"}):
            present.discard("all")  # "All" may describe the records, not a date range.
        if field not in allowed:
            if present - {"all"}:
                raise AcademicFilterError("filter_unsupported", field)
            continue
        if len(present) > 1:
            raise AcademicFilterError("filter_conflicting", field)
        effective = proposed if proposed is not None else period_default if field == "period" else None
        if present and effective not in present:
            reason = "filter_information_missing" if proposed is None else "filter_value_mismatch"
            raise AcademicFilterError(reason, field)
        if partial and field == "period" and present and proposed is None:
            # A grounded request for the default also replaces a prior filter.
            args[field] = effective
        if not present and proposed is not None and not (field == "period" and proposed == period_default):
            uncertain.append(field)
    if tool in {"get_my_grades", "get_my_assignments", "get_my_schedule", "get_my_exams"} and re.search(
        r"\b[A-Z]{2,}[ -]?[0-9]{2,}\b|\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b", question, re.I,
    ):
        raise AcademicFilterError("filter_unsupported")  # Neither course codes nor exact academic dates are filters.
    if tool == "get_my_gpa":
        years = set(re.findall(r"\b(?:19|20)[0-9]{2}\b", question))
        if len(years) > 1 or re.search(r"\b(?:term|semester)\s+\d+\s+(?:or|atau)\s+\d+\b", question, re.I):
            raise AcademicFilterError("filter_conflicting")
        requested = {"year"} if years else set()
        if re.search(r"\b(?:term|semester)\s+\d+\b", question, re.I):
            requested.add("term")
        if requested and not (requested if partial else {"year", "term"}) <= args.keys():
            raise AcademicFilterError("filter_information_missing")
    for field in ("year", "term"):
        if field in args:
            words = {1: "first|satu", 2: "second|dua", 3: "third|tiga"}.get(args[field], str(args[field]))
            if not re.search(rf"\b(?:{args[field]}|{words})\b", question, re.I):
                raise AcademicFilterError("filter_value_mismatch", field)
    if tool == "get_my_schedule" and (_REMINDER_CUE.search(question) or _STUDY.search(question)):
        raise AcademicFilterError("filter_unsupported")

    # Recognized expressions constrain the plan. A verbatim excerpt lets the
    # model interpret one other semantic filter without another sentence parser.
    if uncertain:
        if not evidence:
            raise AcademicFilterError("filter_evidence_missing", uncertain[0])
        excerpt_words = re.findall(r"[^\W_]+", evidence.casefold())
        general_words = STOP_WORDS | {"my", "me", "show", "list", "coursework", "grades", "assignments",
                                      "records", "jadwal", "tugas", "nilai", "aku", "lihat", "tampilkan"}
        if (len(uncertain) > 1 or len(excerpt_words) < 2 or not set(excerpt_words) - general_words
                or source_span(" ".join(question.split()), evidence) is None):
            raise AcademicFilterError("filter_uncertain", uncertain[0])
        observation("backend_validation", "grounded", reason="filter_source_quote", parameter=uncertain[0], tool=tool)
    if not partial and period_default is not None and args.get("period") == period_default:
        del args["period"]
        observation("backend_validation", "normalized", reason="default_period_normalized", tool=tool)
    return args


def clarify_message(language):
    return _CLARIFY[language]


# Broad sensitivity cues hold uncertain requests locally without consent. They
# neither determine the tool nor exclude unfamiliar text from semantic planning.
_PRIVATE_CUE = re.compile(
    r"\b(?:how did i do|what did i get|my (?:marks?|grades?|gpa|credits?|courses?|results?|classes|records?|assignments?|midterms?)|"
    r"enrol[ml]?ent|coursework|submissions?|marks? on file|assessment results?|recorded grades?|"
    r"grade point average|gpa|cgpa|presensi|(?:rekap|data) (?:saya|aku)|"
    r"my section|nilai(?:ku)?|ipk|ips|uts|uas|reminders?|pengingat|remind|nudge|"
    r"diingetin|diingatkan|unfinished|jam masuk)\b", re.I,
)
_DECLINED = re.compile(
    r"\b(?:don['’]t|do not|never|no need to|jangan|(?:tidak|ga|gak|nggak|tak) (?:usah|perlu)|enggak jadi|nggak jadi)\b",
    re.I,
)
_STUDY = re.compile(r"\b(?:study|belajar|revision|revisi|revision sessions?)\b", re.I)


@dataclass(frozen=True)
class PublicPlan:
    tool: str | None = None
    arguments: dict | None = None
    language: str = "en"
    local_only: bool = False
    concept: str | None = None
    policy: bool = False
    educational: bool = False
    grounded: bool = False


_SCHEDULE = re.compile(r"\b(?:jadwal|schedule|timetable|agenda)\b", re.I)
_SCHEDULE_RECORD = re.compile(
    r"\b(?:classes|class|lectures?|kelas|kuliah|perkuliahan|exams?|ujian|uts|uas|assignments?|tugas)\b", re.I,
)
_OWN = re.compile(r"\b(?:my|mine|saya|aku|gua|gue|gw)\b|\bjadwalku\b", re.I)
_ID = re.compile(r"\b(?:apa|apakah|cara|di|mana|beda|jelaskan|pengertian|rumus|gimana|bagaimana|"
                 r"berapa|tolong|jadwal|syarat|ruang(?:an)?|kelulusan|pengingat)\b", re.I)


def _personal_schedule(question):
    return (_SCHEDULE.search(question) and _OWN.search(question) and not _SCHEDULE_RECORD.search(question)
            and not _REMINDER_CUE.search(question))


_REMINDER_WRITE = re.compile(r"\b(?:creat\w*|add|set|save|put|place|drop|"
                             r"buat\w*|bikin\w*|pasang|masuk(?:kan|in))\b", re.I)
_REMINDER_ADDRESS = re.compile(
    r"\b(?:remind me|nudge me|ping me|ingatkan|ingetin|ingatin|diingetin|diingatkan)\b", re.I,
)
_REMINDER_DESIRE = re.compile(r"\b(?:(?:i(?:['’]d| would) (?:love|like|appreciate)|i (?:need|want)) (?:an? )?reminder|"
    r"(?:mau|ingin|pengen) (?:diingatkan|diingetin|pengingat))\b", re.I,
)
_ADVICE_REQUEST = re.compile(r"^(?:(?:any|i (?:need|want)|please give me|ada|minta) )?(?:tips?|advice|saran)\b", re.I)


_DIRECTED_REQUEST = re.compile(
    r"^(?:(?:please|tolong|mohon)\b|(?:can|could|would|will) you\b|bisa(?:kah)?\b)", re.I,
)
_INTO_SCHEDULE = re.compile(
    r"\b(?:into|onto|ke)\s+(?:[\w'-]+\s+){0,5}(?:schedule|agenda|calendar|jadwal|pengingat|reminders?)\b", re.I,
)
_READ_OR_ADVICE = re.compile(
    r"^(?:(?:please|tolong|mohon|(?:can|could|would|will) you(?: please)?|bisa(?:kah)?)[ ,]+)?"
    r"(?:show|list|view|read|display|check|look|tell|explain|review|imagine|picture|lihat(?:kan)?|tampilkan|"
    r"cek|jelaskan|beri tahu)\b", re.I,
)
_DELIVERY = re.compile(r"\b(?:via (?:email|text|whatsapp)|push notifications?|email me|text me|"
                       r"(?:lewat|via) (?:email|whatsapp)|notifikasi push)\b", re.I)
_METALANGUAGE = re.compile(r"(?:(?:give|show|beri) (?:me |saya )?(?:an? )?)?(?:how (?:to|would)|whether|example|contoh|apakah bisa|cara)\b", re.I)


def explicit_reminder_creation(question, evidence=None):
    """Separate a grounded request to add an entry from its title and times."""
    text = " ".join(question.split())
    request = _DIRECTED_REQUEST.match(text)
    framing = text[request.end():].lstrip(" ,") if request else text
    if (_NON_ACTION.match(text) or _READ_OR_ADVICE.match(text) or _ADVICE_REQUEST.match(text)
            or _METALANGUAGE.match(framing) or _DELIVERY.search(text) or _CAPABILITY.fullmatch(text)):
        return False
    if _REMINDER_ADDRESS.search(text) or _REMINDER_CUE.search(text) and (
        _REMINDER_WRITE.search(text) or _REMINDER_DESIRE.search(text)
    ):
        return True
    # An explicit request to put something into a schedule carries evidence
    # even with an unfamiliar verb. The planner must quote that clause.
    clause = source_span(text, evidence) if evidence and request else None
    if clause is None:
        return False
    predicate = text[max(request.end(), clause.start()):clause.end()].lstrip(" ,")
    destination = _INTO_SCHEDULE.search(predicate)
    return bool(destination and len(predicate[:destination.start()].split()) >= 2
                and len(text[request.end():max(request.end(), clause.start())].split()) <= 2)


def reminder_period_unsupported(question):
    periods = _FILTER_WORDS["period"]
    return bool(_UNSUPPORTED_FILTER.search(question) or any(
        re.search(periods[key], question, re.I) for key in ("today", "tomorrow", "this_week")
    ))


def fallback_schedule(question, language):
    framing = _NON_ACTION.match(question)
    if framing and framing[0].casefold() not in {"what is", "what does"}:
        return None
    if not _personal_schedule(question) or _DECLINED.search(question) or _UNSUPPORTED_FILTER.search(question):
        return None
    if not _STUDY.search(question):
        return ChatIntent(decision="schedule", language=language)
    if reminder_period_unsupported(question):
        return ChatIntent(decision="study_period", language=language)
    return ChatIntent(reminder=ReminderIntent("get_my_reminders", language=language, category="study"))


def route_intent(question, academic, profile, consent, *, reference_time, demo=False, campus=None):
    local = plan_intent(question, academic, reference_time=reference_time)
    if question and _ID.search(normalize_question_particles(question)):
        local = replace(local, language="id")
    if question is None or local.decision or local.sensitive or (local.reminder and local.reminder.tool == "no_reminder_change"):
        return local
    student = profile is not None and profile.role == "student" and not demo
    semantic = student and profile.intent_consent and consent is not False
    if local.academic and local.academic.tool == "get_my_profile":
        without_labels = re.sub(r"\b(?:nim|student (?:id|number))\b", "", question, flags=re.I)
        if not private_text_sensitive(without_labels) and private_text_sensitive(question):
            return local  # A named profile field is safe on the local own-record route.
    if private_text_sensitive(question) and (student or local.private or _PRIVATE_CUE.search(question)):
        if local.academic and not local.reminder:
            return ChatIntent(decision="unauthorized", sensitive=True, language=local.language)
        return ChatIntent(decision="sensitive", sensitive=True, language=local.language)
    language = local.language
    if campus_policy(question, bool(campus)):
        return ChatIntent(public_plan=PublicPlan(language=language, local_only=True, policy=True))
    # Institutional deadlines can contain the same noun as a personal
    # assignment request. Keep this route local and exclude personal records.
    campus_deadline = (local.academic and local.academic.tool == "get_my_assignments"
                       and not _OWN.search(question)
                       and not re.search(r"\b(?:assignment|assignments|homework|tugas)\b", question, re.I))
    if (campus_facts(question) and not navigation_request(question)
            and (not local.private or campus_deadline and not local.reminder)):
        return ChatIntent(public_plan=PublicPlan(language=language, local_only=True, grounded=True))
    concept = academic_concept(question)
    if concept:
        adaptive = semantic and not _OWN.search(question) and not local.private
        return ChatIntent(public_allowed=adaptive, public_plan=PublicPlan(
            language=language, local_only=not adaptive, concept=concept, educational=adaptive,
        ))
    if not semantic and local_graduation_advice(question):
        return ChatIntent(public_plan=PublicPlan(language=language, local_only=True,
                                                concept="graduation_planning"))
    room = navigation_code(question)
    if room and not local.reminder:
        return ChatIntent(public_plan=PublicPlan("find_classroom", {"query": room}, language, local_only=True))
    # Only genuine informational framing bypasses interpretation. A sentence
    # that could refer to a private record remains held even if it is a question.
    risk = local.private or bool(_PRIVATE_CUE.search(question) or _personal_schedule(question))
    educational = _NON_ACTION.match(question) and not local.private and not _OWN.search(question)
    if local.reminder and local.reminder.tool == "create_my_reminder" and local.reminder.detail:
        try:
            parse_chat_detail(local.reminder.detail, reference_time)
        except ChatError:
            if student and not _CONDITIONAL.search(local.reminder.detail):
                from .reminder_service import local_reminder_draft
                draft = local_reminder_draft(local.reminder.detail, reference_time)
                if draft:
                    return ChatIntent(reminder=local.reminder, draft=draft, language=language)
        else:
            return local
    if local.reminder and local.reminder.tool == "get_my_reminders" and not local.reminder.detail:
        return local
    reminder_example = (
        _NON_ACTION.match(question) and _REMINDER_CUE.search(question)
        and re.search(r"\b(?:what if|suppose|imagine|example|contoh|python|programming)\b", question, re.I)
        and not _PRIVATE_CUE.search(_REMINDER_CUE.sub("", question))
    )
    if (educational and not risk) or reminder_example:
        return replace(local, public_allowed=True)
    if semantic:
        fallback = (ReminderIntent("create_my_reminder", language=local.language)
                    if explicit_reminder_creation(question) else None)
        return ChatIntent(candidate="semantic", reminder=fallback, detail=question, language=local.language,
                          public_allowed=not risk)
    schedule = fallback_schedule(question, language)
    if schedule:
        return schedule
    if local.academic and _REMINDER_CUE.search(question) and not _NON_ACTION.match(question):
        return ChatIntent(candidate="semantic", detail=question, language=local.language)
    if local.academic and local.academic.tool and _UNSUPPORTED_FILTER.search(question):
        # The existing local reply already explains supported filters.
        return ChatIntent(academic=AcademicRequest(None, language=local.academic.language))
    if risk and not local.private:
        return ChatIntent(candidate="semantic", detail=question, language=local.language)
    return local


def clarification_for(reason, language):
    messages = {
        "activity": ("What activity should the reminder record?", "Kegiatan apa yang ingin diingatkan?"),
        "date": ("Which date should I use?", "Tanggal berapa yang dimaksud?"),
        "reminder_form": ("I couldn’t verify that date or time. Open Reminders and use the form to enter the details.",
                          "Saya belum bisa memastikan tanggal atau jam itu. Buka Pengingat dan isi formulirnya."),
        "future_time": ("That time has passed. What future date and time in WIB should I use?",
                        "Waktu itu sudah lewat. Tanggal dan jam WIB berikutnya yang mana?"),
        "time": ("What time in WIB? Include morning, evening or a 24-hour time.",
                 "Jam berapa WIB? Sebutkan pagi, malam, atau waktu 24 jam."),
        "campus": ("Which campus should I look up?", "Kampus mana yang dimaksud?"),
        "filter": ("Which supported filter should I use?", "Filter mana yang ingin digunakan?"),
        "filter_unsupported": ("This lookup cannot apply the requested filter. Which supported filter should I use?",
                               "Pencarian ini tidak mendukung filter tersebut. Filter yang mana yang bisa digunakan?"),
        "filter_conflicting": ("You mentioned conflicting filters. Which one should I use?",
                               "Ada filter yang bertentangan. Filter mana yang harus digunakan?"),
        "filter_evidence_missing": ("Which filter should I apply to these records?", "Filter mana untuk catatan ini?"),
        "filter_value_mismatch": ("The proposed filter does not match your wording. Which filter should I use?",
                                  "Filter yang diusulkan tidak sesuai. Filter mana yang dimaksud?"),
        "filter_information_missing": ("Which filter did you mean? For a specific semester, include its year and term.",
                                       "Filter mana yang dimaksud? Untuk semester tertentu, sertakan tahun dan nomor semester."),
        "filter_uncertain": ("I could not verify the requested filter. Which filter did you mean?",
                             "Filter tidak dapat diperiksa. Filter mana yang dimaksud?"),
        "recurrence": ("Only one-time reminders are supported. Which date should I use?",
                       "Pengingat hanya bisa dibuat sekali. Tanggal berapa yang dimaksud?"),
        "category": ("Which reminder category should I use: study, assignment, exam, or other?",
                     "Pilih kategori pengingat: belajar, tugas, ujian, atau lainnya."),
        "multiple": ("Which one request should I handle first?", "Permintaan mana yang ingin diproses dulu?"),
        "conflicting": ("Which of the conflicting details should I use?", "Detail mana yang benar di antara pilihan yang bertentangan?"),
        "grade_selection": ("That lookup covers more than one grade or returned none. Which assessment type, UTS or UAS, should I look up?",
                            "Pencarian tadi menampilkan beberapa nilai atau tidak menemukan nilai. Nilai UTS atau UAS yang dimaksud?"),
        "creation_evidence_missing": ("I couldn’t verify a request to create a reminder. You can ask to view reminders or use the reminder form.",
                                      "Saya tidak menemukan permintaan membuat pengingat. Kamu bisa melihat daftar pengingat atau memakai formulir Pengingat."),
        "context_evidence_missing": ("I couldn’t identify the earlier selection. Name the record or filter you want to use.",
                                     "Saya belum bisa menentukan pilihan sebelumnya. Sebutkan jenis catatan atau filter yang diinginkan."),
        "schedule_options": ("Choose “class timetable” or “study reminders” to open one list. You can also ask a new question.",
                             "Pilih “jadwal kuliah” atau “pengingat belajar” untuk membuka salah satu daftar. Kamu juga bisa mengajukan pertanyaan baru."),
        "study_period": ("Chat shows upcoming study reminders. Use Reminders to browse other dates.",
                         "Chat menampilkan pengingat belajar mendatang. Buka Pengingat untuk melihat tanggal lain."),
        "gpa_term": ("Which semester number should I use?", "Semester ke berapa?"),
        "gpa_year": ("Which academic year should I use?", "Tahun akademik berapa?"),
        "schedule": ("Do you mean your class timetable or your personal study reminders?",
                     "Maksudnya jadwal kuliah atau pengingat belajar pribadi?"),
        "record": ("Which record do you need: grades, assignments, classes, exams, or reminders?",
                   "Catatan mana yang dibutuhkan: nilai, tugas, kelas, ujian, atau pengingat?"),
        "invalid_plan": ("I could not validate the AI interpretation. Use the academic menu or the reminder form.",
                         "Interpretasi AI tidak dapat divalidasi. Gunakan menu akademik atau formulir pengingat."),
        "failure": ("AI interpretation is unavailable for this request. Choose an academic quick action or use Reminders.",
                    "Interpretasi AI tidak tersedia untuk pesan ini. Pilih menu akademik atau gunakan Pengingat."),
    }
    return messages.get(reason, messages["record"])[language == "id"]
