// Front end: load a dataset, send questions, render the agent's steps (code, table, chart) and answer.
const $ = (id) => document.getElementById(id);
let sessionId = null;
let busy = false;

const escapeHtml = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// Very small Python highlighter: comments, strings, keywords, numbers.
function highlight(code) {
  const tokens = /(#[^\n]*)|("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')|\b(def|return|for|in|if|else|elif|and|or|not|lambda|True|False|None|result)\b|\b(\d+(?:\.\d+)?(?:e\d+)?)\b/g;
  let out = "", last = 0, m;
  while ((m = tokens.exec(code))) {
    out += escapeHtml(code.slice(last, m.index));
    const cls = m[1] ? "com" : m[2] ? "str" : m[3] ? "kw" : "num";
    out += `<span class="${cls}">${escapeHtml(m[0])}</span>`;
    last = tokens.lastIndex;
  }
  return out + escapeHtml(code.slice(last));
}

// Only **bold** is rendered; everything else is escaped text.
const renderAnswer = (text) => escapeHtml(text).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/\n/g, "<br>");

function renderTable({ columns, rows, total_rows }) {
  const fmt = (v) => (typeof v === "number" ? v.toLocaleString("en-US", { maximumFractionDigits: 2 }) : escapeHtml(v ?? "—"));
  const head = columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("");
  const body = rows
    .map((r) => `<tr>${r.map((v) => `<td class="${typeof v === "number" ? "num" : ""}">${fmt(v)}</td>`).join("")}</tr>`)
    .join("");
  const note = total_rows > rows.length ? `<div class="table-note">Showing ${rows.length} of ${total_rows.toLocaleString()} rows</div>` : "";
  return `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>${note}`;
}

function renderStep(step, i) {
  const el = document.createElement("div");
  el.className = "step";
  const badge = step.ok ? `<span class="badge ok">✓ ran</span>` : `<span class="badge fail">✗ error</span>`;
  let html = `<div class="step-head"><span>Step ${i + 1}</span><span class="tool">run_pandas</span>
    <span class="purpose">${escapeHtml(step.purpose)}</span>${badge}</div>
    <pre class="code">${highlight(step.code)}</pre>`;
  if (!step.ok) html += `<div class="step-error">${escapeHtml(step.error)}</div>`;
  const parts = [];
  if (step.chart_png) parts.push(`<img class="chart" alt="Chart drawn by the agent" src="data:image/png;base64,${step.chart_png}">`);
  if (step.table) {
    // With a chart, the table is one click away so the chart and answer stay in view.
    parts.push(step.chart_png
      ? `<details class="table-toggle"><summary>Show table (${step.table.total_rows} rows)</summary>${renderTable(step.table)}</details>`
      : renderTable(step.table));
  }
  if (parts.length) html += `<div class="step-body">${parts.join("")}</div>`;
  el.innerHTML = html;
  return el;
}

function scrollDown() {
  const t = $("thread");
  t.scrollTop = t.scrollHeight;
  if (window.matchMedia("(max-width: 820px)").matches) window.scrollTo({ top: document.body.scrollHeight });
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

function showDataset(ds) {
  sessionId = ds.session_id;
  $("dataset-info").hidden = false;
  $("upload-error").hidden = true;
  $("ds-name").textContent = ds.name;
  $("ds-meta").textContent = `${ds.rows.toLocaleString()} rows · ${ds.columns.length} columns`;
  $("columns").innerHTML = ds.columns
    .map((c) => `<li><span>${escapeHtml(c.name)}</span><code>${escapeHtml(c.dtype)}</code></li>`)
    .join("");
  $("preview").innerHTML = renderTable({ ...ds.preview, total_rows: ds.preview.rows.length });
  $("suggestions").innerHTML = ds.suggestions.map((s) => `<button class="chip" type="button">${escapeHtml(s)}</button>`).join("");
  $("question").disabled = false;
  $("ask-btn").disabled = false;
  $("question").placeholder = "e.g. Which region had the highest revenue?";
  $("thread").querySelectorAll(".msg-user, .msg-agent").forEach((n) => n.remove());
  $("empty").hidden = false;
  $("empty").querySelector("h2").textContent = `${ds.name} is loaded`;
  $("empty").querySelector("p").textContent = "Pick a suggestion below or type your own question.";
}

async function loadSample() {
  try { showDataset(await api("/api/sample", { method: "POST" })); } catch (e) { showError(e); }
}

async function uploadFile(file) {
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  try { showDataset(await api("/api/upload", { method: "POST", body: form })); } catch (e) { showError(e); }
}

function showError(e) {
  $("upload-error").textContent = e.message;
  $("upload-error").hidden = false;
}

async function ask(question) {
  if (!sessionId || busy || !question.trim()) return;
  busy = true;
  $("ask-btn").disabled = true;
  $("empty").hidden = true;
  const user = document.createElement("div");
  user.className = "msg-user";
  user.textContent = question;
  $("thread").append(user);

  const agent = document.createElement("div");
  agent.className = "msg-agent";
  agent.innerHTML = `<div class="thinking"><span class="dots"><span></span><span></span><span></span></span>Writing and running pandas code…</div>`;
  $("thread").append(agent);
  scrollDown();

  try {
    const data = await api("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, question }),
    });
    agent.innerHTML = "";
    data.steps.forEach((s, i) => agent.append(renderStep(s, i)));
    const answer = document.createElement("div");
    answer.className = "answer";
    answer.innerHTML = renderAnswer(data.answer);
    agent.append(answer);
    agent.querySelectorAll("img").forEach((img) => img.addEventListener("load", scrollDown));
  } catch (e) {
    agent.innerHTML = `<div class="answer" style="border-color:var(--red)">${escapeHtml(e.message)}</div>`;
  } finally {
    busy = false;
    $("ask-btn").disabled = false;
    scrollDown();
  }
}

$("sample-btn").addEventListener("click", loadSample);
$("file").addEventListener("change", (e) => uploadFile(e.target.files[0]));
const drop = $("drop");
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => uploadFile(e.dataTransfer.files[0]));
$("suggestions").addEventListener("click", (e) => {
  if (e.target.classList.contains("chip")) ask(e.target.textContent);
});
$("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("question").value;
  $("question").value = "";
  ask(q);
});

api("/api/status").then((s) => {
  const pill = $("status");
  if (s.demo) {
    pill.textContent = "Demo mode: scripted AI replies";
    pill.className = "pill demo";
  } else {
    pill.textContent = `${s.provider} · ${s.model}`;
    pill.className = "pill live";
  }
}).catch(() => { $("status").textContent = "Server offline"; });
