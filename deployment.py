"""Production startup and trust boundary for the TLS-terminating ingress."""

from ipaddress import ip_address, ip_network
import os
from pathlib import Path
import re
import ssl

from cryptography.fernet import Fernet
from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict
from werkzeug.wrappers import Response

from app import create_app
from app.config import supabase_url
from app.tutor_pdf import parser_available


DATABASE_ROLES = {
    "SESSION_DATABASE_URL": "campus_session_app",
    "AI_DATABASE_URL": "campus_ai_app",
    "CHAT_DATABASE_URL": "campus_chat_app",
}
HOST_NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*", re.I | re.ASCII)


def _validate_database_url(name, role, value):
    try:
        params = conninfo_to_dict(value)
        if (value.startswith(("postgresql://", "postgres://"))
                and params.keys() == {"user", "password", "host", "port", "dbname"}
                and all(params.values())
                and HOST_NAME.fullmatch(params["host"])
                and re.fullmatch(rf"{role}(?:\.[a-z0-9]+)?", params["user"])
                and 1 <= int(params["port"]) <= 65535):
            return
    except (ValueError, ProgrammingError):
        # libpq parser errors may contain connection details.
        pass
    raise RuntimeError(f"Invalid restricted connection settings for {name}")


def create_production_app():
    try:
        app = create_app()
    except ValueError:
        raise RuntimeError("Invalid Campus AI production configuration") from None
    config = app.config
    if config["CAMPUS_DEVELOPMENT"]:
        raise RuntimeError("Production requires CAMPUS_ENV=production")
    for name in ("SECRET_KEY", "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SESSION_ENCRYPTION_KEY",
                 "SESSION_DATABASE_SSLROOTCERT", "GROQ_API_KEY", *DATABASE_ROLES):
        if not (config[name] or "").strip():
            raise RuntimeError(f"Missing production setting: {'FLASK_SECRET_KEY' if name == 'SECRET_KEY' else name}")
    if len(config["SECRET_KEY"].strip()) < 32:
        raise RuntimeError("FLASK_SECRET_KEY must have at least 32 characters")
    if not config["TRUSTED_HOSTS"] or not all(HOST_NAME.fullmatch(host) for host in config["TRUSTED_HOSTS"]):
        raise RuntimeError("CAMPUS_TRUSTED_HOSTS must list exact hostnames")
    try:
        networks = [ip_network(value.strip()) for value in os.environ.get("CAMPUS_INGRESS_NETWORKS", "").split(",")]
        if any(network.prefixlen == 0 for network in networks):
            raise ValueError
    except ValueError:
        raise RuntimeError("CAMPUS_INGRESS_NETWORKS requires explicit ingress peer IPs or CIDRs") from None
    try:
        supabase_url(config["SUPABASE_URL"])
        Fernet(config["SESSION_ENCRYPTION_KEY"].encode("ascii"))
    except ValueError:
        raise RuntimeError("Check SUPABASE_URL and SESSION_ENCRYPTION_KEY") from None
    ca = Path(config["SESSION_DATABASE_SSLROOTCERT"])
    try:
        if not ca.is_absolute() or not ca.is_file():
            raise ValueError
        ssl.create_default_context(cafile=str(ca))
    except (OSError, ValueError):
        raise RuntimeError("SESSION_DATABASE_SSLROOTCERT must point to a readable absolute CA file") from None
    for name, role in DATABASE_ROLES.items():
        _validate_database_url(name, role, config[name])
    if not parser_available():
        raise RuntimeError("Production PDF Tutor requires Linux and a supported pypdf version")

    serve = app.wsgi_app

    def from_ingress(environ, start_response):
        # Render's liveness probe can arrive without browser forwarding headers.
        if environ["PATH_INFO"] == "/health" and environ["REQUEST_METHOD"] in {"GET", "HEAD"}:
            return serve(environ, start_response)
        try:
            peer = ip_address(environ.get("REMOTE_ADDR", ""))
            if (not any(peer in network for network in networks)
                    or environ.get("HTTP_X_FORWARDED_PROTO") != "https"):
                raise ValueError
            value = environ.get("HTTP_TRUE_CLIENT_IP", "")
            if "%" in value:
                raise ValueError
            client = ip_address(value)
        except ValueError:
            return Response("HTTPS through the configured ingress is required.\n", status=403,
                            content_type="text/plain", headers={"Cache-Control": "no-store"})(environ, start_response)
        environ["REMOTE_ADDR"] = str(client)
        environ["wsgi.url_scheme"] = "https"
        return serve(environ, start_response)

    app.wsgi_app = from_ingress
    return app
