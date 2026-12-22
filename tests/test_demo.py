import json
import subprocess
from time import time

from itsdangerous import TimestampSigner
import pytest

from app.visitor_session import DEMO_TTL
from test_academic_chat import academic, academic_fixture
from test_ai_chat import article, chat_fixture, completion, open_chat, send
from test_ai_rendering import NODE, SCRIPT
from test_auth import HOST, csrf, session_cookie, setup, sign_in
from test_conversation_history import BASE, call, history


def transition(client, path, token, **fields):
    return client.post(path, base_url=HOST, data={"csrf_token": token, **fields})


def enter(client, *, peer="127.0.0.1"):
    options = {"base_url": HOST, "environ_overrides": {"REMOTE_ADDR": peer}}
    token = csrf(client.get("/", **options))
    response = client.post("/demo/start", data={"csrf_token": token}, **options)
    assert response.status_code == 303 and response.location == "/"
    page = client.get("/", **options)
    assert b'id="demo-label">Demo Mode' in page.data
    return csrf(page)


def cookie(fixture, client, config_name):
    return client.get_cookie(fixture.app.config[config_name], domain="campus.test")


def set_cookie(fixture, client, config_name, value):
    client.set_cookie(fixture.app.config[config_name], value, domain="campus.test")


def result(client, token, payload):
    response = send(client, token, payload)
    assert response.status_code == 200, response.json
    assert response.headers["Cache-Control"] == "no-store"
    assert set(response.json) == {"academic"}
    data = response.json["academic"]
    assert data["simulation"] is True
    assert data["source"] in {
        "Demo Mode · Simulated academic records", "Mode Demo · Data akademik simulasi",
    }
    assert all(len(row) == len(data["columns"]) for row in data["rows"])
    return data


