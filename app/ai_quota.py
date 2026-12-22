from hmac import digest
from ipaddress import ip_address

from flask import current_app, request

from .auth_service import AuthUnavailable
from .session_service import restricted_transaction


class QuotaExceeded(Exception):
    def __init__(self, retry_after):
        self.retry_after = retry_after


def subject_hash(scope, value):
    return digest(current_app.secret_key.encode(), f"campus-ai:{scope}:{value}".encode(), "sha256").hex()


def _peer_hash():
    try:
        peer = ip_address(request.remote_addr or "")
    except ValueError:
        raise AuthUnavailable() from None
    if peer.version == 6 and peer.ipv4_mapped:
        peer = peer.ipv4_mapped
    return subject_hash("peer", peer)


def _limit(name, maximum=1_000_000):
    try:
        value = int(current_app.config[f"AI_{name}_DAILY_LIMIT"])
    except (ValueError, TypeError):
        raise AuthUnavailable() from None
    if not 1 <= value <= maximum:
        raise AuthUnavailable()
    return value


class PostgresAIQuota:
    def _consume(self, operation, statement, parameters):
        config = current_app.config
        with restricted_transaction(
            config["AI_DATABASE_URL"], config["SESSION_DATABASE_SSLROOTCERT"], "campus_ai_app",
            operation=operation,
        ) as conn:
            row = conn.execute(statement, parameters).fetchone()
            if not row or type(row[0]) is not int or not 0 <= row[0] <= 86400:
                raise AuthUnavailable()
            wait = row[0]
        if wait:
            raise QuotaExceeded(wait)

    def chat(self, profile, guest_id):
        if profile is None:
            keys = ("guest", subject_hash("guest", guest_id), _peer_hash(), _limit("GUEST_SESSION"))
        else:
            keys = (profile.role, subject_hash("account", profile.id), None, _limit("ACCOUNT"))
        self._consume(
            "quota.chat",
            "select campus_private.consume_ai_chat(%s, %s, %s, %s, %s, %s)",
            (*keys, _limit("GUEST_IP"), _limit("GLOBAL")),
        )

    def completion(self, planned_tokens):
        self._consume(
            "quota.completion",
            "select campus_private.reserve_ai_completion(%s, %s, %s)",
            (planned_tokens, _limit("PROVIDER_REQUESTS"), _limit("PROVIDER_TOKENS", 1_000_000_000)),
        )


class TurnQuota:
    """Shared allowance for planning and answering within one HTTP chat turn."""

    MAX_CALLS = 3
    MAX_TOKENS = 37_536  # 8,000 planning + two public completions at 14,768 each.

    def __init__(self):
        self.database = PostgresAIQuota()
        self.charged = False
        self.calls = 0
        self.tokens = 0

    def chat(self, profile, guest_id):
        if not self.charged:
            self.database.chat(profile, guest_id)
            self.charged = True

    def completion(self, planned_tokens):
        if self.calls >= self.MAX_CALLS or self.tokens + planned_tokens > self.MAX_TOKENS:
            from .ai_service import ChatError
            raise ChatError("This request reached its interpretation budget. Try a direct question or a menu option.", 429)
        self.database.completion(planned_tokens)
        self.calls += 1
        self.tokens += planned_tokens
