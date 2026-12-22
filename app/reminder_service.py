from .action_reliability import set_status, NO_ACTION, CLARIFICATION, AWAITING
from dataclasses import dataclass, replace
from datetime import date as calendar_date, datetime, timedelta, timezone
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import current_app
from itsdangerous import BadData, SignatureExpired, URLSafeTimedSerializer
from psycopg import DatabaseError

from . import academic_service as academic, demo_academic
from .ai_quota import subject_hash
from .intent_diagnostics import intent_event, observation, record_synthetic_temporal
from .ai_service import ChatError
from .auth_service import AuthUnavailable, log_database_failure, read_rows
from .authorization import browser_session
from .conversation_service import read_id
from .demo_data import REFERENCE_TIME
from .session_service import restricted_transaction, session_hash


WIB = ZoneInfo("Asia/Jakarta")
CATEGORIES = ("study", "assignment", "exam", "other")
STATUSES = {"pending", "cancelled"}
PAGE_SIZE = 10
CAPACITY = 50
TICKET_TTL = 300
COLUMNS = "id,user_id,title,category,remind_at,due_at,status"
FIELDS = {"title", "category", "remind_at", "due_at"}
INCOMPLETE = {"pending", "assigned", "not started", "in progress", "missing", "overdue", "reopened"}
MIN_TIME = datetime(2000, 1, 1, tzinfo=timezone.utc)
MAX_TIME = datetime(2101, 1, 1, tzinfo=timezone.utc)
_RELATIVE_DAYS = {"hari ini": 0, "today": 0, "besok": 1, "tomorrow": 1,
                  "lusa": 2, "the day after tomorrow": 2}
_DAY = r"the day after tomorrow|hari ini|today|tomorrow|besok|lusa|[0-9]{4}-[0-9]{2}-[0-9]{2}"
_LEADING_DAY = re.compile(rf"^(?P<day>{_DAY})(?:,\s*|\s+)", re.I)
_DATE = re.compile(rf"(?<!\w)(?:on |pada |tanggal )?(?P<day>{_DAY})(?!\w)", re.I)
_CLOCK = re.compile(r"\b(?:at|jam|pukul) (?P<hour>[0-9]{1,2})"
                    r"(?:\s*[:.]\s*(?P<minute>[0-9]{2}))?"
                    r"(?:\s*(?P<period>am|pm|pagi|siang|sore|malam))?"
                    r"(?: WIB)?(?![\w:.])", re.I)
_PRONOUN = r"saya|aku|gua|gue|gw"
_CREATE_EN = re.compile(r"^(?:remind me|(?:create|add|set|schedule) (?:a |my )?reminder)\b", re.I)
_CREATE_ID = re.compile(rf"^(?:(?:ingatkan|ingetin)(?: (?:{_PRONOUN}))?|"
                        r"(?:buat|buatkan|bikin|bikinin|pasang) (?:reminder|pengingat))\b", re.I)
_LIST_EN = re.compile(r"(?:(?:show|list|display|view|see) (?:me )?(?:my )?|(?:what are )?my )"
                      r"(?:upcoming )?reminders?", re.I)
_LIST_ID = re.compile(rf"(?:(?:tampilkan|lihat(?:kan)?|daftar|cek|apa saja|ada berapa) )?"
                      rf"(?:reminders?|pengingat) (?:{_PRONOUN})|"
                      r"(?:tampilkan|lihat(?:kan)?|daftar|cek) (?:reminders?|pengingat)", re.I)
_POLITE = re.compile(r"^(?:please|tolong|(?:can|could|would) you(?: please)?|bisa(?: tolong)?)(?:,\s*|\s+)", re.I)
_POLITE_SUFFIXES = {"ya", "yaa", "dong", "tolong", "makasih", "jangan lupa", "please"}
_NEGATED_CREATE = re.compile(r"^(?:(?P<id>jangan|(?:ga|gak|nggak) usah|tidak perlu)|"
                             r"do not|don['’]t|never|no need to)\s+", re.I)
_LIST_FILTER = re.compile(r"^(?:for|from|due|on|today|tomorrow|this|next|with|"
                          r"untuk|pada|tanggal|hari|besok|lusa|yang|minggu|bulan)\b", re.I)
_NON_REQUEST = re.compile(
    r"^(?:how|what|why|who|when|whether|if|suppose|imagine|for example|as an example|"
    r"apa|apakah|gimana|bagaimana|kenapa|mengapa|kapan|siapa|kalau|jika|seandainya|"
    r"contoh|sebagai contoh)\b|^(?:settings|app|feature|settings page|app settings|"
    r"pengaturan|fitur|aplikasi)\b", re.I,
)
_UNSUPPORTED_DATE = re.compile(
    r"^(?:(?:next )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"next (?:week|month|year)|minggu depan|bulan depan|tahun depan|"
    r"senin|selasa|rabu|kamis|jumat|sabtu|minggu|[0-9]{1,2}/[0-9]{1,2}(?:/[0-9]{2,4})?)(?:,\s*|\s+)", re.I,
)
_AMBIGUOUS = re.compile(
    r"\b(?:at [0-9]|jam [0-9]|pukul [0-9]|next week|minggu depan|"
    r"on (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"hari (?:senin|selasa|rabu|kamis|jumat|sabtu|minggu)|"
    r"utc|gmt|wita|wit|am|pm|kalau|jika|seandainya|if (?:i|you|we|it|they)|"
    r"setiap hari|tiap hari|every day|daily|weekly|setiap minggu|tiap minggu)\b|"
    r"[0-9]{1,2}/[0-9]{1,2}|[0-9]{1,2}[:.][0-9]{2}", re.I,
)
_DAYPART_HOURS = {"pagi": range(1, 12), "siang": (12, 1, 2, 3),
                  "sore": range(3, 7), "malam": (12, 6, 7, 8, 9, 10, 11)}
