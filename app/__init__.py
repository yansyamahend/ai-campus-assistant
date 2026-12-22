from flask import Flask
from flask.sessions import SessionInterface

from .admin_routes import admin
from .auth_routes import auth
from .auth_service import SupabaseAuth, close_supabase_transport
from .authorization import protect_unsafe_requests
from .chat_routes import chat
from .config import environment_config
from .conversation_routes import history
from .intent_diagnostics import configure_development_logging
from .reminder_routes import reminders
from .routes import main
from .session_service import PostgresSessionStore, Sessions
from .tutor_routes import limit_tutor_request, tutor


class ServerSideOnly(SessionInterface):
    def open_session(self, app, request):
        # Flask's built-in cookie session is intentionally unavailable.
        return None


def create_app(test_config=None, *, session_store=None, auth_service=None):
    app = Flask(__name__)
    app.config.update(environment_config())
    if test_config:
        app.config.update(test_config)
    configure_development_logging(app)
    app.session_interface = ServerSideOnly()
    app.extensions["campus_sessions"] = Sessions(
        session_store if session_store is not None else PostgresSessionStore(),
        auth_service if auth_service is not None else SupabaseAuth(),
    )
    app.register_blueprint(main)
    app.register_blueprint(auth)
    app.register_blueprint(admin)
    app.register_blueprint(chat)
    app.register_blueprint(history)
    app.register_blueprint(reminders)
    app.register_blueprint(tutor)
    app.before_request(limit_tutor_request)
    app.before_request(protect_unsafe_requests)
    app.teardown_appcontext(close_supabase_transport)

    @app.after_request
    def security_headers(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; "
            "img-src 'self'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if app.config["SESSION_COOKIE_SECURE"] and app.config["CAMPUS_AUTH_ALLOWED"]:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if response.mimetype != "text/css":
            response.headers["Cache-Control"] = "no-store"
        return response

    return app
