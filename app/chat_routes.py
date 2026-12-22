import json
import re

from dataclasses import asdict, replace

from flask import Blueprint, current_app, g, jsonify, make_response, render_template, request
from werkzeug.exceptions import HTTPException

from . import reminder_service
from .academic_intent import academic_intent
from .action_reliability import CLARIFICATION, NO_ACTION, UNSUPPORTED, set_status
from .academic_tools import (
    StudentAccessRequired, dispatch_academic, dispatch_demo_academic, require_student, validate_academic_request,
)
from .ai_context import MAX_CONTEXT_TOKEN, restore_context, save_context
from .ai_knowledge import CampusConflict, PublicKnowledge, campus_name, campus_unavailable
from .ai_quota import QuotaExceeded, TurnQuota, subject_hash
from .ai_service import ChatError, answer_chat, reviewed_answer
from .chat_language import inferred_language, language_for, language_notice, language_request
from .ai_tools import InvalidToolCall, unique_keys
from .auth_service import AccessDenied, AuthUnavailable
from .authorization import CSRF_TTL, browser_session, clear_cookie, csrf_token, set_cookie
from .demo_data import REFERENCE_TIME
from .intent_router import (
    PublicPlan, clarification_for, clarify_message, consent_available, interpret, route_intent,
    unsupported_assignment_filter,
)
from .intent_diagnostics import dispatch_observed, final_routing, intent_event, observation, routing_observed
from .followup_context import (
    MAX_RECEIPT, finish_context, looks_like_answer, mark_context_used, protect_pending_selection, read_followup,
    remember, remember_academic,
    resolve_followup, with_followup,
)
from .reminder_service import ambiguous_time_message, handle_reminder
from .public_boundaries import educational_answer, navigation_code
from .session_service import session_hash
from .visitor_session import active_demo, demo_cookie, guest_id, start_guest


chat = Blueprint("chat", __name__)
AI_UNAVAILABLE = "Chat is temporarily unavailable. Try again later."
EXPIRED_LOGIN = "Your sign-in expired. Reload the page or sign in again."


def _profile():
    token = browser_session()
    if token is None:
        return None
    profile = current_app.extensions["campus_sessions"].resolve(token)
    if profile.role not in {"student", "admin"}:
        raise AccessDenied()
    return profile


def render_chat_page():
    token = None
    guest = demo = None
    clear_session = False
    message = "Chat is unavailable while the application is being configured."
    try:
        token = csrf_token()
        g.profile = _profile()
        guest = guest_id() if g.profile is None else None
        demo = active_demo(guest, token)
        if not (current_app.config["GROQ_API_KEY"] or "").strip():
            message = "Public AI chat is temporarily unavailable."
        else:
            message = None
    except HTTPException:
        pass  # The public landing page remains available without auth configuration.
    except AccessDenied:
        clear_session = True
        message = EXPIRED_LOGIN
    except AuthUnavailable:
        message = AI_UNAVAILABLE

    student = g.get("profile") is not None and g.profile.role == "student"
    visitor = bool(token and browser_session() is None)
    response = make_response(render_template(
        "home.html", csrf_token=token, unavailable=message, academic_available=student or bool(demo),
        intent_settings=student,
        history_available=student and bool(current_app.config["CHAT_DATABASE_URL"]),
        show_demo_entry=visitor and not demo, demo_mode=bool(demo), demo_reference=REFERENCE_TIME,
    ))
    if clear_session:
        clear_cookie(response, "SESSION_COOKIE_NAME")
        clear_cookie(response, "CSRF_COOKIE_NAME")
    elif token:
        set_cookie(response, "CSRF_COOKIE_NAME", token, CSRF_TTL)
        if visitor and guest is None:
            start_guest(response)
    if token and demo_cookie() is not None and not demo:
        clear_cookie(response, "DEMO_COOKIE_NAME")
    return response