_CREDENTIAL_LIKE = re.compile(
    r"(?<![\w-])[A-Za-z0-9_-]{32,}(?![\w-])|"
    r"\b(?:password|passphrase|passwd|pwd|kata sandi|bearer|api[ _-]?key|kunci api|"
    r"csrf(?:[ _-]?token)?|(?:access|refresh|session|confirmation|auth)[ _-]?token|"
    r"session[ _-]?secret|credential|secret|token|authorization|cookie)\b|"
    r"\b[a-z][a-z0-9+.-]*://\S+|[^\s@]+@[^\s@]+\.[^\s@]+", re.I,
)


def now_wib():
    return datetime.now(WIB)


def local_time(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}", value):
        raise ChatError("Enter a date and 24-hour time in WIB.", 400)
    try:
        result = datetime.fromisoformat(value).replace(tzinfo=WIB).astimezone(timezone.utc)
        if MIN_TIME <= result < MAX_TIME:
            return result
    except (ValueError, OverflowError):
        pass
    raise ChatError("Enter a valid date and time in the supported 2000–2100 UTC range.", 400)


def form_payload(fields):
    if set(fields) != FIELDS:
        raise ChatError("Send only the title, category and reminder times.", 400)
    title = fields["title"]
    category = fields["category"]
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120 or not all(c.isprintable() for c in title):
        raise ChatError("Enter a single-line title of 1 to 120 characters.", 400)
    if category not in CATEGORIES:
        raise ChatError("Choose a supported category.", 400)
    remind = local_time(fields["remind_at"])
    due = local_time(fields["due_at"]) if fields["due_at"] != "" else remind
    if remind > due:
        raise ChatError("The reminder time must be at or before the due time.", 400)
    return {"title": title.strip(), "category": category, "remind_at": remind.isoformat(), "due_at": due.isoformat()}


def _binding(profile):
    session = session_hash(browser_session())
    if not session or profile.role != "student":
        raise ChatError("Sign in as a student to manage reminders.", 403)
    return subject_hash("reminder-session", f"{profile.id}:{session}")


def _serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="campus-reminder-confirmation-v1")


def ticket(profile, action, payload, request_id=None):
    intent_event("confirmation_issued")
    return _serializer().dumps({"audience": _binding(profile), "action": action,
                                "payload": payload, "request_id": str(request_id or uuid4())})


def confirmed(profile, action, value):
    reason = "confirmation_shape_invalid"
    try:
        if isinstance(value, str) and 1 <= len(value) <= 3000:
            data = _serializer().loads(value, max_age=TICKET_TTL)
            if data["audience"] != _binding(profile):
                reason = "confirmation_binding_mismatch"
            elif data["action"] != action:
                reason = "confirmation_action_mismatch"
            else:
                return read_id(data["request_id"], "confirmation ID"), data["payload"]
    except SignatureExpired:
        reason = "confirmation_expired"
    except BadData:
        reason = "confirmation_invalid_signature"
    except (KeyError, TypeError):
        pass
    intent_event(reason)
    raise ChatError("This confirmation is invalid or expired. Review the reminder again.", 400)


def timestamp(value):
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is not None and MIN_TIME <= result < MAX_TIME:
            return result
    except (TypeError, ValueError, OverflowError):
        pass
    raise AuthUnavailable()


def display(value):
    return academic.display_time(timestamp(value), WIB)


def indicators(row, now):
    if row["status"] == "cancelled":
        return "Cancelled"
    if timestamp(row["due_at"]) < now:
        return "Overdue"
    if timestamp(row["remind_at"]) <= now:
        return "Due"
    return "Upcoming"


class ReminderStore:
    def __init__(self, client, profile):
        if profile.role != "student":
            raise ChatError("Only active students can manage reminders.", 403)
        self.client = client
        self.owner = str(profile.id)

    def _target(self, query, identifier):
        return query.eq("user_id", self.owner).eq("id", str(identifier))

    def _row(self, row):
        if (row.get("user_id") != self.owner or row.get("status") not in STATUSES
                or row.get("category") not in CATEGORIES or not isinstance(row.get("title"), str)
                or len(row["title"]) > 120 or not isinstance(row.get("id"), str)
                or timestamp(row.get("remind_at")) > timestamp(row.get("due_at"))):
            raise AuthUnavailable()
        return row

    def _one(self, rows, identifier):
        if not rows:
            raise ChatError("Reminder not found.", 404)
        if len(rows) != 1 or rows[0].get("id") != str(identifier):
            raise AuthUnavailable()
        return self._row(rows[0])

    def list(self, page=1, *, upcoming=False, category=None, reference_time=None):
        offset = (page - 1) * PAGE_SIZE
        query = self.client.table("reminders").select(COLUMNS).eq("user_id", self.owner)
        if category is not None:
            if category not in CATEGORIES:
                raise ChatError("Choose a supported reminder category.", 400)
            query = query.eq("category", category)
        if upcoming:
            floor = reference_time if reference_time is not None else now_wib()
            query = query.eq("status", "pending").gte("due_at", floor.isoformat())
        # Descending lexical status puts pending reminders before cancellations.
        query = query.order("status", desc=True).order("remind_at").order("id").range(offset, offset + PAGE_SIZE)
        rows = read_rows(query, operation="reminder.list")
        if len(rows) > PAGE_SIZE + 1:
            raise AuthUnavailable()
        if category is not None and any(row.get("category") != category for row in rows):
            raise AuthUnavailable()
        return [self._row(row) for row in rows[:PAGE_SIZE]], len(rows) > PAGE_SIZE and offset + PAGE_SIZE < CAPACITY

    def get(self, identifier):
        query = self._target(self.client.table("reminders").select(COLUMNS), identifier).limit(1)
        return self._one(read_rows(query, operation="reminder.get"), identifier)

    def update(self, identifier, payload, *, pending=False):
        query = self._target(self.client.table("reminders").update(payload), identifier)
        if pending:
            query = query.eq("status", "pending")
        self._one(read_rows(query.select(COLUMNS), operation="reminder.update"), identifier)

    def delete(self, identifier):
        query = self._target(self.client.table("reminders").delete(), identifier).select(COLUMNS)
        self._one(read_rows(query, operation="reminder.delete"), identifier)


