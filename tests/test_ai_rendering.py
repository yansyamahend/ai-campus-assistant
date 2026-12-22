from pathlib import Path
import shutil
import subprocess

import pytest


NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[1] / "app" / "static" / "chat.js"


@pytest.mark.skipif(not NODE, reason="Node is needed to exercise the browser rendering function")
def test_model_text_and_sources_are_rendered_without_html_injection():
    harness = r"""
      const assert = require("node:assert/strict");
      const {readFileSync} = require("node:fs");
      const vm = require("node:vm");
      function node(tag) {
        return {
          tag, children: [],
          append(...children) { this.children.push(...children); },
          addEventListener() {},
          setAttribute() {},
          set innerHTML(_value) { throw new Error("unexpected HTML parsing"); },
          insertAdjacentHTML() { throw new Error("unexpected HTML parsing"); },
        };
      }
      const messages = node("div");
      const sandbox = {
        URL,
        window: {addEventListener() {}},
        document: {
          createElement: node,
          querySelector: (selector) => selector === "#chat-messages" ? messages : node("div"),
        },
      };
      vm.createContext(sandbox);
      vm.runInContext(readFileSync(process.argv[1], "utf8"), sandbox);
      const attack = '<img src=x onerror="alert(1)">';
      sandbox.appendMessage("Campus AI", attack, [
        {reference: 1, source_name: attack, title: "Fixture", source_url: "javascript:alert(1)"},
        {reference: 2, source_name: "Fixture", title: "Reference", source_url: "https://example.org/source",
         updated_at: "2026-01-01T00:00:00+00:00"},
      ]);
      const article = messages.children[0];
      assert.equal(article.children[1].textContent, attack);
      const [unsafe, safe] = Array.from(article.children[2].children, (item) => item.children[0]);
      assert.equal(unsafe.tag, "span");
      assert.equal(unsafe.href, undefined);
      assert.ok(unsafe.textContent.includes(attack));
      assert.equal(safe.href, "https://example.org/source");
      assert.ok(safe.textContent.includes("2026-01-01"));
      const fenced = "Example\n```html\n  " + attack + "\n```\nAfter";
      const formatted = sandbox.messageBody(fenced, true);
      assert.deepEqual(Array.from(formatted.children, item => item.tag), ["p", "pre", "p"]);
      assert.equal(formatted.children[1].children[0].textContent, "  " + attack);
      assert.equal(formatted.children[2].textContent, "After");
      const list = sandbox.messageBody("## Materials\n- " + attack, true);
      assert.equal(list.children[0].tag, "h3");
      assert.equal(list.children[1].children[0].textContent, attack);
      assert.equal(sandbox.messageBody(fenced, false).textContent, fenced);
      assert.equal(sandbox.messageBody("```python\npass", true).textContent, "```python\npass");
    """
    subprocess.run([NODE, "-e", harness, str(SCRIPT)], check=True, capture_output=True, text=True)


@pytest.mark.skipif(not NODE, reason="Node is needed to exercise academic chat rendering")
def test_academic_quick_action_renders_literal_cells_and_preserves_public_context():
    harness = r"""
      const assert = require("node:assert/strict");
      const {readFileSync} = require("node:fs");
      const vm = require("node:vm");
      function node(tag, props = {}) {
        return {
          tag, children: [], attrs: {},
          append(...children) { this.children.push(...children); },
          addEventListener() {},
          setAttribute(name, value) { this.attrs[name] = value; },
          set innerHTML(_value) { throw new Error("unexpected HTML parsing"); },
          insertAdjacentHTML() { throw new Error("unexpected HTML parsing"); },
          ...props,
        };
      }
      const attack = '<img src=x onerror="alert(1)">';
      const privateResult = {
        language: "en", title: "My grades", source: "Simulated academic records",
        columns: ["Assessment", "Score"], rows: [[attack, 92]], message: "",
      };
      const messages = node("div");
      const elements = {
        "#chat-messages": messages, "#chat-input": node("textarea", {value: ""}),
        "#chat-campus": node("input", {value: ""}),
        "#chat-form": node("form", {action: "/api/chat", elements: {csrf_token: {value: "fixture"}}}),
      };
      const requests = [];
      const replies = [
        {answer: "First public reply.", context: "public-context", references: []},
        {academic: privateResult},
        {answer: "Second public reply.", context: "updated-context", references: []},
      ];
      const sandbox = {
        URL, AbortController,
        window: {addEventListener() {}},
        document: {
          createElement: node,
          querySelector: (selector) => elements[selector] || node("div"),
        },
        fetch: async (url, options) => {
          assert.equal(url, "/api/chat");
          assert.equal(options.headers["X-CSRF-Token"], "fixture");
          requests.push(JSON.parse(options.body));
          return {ok: true, json: async () => replies.shift()};
        },
      };
      vm.createContext(sandbox);
      vm.runInContext(readFileSync(process.argv[1], "utf8"), sandbox);
      (async () => {
        await sandbox.submitChat("First public question.");
        await sandbox.submitChat("My grades", "get_my_grades");
        await sandbox.submitChat("Second public question.");
        assert.deepEqual(requests[1], {academic: {tool: "get_my_grades", arguments: {}}});
        assert.equal(requests[2].context, "public-context");
        assert.ok(!JSON.stringify(requests).includes(attack));

        const article = messages.children[3];
        assert.equal(article.children[0].textContent, "My grades");
        assert.equal(article.children[1].textContent, "Simulated academic records");
        const region = article.children[2];
        assert.equal(region.tabIndex, 0);
        const table = region.children[0];
        assert.equal(table.attrs["aria-label"], "My grades");
        const header = table.children[0].children[0].children[0];
        assert.equal(header.tag, "th");
        assert.equal(header.scope, "col");
        const [assessment, score] = table.children[1].children[0].children;
        assert.equal(assessment.tag, "td");
        assert.equal(assessment.textContent, attack);
        assert.equal(assessment.children.length, 0);
        assert.equal(score.textContent, 92);
      })().catch((error) => { console.error(error); process.exitCode = 1; });
    """
    subprocess.run([NODE, "-e", harness, str(SCRIPT)], check=True, capture_output=True, text=True)


