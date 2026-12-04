const STORAGE_KEY = "sletax_sessions_v1";
const PREFS_KEY = "sletax_prefs_v1";

const appShellEl = document.getElementById("appShell");
const toggleSessionsBtn = document.getElementById("toggleSessionsBtn");
const toggleArticlesBtn = document.getElementById("toggleArticlesBtn");
const themeToggleBtn = document.getElementById("themeToggleBtn");
const sessionsListEl = document.getElementById("sessionsList");
const newChatBtn = document.getElementById("newChatBtn");
const messagesEl = document.getElementById("messages");
const emptyStateEl = document.getElementById("emptyState");
const composerForm = document.getElementById("composerForm");
const questionInput = document.getElementById("questionInput");
const contextInput = document.getElementById("contextInput");
const rerankToggle = document.getElementById("rerankToggle");
const sendBtn = document.getElementById("sendBtn");
const clearChatBtn = document.getElementById("clearChatBtn");
const sourcesListEl = document.getElementById("sourcesList");
const drawerMetaEl = document.getElementById("drawerMeta");

let selectedAssistantRow = null;
let stepTimer = null;
let typingTimer = null;

const retrievalSteps = [
  "Searching proclamation excerpts",
  "Matching relevant articles",
  "Drafting grounded response",
];

function loadPrefs() {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

let prefs = {
  theme: "light",
  sessionsCollapsed: false,
  articlesCollapsed: false,
  ...loadPrefs(),
};

function savePrefs() {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // Ignore storage quota errors
  }
}

function applyPrefs() {
  const isDark = prefs.theme === "dark";
  document.documentElement.setAttribute("data-theme", isDark ? "dark" : "light");
  themeToggleBtn.textContent = isDark ? "Light" : "Dark";

  appShellEl.classList.toggle("sessions-collapsed", Boolean(prefs.sessionsCollapsed));
  appShellEl.classList.toggle("articles-collapsed", Boolean(prefs.articlesCollapsed));
}

themeToggleBtn.addEventListener("click", () => {
  prefs.theme = prefs.theme === "dark" ? "light" : "dark";
  savePrefs();
  applyPrefs();
});

toggleSessionsBtn.addEventListener("click", () => {
  prefs.sessionsCollapsed = !prefs.sessionsCollapsed;
  savePrefs();
  applyPrefs();
});

toggleArticlesBtn.addEventListener("click", () => {
  prefs.articlesCollapsed = !prefs.articlesCollapsed;
  savePrefs();
  applyPrefs();
});

function renderMarkdownSafe(markdownText) {
  const raw = markdownText || "";
  if (window.marked && typeof window.marked.parse === "function") {
    return window.marked.parse(raw, { breaks: true });
  }
  return raw
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll("\n", "<br>");
}

function stopTypingAnimation() {
  if (typingTimer) {
    clearInterval(typingTimer);
    typingTimer = null;
  }
}

function typeMarkdownIntoBubble(bubbleEl, fullText, onDone) {
  stopTypingAnimation();
  const text = fullText || "";
  if (!text) {
    bubbleEl.innerHTML = "";
    if (onDone) onDone();
    return;
  }

  const step = text.length > 900 ? 10 : text.length > 400 ? 6 : 3;
  let index = 0;

  typingTimer = setInterval(() => {
    index = Math.min(text.length, index + step);
    bubbleEl.innerHTML = renderMarkdownSafe(text.slice(0, index));
    messagesEl.scrollTop = messagesEl.scrollHeight;

    if (index >= text.length) {
      stopTypingAnimation();
      if (onDone) onDone();
    }
  }, 16);
}

