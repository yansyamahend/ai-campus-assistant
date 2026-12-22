"use strict";

const form = document.querySelector("#chat-form");
const input = document.querySelector("#chat-input");
const campusInput = document.querySelector("#chat-campus");
const messages = document.querySelector("#chat-messages");
const statusBox = document.querySelector("#chat-status");
const errorBox = document.querySelector("#chat-error");
const send = document.querySelector("#send-chat");
const academicActions = document.querySelector("#academic-actions")?.children ?? [];
const demoMode = form.dataset?.demo === "true";
const demoPrompts = demoMode ? document.querySelectorAll("[data-demo-prompt]") : [];
const demoChannel = demoMode && typeof BroadcastChannel === "function"
  ? new BroadcastChannel("campus-ai-demo") : null;
const historyUrl = form.dataset?.historyUrl;
let context = "";
let followup = "";
let replyLanguage = "";
let pending = null;
let signedOut = false;
let retry = null;
const historyPanel = historyUrl ? setupHistory() : null;

function safeSourceUrl(value) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    if (url.protocol === "https:" && !url.username && !url.password &&
        !url.port && !url.hash && /^(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*$/.test(url.hostname)) {
      return url.href;
    }
  } catch {
    return null;
  }
  return null;
}

function messageBody(text, formatPublicReply) {
  const plain = document.createElement("p");
  plain.textContent = text;
  if (!formatPublicReply || !/^(?:```|#{1,3} |[-*] )/m.test(text)) return plain;

  const body = document.createElement("div");
  const lines = text.split(/\r?\n/);
  let paragraph = [];
  let list = null;
  function appendText(parent, tag, value) {
    const node = document.createElement(tag);
    node.textContent = value;
    parent.append(node);
  }
  function flushParagraph() {
    if (paragraph.length) appendText(body, "p", paragraph.join("\n"));
    paragraph = [];
  }
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^```[\w+#.-]*[ \t]*$/.test(line)) {
      const start = ++i;
      while (i < lines.length && !/^```[ \t]*$/.test(lines[i])) i++;
      if (i === lines.length) return plain;
      flushParagraph();
      list = null;
      const pre = document.createElement("pre");
      pre.tabIndex = 0;
      appendText(pre, "code", lines.slice(start, i).join("\n"));
      body.append(pre);
    } else if (/^[-*] \S/.test(line)) {
      flushParagraph();
      if (!list) {
        list = document.createElement("ul");
        body.append(list);
      }
      appendText(list, "li", line.slice(2));
    } else {
      list = null;
      const heading = /^#{1,3} (\S.*)$/.exec(line);
      if (heading) {
        flushParagraph();
        appendText(body, "h3", heading[1]);
      } else {
        paragraph.push(line);
      }
    }
  }
  flushParagraph();
  return body;
}

function appendMessage(author, text, references = [], target = messages, formatPublicReply = false) {
  const article = document.createElement("article");
  article.className = author === "You" ? "chat-message chat-message-user" : "chat-message";
  const heading = document.createElement("h2");
  heading.textContent = author;
  article.append(heading, messageBody(text, formatPublicReply && !references.length));

  if (references.length) {
    const sources = document.createElement("ul");
    sources.className = "chat-sources";
    sources.setAttribute("aria-label", replyLanguage === "id" ? "Sumber" : "Sources");
    for (const reference of references) {
      const item = document.createElement("li");
      const url = safeSourceUrl(reference.source_url);
      const label = document.createElement(url ? "a" : "span");
      if (url) {
        label.href = url;
        label.rel = "noreferrer";
      }
      const date = reference.updated_at ? ` (${reference.updated_at.slice(0, 10)})` : "";
      const campus = reference.campus ? ` · ${reference.campus}` : "";
      label.textContent = `[${reference.reference}] ${reference.source_name} · ${reference.title}${campus}${date}`;
      item.append(label);
      sources.append(item);
    }
    article.append(sources);
  }
  if (target === messages) appendArticle(article);
  else target.append(article);
  return article;
}

function appendArticle(article) {
  messages.append(article);
  messages.scrollTop = messages.scrollHeight;
}

function appendAcademic(result, reminderTicket) {
  const article = document.createElement("article");
  article.className = "chat-message academic-result";
  article.lang = result.language;
  const heading = document.createElement("h2");
  heading.textContent = result.title;
  const source = document.createElement("p");
  source.className = "academic-source";
  source.textContent = result.source;
  article.append(heading, source);
  if (result.rows.length) {
    const wrapper = document.createElement("div");
    wrapper.className = "academic-scroll";
    wrapper.tabIndex = 0;
    wrapper.setAttribute("role", "region");
    wrapper.setAttribute("aria-label", result.title);
    const table = document.createElement("table");
    table.setAttribute("aria-label", result.title);
    const head = document.createElement("thead");
    const headers = document.createElement("tr");
    for (const value of result.columns) {
      const cell = document.createElement("th");
      cell.scope = "col";
      cell.textContent = value;
      headers.append(cell);
    }
    head.append(headers);
    const body = document.createElement("tbody");
    for (const values of result.rows) {
      const row = document.createElement("tr");
      for (const value of values) {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.append(cell);
      }
      body.append(row);
    }
    table.append(head, body);
    wrapper.append(table);
    article.append(wrapper);
  }
  if (result.message) {
    const note = document.createElement("p");
    note.textContent = result.message;
    article.append(note);
  }
  if (reminderTicket && form.dataset.reminderConfirmUrl) {
    const confirm = document.createElement("form");
    confirm.className = "reminder-actions";
    confirm.setAttribute("data-reminder-confirmation", "");
    confirm.setAttribute("data-inline-confirmation", "");
    confirm.action = form.dataset.reminderConfirmUrl;
    confirm.method = "post";
    for (const [name, value] of [["ticket", reminderTicket], ["csrf_token", form.elements.csrf_token.value]]) {
      const field = document.createElement("input");
      field.type = "hidden";
      field.name = name;
      field.value = value;
      confirm.append(field);
    }
    const save = document.createElement("button");
    save.className = "btn";
    save.type = "submit";
    save.textContent = result.language === "id" ? "Konfirmasi dan simpan" : "Confirm and save";
    const dismiss = document.createElement("button");
    dismiss.className = "btn btn-secondary";
    dismiss.type = "button";
    dismiss.textContent = result.language === "id" ? "Batal" : "Dismiss";
    dismiss.addEventListener("click", () => confirm.remove());
    const saving = document.createElement("span");
    saving.setAttribute("role", "status");
    saving.setAttribute("data-pending-message", result.language === "id" ? "Menyimpan…" : "Saving…");
    confirm.append(save, dismiss, saving);
    if (form.dataset.reminderListUrl) {
      const reminders = document.createElement("a");
      reminders.href = form.dataset.reminderListUrl;
      reminders.textContent = result.language === "id" ? "Buka Pengingat" : "Open Reminders";
      confirm.append(reminders);
    }
    article.append(confirm);
  }
  appendArticle(article);
}

function showError(message) {
  errorBox.textContent = message;
  errorBox.hidden = !message;
}

function setBusy(busy) {
  send.disabled = busy || signedOut;
  for (const action of academicActions) action.disabled = send.disabled;
  for (const prompt of demoPrompts) prompt.disabled = send.disabled;
}

function clearChat() {
  pending?.abort();
  pending = null;
  context = "";
  followup = "";
  replyLanguage = "";
  retry = null;
  messages.replaceChildren();
  input.value = "";
  statusBox.textContent = "";
  setBusy(false);
  showError("");
}

function lockChat(message = "Reload this page to sign in again.", preserveSelection = false) {
  signedOut = true;
  clearChat();
  campusInput.value = "";
  historyPanel?.lock(preserveSelection);
  statusBox.textContent = message;
}

if (demoMode) {
  const ended = () => lockChat("Demo ended. Reload the page to continue.");
  document.querySelector("#exit-demo").addEventListener("submit", () => {
    ended();
    demoChannel?.postMessage("demo-exit");
  });
  demoChannel?.addEventListener("message", (event) => {
    if (event.data === "demo-exit") ended();
  });
}

document.querySelector("#new-chat").addEventListener("click", () => {
  if (signedOut) return;
  if (historyPanel) {
    historyPanel.start();
    return;
  }
  clearChat();
  statusBox.textContent = "New chat started.";
  input.focus();
});

window.addEventListener("campus:signout", () => lockChat());
window.addEventListener("pagehide", () => {
  if (historyPanel) lockChat(undefined, true);
  else if (demoMode) clearChat();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) window.location.reload();
});

campusInput.addEventListener("change", () => {
  context = "";
  followup = "";
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!pending) form.requestSubmit();
  }
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  submitChat(input.value.trim());
});

for (const action of academicActions) {
  action.addEventListener("click", () => submitChat(action.textContent, action.dataset.academicTool));
}
for (const prompt of demoPrompts) {
  prompt.addEventListener("click", () => submitChat(prompt.textContent));
}

const intentSettings = document.querySelector("#intent-settings[data-url]");
const intentChoices = intentSettings?.querySelectorAll?.("[data-intent-choice]") || [];
let updatingIntent = false;
let localInterpretationOnly = false;

for (const choice of intentChoices) {
  choice.addEventListener("click", async () => {
    if (updatingIntent || signedOut) return;
    updatingIntent = true;
    if (choice.dataset.intentChoice === "false") localInterpretationOnly = true;
    for (const button of intentChoices) button.disabled = true;
    const notice = intentSettings.querySelector("#intent-status");
    try {
      const response = await fetch(intentSettings.dataset.url, {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": form.elements.csrf_token.value},
        body: JSON.stringify({enabled: choice.dataset.intentChoice === "true"}),
      });
      const data = await response.json();
      if (!response.ok || typeof data.enabled !== "boolean") throw new Error("Consent not updated");
      localInterpretationOnly = !data.enabled;
      if (!data.enabled) followup = "";
      intentSettings.dataset.enabled = String(data.enabled);
      for (const button of intentChoices) {
        button.setAttribute("aria-pressed", String(button.dataset.intentChoice === String(data.enabled)));
      }
      notice.textContent = data.enabled ? "Interpretasi AI aktif untuk sesi ini." : "Pemrosesan lokal aktif.";
    } catch {
      notice.textContent = "Perubahan belum dikonfirmasi. Muat ulang halaman untuk memeriksa pilihan Anda.";
    } finally {
      updatingIntent = false;
      for (const button of intentChoices) button.disabled = false;
    }
  });
}

async function submitChat(question, tool) {
  if (!question || pending || updatingIntent || signedOut || historyPanel?.loading()) return;
  const campus = campusInput.value.trim();
  const payload = tool
    ? {academic: {tool, arguments: {}}}
    : {message: question, ...(historyPanel ? {} : {context}), ...(campus ? {campus} : {}), ...(followup ? {followup} : {}),
       ...(localInterpretationOnly ? {intent_consent: false} : {})};
  if (replyLanguage) payload.reply_language = replyLanguage;
  const controller = new AbortController();
  pending = controller;
  setBusy(true);
  showError("");
  const userMessage = appendMessage("You", question);
  if (!tool) input.value = "";
  statusBox.textContent = "Loading response…";
  try {
    let endpoint = form.action;
    if (historyPanel) {
      const conversation = await historyPanel.ensureConversation(controller);
      if (pending !== controller || !conversation) return;
      endpoint = `${historyUrl}/${conversation}/messages`;
      const payloadKey = JSON.stringify(payload);
      if (retry?.endpoint !== endpoint || retry?.payloadKey !== payloadKey) {
        retry = {endpoint, payloadKey, id: crypto.randomUUID()};
      }
      payload.request_id = retry.id;
    }
    const response = await fetch(endpoint, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": form.elements.csrf_token.value,
      },
      signal: controller.signal,
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (pending !== controller) return;
    if (response.ok) followup = response.headers?.get("X-Chat-Followup") || "";
    const language = response.headers?.get("X-Chat-Reply-Language");
    if (language === "id" || language === "en") replyLanguage = language;
    if (response.headers?.get("X-Chat-Followup-Reset") === "1") followup = "";
    if (response.ok && data.intent_consent_required && intentSettings) {
      intentSettings.querySelector("#intent-status").textContent =
        "Pesan ini diproses secara lokal. Jika ingin mencoba AI, izinkan interpretasi lalu kirim kembali pesan ini.";
      if (!input.value) input.value = question;
    }
    if (response.status === 401 && demoMode) {
      lockChat(data.error || "Reload the page to continue.");
    } else if (response.status === 401 && historyPanel) {
      lockChat();
    } else if (!response.ok) {
      showError(data.error || "Chat is temporarily unavailable.");
    } else if (historyPanel && data.replayed) {
      historyPanel.reopen();
    } else if (data.reminder) {
      appendAcademic(data.reminder, data.reminder.ticket);
    } else if (data.academic) {
      appendAcademic(data.academic);
      if (demoMode) messages.scrollIntoView({block: "nearest"});
    } else if (typeof data.private_reply === "string") {
      const reply = appendMessage("Campus AI", data.private_reply);
      if (replyLanguage) reply.lang = replyLanguage;
    } else {
      if (!historyPanel && campusInput.value.trim() === campus && typeof data.context === "string") context = data.context;
      const reply = appendMessage("Campus AI", data.answer, data.references, messages, true);
      if (replyLanguage) reply.lang = replyLanguage;
    }
    if (historyPanel && response.ok && !data.replayed) {
      retry = null;
      if (!data.intent_consent_required) historyPanel.saved();
    }
  } catch (error) {
    if (pending !== controller) return;
    if (historyPanel && error.status === 401) lockChat();
    else showError(error.history ? error.message : "We couldn't reach chat. Try again.");
  } finally {
    if (pending === controller) {
      pending = null;
      setBusy(false);
      statusBox.textContent = "";
      if (!errorBox.hidden) {
        userMessage.remove();
        if (!tool && !input.value) input.value = question;
      }
    }
  }
}

async function historyRequest(path, signal, method = "GET", body) {
  const response = await fetch(historyUrl + path, {
    method, signal, credentials: "same-origin",
    headers: {"Content-Type": "application/json", "X-CSRF-Token": form.elements.csrf_token.value},
    ...(body === undefined ? {} : {body: JSON.stringify(body)}),
  });
  if (response.status === 204) return {};
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || "Chat history is temporarily unavailable.");
    error.history = true;
    error.status = response.status;
    throw error;
  }
  return data;
}

function setupHistory() {
  const sidebar = document.querySelector("#chat-sidebar");
  const toggle = document.querySelector("#history-toggle");
  const list = document.querySelector("#history-list");
  const listStatus = document.querySelector("#history-status");
  const more = document.querySelector("#history-more");
  const actions = document.querySelector("#history-actions");
  const title = document.querySelector("#conversation-title");
  const older = document.querySelector("#messages-more");
  const rename = document.querySelector("#rename-form");
  const renameTitle = document.querySelector("#rename-title");
  const remove = document.querySelector("#delete-chat");
  const seen = new Set();
  let conversations = [];
  let current = null;
  let listOffset = null;
  let messageOffset = null;
  let viewRequest = null;
  let listRequest = null;
  let changeRequest = null;
  const savedSelection = window.history?.state?.campusConversation;
  const restoreSelection = typeof savedSelection === "string" &&
    /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(savedSelection);

  function remember(conversation) {
    window.history?.replaceState({...window.history.state, campusConversation: conversation?.id ?? null}, "");
  }

  function mobileSidebar(open) {
    sidebar.dataset.open = String(open);
    toggle.setAttribute("aria-expanded", String(open));
  }

  function renderList() {
    list.replaceChildren();
    for (const conversation of conversations) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = conversation.title;
      if (current?.id === conversation.id) button.setAttribute("aria-current", "true");
      button.addEventListener("click", () => {
        select(conversation);
        mobileSidebar(false);
        title.focus();
      });
      item.append(button);
      list.append(item);
    }
    more.hidden = listOffset === null;
  }

  async function listPage(offset = 0, openFirst = false) {
    listRequest?.abort();
    const controller = new AbortController();
    listRequest = controller;
    listStatus.textContent = "Loading conversations…";
    more.disabled = true;
    try {
      const data = await historyRequest(`?offset=${offset}`, controller.signal);
      if (listRequest !== controller) return;
      if (!offset) conversations = [];
      const ids = new Set(conversations.map(({id}) => id));
      conversations.push(...data.conversations.filter(({id}) => !ids.has(id)));
      listOffset = data.next_offset;
      listStatus.textContent = conversations.length ? "" : "No conversations yet.";
      renderList();
      if (openFirst && !current && !pending && !viewRequest && conversations.length) select(conversations[0]);
    } catch (error) {
      if (listRequest !== controller) return;
      if (error.status === 401) lockChat();
      else listStatus.textContent = error.history ? error.message : "Could not load conversations. Reload to retry.";
    } finally {
      if (listRequest === controller) {
        listRequest = null;
        more.disabled = false;
      }
    }
  }

  function selection(conversation) {
    current = conversation;
    if (conversation) conversations = conversations.map((row) => row.id === conversation.id ? conversation : row);
    title.textContent = conversation?.title || "New conversation";
    actions.hidden = !conversation;
    rename.hidden = true;
    renderList();
  }

  function resetView(conversation) {
    viewRequest?.abort();
    changeRequest?.abort();
    viewRequest = changeRequest = null;
    const language = conversation && conversation.id === current?.id ? replyLanguage : "";
    clearChat();
    replyLanguage = language;
    seen.clear();
    messageOffset = null;
    older.hidden = true;
    selection(conversation);
  }

  async function loadMessages(offset = 0) {
    const controller = new AbortController();
    viewRequest = controller;
    older.disabled = true;
    setBusy(true);
    statusBox.textContent = "Loading messages…";
    showError("");
    try {
      const data = await historyRequest(`/${current.id}?offset=${offset}`, controller.signal);
      if (viewRequest !== controller) return;
      selection(data.conversation);
      const batch = document.createDocumentFragment();
      for (const message of data.messages) {
        if (seen.has(message.id)) continue;
        seen.add(message.id);
        const author = message.role === "legacy" ? "Legacy message" : message.role === "user" ? "You" :
          message.presentation === "private_summary" ? "Private reply summary" :
          message.presentation === "academic_summary" ? "Academic lookup summary" :
          message.kind === "reminder" ? "Reminder history" : "Campus AI";
        appendMessage(author, message.content, message.references, batch,
                      message.kind === "public" && message.role === "assistant");
      }
      const previousHeight = messages.scrollHeight;
      messages.prepend(batch);
      messages.scrollTop = offset ? messages.scrollTop + messages.scrollHeight - previousHeight : messages.scrollHeight;
      messageOffset = data.next_offset;
      older.hidden = messageOffset === null;
      statusBox.textContent = data.messages.length ? "" : "No messages yet.";
    } catch (error) {
      if (viewRequest !== controller) return;
      if (error.status === 401) lockChat();
      else {
        if (error.status === 404) {
          selection(null);
          remember(null);
          listPage();
        }
        statusBox.textContent = "";
        showError(error.history ? error.message : "Could not load messages. Select the conversation to retry.");
      }
    } finally {
      if (viewRequest === controller) {
        viewRequest = null;
        older.disabled = false;
        setBusy(false);
      }
    }
  }

  function select(conversation) {
    resetView(conversation);
    remember(conversation);
    if (conversation) loadMessages();
  }

  async function start() {
    if (viewRequest && !current) return;
    resetView(null);
    const controller = new AbortController();
    viewRequest = controller;
    setBusy(true);
    statusBox.textContent = "Creating conversation…";
    try {
      const data = await historyRequest("", controller.signal, "POST", {});
      if (viewRequest !== controller) return;
      selection(data.conversation);
      remember(data.conversation);
      listPage();
      mobileSidebar(false);
      statusBox.textContent = "No messages yet.";
    } catch (error) {
      if (viewRequest !== controller) return;
      if (error.status === 401) lockChat();
      else {
        statusBox.textContent = "";
        showError(error.history ? error.message : "Could not create a conversation. Try again.");
      }
    } finally {
      if (viewRequest === controller) {
        viewRequest = null;
        setBusy(false);
        input.focus();
      }
    }
  }

  async function change(method, body) {
    if (!current || changeRequest || signedOut) return;
    const controller = new AbortController();
    changeRequest = controller;
    showError("");
    try {
      const data = await historyRequest(`/${current.id}`, controller.signal, method, body);
      if (changeRequest !== controller) return;
      if (method === "DELETE") {
        select(null);
        listPage();
      } else {
        selection(data.conversation);
      }
    } catch (error) {
      if (changeRequest !== controller) return;
      if (error.status === 401) lockChat();
      else showError(error.history ? error.message : "Could not update the conversation. Try again.");
    } finally {
      if (changeRequest === controller) changeRequest = null;
    }
  }

  sidebar.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && sidebar.dataset.open === "true" && toggle.offsetWidth > 0) {
      mobileSidebar(false);
      toggle.focus();
    }
  });
  toggle.addEventListener("click", () => mobileSidebar(sidebar.dataset.open !== "true"));
  more.addEventListener("click", () => listPage(listOffset));
  older.addEventListener("click", () => {
    if (!pending && !viewRequest && messageOffset !== null) loadMessages(messageOffset);
  });
  document.querySelector("#rename-chat").addEventListener("click", () => {
    renameTitle.value = current.title;
    rename.hidden = false;
    renameTitle.focus();
  });
  document.querySelector("#cancel-rename").addEventListener("click", () => {
    rename.hidden = true;
    document.querySelector("#rename-chat").focus();
  });
  rename.addEventListener("submit", (event) => {
    event.preventDefault();
    change("PATCH", {title: renameTitle.value});
  });
  remove.addEventListener("click", () => {
    if (window.confirm("Delete this conversation and its messages?")) change("DELETE");
  });
  if (restoreSelection) select({id: savedSelection, title: "Loading conversation…"});
  listPage(0, !restoreSelection);

  return {
    start,
    loading: () => viewRequest !== null,
    reopen: () => select(current),
    saved() {
      if (messageOffset !== null) messageOffset += 2;
      listPage();
    },
    async ensureConversation(controller) {
      if (current) return current.id;
      const data = await historyRequest("", controller.signal, "POST", {});
      if (pending !== controller) return null;
      selection(data.conversation);
      remember(data.conversation);
      listPage();
      return current.id;
    },
    lock(preserveSelection) {
      listRequest?.abort();
      listRequest = null;
      conversations = [];
      listOffset = null;
      resetView(null);
      if (!preserveSelection) remember(null);
      renameTitle.value = "";
      listStatus.textContent = "";
    },
  };
}

setBusy(false);
