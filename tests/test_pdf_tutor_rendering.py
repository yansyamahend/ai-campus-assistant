from pathlib import Path
import subprocess

import pytest

from test_ai_rendering import NODE


SCRIPT = Path(__file__).resolve().parents[1] / "app" / "static" / "tutor.js"


@pytest.mark.skipif(not NODE, reason="Node is needed for the tutor DOM tests")
def test_quiz_scoring_safe_rendering_and_discard():
    harness = r"""
      const assert = require("node:assert/strict");
      const fs = require("node:fs");
      const vm = require("node:vm");
      const elements = new Map();
      const events = {};
      const attack = '<img src=x onerror="window.bad()"> javascript:fixture';
      function node(tag) {
        return {
          tag, children: [], listeners: {},
          append(...children) { this.children.push(...children); },
          replaceChildren() { this.children = []; },
          addEventListener(name, fn) { this.listeners[name] = fn; },
          setAttribute() {},
          focus() {},
          set innerHTML(_) { throw new Error("unexpected HTML parsing"); },
          insertAdjacentHTML() { throw new Error("unexpected HTML parsing"); },
        };
      }
      function get(id) {
        if (!elements.has(id)) elements.set(id, node(id));
        return elements.get(id);
      }
      function descendants(node) {
        return [node, ...node.children.flatMap(descendants)];
      }
      const upload = get("tutor-form");
      upload.action = "/api/tutor";
      upload.dataset = {csrf: "fixture"};
      upload.elements = {consent: {checked: true}};
      upload.reset = () => { upload.elements.consent.checked = false; };
      get("tutor-pdf").files = [{size: 501}];
      get("tutor-task").value = "quiz";
      const questions = [0, 1, 2, 3, 0].map((correct, i) => ({
        question: i === 0 ? attack : "Question " + i,
        choices: ["A", "B", "C", "D"],
        correct_index: correct,
        explanation: attack,
        reference: {page: 2, quote: attack},
      }));
      const result = get("tutor-result");
      const answers = ["0", "1", "3", "3", null];
      let respond;
      let request;
      let reloads = 0;
      function setupResponse() {
        respond = () => ({
          ok: true,
          json: async () => ({
            questions, language: "id",
            coverage: {page_count: 4, pages_sent: [2], limited: true},
          }),
        });
      }
      setupResponse();
      const context = {
        AbortController,
        FormData: class { get(name) { return answers[Number(name.split("-").at(-1))]; } },
        fetch: async (url, options) => { request = {url, options}; return respond(); },
        document: {getElementById: get, createElement: node},
        window: {
          addEventListener(name, fn) { events[name] = fn; },
          location: {reload() { reloads += 1; }},
        }
      };
      vm.createContext(context);
      vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
      const click = {preventDefault() {}};
      (async () => {
        await upload.listeners.submit(click);
        assert.equal(request.url, "/api/tutor");
        assert.equal(request.options.headers["X-CSRF-Token"], "fixture");
        assert.equal(upload.elements.consent.checked, false);
        assert.equal(result.lang, "id");
        const all = descendants(result);
        assert.equal(all.filter(element => element.tag === "fieldset").length, 5);
        assert.equal(all.filter(element => element.tag === "input" && element.type === "radio").length, 20);
        assert.equal(all.filter(element => ["img", "a", "iframe"].includes(element.tag)).length, 0);
        assert(all.some(element => element.tag === "legend" && element.textContent.includes(attack)));
        assert(all.some(element => element.textContent === attack));
        assert(all.some(element => element.textContent?.includes("Halaman 2")));
        const quiz = all.find(element => element.tag === "form");
        quiz.listeners.submit(click);
        assert(all.some(element => element.textContent === "Skor · 3 / 5"));
        assert(all.filter(element => element.tag === "fieldset").every(element => element.disabled));
        assert(all.filter(element => element.tag === "div").every(element => !element.hidden));
        const derivation = "2 + a = 4a − 1\na = 1";
        const formula = "f(x) = ax² − 1, for x ≥ 2";
        respond = () => ({
          ok: true,
          json: async () => ({
            language: "en",
            coverage: {page_count: 4, pages_sent: [2], limited: false},
            formula_sources: [{page: 2, quote: formula}],
            sections: [{text: derivation, reference: {page: 2, quote: formula}}],
          }),
        });
        await upload.listeners.submit(click);
        const displayed = result.children.map(element => element.textContent);
        assert(displayed.indexOf("Formula in the source") < displayed.indexOf(derivation));
        assert(displayed.some(text => text.includes(formula)));
        respond = () => ({
          ok: true,
          json: async () => ({
            language: "en",
            coverage: {page_count: 4, pages_sent: [], limited: true},
            abstention: "formula_uncertain",
            sections: [],
          }),
        });
        await upload.listeners.submit(click);
        assert(result.children.some(element => element.textContent.includes("did not establish the formula")));
        let finish;
        respond = () => new Promise(resolve => { finish = resolve; });
        const submitting = upload.listeners.submit(click);
        events["campus:signout"]();
        assert.equal(reloads, 1);
        assert.equal(request.options.signal.aborted, true);
        setupResponse();
        finish(respond());
        await submitting;
        assert.equal(result.children.length, 0);
        assert.equal(result.hidden, true);
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """
    result = subprocess.run([NODE, "-e", harness, str(SCRIPT)], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