class ReminderConflict(ChatError):
    def __init__(self, message, *, reason="confirmation_conflict"):
        super().__init__(message, 409)
        self.reason = reason


def create_personal_reminder(request_id, payload):
    config = current_app.config
    operation = "reminder.create"
    try:
        with restricted_transaction(
            config["SESSION_DATABASE_URL"], config["SESSION_DATABASE_SSLROOTCERT"], "campus_session_app",
            operation=operation, passthrough=(DatabaseError,),
        ) as conn:
            row = conn.execute("select id from campus_private.create_personal_reminder(%s,%s,%s,%s,%s,%s)", (
                session_hash(browser_session()), request_id, payload["title"], payload["category"],
                payload["remind_at"], payload["due_at"],
            )).fetchone()
            if not row or row[0] is None:
                raise AuthUnavailable()
    except DatabaseError as error:
        if error.sqlstate == "PT403":
            raise ChatError("Only active students can create reminders.", 403) from None
        if error.sqlstate == "PT429":
            raise ChatError("Reminder creation is temporarily limited. Try again in 10 minutes.", 429) from None
        if error.sqlstate == "PT409":
            reason = getattr(error.diag, "message_primary", None)
            if reason == "Reminder request already consumed":
                raise ReminderConflict("This confirmation has already been used. Check your reminders.",
                                       reason="confirmation_replayed") from None
            if reason == "Reminder storage limit reached":
                raise ReminderConflict("You have reached the 50-reminder limit. Delete a reminder before saving again.") from None
        if error.sqlstate in {"PT409", "23505"}:
            raise ReminderConflict("The reminder could not be saved with this confirmation. Check your reminders before trying again.") from None
        log_database_failure(operation, error.sqlstate)
        raise AuthUnavailable() from None


def automatic_reminders(client=None, profile=None, *, demo=False):
    if demo:
        assignments, assignment_cutoff = demo_academic.get_assignments("upcoming")
        exams, exam_cutoff = demo_academic.get_exams("upcoming")
        classes, class_cutoff = demo_academic.get_schedule("upcoming")
    else:
        if profile is None or profile.role != "student":
            raise ChatError("Only active students can view academic reminders.", 403)
        assignments, assignment_cutoff = academic.get_assignments(client, profile, "upcoming")
        exams, exam_cutoff = academic.get_exams(client, profile, "upcoming")
        classes, class_cutoff = academic.get_schedule(client, profile, "upcoming")
    rows = [("Assignment", title, course, when) for title, course, when, status in assignments or []
            if status is None or status.strip().casefold().replace("_", " ") in INCOMPLETE]
    rows.extend(("Exam", course, f"{kind} · {room}", when) for course, _, when, _, room, kind, *_ in exams or [])
    rows.extend(("Class", course, room, when) for course, _, when, _, room, *_ in classes or [])
    return sorted(rows, key=lambda row: row[3])[:30], len(rows) > 30 or any(
        (assignment_cutoff, exam_cutoff, class_cutoff),
    )


@dataclass(frozen=True)
class ReminderIntent:
    tool: str
    detail: str = ""
    language: str = "en"
    category: str | None = None


def reminder_intent(question):
    if not question or len(question) > 2000:
        return None
    question = _POLITE.sub("", " ".join(question.split()), count=1).rstrip(" .!?")
    for grammar, language in ((_LIST_ID, "id"), (_LIST_EN, "en")):
        if grammar.fullmatch(question) or grammar.fullmatch(re.sub(r",? please$", "", question, flags=re.I)):
            return ReminderIntent("get_my_reminders", language=language)
        listed = grammar.match(question)
        if listed and question[listed.end():].startswith(" ") and _LIST_FILTER.match(
            question[listed.end():].lstrip()
        ):
            return ReminderIntent("get_my_reminders", "filter", language)

    leading_day = _LEADING_DAY.match(question)
    unsupported_day = _UNSUPPORTED_DATE.match(question)
    prefix = leading_day or unsupported_day
    if prefix:
        question = _POLITE.sub("", question[prefix.end():], count=1)
    for grammar, language in ((_CREATE_ID, "id"), (_CREATE_EN, "en")):
        create = grammar.match(question)
        if create:
            detail = question[create.end():].strip(" ,")
            if re.match(r"^when (?:i|we|it|you|they)\b", detail, re.I):
                return ReminderIntent("create_my_reminder", language=language)
            if _NON_REQUEST.match(re.sub(r"^to ", "", detail, count=1, flags=re.I)):
                return None
            if unsupported_day or (language == "id" and re.match(r"^(?:dia|mereka|kamu|anda|kalian)\b", detail, re.I)):
                detail = ""  # Ask for a supported date without guessing its meaning.
            elif leading_day:
                detail = f"{leading_day['day']} {detail}"
            return ReminderIntent("create_my_reminder", detail, language)
    return None


def reminder_chat_intent(question):
    """Route explicit negations to a local reply as well as actionable requests."""
    action = reminder_intent(question)
    if action or not question or len(question) > 2000:
        return action
    command = _POLITE.sub("", " ".join(question.split()), count=1)
    command = _POLITE.sub("", _LEADING_DAY.sub("", command, count=1), count=1)
    negation = _NEGATED_CREATE.match(command)
    if negation:
        grammar, language = (_CREATE_ID, "id") if negation["id"] else (_CREATE_EN, "en")
        if grammar.match(_LEADING_DAY.sub("", command[negation.end():], count=1)):
            return ReminderIntent("no_reminder_change", language=language)
    # Conservative fallback for informal personal commands, not explanations.
    if re.match(r"^(?:gw|gue|aku|saya)\s+(?:mau|pengen|ingin)\s+(?:diingetin|diingatkan)\b|^(?:please\s+)?(?:ping|notify) me\b|^(?:ingetin|ingetin dong)\b", command, re.I):
        return ReminderIntent("create_my_reminder", language="id" if not re.match(r"(?:please )?(?:ping|notify)", command, re.I) else "en")
    return None


