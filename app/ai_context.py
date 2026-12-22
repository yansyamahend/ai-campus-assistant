from base64 import urlsafe_b64encode
from hmac import compare_digest, digest
import json

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app


CONTEXT_TTL = 1800
MAX_CONTEXT_BYTES = 5000
MAX_CONTEXT_TOKEN = 7000
MAX_PRIOR_TURNS = 4


def json_text(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _cipher():
    key = digest(current_app.secret_key.encode(), b"campus-ai-context-v1", "sha256")
    return Fernet(urlsafe_b64encode(key))


def restore_context(token, audience):
    if not token:
        return []
    try:
        saved = json.loads(_cipher().decrypt(token.encode("ascii"), ttl=CONTEXT_TTL))
        if compare_digest(saved["audience"], audience):
            return saved["turns"]
    except (InvalidToken, UnicodeError, ValueError, KeyError, TypeError):
        pass
    raise ValueError("Chat context expired or is unavailable. Start a new chat.")


def save_context(audience, turns, question, answer):
    turns = [*turns, [question, answer]][-MAX_PRIOR_TURNS:]
    while turns:
        serialized = json_text({"audience": audience, "turns": turns}).encode("utf-8")
        if len(serialized) <= MAX_CONTEXT_BYTES:
            return _cipher().encrypt(serialized).decode("ascii")
        turns.pop(0)
    return ""
