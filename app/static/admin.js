"use strict";

const navigation = document.querySelector("#admin-navigation");
if (navigation && window.matchMedia("(max-width: 48rem)").matches) navigation.open = false;

for (const form of document.querySelectorAll("form[data-busy]")) {
  form.addEventListener("submit", () => {
    form.querySelector(".admin-status").textContent = form.dataset.busy;
  });
}

for (const field of document.querySelectorAll("[data-options]")) {
  const select = field.querySelector("select");
  const controls = field.querySelector(".admin-option-search");
  const input = controls.querySelector("input");
  const search = controls.querySelector(".admin-find-options");
  const more = controls.querySelector(".admin-more-options");
  const status = field.querySelector(".admin-option-status");
  let request = null;
  let term = "";
  let nextOffset = null;
  controls.hidden = false;
  search.addEventListener("click", () => findOptions(input.value.trim(), 0));
  more.addEventListener("click", () => {
    if (nextOffset !== null) findOptions(term, nextOffset);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    findOptions(input.value.trim(), 0);
  });

  async function findOptions(query, offset) {
    request?.abort();
    const controller = new AbortController();
    request = controller;
    more.hidden = true;
    status.textContent = "Loading options…";
    try {
      const params = new URLSearchParams({q: query, offset});
      const response = await fetch(field.dataset.options + "?" + params, {
        signal: controller.signal, credentials: "same-origin",
      });
      if (response.redirected) throw new Error("Your session expired. Reload the page.");
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not load options.");
      if (request !== controller) return;
      const selected = select.value ? select.selectedOptions[0] : null;
      const placeholder = select.options[0];
      select.replaceChildren(placeholder);
      for (const item of data.options) {
        const option = document.createElement("option");
        option.value = item.id;
        option.textContent = item.label;
        select.append(option);
      }
      if (selected && !data.options.some((item) => item.id === selected.value)) select.append(selected);
      select.value = selected?.value || "";
      term = query;
      nextOffset = data.next_offset ?? null;
      more.hidden = nextOffset === null;
      status.textContent = data.options.length ? "" : "No options matched. Try a shorter search.";
    } catch (error) {
      if (request === controller) {
        more.hidden = nextOffset === null;
        status.textContent = error.message || "Could not load options.";
      }
    }
  }
}
