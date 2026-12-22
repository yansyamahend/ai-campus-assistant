from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import ceil
import re
from uuid import UUID

from flask import current_app
from postgrest.exceptions import APIError

from .ai_context import MAX_PRIOR_TURNS, json_text
from .ai_knowledge import CampusConflict, safe_source_url
from .ai_quota import QuotaExceeded
from .ai_service import ChatError, MAX_ANSWER_CHARS
from .ai_tools import InvalidToolCall
from .auth_service import AuthUnavailable, read_rows
from .session_service import restricted_transaction


CONVERSATION_COLUMNS = "id,user_id,title,created_at,updated_at"
MESSAGE_COLUMNS = "id,conversation_id,role,content,created_at,kind,display_references"
MAX_OFFSET = 10_000
TITLE_LIMIT = 120
PRIVATE_SUMMARY = "[Private reply summary] "
HISTORY_UNAVAILABLE = "Chat history is temporarily unavailable. Try again later."


def conversation_missing():
    return ChatError("Conversation not found.", 404)


def read_id(value, label):
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        return UUID(value)
    raise ChatError(f"Enter a valid {label}.", 400)


def validated_title(title):
    if isinstance(title, str):
        title = title.strip()
        if 1 <= len(title) <= TITLE_LIMIT and not re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", title):
            return title
    raise ChatError(f"Enter a title of 1 to {TITLE_LIMIT} characters.", 400)


def display_references(value):
    if not isinstance(value, list) or len(value) > 6:
        raise AuthUnavailable()
    references = []
    for item in value:
        if not isinstance(item, dict) or type(item.get("reference")) is not int or not 1 <= item["reference"] <= 6:
            raise AuthUnavailable()
        name, title, updated = item.get("source_name"), item.get("title"), item.get("updated_at")
        if not isinstance(name, str) or not isinstance(title, str):
            raise AuthUnavailable()
        references.append({
            "reference": item["reference"], "source_name": name[:200], "title": title[:200],
            "source_url": safe_source_url(item.get("source_url")),
            "updated_at": updated[:64] if isinstance(updated, str) else None,
            **({"campus": item["campus"][:120]} if isinstance(item.get("campus"), str) and item["campus"] else {}),
        })
    return references


def _page(query, offset, size, operation):
    rows = read_rows(query.range(offset, offset + size), operation=operation)
    if len(rows) > size + 1:
        raise AuthUnavailable()
    next_offset = offset + size if len(rows) > size and offset + size <= MAX_OFFSET else None
    return rows[:size], next_offset


def _exactly_one(rows):
    if not rows:
        raise conversation_missing()
    if len(rows) != 1:
        raise AuthUnavailable()
    return rows[0]