def _error(message, status, retry_after=None):
    if language_for("en") == "id":
        message = {
            401: "Sesi masuk tidak tersedia. Silakan masuk kembali.",
            403: "Kamu tidak memiliki izin untuk permintaan ini.",
            429: "Batas chat atau penyedia AI tercapai. Coba lagi nanti.",
            502: "Jawaban AI tidak dapat digunakan. Coba lagi.",
            503: "Chat sedang tidak tersedia. Coba lagi nanti.",
            504: "Penyedia AI terlalu lama merespons. Coba lagi.",
        }.get(status, message)
    response = jsonify(error=message)
    if retry_after:
        response.headers["Retry-After"] = str(retry_after)
    return response, status


@chat.errorhandler(HTTPException)
def chat_http_error(error):
    messages = {
        400: "The request could not be verified. Reload the page and try again.",
        403: "Chat is unavailable on this connection.",
        413: "The chat request is too large. Start a new chat or shorten your message.",
        503: AI_UNAVAILABLE,
    }
    return _error(messages.get(error.code, "Chat could not accept the request."), error.code)


def json_payload():
    if request.mimetype != "application/json":
        raise ChatError("Send an application/json request.", 415)
    try:
        return json.loads(request.get_data(), object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        return None


def chat_payload(data, *, temporary=False):
    if isinstance(data, dict) and "reply_language" in data:
        language = data["reply_language"]
        if language not in ("en", "id"):
            raise ChatError("Choose English or Indonesian for chat replies.", 400)
        g.chat_language = language
    if isinstance(data, dict) and "academic" in data and data.keys() <= {"academic", "reply_language"}:
        return None, "", None, validate_academic_request(data["academic"])
    allowed = {"message", "campus", "intent_consent", "followup", "reply_language"}
    if temporary:
        allowed.add("context")
    if not isinstance(data, dict) or not data.keys() <= allowed:
        raise ChatError("Send one chat message or one academic action.", 400)
    # Legacy clients may opt out for a turn. A chat payload never grants consent.
    if "intent_consent" in data and type(data["intent_consent"]) is not bool:
        raise ChatError("Use a boolean for one-message interpretation consent.", 400)
    question, context = data.get("message"), data.get("context", "")
    if (not isinstance(question, str) or not 1 <= len(question) <= 2000 or not question.strip()
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", question)):
        raise ChatError("Enter a message of 1 to 2,000 characters.", 400)
    followup = data.get("followup", "")
    if not isinstance(followup, str) or len(followup) > MAX_RECEIPT:
        raise ChatError("Chat follow-up context is invalid.", 400)
    if not isinstance(context, str) or len(context) > MAX_CONTEXT_TOKEN:
        raise ChatError("Chat context is invalid. Start a new chat.", 400)
    try:
        question.encode("utf-8")
        campus = campus_name(data["campus"]) if "campus" in data else None
    except UnicodeError:
        raise ChatError("Enter a message with valid text.", 400) from None
    except ValueError as error:
        raise ChatError(str(error), 400) from None
    language, content = language_request(question.strip())
    if language:
        g.chat_language = language
        g.chat_language_only = not content
    return content or question.strip(), context, campus, academic_intent(content) if content else None


def public_key():
    key = (current_app.config["GROQ_API_KEY"] or "").strip()
    if not key:
        raise ChatError(AI_UNAVAILABLE)
    return key


def public_knowledge():
    key = "campus_ai.public_knowledge"
    if key not in request.environ:
        request.environ[key] = PublicKnowledge(current_app.extensions["campus_sessions"].auth.client)
    return request.environ[key]


def public_answer(key, question, campus_name_hint, turns, quota, *, planned=None):
    knowledge = public_knowledge()
    campus = knowledge.campus(campus_name_hint) if campus_name_hint else None
    if campus_name_hint and campus is None:
        observation("public_preflight", "failed", reason="selected_campus_unavailable")
        raise ChatError("That campus is unavailable. Check its name or leave the campus field blank.", 400)
    mentioned, unavailable_label = knowledge.campus_in_question(question)
    if campus and (unavailable_label or (mentioned and campus.id != mentioned.id)):
        observation("public_preflight", "failed", reason="campus_conflict")
        raise ChatError("The campus in your message conflicts with the selected campus.", 400)
    if unavailable_label:
        observation("public_preflight", "abstained", reason="named_campus_unavailable")
        return campus_unavailable(question, unavailable_label, language=g.get("chat_language")), []
    options = {"planned": planned} if planned is not None else {}
    if g.get("chat_language"):
        options["language"] = g.chat_language
    return answer_chat(key, current_app.config["GROQ_MODEL"], question, turns, knowledge, campus or mentioned, quota, **options)


def prepare_intent(question, academic, profile, consent, reference_time, followup, campus, *, demo=False):
    if g.get("chat_language_only"):
        command = g.chat_language
        from .intent_router import ChatIntent
        g.chat_language = command
        if followup:
            g.chat_followup = followup
            g.chat_followup_deadline = g.chat_incoming_context_deadline
            g.chat_context_retained = True
            observation("context", "retained", operation=followup["kind"], reason="language_preference")
        plan = ChatIntent(decision="language_preference", language=command, reply_language=command)
        routing_observed(plan, profile, consent)
        return plan, campus
    plan = resolve_followup(
        followup, question, campus, reference_time, lambda label: public_knowledge().campus(label),
    ) or route_intent(question, academic, profile, consent, reference_time=reference_time, demo=demo, campus=campus)
    plan = protect_pending_selection(plan, followup, question)
    if followup.get("kind") == "campus" and campus is None and question and not plan.sensitive:
        room = navigation_code(question)
        if room:
            plan = replace(plan, candidate=None, academic=None, decision=None, reminder=None, public_allowed=False,
                           public_plan=PublicPlan("find_classroom", {"query": room}, plan.language, local_only=True))
            g.chat_inherited_campus = followup["campus"]
    preference = g.get("chat_language") or inferred_language(question)
    if preference:
        public = replace(plan.public_plan, language=preference) if plan.public_plan else None
        plan = replace(plan, language=preference, reply_language=preference, public_plan=public,
                       reminder=replace(plan.reminder, language=preference) if plan.reminder else None,
                       academic=replace(plan.academic, language=preference) if plan.academic else None)
    routing_observed(plan, profile, consent)
    return plan, campus


def restricted_public_answer(plan, question, campus_hint, quota, profile, guest=None):
    quota.chat(profile, guest)
    observation("response_generation", "local", reason="educational" if plan.concept else "reviewed_lookup")
    if plan.concept:
        return educational_answer(plan.concept, plan.language), []
    knowledge = public_knowledge()
    selected = knowledge.campus(campus_hint) if campus_hint else None
    if campus_hint and selected is None:
        return campus_unavailable(question, campus_hint, language=plan.language), []
    mentioned, unavailable = knowledge.campus_in_question(question)
    if selected and (unavailable or (mentioned and selected.id != mentioned.id)):
        raise ChatError("The campus in your message conflicts with the selected campus.", 400)
    if unavailable:
        return campus_unavailable(question, unavailable, language=plan.language), []
    selected = selected or mentioned
    if not selected and g.get("chat_inherited_campus"):
        selected = knowledge.campus(g.chat_inherited_campus)
        if selected:
            mark_context_used("campus", "local")
    requested = (plan.arguments or {}).get("campus")
    if requested and selected is None:
        selected = knowledge.campus(requested)
        if selected is None:
            return campus_unavailable(question, requested, language=plan.language), []
    result = reviewed_answer(question, knowledge, selected, plan)
    if profile and profile.role == "student":
        if selected:
            remember("campus", plan.language, campus=selected.code)
        elif plan.tool == "find_classroom":
            remember("classroom", plan.language, query=plan.arguments["query"])
    return result


def render_public_turn(planned, question, campus, turns, quota, profile, guest=None, *, generate=None):
    """Use the same bounded answer path for temporary and saved chat."""
    local = planned and (planned.local_only or planned.educational and not (current_app.config["GROQ_API_KEY"] or "").strip())
    if local:
        answer, references = restricted_public_answer(planned, question, campus, quota, profile, guest)
        return answer, references, True
    key = public_key()
    quota.chat(profile, guest)
    options = {"planned": planned} if planned is not None else {}
    answer, references = (generate or public_answer)(key, question, campus, turns, quota, **options)
    return answer, references, False


def private_result(plan, question, consent, profile, auth, quota, *, reference_time, demo=False, guest=None, request_id=None):
    """Dispatch a local plan or a consented proposal through existing private handlers."""
    classification_error = None
    draft = plan.draft
    decision = plan.decision
    clarification = None
    offer = False
    if decision == "language_preference":
        if profile is None and guest is None:
            raise ChatError("Open the chat page to start a guest session.", 400)
        quota.chat(profile, guest)
        observation("response_generation", "local", reason=decision)
        return {"private_reply": language_notice(plan.language)}
    if plan.candidate:
        if profile is None or profile.role != "student" or demo:
            raise ChatError("Sign in as a student to use private chat requests.", 403 if profile or demo else 401)
        eligible = consent_available(plan, question)
        enabled = profile.intent_consent and consent is not False
        offer = eligible and not enabled
        if not eligible:
            intent_event("eligibility_rejected")
            observation("admission", "declined", reason="eligibility_rejected")
        elif not enabled:
            reason = "consent_declined" if consent is False else "consent_required"
            intent_event(reason)
            observation("admission", "declined", reason=reason)
        if enabled and eligible:
            observation("semantic_planning", "started")
            quota.chat(profile, None)
            kind, value = interpret(plan, question, quota, reference_time=reference_time)
            if kind == "public":
                return value
            if kind == "reminder_preview":
                reminder, classified = value
                plan = replace(plan, reminder=reminder, academic=None)
                try:
                    draft = reminder_service.classified_reminder_draft(question, classified, reference_time)
                except reminder_service.ReminderEvidenceError as error:
                    classification_error = error
            elif kind in {"no_reminder_change", "reminder_list"}:
                plan = replace(plan, reminder=value, academic=None)
            elif kind == "academic_read":
                plan = replace(plan, reminder=None, academic=value)
            else:
                decision = kind
                if kind in {"schedule", "schedule_options", "study_period", "gpa_term", "gpa_year"}:
                    plan = replace(plan, language=value)
                else:
                    clarification = value
        elif plan.academic:
            plan = replace(plan, academic=replace(plan.academic, tool=None, arguments={}))
        elif not plan.reminder:
            decision = "clarify"
            clarification = clarification_for("record" if offer else "failure", plan.language)
    if (plan.followup and plan.followup["kind"] == "schedule" and not plan.public_allowed
            and (decision == "schedule" or decision == "clarify" and looks_like_answer(question))):
        decision = "schedule_options"
        observation("context", "closed", reason="schedule_unresolved")
    if decision == "unauthorized":
        raise ChatError("You can only access your own student records.", 403)
    if decision in {"schedule", "schedule_options", "study_period", "draft_time", "reminder_form",
                    "gpa_term", "gpa_year", "preview_confirmation", "grade_selection", "context_evidence_missing"}:
        if not demo:
            require_student(profile)
        quota.chat(profile, guest)
        set_status(CLARIFICATION)
        if decision == "schedule":
            observation("context", "offered", operation="schedule")
            remember("schedule", plan.language)
        if decision == "preview_confirmation":
            remember("preview", plan.language)
            return {"private_reply": ("Gunakan tombol konfirmasi pada pratinjau untuk menyimpan pengingat."
                                      if plan.language == "id" else
                                      "Use the confirmation button on the preview to save the reminder.")}
        if decision == "draft_time":
            return {"private_reply": ambiguous_time_message(int(plan.detail), plan.language == "id")}
        return {"private_reply": clarification_for(decision, plan.language)}
    if decision in {"unsupported", "capability", "sensitive"} or (decision == "clarify" and not plan.reminder):
        if quota is not None and not offer:
            if not profile and not guest:
                raise ChatError("Open the chat page to start a guest session.", 400)
            quota.chat(profile, guest)
        if decision in {"unsupported", "capability"}:
            set_status(UNSUPPORTED if decision == "unsupported" else NO_ACTION)
            if clarification:
                return {"private_reply": clarification}
            if plan.language == "id":
                message = ("Mahasiswa yang sudah login dapat membuat pengingat pribadi di halaman Pengingat. "
                           "Pengingat tersimpan setelah dikonfirmasi. Notifikasi push, email, dan pengiriman "
                           "di latar belakang tidak tersedia.")
            else:
                message = ("Signed-in students can create personal reminder records in Reminders. Saving "
                           "requires explicit confirmation. Push, email, and background delivery are unavailable.")
            if decision == "unsupported":
                message = ("Tindakan tersebut tidak tersedia di chat. " if plan.language == "id"
                           else "That action is unavailable in chat. ") + message
        else:
            set_status(CLARIFICATION)
            message = clarification or clarify_message(plan.language)
            if decision == "sensitive":
                message = ("Remove identifiers and sensitive details, or use the private menu."
                           if plan.language == "en" else "Hapus identitas dan data sensitif, atau gunakan menu pribadi.")
        return {"private_reply": message} | ({"intent_consent_required": True} if offer else {})
    if offer:
        quota = None  # The offer does no lookup or provider work. Charge the accepted turn only.
    if plan.reminder:
        with dispatch_observed(plan.reminder.tool):
            result = {"reminder": handle_reminder(
                plan.reminder, profile, auth, quota, reference_time=reference_time,
                demo=demo, guest=guest, request_id=request_id, classification_error=classification_error, draft=draft,
            )}
        if draft is not None and draft.missing:
            remember("reminder", plan.reminder.language, draft=asdict(draft))
        elif "ticket" in result["reminder"]:
            remember("preview", plan.reminder.language)
        g.chat_reminder_history = (
            plan.reminder.tool == "no_reminder_change"
            or plan.reminder.tool == "get_my_reminders" and not plan.reminder.detail
            or "ticket" in result["reminder"]
        )
    else:
        if not demo:
            require_student(profile)
        if quota is not None:
            quota.chat(profile, guest if demo else None)
        if plan.academic.tool is None:
            set_status(CLARIFICATION)
            message = unsupported_assignment_filter(question, plan.language) if question else None
            if message and not offer:
                return {"private_reply": message}
        with dispatch_observed(plan.academic.tool):
            result = {"academic": dispatch_demo_academic(plan.academic) if demo
                      else dispatch_academic(plan.academic, profile, auth)}
        if not demo and plan.academic.tool:
            remember_academic(plan.academic, result["academic"])
    if clarification and "reminder" in result:
        result["reminder"]["message"] = clarification
    if offer:
        result["intent_consent_required"] = True
    return result


def expired_login():
    response, status = _error(EXPIRED_LOGIN, 401)
    clear_cookie(response, "SESSION_COOKIE_NAME")
    clear_cookie(response, "CSRF_COOKIE_NAME")
    return response, status



@chat.post("/api/chat/interpretation-consent")
def interpretation_consent():
    try:
        data = json_payload()
        if not isinstance(data, dict) or data.keys() != {"enabled"} or type(data["enabled"]) is not bool:
            raise ChatError("Pilih pengaturan interpretasi yang valid.", 400)
        token = browser_session()
        if token is None:
            return _error(EXPIRED_LOGIN, 401)
        profile = current_app.extensions["campus_sessions"].resolve(token, intent_consent=data["enabled"])
        if profile.role != "student":
            return _error("Pilihan ini hanya tersedia untuk mahasiswa.", 403)
        if not profile.intent_consent:
            intent_event("consent_declined")
        return jsonify(enabled=profile.intent_consent)
    except AccessDenied:
        return expired_login()
    except AuthUnavailable:
        return _error(AI_UNAVAILABLE, 503)
    except ChatError as error:
        return _error(error.message, error.status)

@chat.post("/api/chat")
def post_chat():
    try:
        data = json_payload()
        question, context, campus_name_hint, academic = chat_payload(data, temporary=True)
        consent = data.get("intent_consent")
        guest = guest_id() if browser_session() is None else None
        demo = active_demo(guest, request.cookies.get(current_app.config["CSRF_COOKIE_NAME"]))
        if demo_cookie() is not None and not demo:
            response, status = _error("Your demo expired or is unavailable. Reload the page to continue.", 401)
            clear_cookie(response, "DEMO_COOKIE_NAME")
            clear_cookie(response, "CSRF_COOKIE_NAME")
            return response, status
        if demo and request.args:
            raise ChatError("Send demo filters in the chat request body.", 400)

        profile = _profile()
        quota = TurnQuota()
        reference_time = reminder_service.now_wib()
        followup = read_followup(data.get("followup"), profile)
        plan, campus_name_hint = prepare_intent(
            question, academic, profile, consent, reference_time, followup, campus_name_hint, demo=bool(demo),
        )
        planned = None
        if plan.private and (not demo or plan.reminder or plan.candidate or plan.decision):
            if plan.academic and not plan.candidate and profile is None and not demo:
                return _error("Sign in as a student to view your own academic records.", 401)
            if plan.candidate and profile and profile.role == "student" and current_app.config["CHAT_DATABASE_URL"]:
                raise ChatError("Open a conversation to send this message.", 400)
            auth = current_app.extensions["campus_sessions"].auth
            result = private_result(
                plan, question, consent, profile, auth, quota,
                reference_time=reference_time, demo=bool(demo), guest=guest,
            )
            if not isinstance(result, PublicPlan):
                return with_followup(jsonify(result), profile)
            planned = result
        planned = plan.public_plan or planned
        academic = plan.academic
        if profile and profile.role == "student" and current_app.config["CHAT_DATABASE_URL"]:
            raise ChatError("Open a conversation to send a public message.", 400)
        if profile is None and guest is None:
            raise ChatError("Open the chat page to start a guest session.", 400)
        if planned and planned.local_only:
            answer, references, _ = render_public_turn(planned, question, campus_name_hint, [], quota, profile, guest)
            return with_followup(jsonify(answer=answer, references=references), profile)

        if demo:
            audience = subject_hash("demo-context", demo)
        elif profile is None:
            audience = subject_hash("guest-context", guest)
        else:
            audience = subject_hash("account-context", f"{profile.id}:{session_hash(browser_session())}")
        audience = subject_hash("campus-context", f"{audience}:{(campus_name_hint or '').casefold()}")
        try:
            turns = restore_context(context, audience)
        except ValueError as error:
            raise ChatError(str(error), 400) from None
        if academic:
            quota.chat(profile, guest)
            return jsonify(academic=dispatch_demo_academic(academic))
        answer, references, local = render_public_turn(planned, question, campus_name_hint, turns, quota, profile, guest)
        result = {"answer": answer, "references": references}
        if not local:
            result["context"] = save_context(audience, turns, question, answer)
        return with_followup(jsonify(result), profile)
    except AccessDenied:
        return expired_login()
    except AuthUnavailable:
        return _error(AI_UNAVAILABLE, 503)
    except StudentAccessRequired:
        return _error("Academic chat is available to student accounts for their own records.", 403)
    except InvalidToolCall:
        return _error("Choose a supported academic action and use only its allowed filters.", 400)
    except CampusConflict:
        return _error("Your message names more than one campus. Ask about one campus at a time.", 400)
    except QuotaExceeded as error:
        return _error("The chat limit has been reached. Try again after the UTC daily reset.", 429, error.retry_after)
    except ChatError as error:
        return _error(error.message, error.status, error.retry_after)


@chat.after_app_request
def action_metadata(response):
    # Headers preserve existing JSON contracts, including private academic results.
    if request.path == "/api/chat" or request.path.startswith(("/api/conversations", "/reminders")):
        from .action_reliability import FAILED, NO_ACTION
        if g.get("chat_followup_rejected"):
            response.headers["X-Chat-Followup-Reset"] = "1"
        observation("http", "returned", http_status=response.status_code)
        response.headers["X-Action-Status"] = FAILED if response.status_code >= 400 else g.get("action_status", NO_ACTION)
        if request.path == "/api/chat" or (request.method == "POST" and request.path.endswith("/messages")):
            finish_context()
            if g.get("chat_language"):
                response.headers["X-Chat-Reply-Language"] = g.chat_language
            final_routing(response.headers["X-Action-Status"])
        response.headers["X-Action-Safeguard"] = "blocked" if g.get("action_safeguard_blocked", False) else "not_triggered"
    return response