def _clock_hour(hour, minute, period):
    if not period and minute is not None and 0 <= hour <= 23:
        return hour
    if period in {"am", "pm"} and 1 <= hour <= 12:
        return hour % 12 + (12 if period == "pm" else 0)
    if hour in _DAYPART_HOURS.get(period, ()):
        afternoon = period in {"siang", "sore", "malam"} and (period, hour) != ("malam", 12)
        return hour % 12 + (12 if afternoon else 0)
    raise ChatError("Specify an unambiguous WIB time.", 400)


def parse_chat_detail(detail, now):
    draft = _local_draft(detail, now)
    if draft.ambiguous_hour is not None:
        raise AmbiguousReminderTime(draft.ambiguous_hour)
    if draft.missing:
        raise ChatError("Give a title, one date and one WIB time.", 400)
    return draft.payload()


_TONIGHT = re.compile(r"\b(?:ntar mal[ae]m|nanti mal[ae]m|tonight)\b", re.I)


class AmbiguousReminderTime(ChatError):
    def __init__(self, hour):
        self.hour = hour
        super().__init__("Specify morning or evening.", 400)


def _resolved_hour(clock, *, tonight=False):
    hour = int(clock["hour"])
    minute = int(clock["minute"] or 0)
    period = (clock["period"] or "").casefold()
    if tonight and not period and clock["minute"] is None:
        period = "malam"
    if not period and clock["minute"] is None and 1 <= hour <= 12:
        raise AmbiguousReminderTime(hour)
    resolved = _clock_hour(hour, clock["minute"], period)
    if minute > 59 or tonight and resolved < 18:
        raise ChatError("Choose one valid evening time." if tonight else "Choose a valid time.", 400)
    return resolved, minute


def _date_value(text, now):
    key = text.casefold()
    if _TONIGHT.fullmatch(key):
        key = "today"
    if key in _RELATIVE_DAYS:
        return (now.astimezone(WIB).date() + timedelta(days=_RELATIVE_DAYS[key])).isoformat()
    return key


def normalize_reminder_detail(detail):
    """Normalize explicit tonight and daypart spelling for the reliable local path."""
    detail = re.sub(r"(?<=\d) malem\b", "malam", detail, flags=re.I)
    tonight = _TONIGHT.match(detail)
    if not tonight:
        return detail
    clocks = list(_CLOCK.finditer(detail))
    if not clocks or len(clocks) != 1 or _DATE.search(detail):
        return detail
    clock, = clocks
    hour, minute = _resolved_hour(clock, tonight=True)
    return f"hari ini{detail[tonight.end():clock.start()]}jam {hour:02d}:{minute:02d}{detail[clock.end():]}"


def _words(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


_CONFLICT = re.compile(
    r"\b(?:or|atau|utc|gmt|wita|wit|if|unless|jika|kalau|seandainya|"
    r"before|around|approximately|sekitar|kira-kira|sebelum|sesudah|setelah|next week|minggu depan|suppose|misalnya)\b|"
    r"(?<=\d)-ish\b|"
    r"\b(?:and|then|also|dan|lalu|juga) (?:cancel|delete|reschedule|batalkan|hapus|ubah|send|kirim)\b", re.I,
)
_RECURRENCE = re.compile(r"\b(?:every|tiap|setiap|daily|weekly|recurring|each (?:day|week|month)|berulang)\b", re.I)
_MONTHS = {
    name: index for index, names in enumerate(
        ("january januari", "february februari", "march maret", "april", "may mei", "june juni",
         "july juli", "august agustus", "september", "october oktober", "november", "december desember"), 1,
    ) for name in names.split()
}
_MONTH_NAME = "|".join(_MONTHS)
_DATE_PREFIX = r"(?:(?:on|pada|di) )?"
_DAY_LABEL = r"(?:tgl\.?|tanggal)"
_ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CALENDAR = re.compile(
    rf"(?:{_DAY_LABEL} )?(?P<day>[0-9]{{1,2}}) "
    rf"(?:bulan (?P<number>[0-9]{{1,2}})|(?P<name>{_MONTH_NAME})),? (?:tahun )?(?P<year>[0-9]{{4}})", re.I,
)
_ORDINALS = {
    name: day for day, name in enumerate(
        ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
         "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth twenty-first twenty-second "
         "twenty-third twenty-fourth twenty-fifth twenty-sixth twenty-seventh twenty-eighth twenty-ninth "
         "thirtieth thirty-first").split(), 1,
    )
}
_DAY_OF_MONTH = re.compile(
    rf"(?:{_DAY_LABEL} (?P<label>[0-9]{{1,2}})|the (?P<ordinal>[0-9]{{1,2}}(?:st|nd|rd|th)|{'|'.join(_ORDINALS)}))",
    re.I,
)
_SEMANTIC_DATE = re.compile(
    rf"\b{_DATE_PREFIX}(?:(?:the )?day after tomorrow|(?:the )?day after today|"
    rf"(?:ntar|nanti) mal[ae]m|tonight|{_CALENDAR.pattern}|(?:{_DAY_LABEL} )?[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}|"
    rf"{_DAY}|{_DAY_OF_MONTH.pattern})(?![\w/-])", re.I,
)
_NUMBER_WORDS = dict(zip(
    "one two three four five six seven eight nine ten eleven twelve".split()
    + "satu dua tiga empat lima enam tujuh delapan sembilan sepuluh sebelas duabelas".split(),
    (*range(1, 13), *range(1, 13)),
))
_HOUR = r"(?:[0-9]{1,2}|" + "|".join(_NUMBER_WORDS) + r"|dua belas)"
_PART = r"(?:[ap]\.?m\.?|pagi|siang|sore|mal[ae]m|in the morning|in the afternoon|in the evening|at night)"
_SEMANTIC_CLOCK = re.compile(
    rf"\b(?:(?:at|(?:di )?jam|(?:di )?pukul)\s+(?:setengah\s+)?{_HOUR}(?:\s*[:.]\s*\d{{2}}|\s+thirty)?(?:\s*{_PART})?"
    rf"|setengah\s+{_HOUR}\s+{_PART}|{_HOUR}\s+{_PART}|\d{{1,2}}[:.]\d{{2}}(?:\s*{_PART})?)"
    rf"(?:\s+WIB)?(?![\w:])", re.I,
)


