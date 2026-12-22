import os
from urllib.parse import urlsplit


def supabase_url(value):
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("SUPABASE_URL must be an HTTPS origin")
    return value.rstrip("/")


def environment_config():
    mode = os.environ.get("CAMPUS_ENV", "production")
    if mode not in {"production", "development"}:
        raise ValueError("CAMPUS_ENV must be production or development")
    if os.environ.get("FLASK_DEBUG", "").lower() not in {"", "0", "false", "no"}:
        raise ValueError("Flask debug mode must be disabled")

    ttl = int(os.environ.get("SESSION_TTL_SECONDS") or "28800")
    if not 60 <= ttl <= 86400:
        raise ValueError("SESSION_TTL_SECONDS must be between 60 and 86400")

    development = mode == "development"
    hosts = ["localhost", "127.0.0.1", "[::1]"] if development else [
        host.strip() for host in os.environ.get("CAMPUS_TRUSTED_HOSTS", "").split(",") if host.strip()
    ]
    return {
        "DEBUG": False,
        "SECRET_KEY": os.environ.get("FLASK_SECRET_KEY"),
        "TRUSTED_HOSTS": hosts or None,
        "CAMPUS_AUTH_ALLOWED": bool(hosts),
        "CAMPUS_DEVELOPMENT": development,
        "CAMPUS_CHAT_ROUTING_DIAGNOSTICS": development and os.environ.get("CAMPUS_CHAT_ROUTING_DIAGNOSTICS") == "1",
        "SESSION_COOKIE_SECURE": not development,
        "SESSION_COOKIE_NAME": "campus_dev_session" if development else "__Host-campus_session",
        "CSRF_COOKIE_NAME": "campus_dev_csrf" if development else "__Host-campus_csrf",
        "SESSION_TTL_SECONDS": ttl,
        "SESSION_DATABASE_URL": os.environ.get("SESSION_DATABASE_URL"),
        "SESSION_DATABASE_SSLROOTCERT": os.environ.get("SESSION_DATABASE_SSLROOTCERT"),
        "SESSION_ENCRYPTION_KEY": os.environ.get("SESSION_ENCRYPTION_KEY"),
        "SUPABASE_URL": os.environ.get("SUPABASE_URL"),
        "SUPABASE_PUBLISHABLE_KEY": os.environ.get("SUPABASE_PUBLISHABLE_KEY"),
        "GROQ_API_KEY": os.environ.get("GROQ_API_KEY"),
        "GROQ_MODEL": (os.environ.get("GROQ_MODEL") or "").strip() or "openai/gpt-oss-20b",
        "AI_DATABASE_URL": os.environ.get("AI_DATABASE_URL"),
        "CHAT_DATABASE_URL": os.environ.get("CHAT_DATABASE_URL"),
        "AI_GUEST_COOKIE_NAME": "campus_dev_ai_guest" if development else "__Host-campus_ai_guest",
        "DEMO_COOKIE_NAME": "campus_dev_demo" if development else "__Host-campus_demo",
        "AI_GUEST_SESSION_DAILY_LIMIT": os.environ.get("AI_GUEST_SESSION_DAILY_LIMIT") or "10",
        "AI_GUEST_IP_DAILY_LIMIT": os.environ.get("AI_GUEST_IP_DAILY_LIMIT") or "30",
        "AI_ACCOUNT_DAILY_LIMIT": os.environ.get("AI_ACCOUNT_DAILY_LIMIT") or "30",
        "AI_GLOBAL_DAILY_LIMIT": os.environ.get("AI_GLOBAL_DAILY_LIMIT") or "100",
        "AI_PROVIDER_REQUESTS_DAILY_LIMIT": os.environ.get("AI_PROVIDER_REQUESTS_DAILY_LIMIT") or "120",
        "AI_PROVIDER_TOKENS_DAILY_LIMIT": os.environ.get("AI_PROVIDER_TOKENS_DAILY_LIMIT") or "500000",
        "MAX_CONTENT_LENGTH": 16 * 1024,
    }