@pytest.mark.skipif(not NODE, reason="Node is needed to exercise the conversation sidebar")
def test_history_renders_literal_titles_and_ignores_stale_switch_and_signout_responses():
    harness = r"""
      const assert = require("node:assert/strict");
      const {readFileSync} = require("node:fs");
      const vm = require("node:vm");
      function node(tag) {
        return {
          tag, children: [], attrs: {}, events: {}, dataset: {}, value: "", textContent: "",
          append(...children) { this.children.push(...children); },
          prepend(fragment) { this.children.unshift(...fragment.children); },
          replaceChildren() { this.children = []; },
          addEventListener(type, handler) { this.events[type] = handler; },
          setAttribute(name, value) { this.attrs[name] = value; },
          focus() { this.focused = true; },
          remove() {},
          set innerHTML(_value) { throw new Error("unexpected HTML parsing"); },
          insertAdjacentHTML() { throw new Error("unexpected HTML parsing"); },
        };
      }
      const elements = new Map();
      const querySelector = (selector) => {
        if (!elements.has(selector)) elements.set(selector, node("div"));
        return elements.get(selector);
      };
      const form = querySelector("#chat-form");
      form.action = "/api/chat";
      form.dataset.historyUrl = "/api/conversations";
      form.elements = {csrf_token: {value: "fixture"}};
      const attack = '<img src=x onerror="alert(1)">';
      const a = {id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", title: "First conversation"};
      const b = {id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", title: attack};
      let resolveA, resolveSend;
      const pendingA = new Promise((resolve) => { resolveA = resolve; });
      const pendingSend = new Promise((resolve) => { resolveSend = resolve; });
      const response = (data) => ({ok: true, status: 200, json: async () => data});
      const historyRequests = [];
      let sendCount = 0;
      const events = {};
      const browserHistory = {state: {campusConversation: a.id}, replaceState(state) { this.state = state; }};
      const sandbox = {
        URL, AbortController, crypto: {randomUUID: () => "one-idempotency-key"},
        window: {history: browserHistory, addEventListener: (event, action) => { events[event] = action; }},
        document: {querySelector, createElement: node, createDocumentFragment: () => node("fragment")},
        async fetch(url, options) {
          historyRequests.push({url, options});
          if (url === "/api/conversations?offset=0") return response({conversations: [a, b], next_offset: null});
          if (url === "/api/conversations/" + a.id + "?offset=0") return pendingA;
          if (url === "/api/conversations/" + b.id + "?offset=0") return response({
            conversation: b, next_offset: null,
            messages: Array.from({length: 10}, (_, i) => ({
              id: "b-message-" + i, role: i % 2 ? "assistant" : "user", content: i === 0 ? attack : String(i),
              kind: i >= 8 || i === 7 ? "reminder" : i === 5 ? "academic" : "public", references: [],
              presentation: i === 7 ? "private_summary" : i === 5 ? "academic_summary" : undefined,
            })),
          });
          if (url === "/api/conversations/" + b.id + "/messages") {
            const payload = JSON.parse(options.body);
            assert.deepEqual(payload, {message: "Fixture", request_id: "one-idempotency-key"});
            sendCount += 1;
            if (sendCount === 1) throw Error("synthetic timeout");
            return pendingSend;
          }
          throw Error("Unexpected endpoint");
        },
      };
      const yieldBrowser = () => new Promise((resolve) => setImmediate(resolve));
      vm.createContext(sandbox);
      vm.runInContext(readFileSync(process.argv[1], "utf8"), sandbox);
      (async () => {
        await yieldBrowser();
        const firstRequest = historyRequests.find((entry) => entry.url.includes(a.id + "?"));
        assert(firstRequest, "restore the conversation stored in browser history state");
        const list = querySelector("#history-list");
        assert.equal(list.children[1].children[0].textContent, attack);
        list.children[1].children[0].events.click();
        await yieldBrowser();
        assert.equal(firstRequest.options.signal.aborted, true);
        assert.equal(list.children[1].children[0].attrs["aria-current"], "true");
        resolveA(response({
          conversation: a, next_offset: null,
          messages: [{id: "a-message", role: "assistant", content: "Stale conversation A", references: []}],
        }));
        await yieldBrowser();
        assert.equal(querySelector("#conversation-title").textContent, attack);
        const transcript = querySelector("#chat-messages");
        assert.equal(transcript.children.length, 10);
        assert.equal(transcript.children[0].children[1].textContent, attack);
        assert.equal(transcript.children[5].children[0].textContent, "Academic lookup summary");
        assert.equal(transcript.children[7].children[0].textContent, "Private reply summary");
        assert.equal(transcript.children[9].children[0].textContent, "Reminder history");
        assert.deepEqual(transcript.children[9].children.map((node) => node.tag), ["h2", "p"]);
        assert.equal(browserHistory.state.campusConversation, b.id);
        const toggle = querySelector("#history-toggle");
        toggle.offsetWidth = 44;
        toggle.events.click();
        assert.equal(toggle.attrs["aria-expanded"], "true");
        querySelector("#chat-sidebar").events.keydown({key: "Escape"});
        assert.equal(toggle.attrs["aria-expanded"], "false");
        assert.equal(toggle.focused, true);
        querySelector("#rename-chat").events.click();
        querySelector("#cancel-rename").events.click();
        assert.equal(querySelector("#rename-form").hidden, true);
        assert.equal(querySelector("#rename-chat").focused, true);

        await sandbox.submitChat("Fixture");
        assert.equal(querySelector("#chat-input").value, "Fixture");
        const sending = sandbox.submitChat("Fixture");
        await yieldBrowser();
        events["campus:signout"]();
        resolveSend(response({answer: "Stale private reply", references: []}));
        await sending;
        assert.equal(sendCount, 2);
        assert.equal(transcript.children.length, 0);
        assert.equal(list.children.length, 0);
        assert.equal(browserHistory.state.campusConversation, null);
        assert.equal(querySelector("#send-chat").disabled, true);
      })().catch((error) => { console.error(error); process.exitCode = 1; });
    """
    subprocess.run([NODE, "-e", harness, str(SCRIPT)], check=True, capture_output=True, text=True)