def _semantic_clock(value):
    text = " ".join(value.casefold().split()).strip(" ,.")
    text = re.sub(r"^(?:at|(?:di )?jam|(?:di )?pukul) ", "", text)
    text = re.sub(r"\b([ap])\.m\.?(?!\w)", r"\1m", text)
    for source, target in (("in the morning", "am"), ("in the afternoon", "pm"),
                           ("in the evening", "pm"), ("at night", "pm"), ("malem", "malam"),
                           ("dua belas", "duabelas")):
        text = text.replace(source, target)
    text = re.sub(r"\b(" + "|".join(_NUMBER_WORDS) + r")\b",
                  lambda m: str(_NUMBER_WORDS[m[0]]), text)
    text = re.sub(r"^(\d{1,2}) thirty\b", r"\1:30", text)
    half = re.match(r"setengah (\d{1,2})\b", text)
    if half:
        text = f"{(int(half[1]) - 1) % 12 or 12}:30" + text[half.end():]
    return _CLOCK.fullmatch("at " + text)


def source_span(text, quote):
    """Locate a verbatim excerpt after whitespace and case normalization."""
    quote = " ".join(quote.split())
    return re.search(r"(?<!\w)" + re.escape(quote) + r"(?!\w)", text, re.I) if quote else None


class ReminderEvidenceError(ChatError):
    def __init__(self, reason, clarification):
        self.reason = reason
        self.clarification = clarification
        super().__init__(reason, 400)


def _without_date_prefix(value):
    return re.sub(r"^(?:on|pada|di) ", "", value.casefold())


def _date_component(value, now):
    text = _without_date_prefix(" ".join(value.split()).strip(" ,."))
    text = re.sub(r"^(?:the )?day after today$", "tomorrow", text)
    text = re.sub(r"^(?:the )?day after tomorrow$", "lusa", text)
    calendar = _CALENDAR.fullmatch(text)
    try:
        if calendar:
            month = int(calendar["number"]) if calendar["number"] else _MONTHS[calendar["name"]]
            return calendar_date(int(calendar["year"]), month, int(calendar["day"])).isoformat()
        day = _date_value(re.sub(rf"^{_DAY_LABEL} ", "", text), now)
        if _ISO_DAY.fullmatch(day):
            return calendar_date.fromisoformat(day).isoformat()
    except ValueError:
        pass
    return None


def _calendar_day(value):
    match = _DAY_OF_MONTH.fullmatch(_without_date_prefix(value))
    if match is None:
        return None
    if match["label"]:
        return int(match["label"])
    ordinal = match["ordinal"]
    return _ORDINALS[ordinal] if ordinal in _ORDINALS else int(ordinal[:-2])


def _time_component(value, *, tonight):
    clock = _semantic_clock(value)
    if not clock:
        return None
    try:
        if clock["period"] is None and len(clock["hour"]) == 1 and int(clock["hour"]) in range(1, 10):
            if not tonight:
                raise AmbiguousReminderTime(int(clock["hour"]))
            # An explicit evening date disambiguates a single-digit hour.
            return _resolved_hour(_CLOCK.fullmatch(f"at {clock['hour']}:{clock['minute'] or '00'} malam"), tonight=True)
        return _resolved_hour(clock, tonight=tonight)
    except AmbiguousReminderTime:
        raise
    except ChatError:
        return None


def _observe_hint(text, quote, matches, field, hint, proposed, effective):
    if quote:
        span = source_span(text, quote)
        if span is None or not any(span.start() < match.end() and span.end() > match.start() for match in matches):
            observation("backend_validation", "normalized", reason=f"source_{field}_quote_ignored", tool="create_my_reminder")
    if hint is not None and proposed != effective:
        observation("backend_validation", "normalized", reason=f"{field}_hint_ignored", tool="create_my_reminder")


_CATEGORY_WORDS = {
    "study": {"study", "belajar"}, "exam": {"exam", "ujian"},
    "assignment": {"assignment", "tugas"}, "other": {"other", "lainnya"},
}


def _validate_category(text, category):
    if category not in _CATEGORY_WORDS:
        raise ReminderEvidenceError("category_unsupported", "category")
    requested = re.findall(r"\b(?:category|kategori)\s*[:=]?\s+([^\W_]+)", text, re.I)
    if requested and any(word.casefold() not in _CATEGORY_WORDS[category] for word in requested):
        raise ReminderEvidenceError("category_value_mismatch", "category")
    if category != "study" and not _CATEGORY_WORDS[category] & set(_words(text).split()):
        raise ReminderEvidenceError("category_evidence_missing", "category")


@dataclass(frozen=True)
class ReminderDraft:
    title: str
    category: str
    day: str | None
    time: str | None
    evening: bool = False
    ambiguous_hour: int | None = None

    @property
    def missing(self):
        return "date" if self.day is None else "time" if self.time is None else None

    def payload(self):
        when = f"{self.day}T{self.time}"
        return form_payload({"title": self.title, "category": self.category, "remind_at": when, "due_at": when})