def test_enter_and_exit_keep_guest_and_rotate_demo_binding(chat_fixture):
    f = chat_fixture
    client = f.app.test_client()
    guest_page = client.get("/", base_url=HOST)
    guest_token = csrf(guest_page)
    guest = cookie(f, client, "AI_GUEST_COOKIE_NAME").value
    assert b"Try Interactive Demo" in guest_page.data and b"Guest chat" in guest_page.data
    assert b"Demo Mode" not in guest_page.data and b"get_my_grades" not in guest_page.data

    response = transition(client, "/demo/start", guest_token)
    assert response.status_code == 303 and response.location == "/"
    assert response.headers["Cache-Control"] == "no-store"
    demo_header = next(header for header in response.headers.getlist("Set-Cookie")
                       if header.startswith("__Host-campus_demo="))
    assert all(flag in demo_header for flag in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/", "Max-Age=1800"))
    assert "Domain=" not in demo_header
    signed = cookie(f, client, "DEMO_COOKIE_NAME").value

    page = client.get("/", base_url=HOST)
    token = csrf(page)
    assert token != guest_token
    assert b"All academic data in this demo is fictional." in page.data
    assert b'datetime="2026-11-30T09:00:00+07:00"' in page.data
    assert b"Exit Demo" in page.data and page.data.count(b"data-academic-tool=") == 7
    assert b"Show my assignments due tomorrow." in page.data and b"Kapan UAS saya?" in page.data
    assert b"data-history-url" not in page.data and signed.encode() not in page.data
    assert cookie(f, client, "AI_GUEST_COOKIE_NAME").value == guest
    assert not session_cookie(client) and not f.sessions.rows
    assert send(client, guest_token, academic()).status_code == 400
    assert client.post("/api/chat", base_url=HOST, json=academic()).status_code == 400

    response = transition(client, "/demo/exit", token)
    assert response.status_code == 303 and response.location == "/"
    assert not cookie(f, client, "DEMO_COOKIE_NAME")
    page = client.get("/", base_url=HOST)
    assert b"Try Interactive Demo" in page.data and b"Demo Mode" not in page.data
    assert csrf(page) != token and cookie(f, client, "AI_GUEST_COOKIE_NAME").value == guest
    assert send(client, token, academic()).status_code == 400
    assert send(client, csrf(page), academic()).status_code == 401

    # Restoring only the demo cookie cannot reactivate it after the browser rotates CSRF.
    set_cookie(f, client, "DEMO_COOKIE_NAME", signed)
    assert send(client, csrf(page), academic()).status_code == 401
    assert not cookie(f, client, "DEMO_COOKIE_NAME")
    assert not f.db.rows and not f.calls and not f.reads


def test_server_rejects_expired_demo_with_unexpired_csrf(chat_fixture, monkeypatch):
    f = chat_fixture
    now = int(time())
    advance = 0
    monkeypatch.setattr(TimestampSigner, "get_timestamp",
                        lambda signer: now + (advance if signer.salt == b"campus-demo-v1" else 0))
    client = f.app.test_client()
    token = enter(client)
    advance = DEMO_TTL + 1
    response = send(client, token, academic())
    assert response.status_code == 401 and "expired" in response.json["error"]
    assert not cookie(f, client, "DEMO_COOKIE_NAME")
    assert b"Try Interactive Demo" in client.get("/", base_url=HOST).data
    assert not f.db.rows and not f.calls and not f.reads


@pytest.mark.parametrize("variant", ["tampered", "other-browser", "copied-csrf", "copied-guest"])
def test_demo_cookie_requires_its_signature_and_both_browser_bindings(chat_fixture, variant):
    f = chat_fixture
    original = f.app.test_client()
    original_csrf = enter(original)
    signed = cookie(f, original, "DEMO_COOKIE_NAME").value
    client = original if variant == "tampered" else f.app.test_client()
    token = open_chat(client)

    if variant == "tampered":
        signed += "x"
    if variant == "copied-csrf":
        set_cookie(f, client, "CSRF_COOKIE_NAME", original_csrf)
        token = original_csrf
    if variant == "copied-guest":
        set_cookie(f, client, "AI_GUEST_COOKIE_NAME", cookie(f, original, "AI_GUEST_COOKIE_NAME").value)
    set_cookie(f, client, "DEMO_COOKIE_NAME", signed)

    response = send(client, token, academic())
    assert response.status_code == 401
    assert "academic" not in response.json and not cookie(f, client, "DEMO_COOKIE_NAME")
    assert not f.db.rows and not f.calls and not f.reads


@pytest.mark.parametrize("path", ["/demo/start", "/demo/exit"])
def test_demo_transitions_are_post_only_and_require_csrf(chat_fixture, path):
    client = chat_fixture.app.test_client()
    token = enter(client) if path.endswith("exit") else open_chat(client)
    assert client.get(path, base_url=HOST).status_code == 405
    assert client.post(path, base_url=HOST).status_code == 400
    assert transition(client, path, token + "x").status_code == 400
    assert transition(client, path, token, user_id="student01").status_code == 400
    assert transition(client, path + "?mode=student", token).status_code == 400
    assert client.post(path, base_url=HOST, data={"csrf_token": [token, token]}).status_code == 400
    assert client.post(path, base_url=HOST, json={"mode": "demo"},
                       headers={"X-CSRF-Token": token}).status_code == 400
    assert bool(cookie(chat_fixture, client, "DEMO_COOKIE_NAME")) == path.endswith("exit")


@pytest.mark.parametrize("tool,check", [
    ("get_my_profile", "FICTION-001"),
    ("get_my_grades", "Prototype portfolio"),
    ("get_my_gpa", "3.78"),
    ("get_my_assignments", "Storyboarding exercise"),
    ("get_my_achievements", "Fictional Design Workshop"),
    ("get_my_schedule", "R-204 · Meridian Studio"),
    ("get_my_exams", "midterm"),
])
def test_all_seven_demo_academic_actions_work_with_external_services_disabled(chat_fixture, monkeypatch, tool, check):
    f = chat_fixture
    f.app.config.update(GROQ_API_KEY=None, SUPABASE_URL=None, SUPABASE_PUBLISHABLE_KEY=None)

    def unexpected(*args, **kwargs):
        pytest.fail("Demo academics attempted to use the Auth or Data API client")

    monkeypatch.setattr(type(f.auth), "client", property(unexpected))
    monkeypatch.setattr(f.auth, "sign_in", unexpected)
    monkeypatch.setattr(f.auth, "profile", unexpected)
    client = f.app.test_client()
    token = enter(client)
    data = result(client, token, academic(tool))
    assert any(check in row for row in data["rows"])
    assert len(f.db.rows) == 1 and f.db.rows[0][1][0] == "guest"
    assert f.db.counters[("global", "global")] == 1
    assert not f.calls and not f.reads and not f.sessions.rows


@pytest.mark.parametrize("filters,expected", [
    ({}, [["3.78", 9, 2]]),
    ({"scope": "semester"}, [[2026, 2, "3.67", 6, 2]]),
    ({"year": 2026, "term": 1}, [[2026, 1, "4.00", 3, 0]]),
    ({"year": 2026, "term": 3}, []),
])
def test_demo_gpa_weights_final_points_by_course_credits(chat_fixture, filters, expected):
    client = chat_fixture.app.test_client()
    data = result(client, enter(client), academic("get_my_gpa", **filters))
    assert data["rows"] == expected


def test_demo_tak_reports_recorded_points_and_unavailable_verification(chat_fixture):
    client = chat_fixture.app.test_client()
    data = result(client, enter(client), {"message": "Tampilkan prestasi saya."})
    assert data["language"] == "id"
    assert [row[-2:] for row in data["rows"]] == [["Tidak tersedia", 8], ["Tidak tersedia", 4]]
    assert "12 poin" in data["message"] and "Total TAK terverifikasi tidak tersedia" in data["message"]


@pytest.mark.parametrize("tool,period,column,expected", [
    ("get_my_assignments", "today", 2, ("11-30 08:00", "11-30 16:00")),
    ("get_my_assignments", "tomorrow", 2, ("12-01 17:00",)),
    ("get_my_assignments", "upcoming", 2, ("11-30 16:00", "12-01 17:00", "12-02 15:00")),
    ("get_my_assignments", "this_week", 2, ("11-30 08:00", "11-30 16:00", "12-01 17:00", "12-02 15:00")),
    ("get_my_schedule", "today", 2, ("11-30 07:00", "11-30 10:00")),
    ("get_my_schedule", "tomorrow", 2, ("12-01 09:00",)),
    ("get_my_schedule", "upcoming", 2, ("11-30 10:00", "12-01 09:00", "12-03 13:00")),
    ("get_my_exams", "today", 2, ("11-30 13:00",)),
    ("get_my_exams", "tomorrow", 2, ("12-01 13:00",)),
    ("get_my_exams", "upcoming", 2, ("11-30 13:00", "12-01 13:00", "12-16 13:00")),
])
def test_demo_date_windows_use_the_fixed_wib_clock(chat_fixture, tool, period, column, expected):
    client = chat_fixture.app.test_client()
    data = result(client, enter(client), academic(tool, period=period))
    assert [row[column] for row in data["rows"]] == [f"2026-{value}+07:00" for value in expected]


@pytest.mark.parametrize("payload,language,column,kinds", [
    ({"message": "When is my midterm?"}, "en", 5, ["midterm"]),
    ({"message": "Kapan UAS saya?"}, "id", 5, ["final", "final"]),
    (academic("get_my_exams", assessment_type="uTs"), "en", 5, ["midterm"]),
    (academic("get_my_exams", assessment_type="UAS", period="today"), "en", 5, []),
    ({"message": "Berapa nilai UTS saya?"}, "id", 4, ["UTS", "UTS"]),
    (academic("get_my_grades", assessment_type="uas"), "en", 4, ["UAS", "UAS", "UAS"]),
])
def test_demo_exam_and_grade_filters(chat_fixture, payload, language, column, kinds):
    client = chat_fixture.app.test_client()
    data = result(client, enter(client), payload)
    assert data["language"] == language
    assert [row[column] for row in data["rows"]] == kinds


@pytest.mark.parametrize("prompt,title", [
    ("Show my assignments due tomorrow.", "My assignments (tomorrow)"),
    ("Hari ini masuk jam berapa?", "Jadwal kuliah saya (hari ini)"),
    ("Kapan UAS saya?", "Jadwal ujian saya (mendatang, UAS)"),
    ("Show my grades and my profile.", "Academic lookup"),
])
def test_demo_example_and_clarification_prompts_are_local(chat_fixture, prompt, title):
    f = chat_fixture
    client = f.app.test_client()
    data = result(client, enter(client), {"message": prompt})
    assert data["title"] == title
    assert not f.calls and not f.reads


@pytest.mark.parametrize("payload", [
    academic("get_my_profile", student_id="student01"), academic("get_my_grades", role="admin"),
    academic("get_my_assignments", reference_date="2099-04-03"),
    academic("get_my_achievements", tak_points=100), academic("get_my_gpa", year=2026),
    academic("set_my_grade", score=100), academic("get_my_exams", period="next_year"),
    {"academic": {"tool": "get_my_profile", "arguments": {}, "user_id": "student01"}},
    {"message": "My grades", "mode": "student"},
    {"message": "My grades", "demo": True, "dataset": {"grades": [100]}},
    {"message": "Hello", "role": "student", "context": ""},
])
def test_demo_rejects_client_identity_and_dataset_fields(chat_fixture, payload):
    f = chat_fixture
    client = f.app.test_client()
    response = send(client, enter(client), payload)
    assert response.status_code == 400 and "academic" not in response.json
    assert not f.db.rows and not f.calls and not f.reads


def test_demo_rejects_client_query_selectors(chat_fixture):
    f = chat_fixture
    client = f.app.test_client()
    response = client.post("/api/chat?student_id=student02", base_url=HOST, json=academic(),
                           headers={"X-CSRF-Token": enter(client)})
    assert response.status_code == 400
    assert not f.db.rows and not f.calls and not f.reads


def test_demo_public_provider_gets_only_public_turns_tools_and_reviewed_retrieval(chat_fixture):
    f = chat_fixture
    f.articles.extend([
        article("Reviewed library information", content="The library is next to Fixture Hall."),
        article("Fictional library draft", is_published=False),
        article("Fictional library fixture", is_synthetic=True),
    ])
    f.replies.extend([completion("Reviewed information [1]."), completion("A public follow-up.")])
    client = f.app.test_client()
    token = enter(client)
    first = send(client, token, {"message": "Where is the library?"})
    assert first.status_code == 200 and first.json["references"][0]["title"] == "Reviewed library information"
    receipt = first.json["context"]
    result(client, token, {"message": "Tampilkan prestasi saya.", "context": receipt})
    result(client, token, academic("get_my_profile"))
    result(client, token, academic("get_my_schedule"))
    reply = send(client, token, {"message": "What else should I know?", "context": receipt})
    assert reply.status_code == 200 and reply.json["context"]
    assert [message["role"] for message in f.calls[-1]["messages"]] == ["system", "user", "assistant", "user"]
    assert {tool["function"]["name"] for tool in f.calls[-1]["tools"]} == {
        "search_campus_info", "find_classroom", "get_courses",
    }
    provider_data = json.dumps(f.calls)
    for excluded in ("FICTION-001", "Fictional Meridian Campus", "Fictional Design Workshop",
                     "Tampilkan prestasi saya.", "R-204", "Fictional library draft", "Fictional library fixture"):
        assert excluded not in provider_data
    assert {table for table, _ in f.reads} == {"knowledge_base"}
    assert f.db.counters["provider"] == 2 and f.db.counters[("global", "global")] == 5


def test_receipts_are_isolated_across_guest_and_independent_demo_sessions(chat_fixture):
    f = chat_fixture
    one, two = f.app.test_client(), f.app.test_client()

    def follow(client, token, receipt):
        return send(client, token, {"message": "Continue.", "context": receipt})

    guest_receipt = send(one, open_chat(one)).json["context"]
    first_demo = enter(one)
    assert follow(one, first_demo, guest_receipt).status_code == 400
    demo_receipt = send(one, first_demo).json["context"]
    assert follow(one, first_demo, demo_receipt).status_code == 200

    other_demo = enter(two)
    assert follow(two, other_demo, demo_receipt).status_code == 400
    assert send(two, other_demo, {"message": "My GPA", "context": demo_receipt}).status_code == 400
    other_receipt = send(two, other_demo).json["context"]
    assert follow(one, first_demo, other_receipt).status_code == 400

    assert transition(one, "/demo/exit", first_demo).status_code == 303
    assert follow(one, open_chat(one), demo_receipt).status_code == 400
    assert follow(one, enter(one), demo_receipt).status_code == 400
    assert len(f.calls) == 4 and f.db.counters[("global", "global")] == 4


@pytest.mark.parametrize("role", ["student", "admin"])
def test_login_and_logout_remove_demo_without_altering_real_role(academic_fixture, role):
    f = academic_fixture
    client = f.app.test_client()
    demo_token = enter(client)
    signed_demo = cookie(f, client, "DEMO_COOKIE_NAME").value
    demo_receipt = send(client, demo_token).json["context"]

    email = "student01@campus.example" if role == "student" else "admin@campus.example"
    assert sign_in(client, email=email, password="").status_code == 401
    assert result(client, open_chat(client), academic("get_my_profile"))["rows"][1][1] == "FICTION-001"
    assert sign_in(client, email=email).location == f"/{role}"
    assert session_cookie(client) and not cookie(f, client, "DEMO_COOKIE_NAME")
    page = client.get("/", base_url=HOST)
    assert b"Try Interactive Demo" not in page.data and b"Demo Mode" not in page.data
    token = csrf(page)
    assert transition(client, "/demo/start", token).status_code == 403
    assert transition(client, "/demo/exit", token).status_code == 403
    assert send(client, demo_token, academic()).status_code == 400
    assert send(client, token, {"message": "Continue.", "context": demo_receipt}).status_code == 400

    account_receipt = send(client, token).json["context"]
    assert account_receipt
    response = send(client, token, academic("get_my_profile"))
    if role == "student":
        assert response.status_code == 200 and response.json["academic"]["rows"][1][1] == "DEMO-PRIVATE-NIM-A"
    else:
        assert response.status_code == 403

    # A stray demo token cannot select either an account or a demo chat path.
    set_cookie(f, client, "DEMO_COOKIE_NAME", signed_demo)
    assert send(client, token, academic()).status_code == 401
    assert session_cookie(client) and not cookie(f, client, "DEMO_COOKIE_NAME")
    token = open_chat(client)
    assert transition(client, "/logout", token).status_code == 303
    assert not session_cookie(client) and not cookie(f, client, "DEMO_COOKIE_NAME")
    assert send(client, open_chat(client), academic()).status_code == 401
    new_demo = enter(client)
    for old_receipt in (account_receipt, demo_receipt):
        assert send(client, new_demo, {"message": "Continue.", "context": old_receipt}).status_code == 400
    assert result(client, new_demo, academic("get_my_profile"))["rows"][1][1] == "FICTION-001"


def test_logout_also_clears_a_demo_visitor(chat_fixture):
    f = chat_fixture
    client = f.app.test_client()
    token = enter(client)
    assert transition(client, "/logout", token).status_code == 303
    assert not cookie(f, client, "DEMO_COOKIE_NAME")
    assert send(client, open_chat(client), academic()).status_code == 401
    assert not f.sessions.rows and not f.db.rows and not f.reads


def test_demo_never_gets_private_conversation_or_dashboard_access(history):
    f = history
    client = f.app.test_client()
    token = enter(client)
    identifier = "36000000-0000-4000-8000-000000000001"
    for method, path, body in [
        ("GET", BASE, None), ("POST", BASE, {}),
        ("GET", f"{BASE}/{identifier}", None), ("PATCH", f"{BASE}/{identifier}", {"title": "New"}),
        ("DELETE", f"{BASE}/{identifier}", None),
        ("POST", f"{BASE}/{identifier}/messages", {"message": "Hello", "request_id": identifier}),
    ]:
        assert call(client, method, path, body, token).status_code == 401

    for path in ("/admin", "/admin/grades", "/admin/grades/options/enrollment_id", "/student"):
        assert client.get(path, base_url=HOST).location == "/login"
    assert transition(client, "/admin/grades/new", token).location == "/login"
    assert not f.history_db.conversations and not f.history_db.messages
    assert not f.reads and not f.db.rows and not f.sessions.rows


def test_guest_and_demo_academics_share_the_persistent_guest_budget(chat_fixture):
    f = chat_fixture
    f.app.config["AI_GUEST_SESSION_DAILY_LIMIT"] = "2"
    client = f.app.test_client()
    assert send(client, open_chat(client)).status_code == 200
    token = enter(client)
    result(client, token, academic())
    assert transition(client, "/demo/exit", token).status_code == 303
    denied = send(client, open_chat(client))
    assert denied.status_code == 429 and denied.headers["Retry-After"] == "1234"
    assert send(client, enter(client), academic()).status_code == 429
    guest_charges = [args[:3] for statement, args in f.db.rows if "consume_ai_chat" in statement]
    assert len(guest_charges) == 4 and len(set(guest_charges)) == 1
    assert f.db.counters[("global", "global")] == 2 and f.db.counters["provider"] == 1


@pytest.mark.parametrize("bucket,fresh_peer", [
    ("AI_GUEST_IP_DAILY_LIMIT", "127.0.0.1"),
    ("AI_GLOBAL_DAILY_LIMIT", "127.0.0.2"),
])
def test_demo_uses_ip_and_global_limits_even_across_fresh_browsers(chat_fixture, bucket, fresh_peer):
    f = chat_fixture
    f.app.config[bucket] = "1"
    client = f.app.test_client()
    result(client, enter(client), academic())
    second = f.app.test_client()
    token = enter(second, peer=fresh_peer)
    denied = send(second, token, academic(), environ_overrides={"REMOTE_ADDR": fresh_peer},
                  headers={"X-Forwarded-For": "203.0.113.24"})
    assert denied.status_code == 429 and denied.headers["Retry-After"] == "1234"
    assert f.db.counters[("global", "global")] == 1 and not f.calls and not f.reads


def test_demo_fails_closed_if_persistent_quota_is_unavailable(chat_fixture):
    f = chat_fixture
    client = f.app.test_client()
    token = enter(client)
    f.db.down = True
    response = send(client, token, academic())
    assert response.status_code == 503 and "academic" not in response.json
    assert not f.calls and not f.reads


@pytest.mark.skipif(not NODE, reason="Node is needed to exercise the demo browser flow")
@pytest.mark.parametrize("end_event", ["submit", "other-tab", "pagehide"])
def test_demo_renders_text_and_discards_late_responses_and_local_state(end_event):
    harness = r"""
      const assert = require("node:assert/strict");
      const {readFileSync} = require("node:fs");
      const vm = require("node:vm");
      function node(tag) {
        return {
          tag, children: [], dataset: {}, events: {}, value: "",
          append(...children) { this.children.push(...children); },
          replaceChildren() { this.children = []; },
          scrollIntoView() { this.scrolled = true; },
          addEventListener(type, handler) { this.events[type] = handler; },
          setAttribute() {},
          set innerHTML(_value) { throw new Error("unexpected HTML parsing"); },
          insertAdjacentHTML() { throw new Error("unexpected HTML parsing"); },
        };
      }
      const attack = '<img src=x onerror="alert(1)">';
      const elements = new Map();
      const querySelector = (key) => {
        if (!elements.has(key)) elements.set(key, node(key));
        return elements.get(key);
      };
      Object.assign(querySelector("#chat-form"), {
        action: "/api/chat", dataset: {demo: "true"}, elements: {csrf_token: {value: "fixture"}},
      });
      const action = node("button");
      action.dataset.academicTool = "get_my_grades";
      action.textContent = "My grades";
      querySelector("#academic-actions").children.push(action);
      const prompt = node("button");
      prompt.textContent = "Show my assignments due tomorrow.";
      const requests = [];
      let channel, finish;
      const sandbox = {
        AbortController, URL,
        BroadcastChannel: class {
          constructor(name) { this.name = name; channel = this; }
          addEventListener(type, handler) { this[type] = handler; }
          postMessage(value) { this.sent = value; }
        },
        window: {
          events: {},
          addEventListener(type, handler) { this.events[type] = handler; },
        },
        document: {createElement: node, querySelector, querySelectorAll: () => [prompt]},
        fetch: (url, options) => {
          assert.equal(url, "/api/chat");
          requests.push(options);
          const body = JSON.parse(options.body);
          let reply;
          if (body.academic) {
            reply = {academic: {language: "en", title: "My grades", columns: [attack],
                     rows: [[attack]], source: "Demo Mode · Simulated academic records", message: attack}};
          } else if (body.message === prompt.textContent) {
            reply = {academic: {language: "en", title: "Assignments", columns: [], rows: [],
                      source: "Demo Mode · Simulated academic records", message: ""}};
          } else if (requests.length === 3) {
            reply = {answer: "A public answer", context: "demo-only-context", references: []};
          } else {
            return new Promise((resolve) => { finish = resolve; });
          }
          return Promise.resolve({ok: true, json: async () => reply});
        },
      };
      vm.createContext(sandbox);
      vm.runInContext(readFileSync(process.argv[1], "utf8"), sandbox);
      (async () => {
        assert.equal(channel.name, "campus-ai-demo");
        assert.equal(prompt.disabled, false);
        await action.events.click();
        const messages = querySelector("#chat-messages");
        assert.equal(messages.scrolled, true);
        const article = messages.children[1];
        assert.equal(article.children[1].textContent, "Demo Mode · Simulated academic records");
        const [head, body] = article.children[2].children[0].children;
        assert.equal(head.children[0].children[0].textContent, attack);
        assert.equal(body.children[0].children[0].textContent, attack);
        assert.equal(article.children[3].textContent, attack);
        await prompt.events.click();
        assert.equal(JSON.parse(requests[1].body).message, prompt.textContent);
        await sandbox.submitChat("A public question");
        const late = sandbox.submitChat("A follow-up");
        assert.equal(JSON.parse(requests[3].body).context, "demo-only-context");

        const endEvent = process.argv[2];
        if (endEvent === "submit") {
          querySelector("#exit-demo").events.submit();
          assert.equal(channel.sent, "demo-exit");
        } else if (endEvent === "other-tab") {
          channel.message({data: "demo-exit"});
        } else {
          sandbox.window.events.pagehide();
        }
        assert.equal(requests[3].signal.aborted, true);
        assert.equal(messages.children.length, 0);
        assert.equal(vm.runInContext("context", sandbox), "");
        if (endEvent !== "pagehide") assert.equal(querySelector("#send-chat").disabled, true);
        finish({ok: true, json: async () => ({answer: "Late answer", references: [], context: "late"})});
        await late;
        assert.equal(messages.children.length, 0);
        assert.equal(vm.runInContext("context", sandbox), "");
      })().catch((error) => { console.error(error); process.exitCode = 1; });
    """
    subprocess.run([NODE, "-e", harness, str(SCRIPT), end_event], check=True, capture_output=True, text=True)
