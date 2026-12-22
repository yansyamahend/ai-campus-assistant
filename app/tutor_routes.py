from flask import Blueprint, current_app, g, make_response, render_template, request
from werkzeug.exceptions import HTTPException

from .ai_quota import PostgresAIQuota, QuotaExceeded
from .ai_service import ChatError
from .auth_service import AccessDenied, AuthUnavailable
from .authorization import CSRF_TTL, browser_session, clear_cookie, csrf_token, set_cookie
from .chat_routes import _error, _profile, expired_login, public_key
from .tutor_pdf import extract_pdf, parser_available
from .tutor_pdf_worker import MAX_PDF_BYTES, PDF_HEADER
from .tutor_service import answer_pdf
from .visitor_session import active_demo, demo_cookie, guest_id, start_guest


tutor = Blueprint("tutor", __name__)
UNAVAILABLE = "The PDF Tutor is temporarily unavailable."


def limit_tutor_request():
    if request.endpoint == "tutor.process":
        request.max_content_length = MAX_PDF_BYTES + 32 * 1024
        request.max_form_memory_size = 128 * 1024
        request.max_form_parts = 8


@tutor.get("/tutor")
def page():
    token = None
    guest = demo = None
    unavailable = UNAVAILABLE
    clear_session = False
    try:
        token = csrf_token()
        g.profile = _profile()
        guest = guest_id() if g.profile is None else None
        demo = active_demo(guest, token)
        public_key()
        if parser_available():
            unavailable = None
    except (HTTPException, AuthUnavailable, ChatError):
        pass
    except AccessDenied:
        clear_session = True
        unavailable = "Your sign-in expired. Reload this page or sign in again."
    response = make_response(render_template(
        "tutor.html", csrf_token=token, unavailable=unavailable, demo_mode=bool(demo),
    ))
    if clear_session:
        clear_cookie(response, "SESSION_COOKIE_NAME")
        clear_cookie(response, "CSRF_COOKIE_NAME")
    elif token:
        set_cookie(response, "CSRF_COOKIE_NAME", token, CSRF_TTL)
        if g.get("profile") is None and guest is None:
            start_guest(response)
    if token and demo_cookie() is not None and not demo:
        clear_cookie(response, "DEMO_COOKIE_NAME")
    return response


@tutor.errorhandler(HTTPException)
def http_error(error):
    messages = {
        400: "The request could not be verified. Reload the tutor and try again.",
        403: "The PDF Tutor is unavailable on this connection.",
        413: "The upload is too large. Choose a PDF of at most 5 MB.",
        503: UNAVAILABLE,
    }
    return _error(messages.get(error.code, "The PDF Tutor could not accept the request."), error.code)


def _upload():
    if request.mimetype != "multipart/form-data":
        raise ChatError("Upload one PDF using the tutor form.", 415)
    form = request.form
    task = form.get("task")
    expected = {"task", "language", "consent"}
    if task == "ask":
        expected.add("question")
    if task == "quiz":
        expected.add("quiz_size")
    if (request.args or not form.keys() <= expected or any(len(form.getlist(key)) != 1 for key in form)
            or request.files.keys() != {"pdf"} or len(request.files.getlist("pdf")) != 1):
        raise ChatError("Submit one PDF and only the fields for the selected task.", 400)
    if form.get("consent") != "yes":
        raise ChatError("Confirm that selected PDF text may be sent to Groq.", 400)
    language = form.get("language")
    if task not in {"explain", "summarize", "ask", "quiz"} or language not in {"en", "id"}:
        raise ChatError("Choose a tutor task and a supported language.", 400)
    question, quiz_size = None, None
    if task == "ask":
        question = form.get("question", "").strip()
        if not 1 <= len(question) <= 1000 or not all(char.isprintable() for char in question):
            raise ChatError("Enter a question of 1 to 1,000 printable characters on one line.", 400)
    if task == "quiz":
        value = form.get("quiz_size")
        if value not in {"5", "10"}:
            raise ChatError("Choose 5 or 10 quiz questions.", 400)
        quiz_size = int(value)

    upload = request.files["pdf"]
    with upload.stream:
        if (not upload.filename or not upload.filename.lower().endswith(".pdf")
                or upload.mimetype not in {"", "application/pdf", "application/octet-stream"}):
            raise ChatError("Choose a PDF file with a .pdf extension.", 415)
        raw = upload.stream.read(MAX_PDF_BYTES + 1)
    if len(raw) > MAX_PDF_BYTES:
        raise ChatError("Choose a PDF of at most 5 MB.", 413)
    if not PDF_HEADER.match(raw):
        raise ChatError("This file does not have a supported PDF signature.", 415)
    return raw, task, language, question, quiz_size


@tutor.post("/api/tutor")
def process():
    try:
        profile = _profile()
        guest = guest_id() if browser_session() is None else None
        csrf = request.cookies.get(current_app.config["CSRF_COOKIE_NAME"])
        if demo_cookie() is not None and not active_demo(guest, csrf):
            response, status = _error("Your demo expired or is unavailable. Reload the tutor to continue.", 401)
            clear_cookie(response, "DEMO_COOKIE_NAME")
            clear_cookie(response, "CSRF_COOKIE_NAME")
            return response, status
        if profile is None and guest is None:
            raise ChatError("Open the tutor page to start a browser session.", 400)
        if not parser_available():
            current_app.logger.warning("PDF_EXTRACTION_UNAVAILABLE",
                                       extra={"reason_code": "PDF_EXTRACTION_UNAVAILABLE"})
            raise ChatError(UNAVAILABLE)
        key = public_key()
        raw, task, language, question, quiz_size = _upload()
        quota = PostgresAIQuota()
        quota.chat(profile, guest)
        document = extract_pdf(raw)
        del raw
        return answer_pdf(key, current_app.config["GROQ_MODEL"], document, task, language, question, quiz_size, quota)
    except AccessDenied:
        return expired_login()
    except AuthUnavailable:
        return _error(UNAVAILABLE, 503)
    except QuotaExceeded as error:
        return _error("The shared AI limit has been reached. Try again after the UTC daily reset.", 429, error.retry_after)
    except ChatError as error:
        return _error(error.message, error.status, error.retry_after)
