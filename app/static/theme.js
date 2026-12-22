"use strict";

(() => {
  const key = "campus-theme";
  const picker = document.getElementById("theme-choice");

  function apply(value) {
    const theme = value === "light" || value === "dark" ? value : "system";
    picker.value = theme;
    if (theme === "system") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme;
  }
  function restore() {
    try { apply(localStorage.getItem(key)); }
    catch { apply("system"); }
  }
  restore();
  picker.hidden = false;
  picker.addEventListener("change", () => {
    apply(picker.value);
    try { localStorage.setItem(key, picker.value); }
    catch { /* The selection still applies to this document. */ }
  });
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) restore();
  });
})();