@pytest.mark.skipif(not NODE, reason="Node is needed to exercise browser consent")
@pytest.mark.parametrize("accept", [False, True])
def test_inline_interpretation_setting_never_grants_consent_via_chat(accept):
    harness = r"""
      const assert = require("node:assert/strict");
      const {readFileSync} = require("node:fs");
      const vm = require("node:vm");
      function node(tag, props = {}) {
        return {tag, children: [], hidden: true, value: "", ...props,
          append(...children) { this.children.push(...children); },
          addEventListener(kind, listener) { this[kind] = listener; }, setAttribute() {}};
      }
      const requests = [];
      const notice = node("p");
      const useAI = node("button", {dataset: {intentChoice: "true"}});
      const local = node("button", {dataset: {intentChoice: "false"}});
      const settings = node("fieldset", {dataset: {url: "/consent"},
        querySelectorAll: () => [useAI, local], querySelector: () => notice});
      const elements = {
        "#chat-form": node("form", {action: "/api/chat", elements: {csrf_token: {value: "fixture"}}}),
        "#intent-settings[data-url]": settings,
        "#chat-messages": node("div"),
      };
      const sandbox = {
        URL, AbortController,
        window: {addEventListener() {}, confirm() { throw Error("unexpected popup"); }},
        document: {createElement: node, querySelector: selector => elements[selector] ??= node("div")},
        fetch: async (url, options) => {
          const payload = JSON.parse(options.body);
          requests.push([url, payload]);
          const data = url === "/consent" ? {enabled: payload.enabled}
            : {reminder: {title: "Reminders", rows: [], message: "Clarification"}};
          assert.equal(options.headers["X-CSRF-Token"], "fixture");
          return {ok: true, json: async () => data,
            headers: {get: name => name === "X-Chat-Reply-Language" && payload.message === "Reply in Indonesian." ? "id" : null}};
        },
      };
      vm.createContext(sandbox);
      vm.runInContext(readFileSync(process.argv[1], "utf8"), sandbox);
      (async () => {
        const accept = process.argv[2] === "True";
        await (accept ? useAI : local).click();
        await sandbox.submitChat("One private utterance");
        await sandbox.submitChat("Reply in Indonesian.");
        await sandbox.submitChat("Another private utterance");
        assert.deepEqual(requests[0], ["/consent", {enabled: accept}]);
        assert.deepEqual(requests.slice(1).map(([url, payload]) => [url, payload.intent_consent]),
          Array(3).fill(["/api/chat", accept ? undefined : false]));
        assert.deepEqual(requests.slice(1).map(([, payload]) => payload.reply_language), [undefined, undefined, "id"]);
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """
    run = subprocess.run([NODE, "-e", harness, str(SCRIPT), str(accept)], capture_output=True, text=True, timeout=5)
    assert run.returncode == 0, run.stderr