class ConversationStore:
    def __init__(self, client, student_id):
        self.client = client
        self.student_id = str(student_id)

    def _target(self, query, conversation_id):
        return query.eq("user_id", self.student_id).eq("id", str(conversation_id))

    def _conversation(self, row, expected_id=None):
        if (row.get("user_id") != self.student_id or (expected_id and row.get("id") != str(expected_id))
                or any(not isinstance(row.get(key), str) for key in ("id", "title", "created_at", "updated_at"))):
            raise AuthUnavailable()
        return {
            "id": row["id"], "title": row["title"][:TITLE_LIMIT],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    def create(self, title):
        query = self.client.table("conversations").insert({"title": title}).select(CONVERSATION_COLUMNS)
        try:
            rows = read_rows(query, operation="history.create", passthrough_codes=("PT409", "PT429"))
        except APIError as error:
            if error.code == "PT409":
                raise ChatError("You have 100 saved conversations. Delete one to create another.", 409) from None
            now = datetime.now(timezone.utc)
            reset = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            raise ChatError("The daily conversation creation limit has been reached.", 429,
                            ceil((reset - now).total_seconds())) from None
        if len(rows) != 1:
            raise AuthUnavailable()
        return self._conversation(rows[0])

    def list(self, offset, size):
        query = (self.client.table("conversations").select(CONVERSATION_COLUMNS).eq("user_id", self.student_id)
                 .order("updated_at", desc=True).order("id", desc=True))
        rows, next_offset = _page(query, offset, size, "history.list")
        return [self._conversation(row) for row in rows], next_offset

    def get(self, conversation_id):
        query = self._target(self.client.table("conversations").select(CONVERSATION_COLUMNS), conversation_id).limit(2)
        return self._conversation(_exactly_one(read_rows(query, operation="history.load")), conversation_id)

    def load(self, conversation_id, offset, size):
        conversation = self.get(conversation_id)
        query = (self.client.table("messages").select(MESSAGE_COLUMNS).eq("conversation_id", str(conversation_id))
                 .order("created_at", desc=True).order("id", desc=True))
        rows, next_offset = _page(query, offset, size, "history.messages")
        messages = []
        for row in reversed(rows):
            if (row.get("conversation_id") != str(conversation_id)
                    or any(not isinstance(row.get(key), str) for key in ("id", "content", "created_at"))):
                raise AuthUnavailable()
            kind = row.get("kind")
            if kind is None:
                role, kind, references = "legacy", "legacy", []
            elif kind in ("public", "academic") and row.get("role") in ("user", "assistant"):
                role, references = row["role"], display_references(row.get("display_references"))
            elif kind == "reminder" and row.get("role") in ("user", "assistant"):
                role, references = row["role"], []
            else:
                raise AuthUnavailable()
            content = row["content"]
            presentation = {}
            if kind == "academic" and role == "assistant":
                presentation = {"presentation": "academic_summary"}
            elif kind == "reminder" and role == "assistant":
                if content.startswith(PRIVATE_SUMMARY):
                    content = content.removeprefix(PRIVATE_SUMMARY)
                    presentation = {"presentation": "private_summary"}
                elif not re.match(r"^(?:Historical reminder preview|Displayed [0-9]+ upcoming personal |"
                                  r"No (?:upcoming reminders\.|reminder was created)|Tidak ada pengingat (?:mendatang\.|yang dibuat)|"
                                  r"Open Reminders for more\.|Lihat halaman Pengingat untuk hasil lainnya\.)", content):
                    presentation = {"presentation": "private_summary"}
            messages.append({
                "id": row["id"], "role": role, "kind": kind, "content": content[:MAX_ANSWER_CHARS],
                "created_at": row["created_at"], "references": references, **presentation,
            })
        return conversation, messages, next_offset

    def rename(self, conversation_id, title):
        query = self._target(self.client.table("conversations").update({"title": title}), conversation_id)
        rows = read_rows(query.select(CONVERSATION_COLUMNS), operation="history.rename")
        return self._conversation(_exactly_one(rows), conversation_id)

    def delete(self, conversation_id):
        query = self._target(self.client.table("conversations").delete(), conversation_id)
        rows = read_rows(query.select("id,user_id"), operation="history.delete")
        if _exactly_one(rows) != {"id": str(conversation_id), "user_id": self.student_id}:
            raise AuthUnavailable()


@dataclass(frozen=True)
class HistoryTurn:
    student_id: UUID
    conversation_id: UUID
    request_id: UUID
    fingerprint: str
    campus_key: str | None

    @property
    def parameters(self):
        return self.student_id, self.conversation_id, self.request_id, self.fingerprint, self.campus_key

    def transaction(self):
        config = current_app.config
        return restricted_transaction(
            config["CHAT_DATABASE_URL"], config["SESSION_DATABASE_SSLROOTCERT"], "campus_chat_app",
            operation="history.turn", passthrough=(ChatError, CampusConflict, QuotaExceeded, InvalidToolCall),
        )

    def begin(self, conn):
        row = conn.execute(
            "select campus_private.begin_chat_turn(%s, %s, %s, %s, %s)", self.parameters,
        ).fetchone()
        data = row[0] if row else None
        if not isinstance(data, dict):
            raise AuthUnavailable()
        status = data.get("status")
        if status == "missing":
            raise conversation_missing()
        if status == "busy":
            raise ChatError("A message is still being processed. Retry shortly.", 409, 1)
        if status == "conflict":
            raise ChatError("This request ID was already used for a different message.", 409)
        if status == "saved":
            if data.get("kind") in ("academic", "reminder"):
                return [], {"replayed": True}
            if data.get("kind") == "public" and isinstance(data.get("answer"), str):
                return [], {"replayed": True, "answer": data["answer"], "references": display_references(data.get("references"))}
            raise AuthUnavailable()
        turns = data.get("turns")
        if (status != "ready" or not isinstance(turns, list) or len(turns) > MAX_PRIOR_TURNS
                or any(not isinstance(turn, list) or len(turn) != 2 or
                       any(not isinstance(text, str) for text in turn) for turn in turns)):
            raise AuthUnavailable()
        return turns, None

    def append(self, conn, question=None, answer=None, references=()):
        row = conn.execute(
            "select campus_private.append_chat_turn(%s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
            (*self.parameters, question, answer, json_text(references)),
        ).fetchone()
        self._check_append(row)

    def append_reminder(self, conn, question, display):
        row = conn.execute(
            "select campus_private.append_reminder_turn(%s, %s, %s, %s, %s, %s)",
            (self.student_id, self.conversation_id, self.request_id, self.fingerprint, question, display[:1000]),
        ).fetchone()
        self._check_append(row)

    @staticmethod
    def _check_append(row):
        if row == (False,):
            raise conversation_missing()
        if row != (True,):
            raise AuthUnavailable()