_UNSUPPORTED_CALENDAR = re.compile(
    r"\b(?:[0-9]{1,2}/[0-9]{1,2}(?:/[0-9]{2,4})?|[0-9]{1,4}-[0-9]{1,2}-[0-9]{1,4}(?:T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?|"
    rf"{_DAY_LABEL} [0-9]{{1,2}} (?:bulan [0-9]{{1,2}}|{_MONTH_NAME})|"
    r"(?:in|dalam) [\w-]+ (?:days?|weeks?|months?|hari|minggu|bulan)|[\w-]+ (?:hari|minggu) lagi|"
    r"(?:[0-9]{1,2} )?(?:january|february|march|april|may|june|july|august|september|october|november|december|"
    r"januari|februari|maret|mei|juni|juli|agustus|oktober|desember) [0-9]{1,4}|"
    r"[0-9]{1,2} (?:jan(?:uary|uari)?|feb(?:ruary|ruari)?|mar(?:ch|et)?|apr(?:il)?|may|mei|jun(?:e|i)?|"
    r"jul(?:y|i)?|aug(?:ust)?|agu(?:stus)?|sep(?:tember)?|oct(?:ober)?|okt(?:ober)?|nov(?:ember)?|dec(?:ember)?|des(?:ember)?)|"
    r"(?:(?:next|this|on|hari) )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"senin|selasa|rabu|kamis|jumat|sabtu)|yesterday|kemarin)\b", re.I,
)


def _date_evidence(text, now):
    dates = list(_SEMANTIC_DATE.finditer(text))
    if _UNSUPPORTED_CALENDAR.search(_mask_evidence(text, dates)):
        raise ReminderEvidenceError("source_date_unsupported", "date")
    values = set()
    day_numbers = set()
    for match in dates:
        day = _date_component(match[0], now)
        if day is not None:
            values.add(day)
        else:
            number = _calendar_day(match[0])
            if number is None:
                raise ReminderEvidenceError("source_date_unsupported", "date")
            day_numbers.add(number)
    if len(values) > 1 or len(day_numbers) > 1:
        raise ReminderEvidenceError("source_date_conflicting", "conflicting")
    day = next(iter(values), None)
    if day_numbers and not day:
        raise ReminderEvidenceError("source_date_incomplete", "date")
    if day_numbers and calendar_date.fromisoformat(day).day not in day_numbers:
        raise ReminderEvidenceError("source_date_conflicting", "conflicting")
    if day and calendar_date.fromisoformat(day) < now.astimezone(WIB).date():
        raise ReminderEvidenceError("time_not_future", "future_time")
    evening = any(_TONIGHT.fullmatch(_without_date_prefix(match[0])) for match in dates)
    return day, evening, dates


_OTHER_CLOCK_ZONE = re.compile(
    r"\s*(?:[+-][0-9]{2}:?[0-9]{2}\b|(?:CET|CEST|EDT|EST|CDT|CST|MDT|MST|PDT|PST|IST|JST|KST|SGT|AEST|AEDT)\b)",
    re.I,
)
_DETACHED_DAYPART = re.compile(r" +(?:morning|afternoon|evening|night|pagi|siang|sore|mal[ae]m)\b", re.I)


def _time_evidence(text, evening):
    clocks = list(_SEMANTIC_CLOCK.finditer(text))
    values = set()
    ambiguous = set()
    for match in clocks:
        if _OTHER_CLOCK_ZONE.match(text, match.end()):
            raise ReminderEvidenceError("source_time_zone_unsupported", "time")
        try:
            clock = _time_component(match[0], tonight=evening)
        except AmbiguousReminderTime as error:
            ambiguous.add(error.hour)
        else:
            if clock is None:
                raise ReminderEvidenceError("source_time_unsupported", "time")
            values.add(clock)
    if len(values) > 1 or len(ambiguous) > 1 or values and ambiguous:
        raise ReminderEvidenceError("source_time_conflicting", "conflicting")
    return next(iter(values), None), clocks, next(iter(ambiguous), None)


def _mask_evidence(text, matches, filler=" "):
    chars = list(text)
    for match in matches:
        chars[match.start():match.end()] = filler * (match.end() - match.start())
    return "".join(chars)


def _validate_temporal_constraints(text):
    if _RECURRENCE.search(text):
        raise ReminderEvidenceError("source_recurrence_unsupported", "recurrence")
    if _CONFLICT.search(text):
        raise ReminderEvidenceError("source_constraints_conflicting_or_unsupported", "conflicting")


def _resolve_temporal(text, now):
    day, evening, dates = _date_evidence(text, now)
    if any(_DETACHED_DAYPART.match(text, date.end()) for date in dates):
        raise ReminderEvidenceError("source_time_unsupported", "time")
    clock, clocks, ambiguous_hour = _time_evidence(_mask_evidence(text, dates), evening)
    _validate_temporal_constraints(text)
    return day, clock, evening, ambiguous_hour, dates, clocks


def _clock_label(clock):
    return f"{clock[0]:02d}:{clock[1]:02d}" if clock else None


def classified_reminder_draft(detail, proposal, now):
    """Return independently validated fields, leaving unresolved slots empty."""
    text = " ".join(detail.split())
    if _RECURRENCE.search(text):
        raise ReminderEvidenceError("source_recurrence_unsupported", "recurrence")
    day, clock, evening, ambiguous_hour, dates, clocks = _resolve_temporal(text, now)
    activity_source = _mask_evidence(text, dates + clocks, "|")
    title_words = _words(proposal["title"])
    if not title_words:
        raise ReminderEvidenceError("activity_evidence_mismatch", "activity")
    pattern = r"(?<!\w)" + r"[^\w|]+".join(map(re.escape, title_words.split())) + r"(?!\w)"
    activity = re.search(pattern, activity_source, re.I)
    if (activity is None or _NON_REQUEST.match(activity[0]) or not activity[0].isprintable()
            or len(activity[0]) > 120 or activity[0].casefold() in _POLITE_SUFFIXES):
        raise ReminderEvidenceError("activity_evidence_mismatch", "activity")
    category = proposal["category"]
    _validate_category(text, category)
    date_hint, time_hint = proposal["date"], proposal["time"]
    proposed_day = _date_component(date_hint, now) if date_hint else None
    try:
        proposed_clock = _time_component(time_hint, tonight=evening) if time_hint else None
    except AmbiguousReminderTime:
        proposed_clock = None
    record_synthetic_temporal("proposed", day=proposed_day, clock=proposed_clock)
    record_synthetic_temporal("source", day=day, clock=clock)
    _observe_hint(text, proposal.get("date_source"), dates, "date", date_hint, proposed_day, day)
    _observe_hint(text, proposal.get("time_source"), clocks, "time", time_hint, proposed_clock, clock)
    record_synthetic_temporal("effective", day=day, clock=clock)
    return ReminderDraft(activity[0], category, day, _clock_label(clock), evening, ambiguous_hour)


