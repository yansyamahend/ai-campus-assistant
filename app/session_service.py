from contextlib import contextmanager
from dataclasses import asdict, replace as replace_profile
from hashlib import sha256
import json
import re
import secrets
from time import time

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app

from .auth_service import AccessDenied, AuthUnavailable, Credentials, log_database_failure


def session_hash(token):
    if token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return sha256(token.encode("ascii")).hexdigest()
    return None


@contextmanager
def restricted_transaction(dsn, ca, role, *, operation, passthrough=()):
    phase = "configuration"
    try:
        import psycopg
        from psycopg.conninfo import conninfo_to_dict

        if not ca or not (dsn or "").startswith(("postgresql://", "postgres://")):
            raise AuthUnavailable()
        params = conninfo_to_dict(dsn)
        if (set(params) - {"user", "password", "host", "port", "dbname"}
                or not re.fullmatch(r"[A-Za-z0-9.-]+", params.get("host", ""))
                or not all(params.get(key) for key in ("host", "port", "dbname", "password"))
                or not re.fullmatch(rf"{re.escape(role)}(?:\.[a-z0-9]+)?", params.get("user", ""))):
            raise AuthUnavailable()
        phase = "connection"
        with psycopg.connect(
            **params, sslmode="verify-full", sslrootcert=ca, gssencmode="disable",
            connect_timeout=5, prepare_threshold=None,
        ) as conn:
            phase = "setup"
            conn.execute("set local statement_timeout = '5s'")
            conn.execute("set local lock_timeout = '3s'")
            conn.execute("set local idle_in_transaction_session_timeout = '45s'")
            identity = conn.execute("select session_user, current_user").fetchone()
            if identity != (role, role):
                raise AuthUnavailable()
            phase = "statement"
            yield conn
            phase = "commit"
    except (AccessDenied, AuthUnavailable, *passthrough):
        raise
    except Exception as error:
        code = getattr(error, "sqlstate", None)
        reason = {
            "55P03": "lock_timeout_or_unavailable", "57014": "statement_timeout_or_cancel",
            "25P03": "idle_transaction_timeout", "25P04": "transaction_timeout",
        }.get(code)
        if reason is None:
            if isinstance(error, TimeoutError) or type(error).__name__ in {"ConnectionTimeout", "QueryTimeout"}:
                reason = "timeout"
            elif phase == "connection" or (isinstance(code, str) and code.startswith("08")):
                reason = "connection_failure"
            elif phase == "commit" or (isinstance(code, str) and code.startswith(("25", "40"))):
                reason = "transaction_failure"
            else:
                reason = "database_failure"
        log_database_failure(operation, code, phase=phase, reason=reason)
        raise AuthUnavailable() from None


class PostgresSessionStore:
    def transaction(self, operation):
        config = current_app.config
        return restricted_transaction(
            config["SESSION_DATABASE_URL"], config["SESSION_DATABASE_SSLROOTCERT"], "campus_session_app",
            operation=operation,
        )

    def allow_login(self, address_hash):
        with self.transaction("session.login_throttle") as conn:
            return conn.execute(
                "select campus_private.consume_login_attempt(%s)", (address_hash,)
            ).fetchone()[0]

    def cleanup(self):
        with self.transaction("session.cleanup") as conn:
            conn.execute("select campus_private.cleanup_server_sessions()")

    def rotate(self, old_hash, new_hash, user_id, encrypted, ttl):
        with self.transaction("session.rotate") as conn:
            conn.execute(
                "select campus_private.rotate_server_session(%s, %s, %s, %s, %s)",
                (old_hash, new_hash, user_id, encrypted, ttl),
            )

    def revoke(self, digest):
        with self.transaction("session.revoke") as conn:
            conn.execute("select campus_private.revoke_server_session(%s)", (digest,))

    def publish_knowledge(self, digest, actor_id, article_id, revision, publish):
        with self.transaction("admin.publication") as conn:
            row = conn.execute(
                "select campus_private.set_knowledge_publication(%s, %s, %s, %s, %s)",
                (digest, actor_id, article_id, revision, publish),
            ).fetchone()
            if row not in (("changed",), ("conflict",), ("denied",)):
                raise AuthUnavailable()
            return row[0]

    def require_knowledge_draft_guard(self):
        # Migration 007 made draft conversion and revision stamping server-owned.
        with self.transaction("admin.draft_guard") as conn:
            row = conn.execute("""
                select exists (
                    select 1 from pg_catalog.pg_trigger
                    where tgrelid = 'public.knowledge_base'::regclass
                        and tgname = 'save_knowledge_draft' and tgenabled in ('O', 'A')
                ) and not has_column_privilege(
                    'authenticated', 'public.knowledge_base', 'is_published', 'UPDATE'
                )
            """).fetchone()
            if row != (True,):
                raise AuthUnavailable()

    @contextmanager
    def locked(self, digest):
        with self.transaction("session.resolve") as conn:
            row = conn.execute(
                "select * from campus_private.lock_server_session(%s)", (digest,)
            ).fetchone()

            def replace(encrypted):
                replaced = conn.execute(
                    "select campus_private.replace_server_session_tokens(%s, %s)",
                    (digest, encrypted),
                ).fetchone()[0]
                if not replaced:
                    raise AccessDenied()

            def discard():
                conn.execute("select campus_private.revoke_server_session(%s)", (digest,))

            yield row, replace, discard


