const API = "http://127.0.0.1:8765";
const chat = document.getElementById("chat");
const statusEl = document.getElementById("status");
const input = document.getElementById("q");
const send = document.getElementById("send");
let session = null;
let selection = "";
let lastPending = 0;

function esc(s) {
  return s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// Tiny, safe markdown: escape first, then **bold** and "- " / "* " bullet lists.
function md(text) {
  const lines = esc(text).split("\n");
  let html = "", inList = false;
  for (const raw of lines) {
    const line = raw.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
    const m = line.match(/^\s*[-*•]\s+(.*)/);
    if (m) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${m[1]}</li>`; continue; }
    if (inList) { html += "</ul>"; inList = false; }
    html += line.trim() ? `<div>${line}</div>` : "<div style='height:6px'></div>";
  }
  return html + (inList ? "</ul>" : "");
}

function render(s) {
  const fw = s.firewall || {};
  const masked = (s.masked || []).map(m => `${m.kind} → ${m.placeholder}`).join(", ") || "nothing sensitive";
  const kb = (s.knowledge || []).map(k => k.source).join(", ") || "none";
  statusEl.innerHTML = `Firewall: <b class="${fw.action}">${(fw.action || "").toUpperCase()}</b> · `
    + `Masked: ${esc(masked)} · Knowledge: ${esc(kb)}${s.provider ? " · Model: " + esc(s.provider) : ""}`;
  chat.innerHTML = `<div class="quote">“${esc(selection)}”</div>`
    + s.turns.filter((t, i) => !(i === 0 && t.role === "user"))
             .map(t => `<div class="msg ${t.role}">${md(t.text)}</div>`).join("");
  chat.scrollTop = chat.scrollHeight;
  const canChat = !s.blocked;
  input.disabled = send.disabled = !canChat;
}

async function call(path, body) {
  const r = await fetch(API + path, { method: "POST", headers: { "Content-Type": "application/json" },
                                       body: JSON.stringify(body) });
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}

async function explain(p) {
  if (!p || p.at === lastPending) return;
  lastPending = p.at;
  selection = p.text;
  session = null;
  chat.innerHTML = `<div class="quote">“${esc(selection)}”</div><div class="msg assistant">Intent is checking safety, masking personal data and explaining…</div>`;
  statusEl.textContent = "Working…";
  input.disabled = send.disabled = true;
  try {
    session = await call("/explain", { text: p.text, context: p.context, source: p.source });
    render(session);
  } catch (e) {
    chat.innerHTML += `<div class="msg assistant">⚠ ${esc(e.message)}<br>Is the Intent app running on this PC?</div>`;
    statusEl.textContent = "Could not reach Intent.";
  }
}

document.getElementById("f").addEventListener("submit", async e => {
  e.preventDefault();
  const q = input.value.trim();
  if (!q || !session) return;
  input.value = "";
  input.disabled = send.disabled = true;
  chat.innerHTML += `<div class="msg user">${md(q)}</div><div class="msg assistant">…</div>`;
  chat.scrollTop = chat.scrollHeight;
  try {
    session = await call("/chat", { id: session.id, message: q });
    render(session);
  } catch (err) {
    chat.lastElementChild.innerHTML = "⚠ " + esc(err.message);
    input.disabled = send.disabled = false;
  }
});

chrome.storage.session.get("intentPending").then(r => explain(r.intentPending));
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "session" && changes.intentPending) explain(changes.intentPending.newValue);
});
