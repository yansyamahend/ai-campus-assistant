from dataclasses import asdict, replace
from functools import wraps
import re

from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.exceptions import HTTPException

from . import reminder_service
from .ai_context import json_text
from .ai_knowledge import CampusConflict
from .ai_quota import QuotaExceeded, TurnQuota, subject_hash
from .ai_service import ChatError
from .ai_tools import InvalidToolCall
from .auth_service import AccessDenied, AuthUnavailable
from .authorization import require_auth_configuration
from .chat_routes import (
    _error, _profile, chat_http_error, chat_payload, expired_login, json_payload, prepare_intent,
    private_result, public_answer, render_public_turn,
)
from .conversation_service import (
    HISTORY_UNAVAILABLE, MAX_OFFSET, PRIVATE_SUMMARY, ConversationStore, HistoryTurn, display_references, read_id, validated_title,
)
from .intent_router import PublicPlan
from .followup_context import read_followup, with_followup
from .intent_diagnostics import observation
from .reminder_service import reminder_history_text


history = Blueprint("history", __name__, url_prefix="/api/conversations")
history.register_error_handler(HTTPException, chat_http_error)


def student_history(view):
    @wraps(view)
    def authorized(*args, **kwargs):
        require_auth_configuration()
        try:
            profile = _profile()
            if profile is None:
                return _error("Sign in as a student to access chat history.", 401)
            if profile.role != "student":
                return _error("Chat history is available to student accounts.", 403)
            if not current_app.config["CHAT_DATABASE_URL"]:
                raise AuthUnavailable()
            auth = current_app.extensions["campus_sessions"].auth
            return view(profile, auth, *args, **kwargs)
        except AccessDenied:
            return expired_login()
        except AuthUnavailable:
            return _error(HISTORY_UNAVAILABLE, 503)
        except InvalidToolCall:
            return _error("Choose a supported academic action and use only its allowed filters.", 400)
        except CampusConflict:
            return _error("Your message names more than one campus. Ask about one campus at a time.", 400)
        except QuotaExceeded as error:
            return _error("The chat limit has been reached. Try again after the UTC daily reset.", 429, error.retry_after)
        except ChatError as error:
            return _error(error.message, error.status, error.retry_after)

    return authorized


def pagination(default):
    args = request.args
    if not set(args) <= {"offset", "limit"} or any(len(args.getlist(key)) != 1 for key in args):
        raise ChatError("Use one offset and one limit for pagination.", 400)
    offset, size = args.get("offset", "0"), args.get("limit", str(default))
    if (not re.fullmatch(r"[0-9]{1,5}", offset) or not re.fullmatch(r"[0-9]{1,2}", size)
            or not 0 <= int(offset) <= MAX_OFFSET or not 1 <= int(size) <= 50):
        raise ChatError("Choose an offset up to 10,000 and a limit from 1 to 50.", 400)
    return int(offset), int(size)


def body_title(default=None):
    data = json_payload()
    if not isinstance(data, dict) or not data.keys() <= {"title"}:
        raise ChatError("Send only a conversation title.", 400)
    return validated_title(data.get("title", default))


@history.get("")
@student_history
def list_conversations(profile, auth):
    rows, next_offset = ConversationStore(auth.client, profile.id).list(*pagination(20))
    return jsonify(conversations=rows, next_offset=next_offset)


@history.post("")
@student_history
def create_conversation(profile, auth):
    title = body_title(default="New conversation")
    conversation = ConversationStore(auth.client, profile.id).create(title)
    return jsonify(conversation=conversation), 201


@history.get("/<conversation_id>")
@student_history
def load_conversation(profile, auth, conversation_id):
    identifier = read_id(conversation_id, "conversation ID")
    conversation, messages, next_offset = ConversationStore(auth.client, profile.id).load(identifier, *pagination(30))
    return jsonify(conversation=conversation, messages=messages, next_offset=next_offset)