def _local_draft(detail, now):
    """Resolve temporal evidence in the body of an explicit local command."""
    text = " ".join(detail.split()).strip(" ,.!?")
    day, clock, evening, ambiguous_hour, dates, clocks = _resolve_temporal(text, now)
    pieces = [piece.strip(" ,") for piece in re.split(r"\|+", _mask_evidence(text, dates + clocks, "|"))]
    if len(pieces) > 1 and pieces[-1].casefold() in _POLITE_SUFFIXES:
        pieces[-1] = ""
    elif not any(pieces[:-1]) and "," in pieces[-1]:
        activity, _, suffix = pieces[-1].rpartition(",")
        if suffix.strip().casefold() not in _POLITE_SUFFIXES:
            raise ChatError("Keep the title and omit additional instructions.", 400)
        pieces[-1] = activity.strip()
    titles = [part for part in pieces if part]
    if len(titles) != 1:
        raise ChatError("Give a single title with one date and time.", 400)
    title = re.sub(r"^to ", "", titles[0], flags=re.I)
    if (not 1 <= len(title) <= 120 or not title.isprintable() or _AMBIGUOUS.search(title)
            or _NON_REQUEST.match(title) or title.casefold() in _POLITE_SUFFIXES
            or title.startswith((":", ".", "/", "+", "-"))
            or re.match(r"^(?:or|and|atau|dan)\b", title, re.I)
            or re.search(r"\b(?:before|after|until|sebelum|setelah|sesudah|sampai|hingga)$", title, re.I)):
        raise ChatError("Specify a single reminder and an unambiguous date and time.", 400)
    return ReminderDraft(title, "study", day, _clock_label(clock), evening, ambiguous_hour)


def local_reminder_draft(detail, now):
    try:
        draft = _local_draft(detail, now)
        return draft if draft.missing else None
    except ChatError:
        return None


_FOLLOWUP_UNCERTAIN = {"later", "not sure", "i don't know", "nanti", "belum tahu", "terserah"}
_FOLLOWUP_CONNECTORS = frozenset(
    ("or atau and dan about around sekitar at jam pukul tanggal tgl on pada di "
     "please ya yaa dong wib every tiap setiap").split()
)


def _temporal_fragment(text):
    dates = list(_SEMANTIC_DATE.finditer(text))
    masked = _mask_evidence(text, dates)
    unsupported = list(_UNSUPPORTED_CALENDAR.finditer(masked))
    clocks = list(_SEMANTIC_CLOCK.finditer(_mask_evidence(masked, unsupported)))
    matches = dates + unsupported + clocks
    residue = set(_words(_mask_evidence(text, matches)).split())
    return bool(matches and not residue - _FOLLOWUP_CONNECTORS)


def reminder_fragment(draft, question, now):
    """Use the requested slot, or close an unresolvable temporal reply."""
    text = " ".join(question.split()).strip(" ,.!?")
    if draft.missing == "date" and _SEMANTIC_DATE.fullmatch(text):
        day, evening, _ = _date_evidence(text, now)
        return replace(draft, day=day, evening=evening)
    if draft.missing == "time":
        daypart = {"morning": "in the morning", "afternoon": "in the afternoon",
                   "evening": "in the evening", "night": "at night"}.get(text.casefold(), text)
        if draft.ambiguous_hour is not None and re.fullmatch(_PART, daypart, re.I):
            text = f"{draft.ambiguous_hour} {daypart}"
        elif re.fullmatch(_HOUR, text, re.I):
            text = f"at {text}"
        if _SEMANTIC_CLOCK.fullmatch(text):
            clock, _, ambiguous_hour = _time_evidence(text, draft.evening)
            if ambiguous_hour is not None:
                if draft.ambiguous_hour is not None:
                    raise ReminderEvidenceError("followup_time_still_ambiguous", "reminder_form")
                return replace(draft, ambiguous_hour=ambiguous_hour)
            return replace(draft, time=_clock_label(clock), ambiguous_hour=None)
    if text.casefold() in _FOLLOWUP_UNCERTAIN or _temporal_fragment(text):
        raise ReminderEvidenceError("followup_temporal_unresolved", "reminder_form")
    return None


def ambiguous_time_message(hour, indonesian):
    morning, evening = hour % 12, hour % 12 + 12
    return (f"Maksudnya pukul {morning:02d}:00 atau {evening:02d}:00 WIB?" if indonesian
            else f"Do you mean {morning:02d}:00 or {evening:02d}:00 WIB?")


