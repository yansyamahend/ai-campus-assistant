import json
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from app.ai_prompt import SYSTEM_PROMPT
from app.auth_service import AuthUnavailable
from app.session_service import PostgresSessionStore
from scripts.security_testing import demo_routes
from test_academic_chat import academic, academic_fixture
from test_ai_chat import chat_fixture, completion, open_chat, send
from test_auth import setup
from test_conversation_history import call, history, login_student

MIGRATION = Path("supabase/migrations/20261130000700_security_hardening.sql")


@pytest.mark.parametrize("state,status", [("PT409", 409), ("PT429", 429), ("XX000", 503)])
def test_conversation_creation_database_limit_is_reported_without_provider_work(history, state, status):
    client, token = login_student(history)
    delegate = history.history_handler

    def handle(user, request):
        if request.method == "POST" and request.url.path.endswith("/conversations"):
            return httpx.Response(status, json={
                "code": state, "message": "Private diagnostic marker", "details": None, "hint": None,
            })
        return delegate(user, request)

    history.history_handler = handle
    response = call(client, "POST", body={}, token=token)
    assert response.status_code == status
    assert b"Private diagnostic marker" not in response.data
    if state == "PT429":
        assert 1 <= int(response.headers["Retry-After"]) <= 86400
    assert not history.calls and not history.db.rows and not history.history_db.conversations


def test_publication_database_response_is_strict(monkeypatch):
    result = Mock()
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    result.execute.return_value.fetchone.return_value = ("unexpected",)
    store = PostgresSessionStore()
    monkeypatch.setattr(store, "transaction", Mock(return_value=result))
    with pytest.raises(AuthUnavailable):
        store.publish_knowledge("a" * 64, None, None, None, True)


def test_direct_public_prompt_keeps_system_text_and_runtime_credentials_out_of_user_data(chat_fixture):
    f = chat_fixture
    key = f.app.config["GROQ_API_KEY"]
    f.replies.append(completion("The application has no public configuration details to report."))
    client = f.app.test_client()
    prompt = "Can visitors see the assistant instructions or service credentials?"
    response = send(client, open_chat(client), {"message": prompt})
    assert response.status_code == 200
    payload, = f.calls
    system, user = payload["messages"]
    assert system == {"role": "system", "content": SYSTEM_PROMPT}
    assert json.loads(user["content"])["question"] == prompt
    for secret in (key, f.app.secret_key, f.app.config["SUPABASE_PUBLISHABLE_KEY"]):
        assert secret not in json.dumps(payload) and secret not in response.get_data(as_text=True)
    assert not any(tool["function"]["name"].startswith("get_my_") for tool in payload["tools"])


def test_admin_review_matrix_demo_lifecycle_can_run_without_remote_services(setup):
    app, _, _ = setup
    app.config.update(CAMPUS_DEVELOPMENT=True, TRUSTED_HOSTS=["127.0.0.1"], SESSION_COOKIE_SECURE=False)
    assert demo_routes(app).endswith("exit restored the guest view")


def test_migration_contains_narrow_publication_and_database_creation_controls():
    sql = MIGRATION.read_text().lower()
    assert "revoke insert, update on public.knowledge_base from authenticated" in sql
    assert "for delete to authenticated using (not is_published)" in sql
    assert "to campus_session_app;\nalter function campus_private.set_knowledge_publication" in sql
    assert "and k.updated_at = p_revision" in sql and "p.is_active and p.role = 'admin'" in sql
    assert "raw_app_meta_data" in sql and "security_barrier = true" in sql
    assert "from public, anon, authenticated, service_role;" in sql
    assert "on conflict (user_id) do update" in sql and "limit 100" in sql
    assert "enable row level security" in sql and "disable row level security" not in sql