@history.patch("/<conversation_id>")
@student_history
def rename_conversation(profile, auth, conversation_id):
    identifier = read_id(conversation_id, "conversation ID")
    title = body_title()
    return jsonify(conversation=ConversationStore(auth.client, profile.id).rename(identifier, title))


@history.delete("/<conversation_id>")
@student_history
def delete_conversation(profile, auth, conversation_id):
    identifier = read_id(conversation_id, "conversation ID")
    ConversationStore(auth.client, profile.id).delete(identifier)
    return "", 204


@history.post("/<conversation_id>/messages")
@student_history
def send_message(profile, auth, conversation_id):
    identifier = read_id(conversation_id, "conversation ID")
    data = json_payload()
    if not isinstance(data, dict):
        raise ChatError("Send one message or academic action with a request ID.", 400)
    request_id = read_id(data.pop("request_id", None), "request ID")
    question, _, campus, academic = chat_payload(data)
    consent = data.get("intent_consent")
    reference_time = reminder_service.now_wib()
    # Fingerprint the submitted request, independent of current consent, temporal
    # interpretation, and whichever route subsequently executes.
    receipt = data.get("followup", "")
    intent = asdict(academic) if question is None else [data["message"].strip(), campus, consent, receipt]
    if "reply_language" in data:
        intent = [intent, data["reply_language"]]
    fingerprint = subject_hash("history-request", json_text(
        [str(profile.id), str(identifier), str(request_id), intent],
    ))
    # Resolve only session-bound follow-up fields in preflight. The existing
    # lock verifies ownership before provider interpretation or private reads.
    followup = read_followup(receipt, profile, identifier)
    plan, campus = prepare_intent(question, academic, profile, consent, reference_time, followup, campus)
    can_export = (not plan.private and not plan.public_plan) or plan.public_allowed
    scope = subject_hash("history-campus", (campus or "").casefold()) if can_export else None
    turn = HistoryTurn(profile.id, identifier, request_id, fingerprint, scope)

    quota = TurnQuota()
    persistence = "none"
    with turn.transaction() as conn:
        turns, saved = turn.begin(conn)
        if saved is not None:
            g.chat_persistence = "replay"
            observation("persistence", "replayed", reason="saved_turn")
            return jsonify(saved)
        result = plan.public_plan or PublicPlan()
        if plan.private:
            result = private_result(
                plan, question, consent, profile, auth, quota,
                reference_time=reference_time, request_id=request_id,
            )
        if isinstance(result, PublicPlan):
            planned = result if plan.candidate or plan.public_plan else None
            answer, references, local = render_public_turn(planned, question, campus, turns, quota, profile, generate=public_answer)
            if local:
                summary = answer
                if references:
                    summary = ("Hasil publik terverifikasi ditampilkan. Cari lagi untuk hasil dan sumber terbaru."
                               if result.language == "id" else
                               "A reviewed public lookup was displayed. Ask again for the current result and sources.")
                turn.append_reminder(conn, "[Question omitted from model context.]", PRIVATE_SUMMARY + summary)
                persistence = "local_answer"
            else:
                references = display_references(references)
                turn.append(conn, question, answer, references)
                persistence = "public"
            result = {"answer": answer, "references": references}
        elif "intent_consent_required" not in result:
            if "academic" in result:
                replace(turn, campus_key=None).append(conn)
                persistence = "academic_marker"
            elif "reminder" in result and g.get("chat_reminder_history"):
                saved_question = "[Private request omitted.]" if plan.sensitive or plan.context_used else question
                turn.append_reminder(conn, *reminder_history_text(saved_question, result["reminder"]))
                persistence = "reminder_summary"
            else:
                summary = result["reminder"]["message"] if "reminder" in result else result["private_reply"]
                turn.append_reminder(conn, "[Private request omitted.]", PRIVATE_SUMMARY + summary)
                persistence = "private_summary"
    g.chat_persistence = persistence
    observation("persistence", "committed" if persistence != "none" else "skipped", classification=persistence)
    return with_followup(jsonify(result), profile, identifier)
