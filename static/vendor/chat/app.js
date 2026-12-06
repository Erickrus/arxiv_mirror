"use strict";
const PID = window.PAPER_ID;
const log = document.getElementById("log");
const input = document.getElementById("input");
const sendBtn = document.getElementById("send");

mermaid.initialize({ startOnLoad: false, theme: "default", securityLevel: "loose" });

function esc(s) {
  return (s || "").replace(/[&<>"]/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// Render markdown into a container, then run mermaid + MathJax over it.
let mermaidSeq = 0;
async function renderMarkdown(el, text) {
  el.innerHTML = marked.parse(text || "", { gfm: true, breaks: true });
  // turn ```mermaid code blocks into live diagrams
  const blocks = el.querySelectorAll("pre > code.language-mermaid");
  for (const code of blocks) {
    const src = code.textContent;
    const holder = document.createElement("div");
    holder.className = "mermaid";
    try {
      const id = "mmd" + (mermaidSeq++);
      const { svg } = await mermaid.render(id, src);
      holder.innerHTML = svg;
    } catch (e) {
      holder.textContent = "mermaid error: " + e.message;
    }
    code.parentElement.replaceWith(holder);
  }
  if (window.MathJax && MathJax.typesetPromise) {
    try { await MathJax.typesetPromise([el]); } catch (e) {}
  }
}

function msgShell(role, index) {
  const wrap = document.createElement("div");
  wrap.className = "msg " + role;
  const head = document.createElement("div");
  head.className = "role";
  head.innerHTML = "<span>" + (role === "user" ? "You" : "Agent") + "</span>";
  if (index !== undefined) {
    const del = document.createElement("button");
    del.className = "del"; del.title = "Delete this entry"; del.textContent = "🗑";
    del.onclick = () => deleteEntry(index, wrap);
    head.appendChild(del);
  }
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  wrap.appendChild(head); wrap.appendChild(bubble);
  log.appendChild(wrap);
  return { wrap, bubble };
}

function toolEl(t) {
  const d = document.createElement("details");
  d.className = "tool"; d.dataset.id = t.id || "";
  updateTool(d, t);
  return d;
}
function updateTool(d, t) {
  const title = t.title || t.kind || "tool";
  const st = t.status || "";
  d.querySelectorAll(":scope > summary").forEach(s => s.remove());
  const sum = document.createElement("summary");
  sum.innerHTML = "🔧 " + esc(title) +
    '<span class="tool-status s-' + esc(st) + '">' + esc(st) + "</span>";
  d.prepend(sum);
  let body = d.querySelector(".body");
  if (!body) { body = document.createElement("div"); body.className = "body"; d.appendChild(body); }
  let html = "";
  if (t.input && Object.keys(t.input).length)
    html += "<pre>" + esc(JSON.stringify(t.input, null, 2)) + "</pre>";
  if (t.output) html += "<pre>" + esc(t.output) + "</pre>";
  body.innerHTML = html;
}

function scrollDown() { window.scrollTo(0, document.body.scrollHeight); }

// ── render a stored assistant turn (thought + tools + text) ──
async function renderAssistant(bubble, m) {
  bubble.innerHTML = "";
  if (m.thought) {
    const th = document.createElement("div");
    th.className = "thought"; th.textContent = m.thought;
    bubble.appendChild(th);
  }
  for (const t of (m.tools || [])) bubble.appendChild(toolEl(t));
  const textEl = document.createElement("div");
  bubble.appendChild(textEl);
  await renderMarkdown(textEl, m.text || "");
}

// ── load persisted history ──
async function loadHistory() {
  const r = await fetch(`/chat/${PID}/history`);
  const data = await r.json();
  log.innerHTML = "";
  if (!data.messages || !data.messages.length) {
    log.innerHTML = '<div class="empty">No messages yet. Ask something about the paper.</div>';
    return;
  }
  for (let i = 0; i < data.messages.length; i++) {
    const m = data.messages[i];
    const { bubble } = msgShell(m.role, i);
    if (m.role === "user") bubble.textContent = m.text;
    else await renderAssistant(bubble, m);
  }
  scrollDown();
}

async function deleteEntry(index, wrap) {
  if (!confirm("Delete this entry from the history?")) return;
  const r = await fetch(`/chat/${PID}/history?i=${index}`, { method: "DELETE" });
  if (r.ok) loadHistory();  // reindex
}

document.getElementById("reset").onclick = async () => {
  if (!confirm("Reset this conversation? The exported text and images are kept, " +
               "but the chat history and opencode session are cleared.")) return;
  await fetch(`/chat/${PID}/session`, { method: "DELETE" });
  loadHistory();
};

// ── send + live stream ──
let streaming = false;
async function send() {
  const text = input.value.trim();
  if (!text || streaming) return;
  input.value = "";
  streaming = true; sendBtn.disabled = true;

  const empty = log.querySelector(".empty"); if (empty) empty.remove();
  msgShell("user").bubble.textContent = text;

  const { bubble } = msgShell("assistant");
  const live = { thought: null, text: "", textEl: null, tools: {} };
  const thinking = document.createElement("div");
  thinking.className = "thought"; thinking.textContent = "…";
  bubble.appendChild(thinking);

  const es = new EventSource(`/chat/${PID}/stream`);
  let typesetTimer = null;
  const scheduleRender = () => {
    clearTimeout(typesetTimer);
    typesetTimer = setTimeout(() => renderMarkdown(live.textEl, live.text), 120);
  };

  es.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    if (ev.type === "thought") {
      if (!live.thought) {
        live.thought = document.createElement("div");
        live.thought.className = "thought";
        bubble.insertBefore(live.thought, bubble.firstChild);
      }
      live.thought.textContent += ev.text;
    } else if (ev.type === "tool") {
      let d = live.tools[ev.id];
      if (!d) { d = toolEl(ev); live.tools[ev.id] = d;
                if (live.textEl) bubble.insertBefore(d, live.textEl); else bubble.appendChild(d); }
      else updateTool(d, ev);
    } else if (ev.type === "text") {
      if (thinking.parentElement) thinking.remove();
      if (!live.textEl) { live.textEl = document.createElement("div"); bubble.appendChild(live.textEl); }
      live.text += ev.text;
      scheduleRender();
    } else if (ev.type === "done") {
      es.close(); streaming = false; sendBtn.disabled = false;
      if (thinking.parentElement) thinking.remove();
      if (live.textEl) renderMarkdown(live.textEl, live.text);
      scrollDown();
    }
    scrollDown();
  };
  es.onerror = () => { es.close(); streaming = false; sendBtn.disabled = false; };

  // fire the actual prompt (response streams over the EventSource above)
  fetch(`/chat/${PID}/message`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  }).catch(() => {});
}

sendBtn.onclick = send;
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
});
input.addEventListener("input", () => {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 180) + "px";
});

// ── PDF pane: toggle + drag-resize ──
const togglePdf = document.getElementById("toggle-pdf");
if (togglePdf) {
  const KEY = "paperChatHidePdf";
  if (localStorage.getItem(KEY) === "1") {
    document.body.classList.add("nopdf"); togglePdf.textContent = "Show paper";
  }
  togglePdf.onclick = () => {
    const hidden = document.body.classList.toggle("nopdf");
    togglePdf.textContent = hidden ? "Show paper" : "Hide paper";
    localStorage.setItem(KEY, hidden ? "1" : "0");
  };
}
const drag = document.getElementById("drag");
const pdfPane = document.getElementById("pdf-pane");
if (drag && pdfPane) {
  let dragging = false;
  const frame = pdfPane.querySelector("iframe");
  drag.addEventListener("mousedown", () => {
    dragging = true; document.body.style.userSelect = "none";
    frame.style.pointerEvents = "none";  // let drag win over the iframe
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const pct = Math.min(80, Math.max(20, (e.clientX / window.innerWidth) * 100));
    pdfPane.style.width = pct + "%";
  });
  window.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false; document.body.style.userSelect = ""; frame.style.pointerEvents = "";
  });
}

loadHistory();

