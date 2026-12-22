"use strict";

(() => {
  const form = document.getElementById("tutor-form");
  if (!form) return;
  const controls = document.getElementById("tutor-controls");
  const task = document.getElementById("tutor-task");
  const question = document.getElementById("tutor-question");
  const size = document.getElementById("tutor-size");
  const file = document.getElementById("tutor-pdf");
  const status = document.getElementById("tutor-status");
  const error = document.getElementById("tutor-error");
  const result = document.getElementById("tutor-result");
  let pending = null;

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function syncFields() {
    document.getElementById("tutor-question-field").hidden = question.disabled = task.value !== "ask";
    question.required = !question.disabled;
    document.getElementById("tutor-size-field").hidden = size.disabled = task.value !== "quiz";
  }

  function reference(source, id) {
    return node("p", `${id ? "Halaman" : "Page"} ${source.page} · “${source.quote}”`, "tutor-reference");
  }

  function scoreQuiz(items, answers) {
    return items.reduce((score, item, index) => score + Number(answers[index] === item.correct_index), 0);
  }

  function renderQuiz(items, id) {
    const quiz = node("form");
    quiz.autocomplete = "off";
    const groups = [];
    const feedback = [];
    items.forEach((item, index) => {
      const group = node("fieldset", undefined, "tutor-quiz-item");
      groups.push(group);
      group.append(node("legend", `${index + 1}. ${item.question}`));
      item.choices.forEach((text, choice) => {
        const label = node("label", undefined, "tutor-choice");
        const input = node("input");
        input.type = "radio";
        input.name = `question-${index}`;
        input.value = String(choice);
        input.required = true;
        label.append(input, node("span", text));
        group.append(label);
      });
      const details = node("div");
      details.hidden = true;
      details.append(
        node("p", `${id ? "Jawaban benar" : "Correct answer"} · ${item.choices[item.correct_index]}`),
        node("p", item.explanation, "tutor-text"), reference(item.reference, id)
      );
      feedback.push(details);
      group.append(details);
      quiz.append(group);
    });
    const button = node("button", id ? "Periksa jawaban" : "Check answers", "btn");
    button.type = "submit";
    const score = node("p");
    score.setAttribute("role", "status");
    quiz.append(button, score);
    quiz.addEventListener("submit", (event) => {
      event.preventDefault();
      const data = new FormData(quiz);
      const answers = items.map((_, index) => {
        const value = data.get(`question-${index}`);
        return value === null ? null : Number(value);
      });
      score.textContent = `${id ? "Skor" : "Score"} · ${scoreQuiz(items, answers)} / ${items.length}`;
      feedback.forEach((details) => { details.hidden = false; });
      groups.forEach((group) => { group.disabled = true; });
      button.disabled = true;
    });
    result.append(quiz);
  }

  function clearResult() {
    result.replaceChildren();
    result.hidden = true;
    error.hidden = true;
  }

  function render(data) {
    const id = data.language === "id";
    result.lang = data.language;
    const heading = node("h2", data.questions
      ? (id ? "Kuis latihan" : "Practice quiz")
      : (id ? "Hasil tutor" : "Tutor response"));
    heading.tabIndex = -1;
    result.append(heading);
    if (data.coverage.limited && data.coverage.pages_sent.length) {
      const pages = data.coverage.pages_sent.join(", ");
      result.append(node("p", id
        ? `Tutor menggunakan cuplikan. Halaman yang dikirim dari ${data.coverage.page_count} halaman · ${pages}`
        : `The tutor used excerpts. Pages sent out of ${data.coverage.page_count} · ${pages}`));
    }
    if (data.coverage.concepts_only) {
      result.append(node("p", id
        ? "Hanya teks konsep yang dapat dibaca digunakan. Rumus, perhitungan, dan diagram tidak ditafsirkan."
        : "This response uses readable prose only. Equations, calculations and diagrams were excluded."));
    }
    if (data.questions) renderQuiz(data.questions, id);
    else if (data.sections.length) {
      if (data.formula_sources?.length) {
        result.append(node("h3", id ? "Rumus dalam sumber" : "Formula in the source"));
        for (const source of data.formula_sources) result.append(reference(source, id));
      }
      data.sections.forEach((section) =>
        result.append(node("p", section.text, "tutor-text"), reference(section.reference, id)));
    } else if (data.abstention === "visual_unavailable") {
      result.append(node("p", id ? "Tutor membaca teks PDF dan tidak dapat menafsirkan diagram yang diminta."
        : "The tutor reads PDF text and cannot interpret the requested diagram."));
    } else if (data.abstention === "formula_uncertain") {
      result.append(node("p", id
        ? "Rumus atau syaratnya tidak dapat dipastikan dari teks PDF. Gunakan PDF dengan notasi yang dapat disalin."
        : "The extracted PDF text did not establish the formula or its conditions. Use a PDF with selectable notation."));
    } else {
      result.append(node("p", id
        ? "Cuplikan PDF tidak cukup untuk menjawab."
        : "The supplied PDF text did not support an answer."));
    }
    result.hidden = false;
    heading.focus();
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (pending) return;
    clearResult();
    if ((file.files[0]?.size ?? 0) > 5_000_000) {
      error.textContent = "Choose a PDF of at most 5 MB.";
      error.hidden = false;
      return;
    }
    const body = new FormData(form);
    file.value = "";
    form.elements.consent.checked = false;
    const controller = new AbortController();
    pending = controller;
    controls.disabled = true;
    status.textContent = "Reading the PDF and preparing your response…";
    try {
      const response = await fetch(form.action, {
        method: "POST",
        headers: { "X-CSRF-Token": form.dataset.csrf },
        body,
        signal: controller.signal,
        redirect: "error",
      });
      const data = await response.json();
      if (pending !== controller) return;
      if (response.ok) render(data);
      else {
        error.textContent = data.error || "The PDF Tutor could not process this file.";
        error.hidden = false;
      }
    } catch {
      if (pending === controller) {
        error.textContent = "The PDF Tutor could not finish the request. Try again.";
        error.hidden = false;
      }
    } finally {
      if (pending === controller) {
        pending = null;
        status.textContent = "";
        controls.disabled = false;
      }
    }
  });

  function discard() {
    pending?.abort();
    pending = null;
    form.reset();
    syncFields();
    status.textContent = "";
    clearResult();
  }

  window.addEventListener("pagehide", discard);
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) location.reload();
  });
  window.addEventListener("campus:signout", () => {
    discard();
    controls.disabled = true;
    window.location.reload();
  });
  task.addEventListener("change", syncFields);
  file.addEventListener("change", clearResult);
  syncFields();
  controls.disabled = false;
})();
