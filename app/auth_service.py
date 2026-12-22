from dataclasses import dataclass, field
import logging
import re
from time import time
from uuid import UUID

import httpx
from flask import current_app, g
from postgrest.exceptions import APIError
from supabase import create_client
from supabase.lib.client_options import SyncClientOptions
from supabase_auth.errors import AuthApiError, AuthError, AuthSessionMissingError

from .config import supabase_url


_database_logger = logging.getLogger("campus_ai.database")
# Keep logged codes within the PostgreSQL SQLSTATE and PostgREST formats.
_DATABASE_CODE = re.compile(r"(?:[0-9][0-9A-Z]{4}|(?:F0|HV|P0|XX)[0-9A-Z]{3}|PGRST[0-9X][0-9]{2})")


def supabase_transport(timeout=5):
    def remove_key_as_bearer(request):
        key = request.headers.get("apikey", "")
        if key.startswith("sb_") and request.headers.get("authorization") == f"Bearer {key}":
            del request.headers["authorization"]

    # HTTPX request logs would include user-specific profile filters.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    return httpx.Client(
        timeout=timeout, trust_env=False, event_hooks={"request": [remove_key_as_bearer]},
    )


class AccessDenied(Exception):
    """Credentials, remote session or profile are invalid."""


class AuthUnavailable(Exception):
    """Authentication or local session infrastructure is unavailable."""


def log_database_failure(operation, code=None, *, phase=None, reason=None):
    if phase is not None:
        safe_code = code if isinstance(code, str) and _DATABASE_CODE.fullmatch(code) else "unavailable"
        _database_logger.warning("Database operation failed operation=%s phase=%s reason=%s code=%s",
                                 operation, phase, reason, safe_code)
        return
    if isinstance(code, str) and _DATABASE_CODE.fullmatch(code):
        _database_logger.warning("Database query failed operation=%s code=%s", operation, code)
    else:
        _database_logger.warning("Database query failed operation=%s", operation)


def read_row_response(query, *, operation, passthrough_codes=()):
    try:
        response = query.execute()
        rows = response.data
    except APIError as error:
        if error.code in passthrough_codes:
            raise
        log_database_failure(operation, error.code)
        raise AuthUnavailable() from None
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        log_database_failure(operation)
        raise AuthUnavailable() from None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        log_database_failure(operation)
        raise AuthUnavailable()
    return response


def read_rows(query, *, operation, passthrough_codes=()):
    return read_row_response(query, operation=operation, passthrough_codes=passthrough_codes).data


@dataclass(frozen=True)
class Credentials:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: int


@dataclass(frozen=True)
class Profile:
    id: UUID
    full_name: str
    role: str
    intent_consent: bool = field(default=False, repr=False)


class SupabaseAuth:
    @property
    def client(self):
        if "supabase_user_client" not in g:
            config = current_app.config
            key = config["SUPABASE_PUBLISHABLE_KEY"] or ""
            if not config["SUPABASE_URL"] or not key.startswith("sb_publishable_"):
                raise AuthUnavailable()
            try:
                url = supabase_url(config["SUPABASE_URL"])
                g.supabase_transport = supabase_transport()
                g.supabase_user_client = create_client(
                    url, key, options=SyncClientOptions(
                        auto_refresh_token=False, persist_session=False,
                        postgrest_client_retry=False, httpx_client=g.supabase_transport,
                    ),
                )
            except Exception:
                raise AuthUnavailable() from None
        return g.supabase_user_client

    def sign_in(self, email, password):
        return self._exchange(lambda: self.client.auth.sign_in_with_password(
            {"email": email, "password": password}
        ))

    def refresh(self, credentials):
        return self._exchange(lambda: self.client.auth.refresh_session(credentials.refresh_token))

    def _exchange(self, operation):
        try:
            session = operation().session
            if not session or not session.access_token or not session.refresh_token:
                raise AccessDenied()
            return Credentials(
                session.access_token, session.refresh_token,
                int(session.expires_at or (time() + session.expires_in)),
            )
        except AuthApiError as error:
            if error.status in {400, 401, 403, 422}:
                raise AccessDenied() from None
            raise AuthUnavailable() from None
        except AuthSessionMissingError:
            raise AccessDenied() from None
        except (AuthError, httpx.HTTPError, AttributeError, TypeError, ValueError):
            raise AuthUnavailable() from None

    def profile(self, credentials, expected_id=None):
        try:
            client = self.client
            verified = client.auth.get_user(credentials.access_token)
            if not verified or not verified.user:
                raise AccessDenied()
            user_id = UUID(str(verified.user.id))
            if expected_id is not None and user_id != expected_id:
                raise AccessDenied()
            client.postgrest.auth(credentials.access_token)
            query = (client.table("profiles").select("id,full_name,role,is_active")
                     .eq("id", str(user_id)).limit(1))
            rows = read_rows(query, operation="auth.profile")
            row = rows[0] if rows else {}
            if (row.get("id") != str(user_id) or row.get("is_active") is not True
                    or row.get("role") not in {"student", "admin"}
                    or not isinstance(row.get("full_name"), str)):
                raise AccessDenied()
            return Profile(user_id, row["full_name"], row["role"])
        except AuthApiError as error:
            if error.status in {400, 401, 403, 404}:
                raise AccessDenied() from None
            raise AuthUnavailable() from None
        except AuthSessionMissingError:
            raise AccessDenied() from None
        except (AuthError, httpx.HTTPError, AttributeError, TypeError, ValueError):
            raise AuthUnavailable() from None


def close_supabase_transport(_error):
    transport = g.pop("supabase_transport", None)
    if transport is not None:
        transport.close()
