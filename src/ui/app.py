import json
import os
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel
import uvicorn

from src.rag.chain import (
    _invoke_with_backoff,
    format_docs,
    get_llm,
    is_amharic,
    rerank_with_llm,
    rewrite_to_english,
)
from src.rag.tools import SLETAX_TOOLS, TOOL_MAP
from src.rag.vectorstore import get_hybrid_retriever

app = FastAPI(title="SleTax — Ethiopian Income Tax Assistant")


class HistoryTurn(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str
    history: list[HistoryTurn] = []
    user_context: str = ""
    use_reranker: bool = False


def _message_to_text(msg) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
            elif hasattr(item, "text"):
                parts.append(str(item.text))
        return "".join(parts)
    return str(content or "")


def _sse_event(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def stream_sletax_events(req: ChatRequest):
    question = (req.message or "").strip()
    if not question:
        yield _sse_event({"type": "error", "message": "Please enter a question."})
        return

    try:
        yield _sse_event({"type": "status", "text": "Initializing SleTax…"})
        llm = get_llm()
        retriever = get_hybrid_retriever()

        amharic = is_amharic(question)
        if amharic:
            yield _sse_event({"type": "status", "text": "Translating Amharic query…"})
            english_query = rewrite_to_english(question, llm)
        else:
            english_query = question

        yield _sse_event({
            "type": "status",
            "text": f"Searching Proclamation 979/2016: {english_query}",
        })
        candidate_k = 10 if req.use_reranker else 5
        docs = retriever.search(english_query, k=candidate_k)

        if req.use_reranker:
            yield _sse_event({"type": "status", "text": "Reranking candidate articles…"})
            docs = rerank_with_llm(english_query, docs, llm, top_k=5)

        context = format_docs(docs)
        language_rule = (
            "Write your response in clear, natural Amharic while keeping article citations "
            "like [Article 19] or [Article 11(1)] and keeping all Birr amounts, percentages, "
            "and numbers exact."
            if amharic
            else "Write your response in clear English, citing article numbers inline like [Article 19]."
        )

        system_prompt = (
            "You are SleTax, a legal reference assistant for Ethiopia's Federal Income Tax "
            "Proclamation No. 979/2016.\n"
            "Rules:\n"
            "1. Answer ONLY using the retrieved proclamation excerpts, deterministic calculation "
            "tool outputs, and prior conversation context when helpful.\n"
            "2. Whenever a user asks to calculate tax or gives specific Birr income/profit/rental/"
            "dividend/capital-gain amounts to compute tax, call the appropriate calculator tool "
            "instead of doing mental math.\n"
            f"3. {language_rule}\n"
            "4. Format responses cleanly using Markdown (headings, bullet points, or compact tables "
            "when comparing brackets/figures).\n"
            "5. Quote tax rates, thresholds, brackets, time limits, and tool results accurately, "
            "including any statutory disclaimer from the tool.\n"
            "6. If the retrieved excerpts do not cover the question or depend on regulations/directives "
            "not shown, state that clearly.\n"
            "7. Legal reference information only—not formal or binding tax advice."
        )

        messages = [SystemMessage(content=system_prompt)]

        for turn in req.history[-8:]:
            role = (turn.role or "").lower()
            text = (turn.content or "").strip()
            if not text:
                continue
            if role == "user":
                messages.append(HumanMessage(content=text))
            elif role == "assistant":
                messages.append(AIMessage(content=text))

        human_prompt = (
            f"Optional user situation: {(req.user_context or '').strip() or 'None provided'}\n\n"
            f"Retrieved Proclamation Excerpts:\n{context}\n\n"
            f"Current Question: {question}\n"
            f"English Search Query: {english_query}"
        )
        messages.append(HumanMessage(content=human_prompt))

        llm_with_tools = llm.bind_tools(SLETAX_TOOLS)
        tool_calls_used: list[dict] = []

        yield _sse_event({"type": "status", "text": "Checking rules & calculation tools…"})

        final_text = ""
        for _ in range(3):
            ai_msg = _invoke_with_backoff(llm_with_tools, messages)
            if isinstance(ai_msg, AIMessage) and ai_msg.tool_calls:
                messages.append(ai_msg)
                for tc in ai_msg.tool_calls:
                    t_name = tc.get("name", "")
                    t_args = tc.get("args", {})
                    t_id = tc.get("id", t_name)
                    yield _sse_event({"type": "status", "text": f"Running {t_name}…"})
                    tool_fn = TOOL_MAP.get(t_name)
                    result_obj = (
                        tool_fn.invoke(t_args)
                        if tool_fn is not None
                        else {"error": f"Unknown tool: {t_name}"}
                    )
                    tool_calls_used.append({
                        "tool": t_name,
                        "args": t_args,
                        "result": result_obj,
                    })
                    messages.append(
                        ToolMessage(
                            content=json.dumps(result_obj, ensure_ascii=False),
                            tool_call_id=t_id,
                        )
                    )
                continue

            final_text = _message_to_text(ai_msg).strip()
            break

        if not final_text:
            last_msg = _invoke_with_backoff(llm, messages)
            final_text = _message_to_text(last_msg).strip()

        chunk_size = 28
        for i in range(0, len(final_text), chunk_size):
            yield _sse_event({"type": "token", "delta": final_text[i : i + chunk_size]})

        sources = [
            {
                "chunk_id": d.metadata.get("chunk_id"),
                "article_number": d.metadata.get("article_number"),
                "title": d.metadata.get("title"),
                "page": d.metadata.get("page"),
                "snippet": d.page_content[:240].replace("\n", " ") + ("..." if len(d.page_content) > 240 else ""),
            }
            for d in docs
        ]

        yield _sse_event({
            "type": "done",
            "english_query": english_query,
            "is_amharic": amharic,
            "reranked": req.use_reranker,
            "tool_calls": tool_calls_used,
            "sources": sources,
        })

    except Exception as exc:
        yield _sse_event({"type": "error", "message": str(exc)})


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SleTax — Ethiopian Income Tax Assistant</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=Noto+Sans+Ethiopic:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
  <style>
    :root {
      --bg: #121316;
      --rail: #17191d;
      --surface: #1e2127;
      --surface-hover: #262a31;
      --border: #2d323b;
      --text: #eef1f5;
      --muted: #9aa2b1;
      --accent: #34d399;
      --accent-ink: #062e20;
      --accent-soft: rgba(52, 211, 153, 0.12);
      --accent-border: rgba(52, 211, 153, 0.28);
      --amber: #fbbf24;
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: 'Plus Jakarta Sans', 'Noto Sans Ethiopic', -apple-system, sans-serif;
      height: 100vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }

    code, pre, .mono {
      font-family: 'IBM Plex Mono', 'Noto Sans Ethiopic', monospace;
    }

    /* Top Bar */
    .topbar {
      height: 56px;
      padding: 0 20px;
      border-bottom: 1px solid var(--border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      background: var(--bg);
      flex-shrink: 0;
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .wordmark {
      font-size: 1.35rem;
      font-weight: 800;
      letter-spacing: -0.03em;
    }
    .wordmark .tax { color: var(--accent); }
    .wordmark .dot { color: var(--amber); }

    .badge {
      font-size: 0.72rem;
      font-weight: 600;
      color: var(--accent);
      background: var(--accent-soft);
      border: 1px solid var(--accent-border);
      padding: 3px 9px;
      border-radius: 999px;
    }

    .topbar-actions {
      display: flex;
      gap: 8px;
    }

    .btn {
      font-family: inherit;
      font-size: 0.8rem;
      font-weight: 600;
      padding: 7px 13px;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      cursor: pointer;
      transition: background 0.15s, border-color 0.15s;
    }
    .btn:hover { background: var(--surface-hover); border-color: #424954; }
    .btn.primary {
      background: var(--accent);
      color: var(--accent-ink);
      border-color: var(--accent);
    }
    .btn.primary:hover { filter: brightness(1.05); }

    /* Main Layout */
    .app-body {
      flex: 1;
      display: flex;
      min-height: 0;
    }

    /* Left Sidebar: Chat Sessions */
    .sidebar {
      width: 248px;
      background: var(--rail);
      border-right: 1px solid var(--border);
      padding: 14px 10px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      flex-shrink: 0;
    }

    .section-label {
      font-size: 0.7rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--muted);
      padding: 0 8px;
    }

    .thread-list {
      flex: 1;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }

    .thread-btn {
      width: 100%;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding: 8px 10px;
      border-radius: 9px;
      border: 1px solid transparent;
      background: transparent;
      color: var(--muted);
      font-family: inherit;
      font-size: 0.82rem;
      text-align: left;
      cursor: pointer;
    }
    .thread-btn:hover { background: var(--surface); color: var(--text); }
    .thread-btn.active {
      background: var(--surface);
      border-color: var(--border);
      color: var(--text);
      font-weight: 600;
    }
    .thread-title {
      flex: 1;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .thread-x {
      background: none;
      border: none;
      color: var(--muted);
      font-size: 0.78rem;
      cursor: pointer;
      padding: 2px 5px;
      border-radius: 5px;
    }
    .thread-x:hover { color: #f87171; background: rgba(248, 113, 113, 0.14); }

    /* Center Chat Column */
    .chat-main {
      flex: 1;
      display: flex;
      flex-direction: column;
      min-width: 0;
      max-width: 820px;
      margin: 0 auto;
      padding: 0 20px;
    }

    .messages {
      flex: 1;
      overflow-y: auto;
      padding: 24px 0 16px;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }

    .welcome {
      margin: auto 0;
      text-align: center;
      padding: 16px 8px;
    }

    .welcome h1 {
      margin: 0 0 8px;
      font-size: 1.75rem;
      font-weight: 800;
      letter-spacing: -0.025em;
    }

    .welcome p {
      margin: 0 auto 22px;
      max-width: 520px;
      color: var(--muted);
      font-size: 0.92rem;
      line-height: 1.55;
    }

    .starter-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
      max-width: 640px;
      margin: 0 auto;
    }

    @media (max-width: 640px) {
      .starter-grid { grid-template-columns: 1fr; }
      .sidebar { display: none; }
    }

    .starter-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 11px 13px;
      color: var(--text);
      font-family: inherit;
      font-size: 0.83rem;
      line-height: 1.4;
      text-align: left;
      cursor: pointer;
    }
    .starter-card:hover { border-color: var(--accent); background: var(--surface-hover); }

    .msg {
      display: flex;
      gap: 12px;
      align-items: flex-start;
    }
    .msg.user { justify-content: flex-end; }

    .user-bubble {
      background: var(--surface-hover);
      border: 1px solid var(--border);
      border-radius: 16px 16px 4px 16px;
      padding: 11px 16px;
      max-width: 75%;
      font-size: 0.92rem;
      line-height: 1.55;
      white-space: pre-wrap;
    }

    .ai-avatar {
      width: 30px;
      height: 30px;
      border-radius: 9px;
      background: var(--accent);
      color: var(--accent-ink);
      font-weight: 800;
      font-size: 0.85rem;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      margin-top: 2px;
    }

    .ai-bubble {
      flex: 1;
      min-width: 0;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 4px 16px 16px 16px;
      padding: 13px 17px;
      font-size: 0.93rem;
      line-height: 1.65;
    }

    .status-tag {
      display: inline-block;
      font-size: 0.76rem;
      font-weight: 600;
      color: var(--accent);
      background: var(--accent-soft);
      border: 1px solid var(--accent-border);
      padding: 3px 9px;
      border-radius: 999px;
      margin-bottom: 8px;
    }

    .prose p { margin: 0 0 10px; }
    .prose p:last-child { margin-bottom: 0; }
    .prose ul, .prose ol { margin: 6px 0 10px; padding-left: 20px; }
    .prose li { margin-bottom: 4px; }
    .prose table {
      width: 100%;
      border-collapse: collapse;
      margin: 10px 0;
      font-size: 0.84rem;
    }
    .prose th, .prose td {
      border: 1px solid var(--border);
      padding: 6px 10px;
      text-align: left;
    }
    .prose th { background: var(--surface-hover); }
    .prose code {
      background: var(--surface-hover);
      padding: 2px 5px;
      border-radius: 5px;
      font-size: 0.84em;
    }

    /* Composer */
    .composer-box {
      padding: 8px 0 14px;
      flex-shrink: 0;
    }

    .composer {
      display: flex;
      align-items: flex-end;
      gap: 10px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 9px 11px 9px 15px;
    }
    .composer:focus-within { border-color: var(--accent); }

    textarea#promptInput {
      flex: 1;
      background: transparent;
      border: none;
      outline: none;
      color: var(--text);
      font-family: inherit;
      font-size: 0.92rem;
      line-height: 1.45;
      resize: none;
      max-height: 140px;
      padding: 3px 0;
    }

    button#sendBtn {
      background: var(--accent);
      color: var(--accent-ink);
      border: none;
      border-radius: 11px;
      padding: 8px 16px;
      font-family: inherit;
      font-size: 0.84rem;
      font-weight: 700;
      cursor: pointer;
    }
    button#sendBtn:disabled { opacity: 0.45; cursor: not-allowed; }

    .disclaimer {
      text-align: center;
      font-size: 0.72rem;
      color: var(--muted);
      padding-top: 6px;
    }

    /* Right Drawer: Context & Inspector */
    .drawer {
      width: 320px;
      background: var(--rail);
      border-left: 1px solid var(--border);
      padding: 14px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 12px;
      flex-shrink: 0;
    }
    .drawer.hidden { display: none; }

    .box {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px;
    }

    .box-title {
      font-size: 0.72rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--accent);
      margin-bottom: 8px;
    }

    .box label {
      display: block;
      font-size: 0.78rem;
      color: var(--muted);
      margin-bottom: 5px;
    }

    .box textarea {
      width: 100%;
      background: var(--bg);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 7px 9px;
      font-family: inherit;
      font-size: 0.82rem;
      resize: vertical;
    }

    .check-row {
      display: flex;
      align-items: center;
      gap: 7px;
      margin-top: 8px;
      font-size: 0.8rem;
    }

    .kv-card {
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 10px;
      margin-bottom: 7px;
      font-size: 0.78rem;
    }
    .kv-card:last-child { margin-bottom: 0; }
    .kv-line {
      display: flex;
      justify-content: space-between;
      gap: 8px;
      padding: 2px 0;
    }
    .kv-k { color: var(--muted); }
    .kv-v { font-weight: 600; text-align: right; }

    .empty-hint { font-size: 0.78rem; color: var(--muted); }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="brand">
      <div class="wordmark">Sle<span class="tax">Tax</span><span class="dot">.</span></div>
      <span class="badge">Proclamation 979/2016 • EN / አማ</span>
    </div>
    <div class="topbar-actions">
      <button class="btn primary" id="newChatBtn">+ New Chat</button>
      <button class="btn" id="toggleDrawerBtn">Inspector</button>
    </div>
  </header>

  <div class="app-body">
    <aside class="sidebar">
      <div class="section-label">Chats</div>
      <div class="thread-list" id="threadList"></div>
    </aside>

    <main class="chat-main">
      <div class="messages" id="messages"></div>

      <div class="composer-box">
        <div class="composer">
          <textarea id="promptInput" rows="1" placeholder="Ask in English or አማርኛ…"></textarea>
          <button id="sendBtn" type="button">Send</button>
        </div>
        <div class="disclaimer">
          Grounded in Proclamation No. 979/2016 (reference only, not formal tax advice). Later amendments like Proclamation No. 1395/2025 may affect current rules.
        </div>
      </div>
    </main>

    <aside class="drawer" id="drawer">
      <div class="box">
        <div class="box-title">Context &amp; Options</div>
        <label for="userContextInput">User Situation (optional)</label>
        <textarea id="userContextInput" rows="2" placeholder="e.g., Monthly salary earner, sole proprietor, or PLC…"></textarea>
        <div class="check-row">
          <input type="checkbox" id="rerankerCheck" />
          <label for="rerankerCheck" style="margin:0;color:var(--text);cursor:pointer;">Enable LLM Reranker</label>
        </div>
      </div>

      <div class="box">
        <div class="box-title">Calculator Output</div>
        <div id="calcOutput"><span class="empty-hint">No calculation tool invoked yet.</span></div>
      </div>

      <div class="box">
        <div class="box-title">Retrieved Articles</div>
        <div id="sourcesOutput"><span class="empty-hint">No articles retrieved yet.</span></div>
      </div>
    </aside>
  </div>

  <script>
    const STORAGE_KEY = "sletax_chats_v2";
    let memoryFallback = null;
    let threads = [];
    let activeId = null;
    let busy = false;

    const threadListEl = document.getElementById("threadList");
    const messagesEl = document.getElementById("messages");
    const promptInput = document.getElementById("promptInput");
    const sendBtn = document.getElementById("sendBtn");
    const calcOutput = document.getElementById("calcOutput");
    const sourcesOutput = document.getElementById("sourcesOutput");

    function createSession() {
      return {
        id: "chat_" + Date.now() + "_" + Math.random().toString(36).slice(2, 6),
        title: "New chat",
        messages: [],
        toolCalls: [],
        sources: [],
      };
    }

    function persistState() {
      memoryFallback = JSON.stringify(threads);
      try {
        localStorage.setItem(STORAGE_KEY, memoryFallback);
      } catch (_) {}
    }

    function restoreState() {
      let raw = memoryFallback;
      try {
        const saved = localStorage.getItem(STORAGE_KEY);
        if (saved) raw = saved;
      } catch (_) {}

      if (raw) {
        try {
          const parsed = JSON.parse(raw);
          if (Array.isArray(parsed) && parsed.length > 0) {
            threads = parsed;
            activeId = threads[0].id;
            return;
          }
        } catch (_) {}
      }

      const initial = createSession();
      threads = [initial];
      activeId = initial.id;
    }

    function currentThread() {
      return threads.find(t => t.id === activeId) || threads[0];
    }

    function startNewChat() {
      if (busy) return;
      const fresh = createSession();
      threads.unshift(fresh);
      activeId = fresh.id;
      persistState();
      renderThreads();
      renderMessages();
      renderInspector([], []);
      promptInput.focus();
    }

    function switchThread(id) {
      if (busy || id === activeId) return;
      activeId = id;
      persistState();
      renderThreads();
      renderMessages();
      const t = currentThread();
      renderInspector(t.toolCalls || [], t.sources || []);
    }

    function removeThread(e, id) {
      e.stopPropagation();
      if (busy) return;
      threads = threads.filter(t => t.id !== id);
      if (threads.length === 0) {
        const fresh = createSession();
        threads = [fresh];
      }
      if (!threads.some(t => t.id === activeId)) {
        activeId = threads[0].id;
      }
      persistState();
      renderThreads();
      renderMessages();
      const t = currentThread();
      renderInspector(t.toolCalls || [], t.sources || []);
    }

    function renderThreads() {
      threadListEl.innerHTML = "";
      for (const t of threads) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "thread-btn" + (t.id === activeId ? " active" : "");
        btn.onclick = () => switchThread(t.id);

        const span = document.createElement("span");
        span.className = "thread-title";
        span.textContent = t.title || "New chat";

        const del = document.createElement("button");
        del.type = "button";
        del.className = "thread-x";
        del.title = "Delete chat";
        del.textContent = "✕";
        del.onclick = (ev) => removeThread(ev, t.id);

        btn.appendChild(span);
        btn.appendChild(del);
        threadListEl.appendChild(btn);
      }
    }

    function toHtml(md) {
      if (window.marked) return marked.parse(md || "");
      return (md || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/\n/g, "<br>");
    }

    function renderWelcome() {
      messagesEl.innerHTML = `
        <div class="welcome">
          <h1>SleTax Assistant</h1>
          <p>Ask questions or calculate taxes under Ethiopia's Federal Income Tax Proclamation No. 979/2016 in English or Amharic.</p>
          <div class="starter-grid">
            <button type="button" class="starter-card" data-q="Calculate the monthly employment income tax on 25,000 Birr.">Calculate the monthly employment income tax on 25,000 Birr.</button>
            <button type="button" class="starter-card" data-q="What are the corporate business income tax rates for bodies?">What are the corporate business income tax rates for bodies?</button>
            <button type="button" class="starter-card" data-q="የድርጅቶች የንግድ ትርፍ ግብር መጠን ስንት ነው?">የድርጅቶች የንግድ ትርፍ ግብር መጠን ስንት ነው?</button>
            <button type="button" class="starter-card" data-q="ከቤት ኪራይ የሚገኝ ገቢ ግብር እንዴት ይሰላል?">ከቤት ኪራይ የሚገኝ ገቢ ግብር እንዴት ይሰላል?</button>
          </div>
        </div>
      `;
      messagesEl.querySelectorAll(".starter-card").forEach(card => {
        card.addEventListener("click", () => {
          promptInput.value = card.getAttribute("data-q") || "";
          sendPrompt();
        });
      });
    }

    function renderMessages() {
      const t = currentThread();
      if (!t.messages || t.messages.length === 0) {
        renderWelcome();
        return;
      }
      messagesEl.innerHTML = "";
      for (const m of t.messages) {
        if (m.role === "user") {
          const row = document.createElement("div");
          row.className = "msg user";
          const bubble = document.createElement("div");
          bubble.className = "user-bubble";
          bubble.textContent = m.content;
          row.appendChild(bubble);
          messagesEl.appendChild(row);
        } else {
          const row = document.createElement("div");
          row.className = "msg";
          row.innerHTML = `
            <div class="ai-avatar">S</div>
            <div class="ai-bubble"><div class="prose">${toHtml(m.content)}</div></div>
          `;
          messagesEl.appendChild(row);
        }
      }
      messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    function renderInspector(toolCalls, sources) {
      if (toolCalls && toolCalls.length > 0) {
        calcOutput.innerHTML = "";
        for (const tc of toolCalls) {
          const card = document.createElement("div");
          card.className = "kv-card";
          let html = `<div style="font-weight:700;color:var(--accent);margin-bottom:4px;">${tc.tool}</div>`;
          const res = tc.result || {};
          for (const [k, v] of Object.entries(res)) {
            if (k === "disclaimer") continue;
            html += `<div class="kv-line"><span class="kv-k">${k.replace(/_/g, " ")}</span><span class="kv-v mono">${v}</span></div>`;
          }
          card.innerHTML = html;
          calcOutput.appendChild(card);
        }
      } else {
        calcOutput.innerHTML = `<span class="empty-hint">No calculation tool invoked yet.</span>`;
      }

      if (sources && sources.length > 0) {
        sourcesOutput.innerHTML = "";
        for (const s of sources) {
          const card = document.createElement("div");
          card.className = "kv-card";
          card.innerHTML = `
            <div style="font-weight:700;">Article ${s.article_number} — ${s.title || ""}</div>
            <div style="font-size:0.72rem;color:var(--accent);margin:2px 0 4px;">Page ${s.page || "?"}</div>
            <div style="color:var(--muted);line-height:1.38;">${s.snippet || ""}</div>
          `;
          sourcesOutput.appendChild(card);
        }
      } else {
        sourcesOutput.innerHTML = `<span class="empty-hint">No articles retrieved yet.</span>`;
      }
    }

    function autoGrow() {
      promptInput.style.height = "auto";
      promptInput.style.height = Math.min(promptInput.scrollHeight, 140) + "px";
    }

    promptInput.addEventListener("input", autoGrow);
    promptInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendPrompt();
      }
    });

    async function sendPrompt() {
      if (busy) return;
      const text = promptInput.value.trim();
      if (!text) return;

      const thread = currentThread();
      const historyPayload = thread.messages.slice(-8);

      if (thread.messages.length === 0) {
        thread.title = text.slice(0, 38) + (text.length > 38 ? "…" : "");
      }
      thread.messages.push({ role: "user", content: text });
      persistState();
      renderThreads();
      renderMessages();

      promptInput.value = "";
      autoGrow();
      busy = true;
      sendBtn.disabled = true;

      const aiRow = document.createElement("div");
      aiRow.className = "msg";
      aiRow.innerHTML = `
        <div class="ai-avatar">S</div>
        <div class="ai-bubble">
          <div class="status-tag" id="liveStatus">Working…</div>
          <div class="prose" id="liveProse"></div>
        </div>
      `;
      messagesEl.appendChild(aiRow);
      messagesEl.scrollTop = messagesEl.scrollHeight;

      const statusEl = aiRow.querySelector("#liveStatus");
      const proseEl = aiRow.querySelector("#liveProse");
      let replyText = "";

      try {
        const res = await fetch("/api/chat/stream", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            message: text,
            history: historyPayload,
            user_context: document.getElementById("userContextInput").value,
            use_reranker: document.getElementById("rerankerCheck").checked,
          }),
        });

        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const parts = buffer.split("\n\n");
          buffer = parts.pop() || "";

          for (const part of parts) {
            if (!part.startsWith("data: ")) continue;
            const ev = JSON.parse(part.slice(6));
            if (ev.type === "status") {
              statusEl.textContent = ev.text;
            } else if (ev.type === "token") {
              statusEl.style.display = "none";
              replyText += ev.delta;
              proseEl.innerHTML = toHtml(replyText);
              messagesEl.scrollTop = messagesEl.scrollHeight;
            } else if (ev.type === "error") {
              statusEl.style.display = "none";
              replyText = "Error: " + ev.message;
              proseEl.innerHTML = toHtml(replyText);
            } else if (ev.type === "done") {
              statusEl.style.display = "none";
              thread.toolCalls = ev.tool_calls || [];
              thread.sources = ev.sources || [];
              renderInspector(thread.toolCalls, thread.sources);
            }
          }
        }
      } catch (err) {
        statusEl.style.display = "none";
        replyText = "Connection error: " + err.message;
        proseEl.innerHTML = toHtml(replyText);
      } finally {
        thread.messages.push({ role: "assistant", content: replyText });
        persistState();
        renderMessages();
        busy = false;
        sendBtn.disabled = false;
        promptInput.focus();
      }
    }

    sendBtn.addEventListener("click", sendPrompt);
    document.getElementById("newChatBtn").addEventListener("click", startNewChat);
    document.getElementById("toggleDrawerBtn").addEventListener("click", () => {
      document.getElementById("drawer").classList.toggle("hidden");
    });

    restoreState();
    renderThreads();
    renderMessages();
    const startThread = currentThread();
    renderInspector(startThread.toolCalls || [], startThread.sources || []);
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index():
    return HTML_PAGE


@app.post("/api/chat/stream")
def chat_stream(req: ChatRequest):
    return StreamingResponse(
        stream_sletax_events(req),
        media_type="text/event-stream",
    )


if __name__ == "__main__":
    port = int(os.getenv("GRADIO_SERVER_PORT", "7860"))
    uvicorn.run(app, host="127.0.0.1", port=port)