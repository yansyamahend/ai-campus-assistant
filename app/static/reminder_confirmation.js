"use strict";

function unlockConfirmation(form) {
  delete form.dataset.submitting;
  for (const button of form.querySelectorAll("[data-disabled-by-confirmation]")) {
    delete button.dataset.disabledByConfirmation;
    button.disabled = false;
  }
}

document.addEventListener("submit", async (event) => {
  const form = event.target;
  if (!form.matches("form[data-reminder-confirmation]") || event.defaultPrevented) return;
  if (form.dataset.submitting === "true") {
    event.preventDefault();
    return;
  }
  // Native validation precedes submit. Leave the hidden ticket and CSRF fields enabled.
  form.dataset.submitting = "true";
  for (const button of form.querySelectorAll("button:enabled")) {
    button.dataset.disabledByConfirmation = "true";
    button.disabled = true;
  }
  const status = form.querySelector("[role=status]");
  status.textContent = status.dataset.pendingMessage;

  if (form.dataset.inlineConfirmation === undefined) return;
  event.preventDefault();
  const ticket = form.elements.ticket;
  try {
    const response = await fetch(form.action, {
      method: "POST",
      credentials: "same-origin",
      redirect: "error",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": form.elements.csrf_token.value},
      body: JSON.stringify({ticket: ticket.value}),
    });
    const data = await response.json().catch(() => ({}));
    if (response.ok && data?.saved === true && response.headers.get("X-Action-Status") === "confirmed_and_committed") {
      status.textContent = form.closest("[lang]")?.lang === "id" ? "Pengingat disimpan. Tidak ada pengiriman push atau email." : "Reminder saved. No push or email delivery is scheduled.";
    } else if (!response.ok) {
      status.textContent = typeof data?.error === "string" ? data.error : "Could not save this reminder.";
    } else {
      throw new Error("Missing confirmation");
    }
    if (response.status >= 500) {
      unlockConfirmation(form);
    } else {
      form.dataset.completed = "true";
      ticket.value = "";
    }
  } catch {
    status.textContent = "Could not verify whether the reminder was saved. Check Reminders before retrying.";
    unlockConfirmation(form);
  }
});

window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  for (const form of document.querySelectorAll("form[data-reminder-confirmation][data-submitting]")) {
    if (form.dataset.completed === "true") continue;
    unlockConfirmation(form);
    form.querySelector("[role=status]").textContent = "";
  }
});