def handle_reminder(intent, profile, auth, quota, *, reference_time,
                    demo=False, guest=None, request_id=None, classification_error=None, draft=None):
    set_status(NO_ACTION)
    lang = intent.language
    idn = lang == "id"
    statuses = {"Cancelled": "Dibatalkan", "Overdue": "Lewat tenggat", "Due": "Jatuh tempo", "Upcoming": "Mendatang"}
    categories = {"study": "Belajar", "assignment": "Tugas", "exam": "Ujian", "other": "Lainnya"}
    result = {"title": "Pengingat" if idn else "Reminders", "language": lang, "rows": [],
              "columns": ["Judul", "Pengingat (WIB)", "Tenggat (WIB)", "Status"] if idn
              else ["Title", "Reminder (WIB)", "Due (WIB)", "Status"],
              "source": (("Mode Demo · Contoh fiktif" if idn else "Demo Mode · Fictional examples") if demo
                         else ("Pengingat pribadi" if idn else "Personal reminders"))}
    if intent.tool == "no_reminder_change":
        if not demo and (profile is None or profile.role != "student"):
            raise ChatError("Sign in as a student to access personal reminders.", 401 if profile is None else 403)
        if quota is not None:
            quota.chat(None if demo else profile, guest if demo else None)
        return result | {"message": "Tidak ada pengingat yang dibuat atau dibatalkan. Gunakan halaman Pengingat "
                         "untuk membatalkan pengingat yang sudah ada." if idn else
                         "No reminder was created or cancelled. Use the Reminders page to cancel an existing reminder."}
    if demo:
        if intent.tool == "create_my_reminder":
            raise ChatError("Demo reminders are read-only.", 403)
        quota.chat(None, guest)
        if intent.detail:
            return result | {"message": "Tanyakan semua pengingat demo tanpa filter."
                             if idn else "Ask for demo reminders without a filter."}
        sample = academic.display_time(REFERENCE_TIME + timedelta(days=1), WIB)
        return result | {"rows": [["Fictional studio review", sample, sample, "Upcoming"]]}
    if profile is None or profile.role != "student":
        raise ChatError("Sign in as a student to access personal reminders.", 401 if profile is None else 403)
    if quota is not None:
        quota.chat(profile, None)
    if intent.tool == "get_my_reminders":
        if intent.detail:
            return result | {"message": "Chat menampilkan pengingat mendatang tanpa filter. Buka Pengingat "
                             "untuk melihat daftar lengkap." if idn else
                             "Chat lists upcoming reminders without filters. Open Reminders for the full list."}
        kwargs = {"category": intent.category} if intent.category else {}
        rows, more = ReminderStore(auth.client, profile).list(upcoming=True, reference_time=reference_time, **kwargs)
        if intent.category == "study":
            result["title"] = "Pengingat belajar mendatang" if idn else "Upcoming study reminders"
        return result | {
            "rows": [[r["title"], display(r["remind_at"]), display(r["due_at"]),
                      statuses[indicators(r, reference_time)] if idn else indicators(r, reference_time)] for r in rows],
            "message": ("Lihat halaman Pengingat untuk hasil lainnya." if idn else "Open Reminders for more.")
            if more else (("Tidak ada pengingat mendatang." if idn else "No upcoming reminders.") if not rows else ""),
        }
    if draft is not None and draft.missing:
        from .intent_router import clarification_for
        set_status(CLARIFICATION)
        if draft.missing == "time" and draft.ambiguous_hour is not None:
            intent_event("ambiguous_time")
            observation("backend_validation", "clarification", reason="time_ambiguous", tool="create_my_reminder")
            return result | {"message": ambiguous_time_message(draft.ambiguous_hour, idn)}
        observation("backend_validation", "clarification", reason=f"source_{draft.missing}_missing",
                    tool="create_my_reminder")
        return result | {"message": clarification_for(draft.missing, lang)}
    try:
        if classification_error is not None:
            raise classification_error
        payload = draft.payload() if draft is not None else parse_chat_detail(intent.detail, reference_time)
        if timestamp(payload["remind_at"]) <= reference_time:
            raise ReminderEvidenceError("time_not_future", "future_time")
    except AmbiguousReminderTime as error:
        intent_event("ambiguous_time")
        observation("backend_validation", "failed", reason="ambiguous_time",
                    tool="create_my_reminder")
        set_status(CLARIFICATION)
        return result | {"message": ambiguous_time_message(error.hour, idn)}
    except ReminderEvidenceError as error:
        from .intent_router import clarification_for
        intent_event("parameter_validation_failure")
        observation("backend_validation", "failed", reason=error.reason, tool="create_my_reminder")
        set_status(CLARIFICATION)
        if classification_error is not None or error.reason == "time_not_future":
            message = clarification_for(error.clarification, lang)
            form = " Gunakan formulir Pengingat." if idn else " Use the Reminders form to enter the details."
            return result | {"message": message + form}
    except ChatError:
        set_status(CLARIFICATION)
    else:
        return _reminder_preview(profile, payload, request_id, result, categories, idn)
    return result | {"message": (
        "Sebutkan judul, satu tanggal, dan satu waktu WIB tanpa instruksi tambahan. Gunakan formulir Pengingat."
        if idn else "Give a title, one date and one WIB time without extra instructions. Use the Reminders form."
    )}


def _reminder_preview(profile, payload, request_id, result, categories, idn):
    category = categories[payload["category"]] if idn else payload["category"].capitalize()
    set_status(AWAITING)
    intent_event("preview_succeeded")
    observation("backend_validation", "passed", tool="create_my_reminder")
    return result | {
        "title": "Konfirmasi pengingat" if idn else "Confirm reminder",
        "rows": [[payload["title"], display(payload["remind_at"]), display(payload["due_at"]), category]],
        "message": f"Kategori: {category}. Tinjau detail sebelum menyimpan." if idn else
        f"Category: {payload['category']}. Review the details before saving.",
        "ticket": ticket(profile, "create", payload, request_id),
    }


def reminder_history_text(question, result):
    """Store a private transcript without serializing the live reminder result."""
    saved_question = ("[Reminder request omitted because it may contain credentials.]"
                      if _CREDENTIAL_LIKE.search(question) else question)
    if "ticket" in result:
        when = result["rows"][0][1]
        summary = (f"Historical reminder preview for {when}. This chat entry does not record confirmation. "
                   "Check Reminders for the current list or send a new request to get a fresh preview.")
    elif result["rows"]:
        count = len(result["rows"])
        label = "reminder" if count == 1 else "reminders"
        summary = f"Displayed {count} upcoming personal {label}. Open Reminders for the current list."
    else:
        summary = result["message"]
    return saved_question, summary