class Sessions:
    def __init__(self, store, auth):
        self.store = store
        self.auth = auth

    def _cipher(self):
        key = current_app.config["SESSION_ENCRYPTION_KEY"]
        try:
            return Fernet(key or "")
        except (TypeError, ValueError):
            raise AuthUnavailable() from None

    @staticmethod
    def _encrypt(cipher, digest, credentials, consent=False):
        payload = {"session": digest, "intent_consent": consent, **asdict(credentials)}
        return cipher.encrypt(json.dumps(payload).encode()).decode()

    @staticmethod
    def _decrypt(cipher, digest, encrypted):
        try:
            payload = json.loads(cipher.decrypt(encrypted.encode()))
            if payload.pop("session") != digest:
                raise AccessDenied()
            consent = payload.pop("intent_consent", False) is True
            credentials = Credentials(**payload)
            if (not isinstance(credentials.access_token, str) or not credentials.access_token
                    or not isinstance(credentials.refresh_token, str) or not credentials.refresh_token
                    or not isinstance(credentials.expires_at, int)):
                raise AccessDenied()
            return credentials, consent
        except (InvalidToken, AttributeError, UnicodeError, ValueError, KeyError, TypeError):
            raise AccessDenied() from None

    def login(self, email, password, previous_token):
        cipher = self._cipher()
        credentials = self.auth.sign_in(email, password)
        profile = self.auth.profile(credentials)
        token = secrets.token_urlsafe(32)
        digest = session_hash(token)
        self.store.rotate(
            session_hash(previous_token), digest, profile.id,
            self._encrypt(cipher, digest, credentials), current_app.config["SESSION_TTL_SECONDS"],
        )
        return token, profile

    def resolve(self, token, *, intent_consent=None):
        digest = session_hash(token)
        if not digest:
            raise AccessDenied()
        cipher = self._cipher()
        error = None
        with self.store.locked(digest) as (row, replace, discard):
            if not row:
                raise AccessDenied()
            user_id, encrypted, expiry = row
            refresh = False
            upstream = None
            try:
                credentials, consent = self._decrypt(cipher, digest, encrypted)
                refresh = credentials.expires_at <= time() + 30
                if refresh:
                    upstream = "auth_refresh"
                    credentials = self.auth.refresh(credentials)
                upstream = "auth_profile"
                profile = self.auth.profile(credentials, expected_id=user_id)
                upstream = None
                if expiry <= time():
                    raise AccessDenied()
                if profile.role != "student":
                    consent = False
                elif intent_consent is not None:
                    consent = intent_consent is True
                if refresh or (intent_consent is not None and profile.role == "student"):
                    replace(self._encrypt(cipher, digest, credentials, consent))
            except AccessDenied as denied:
                discard()
                error = denied
            except AuthUnavailable as unavailable:
                if upstream:
                    log_database_failure("session.resolve", phase=upstream, reason="upstream_unavailable")
                if refresh:
                    # A timed-out exchange may already have consumed the refresh token.
                    discard()
                error = unavailable
        if error:
            raise error
        return replace_profile(profile, intent_consent=consent)

    def revoke(self, token):
        digest = session_hash(token)
        if digest:
            self.store.revoke(digest)