function createSession() {
  return {
    id: `sess_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
    title: "New chat",
    userContext: "",
    messages: [],
  };
}

function loadState() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) {
      const initial = createSession();
      return { activeId: initial.id, sessions: [initial] };
    }
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed.sessions) || parsed.sessions.length === 0) {
      const initial = createSession();
      return { activeId: initial.id, sessions: [initial] };
    }
    const activeId = parsed.sessions.some((s) => s.id === parsed.activeId)
      ? parsed.activeId
      : parsed.sessions[0].id;
    return { activeId, sessions: parsed.sessions };
  } catch {
    const initial = createSession();
    return { activeId: initial.id, sessions: [initial] };
  }
}

let state = loadState();

function saveState() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    // Ignore storage quota errors
  }
}

function getActiveSession() {
  return state.sessions.find((s) => s.id === state.activeId) || state.sessions[0];
}

function autoResizeTextarea() {
  questionInput.style.height = "auto";
  questionInput.style.height = `${Math.min(questionInput.scrollHeight, 140)}px`;
}

questionInput.addEventListener("input", autoResizeTextarea);

questionInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    composerForm.requestSubmit();
  }
});

contextInput.addEventListener("input", () => {
  const session = getActiveSession();
  session.userContext = contextInput.value;
  saveState();
});

document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    questionInput.value = chip.dataset.q || "";
    autoResizeTextarea();
    questionInput.focus();
  });
});

function renderSources(sources, queryLabel = "") {
  sourcesListEl.innerHTML = "";

  if (!sources || sources.length === 0) {
    drawerMetaEl.textContent = queryLabel ? `Query: ${queryLabel}` : "No articles returned";
    sourcesListEl.innerHTML = `<div class="drawer-empty">No proclamation articles were attached to this response.</div>`;
    return;
  }

  drawerMetaEl.textContent = queryLabel
    ? `${sources.length} articles · "${queryLabel}"`
    : `${sources.length} retrieved articles`;

  sources.forEach((src) => {
    const card = document.createElement("article");
    card.className = "source-card";

    const top = document.createElement("div");
    top.className = "source-top";

    const art = document.createElement("span");
    art.className = "source-article";
    art.textContent = `Article ${src.article_number ?? "?"}`;

    const page = document.createElement("span");
    page.className = "source-page";
    page.textContent = src.page ? `p. ${src.page}` : "";

    top.append(art, page);

    const title = document.createElement("p");
    title.className = "source-title";
    title.textContent = src.title || "Untitled Article";

    const snippet = document.createElement("p");
    snippet.className = "source-snippet";
    snippet.textContent = src.snippet || "";

    card.append(top, title, snippet);
    sourcesListEl.appendChild(card);
  });
}

function renderSessionsList() {
  sessionsListEl.innerHTML = "";
  state.sessions.forEach((sess) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `session-item${sess.id === state.activeId ? " active" : ""}`;
    btn.textContent = sess.title || "New chat";
    btn.title = sess.title || "New chat";
    btn.addEventListener("click", () => {
      state.activeId = sess.id;
      saveState();
      renderActiveSession();
    });
    sessionsListEl.appendChild(btn);
  });
}

const AM_RE = /[\u1200-\u137F]/;
function markLanguage(el, text) {
  if (AM_RE.test(text || "")) {
    el.lang = "am";
    el.setAttribute("translate", "no");
  }
}

function appendUserBubble(text) {
  if (emptyStateEl) emptyStateEl.style.display = "none";

  const row = document.createElement("div");
  row.className = "message-row user";

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  markLanguage(bubble, text);

  row.appendChild(bubble);
  messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function selectAssistantRow(row, data) {
  if (selectedAssistantRow) {
    selectedAssistantRow.classList.remove("selected");
  }
  selectedAssistantRow = row;
  row.classList.add("selected");
  renderSources(data.sources || [], data.english_query || "");
}

function appendAssistantBubble(data, autoSelect = true, animateReveal = false) {
  if (emptyStateEl) emptyStateEl.style.display = "none";

  const row = document.createElement("div");
  row.className = "message-row assistant";

  const bubble = document.createElement("div");
  bubble.className = "bubble md-body";
  markLanguage(bubble, data.answer);

  const footer = document.createElement("div");
  footer.className = "msg-footer";

  const count = (data.sources || []).length;
  const metaText = document.createElement("span");
  metaText.textContent = `${count} article${count === 1 ? "" : "s"} retrieved${data.reranked ? " · reranked" : ""}`;

  const inspectBtn = document.createElement("button");
  inspectBtn.type = "button";
  inspectBtn.className = "inspect-link";
  inspectBtn.textContent = "View articles";
  inspectBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (prefs.articlesCollapsed) {
      prefs.articlesCollapsed = false;
      savePrefs();
      applyPrefs();
    }
    selectAssistantRow(row, data);
  });

  bubble.addEventListener("click", () => selectAssistantRow(row, data));

  footer.append(metaText, inspectBtn);
  row.append(bubble, footer);
  messagesEl.appendChild(row);

  if (animateReveal) {
    typeMarkdownIntoBubble(bubble, data.answer, () => {
      messagesEl.scrollTop = messagesEl.scrollHeight;
    });
  } else {
    bubble.innerHTML = renderMarkdownSafe(data.answer);
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  if (autoSelect) {
    selectAssistantRow(row, data);
  }
  return { row, bubble, metaText };
}

function renderActiveSession() {
  stopRetrievingAnimation();
  stopTypingAnimation();
  renderSessionsList();

  const session = getActiveSession();
  contextInput.value = session.userContext || "";
  selectedAssistantRow = null;

  messagesEl.innerHTML = "";
  if (emptyStateEl) {
    messagesEl.appendChild(emptyStateEl);
    emptyStateEl.style.display = session.messages.length === 0 ? "block" : "none";
  }

  let lastAssistant = null;
  session.messages.forEach((msg) => {
    if (msg.role === "user") {
      appendUserBubble(msg.content);
    } else if (msg.role === "assistant") {
      appendAssistantBubble(msg, false, false);
      lastAssistant = msg;
    }
  });

  if (lastAssistant) {
    const rows = messagesEl.querySelectorAll(".message-row.assistant");
    const lastRow = rows[rows.length - 1];
    if (lastRow) {
      selectAssistantRow(lastRow, lastAssistant);
    }
  } else {
    drawerMetaEl.textContent = "No query run yet";
    sourcesListEl.innerHTML = `<div class="drawer-empty">Articles matched for your active response will appear here with page numbers and excerpts.</div>`;
  }
}

function createRetrievingRow() {
  const row = document.createElement("div");
  row.className = "message-row assistant";

  const box = document.createElement("div");
  box.className = "retrieving-indicator";

  const icon = document.createElement("span");
  icon.className = "scan-icon";
  icon.innerHTML = `<span class="scan-bar"></span>`;

  const label = document.createElement("span");
  label.className = "step-label";
  label.textContent = retrievalSteps[0];

  const dots = document.createElement("span");
  dots.className = "dots";
  dots.innerHTML = `<span></span><span></span><span></span>`;

  box.append(icon, label, dots);
  row.appendChild(box);
  messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;

  let idx = 0;
  stepTimer = setInterval(() => {
    idx = (idx + 1) % retrievalSteps.length;
    label.textContent = retrievalSteps[idx];
  }, 1500);

  return row;
}

function stopRetrievingAnimation() {
  if (stepTimer) {
    clearInterval(stepTimer);
    stepTimer = null;
  }
}

newChatBtn.addEventListener("click", () => {
  const fresh = createSession();
  state.sessions.unshift(fresh);
  state.activeId = fresh.id;
  saveState();
  renderActiveSession();
  questionInput.focus();
});

clearChatBtn.addEventListener("click", () => {
  const session = getActiveSession();
  session.messages = [];
  session.title = "New chat";
  saveState();
  renderActiveSession();
});

composerForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = questionInput.value.trim();
  if (!question) return;

  const session = getActiveSession();
  const priorHistory = session.messages
    .filter((m) => m.role === "user" || m.role === "assistant")
    .map((m) => ({
      role: m.role,
      content: m.role === "user" ? m.content : m.answer,
    }))
    .filter((m) => m.content)
    .slice(-4);

  if (session.messages.length === 0) {
    session.title = question.slice(0, 42) + (question.length > 42 ? "..." : "");
  }

  const userMsg = { role: "user", content: question };
  session.messages.push(userMsg);
  saveState();
  renderSessionsList();

  appendUserBubble(question);
  questionInput.value = "";
  autoResizeTextarea();
  sendBtn.disabled = true;

  const loadingRow = createRetrievingRow();

  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        user_context: session.userContext || "",
        history: priorHistory,
        k: 4,
        use_reranker: rerankToggle.checked,
      }),
    });

    if (!res.ok || !res.body) {
      const errBody = await res.json().catch(() => ({}));
      throw new Error(errBody.detail || `Request failed with status ${res.status}`);
    }

    // The assistant message object is filled in as events arrive.
    const assistantMsg = {
      role: "assistant",
      answer: "",
      english_query: "",
      sources: [],
      reranked: false,
      is_amharic: false,
    };
    let ui = null;
    let shown = 0;
    let streamDone = false;
    let timer = null;

    // Typewriter reveal: shows text smoothly and speeds up when a lot of text has arrived.
    const startTyping = () => {
      timer = setInterval(() => {
        if (!ui || !ui.bubble.isConnected) {
          clearInterval(timer);
          return;
        }
        const total = assistantMsg.answer.length;
        const backlog = total - shown;
        if (backlog > 0) {
          const step = Math.max(2, Math.ceil(backlog / 18));
          shown = Math.min(total, shown + step);
          ui.bubble.innerHTML = renderMarkdownSafe(assistantMsg.answer.slice(0, shown));
          messagesEl.scrollTop = messagesEl.scrollHeight;
        }
        if (streamDone && shown >= assistantMsg.answer.length) {
          clearInterval(timer);
        }
      }, 16);
    };

    // The assistant bubble is created only when the first piece of text arrives,
    // so the "retrieving" animation stays visible until then (no empty bubble).
    const ensureBubble = () => {
      if (ui) return;
      stopRetrievingAnimation();
      loadingRow.remove();
      ui = appendAssistantBubble(assistantMsg, true, false);
      startTyping();
    };

    const handleEvent = (rawEvent) => {
      let name = "message";
      let dataLine = "";
      for (const line of rawEvent.split("\n")) {
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLine += line.slice(5).trim();
      }
      if (!dataLine) return;
      const payload = JSON.parse(dataLine);

      if (name === "meta") {
        assistantMsg.english_query = payload.english_query || "";
        assistantMsg.sources = payload.sources || [];
        assistantMsg.reranked = Boolean(payload.reranked);
        assistantMsg.is_amharic = Boolean(payload.is_amharic);
      } else if (name === "delta") {
        assistantMsg.answer += payload.text || "";
        ensureBubble();
        if (assistantMsg.is_amharic) {
          ui.bubble.lang = "am";
          ui.bubble.setAttribute("translate", "no");
        }
      } else if (name === "error") {
        throw new Error(payload.detail || "The assistant could not answer.");
      }
    };

    try {
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let sep;
        while ((sep = buffer.indexOf("\n\n")) >= 0) {
          const rawEvent = buffer.slice(0, sep);
          buffer = buffer.slice(sep + 2);
          handleEvent(rawEvent);
        }
      }
    } finally {
      streamDone = true; // lets the typewriter finish and stop, even after an error
    }

    ensureBubble();
    session.messages.push(assistantMsg);
    saveState();
  } catch (err) {
    stopRetrievingAnimation();
    loadingRow.remove();

    const errMsg = {
      role: "assistant",
      answer: `Error: ${err.message}`,
      english_query: "",
      sources: [],
      reranked: false,
    };
    session.messages.push(errMsg);
    saveState();
    appendAssistantBubble(errMsg, true, false);
  } finally {
    sendBtn.disabled = false;
    questionInput.focus();
  }
});

applyPrefs();
renderActiveSession();