/* RepoMind Web Playground */

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

let indexed = false;

mermaid.initialize({
  startOnLoad: false,
  theme: "dark",
  themeVariables: {
    primaryColor: "#141b26",
    primaryTextColor: "#e6eaf0",
    primaryBorderColor: "#00e5b8",
    lineColor: "#3d5168",
    secondaryColor: "#0d1119",
    tertiaryColor: "#1a2332",
  },
});

// --- API ---

async function api(path, body) {
  const res = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ repo: repo(), ...body }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function repo() {
  return $("#repo-input").value.trim() || ".";
}

// --- UI helpers ---

function showLoading(msg = "Working...") {
  $("#loading-text").textContent = msg;
  $("#loading").classList.add("show");
}

function hideLoading() {
  $("#loading").classList.remove("show");
}

function toast(msg, isError = false) {
  const el = document.createElement("div");
  el.className = `toast${isError ? " error" : ""}`;
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

function escapeHtml(s) {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderStats(data) {
  const s = data.stats;
  const edges = s.graph?.edges || {};
  $("#stats-panel").innerHTML = `
    <h3>${escapeHtml(data.repo.name)}</h3>
    <div class="stat-grid">
      <div class="stat-item"><div class="val">${s.files_seen}</div><div class="lbl">files</div></div>
      <div class="stat-item"><div class="val">${s.chunks}</div><div class="lbl">chunks</div></div>
      <div class="stat-item"><div class="val">${s.graph?.total_nodes || 0}</div><div class="lbl">nodes</div></div>
      <div class="stat-item"><div class="val">${s.seconds}s</div><div class="lbl">index time</div></div>
    </div>
    <div style="margin-top:0.6rem;font-size:0.72rem;color:var(--text-dim)">
      calls: ${edges.calls || 0} · imports: ${edges.imports || 0}
    </div>
  `;
  indexed = true;
}

function resultCard(item) {
  const c = item.chunk;
  return `
    <div class="result-card">
      <div class="result-header">
        <span class="path">${escapeHtml(c.file)}:${c.start_line}-${c.end_line}</span>
        <span>
          <span class="badge">${escapeHtml(item.why)}</span>
          <span class="meta">${escapeHtml(c.kind)} ${escapeHtml(c.name)} · ${item.score.toFixed(2)}</span>
        </span>
      </div>
      <div class="result-body"><pre>${escapeHtml(c.text)}</pre></div>
    </div>
  `;
}

function renderTrace(trace) {
  if (!trace?.length) return "";
  return `
    <div class="trace-panel">
      <h4>Graph trace</h4>
      <ul>${trace.map((t) => `<li>${escapeHtml(t)}</li>`).join("")}</ul>
    </div>
  `;
}

function renderBundle(container, data) {
  if (!data.items?.length) {
    container.innerHTML = `<div class="empty"><p>No results found.</p></div>`;
    return;
  }
  container.innerHTML =
    renderTrace(data.trace) + data.items.map(resultCard).join("");
}

// --- Actions ---

async function doIndex(force = false) {
  showLoading(force ? "Force rebuilding index..." : "Indexing repository...");
  try {
    const data = await api("/index", { force });
    renderStats(data);
    toast(`Indexed ${data.repo.name}: ${data.stats.chunks} chunks in ${data.stats.seconds}s`);
  } catch (e) {
    toast(e.message, true);
  } finally {
    hideLoading();
  }
}

async function doChat() {
  const q = $("#chat-input").value.trim();
  if (!q) return;
  if (!indexed) await doIndex();

  const container = $("#chat-messages");
  if (container.querySelector(".empty")) container.innerHTML = "";

  container.insertAdjacentHTML(
    "beforeend",
    `<div class="msg user"><div class="role">You</div><div class="content">${escapeHtml(q)}</div></div>`
  );
  $("#chat-input").value = "";
  showLoading("Tracing through codebase...");

  try {
    const data = await api("/ask", { question: q });
    let html = "";
    if (data.answer) {
      html = marked.parse(data.answer);
    } else {
      html = `<p><em>No API key — showing retrieved context:</em></p><ul>`;
      html += (data.context_preview || [])
        .map((l) => `<li><code>${escapeHtml(l)}</code></li>`)
        .join("");
      html += "</ul>";
      if (data.trace?.length) {
        html += renderTrace(data.trace);
      }
    }
    container.insertAdjacentHTML(
      "beforeend",
      `<div class="msg assistant"><div class="role">RepoMind</div><div class="content">${html}</div></div>`
    );
    container.scrollTop = container.scrollHeight;
  } catch (e) {
    toast(e.message, true);
  } finally {
    hideLoading();
  }
}

async function doSearch() {
  const query = $("#search-input").value.trim();
  if (!query) return;
  if (!indexed) await doIndex();
  showLoading("Searching + graph expansion...");
  try {
    const data = await api("/search", { query });
    renderBundle($("#search-results"), data);
  } catch (e) {
    toast(e.message, true);
  } finally {
    hideLoading();
  }
}

async function doImpact() {
  const symbol = $("#impact-input").value.trim();
  if (!symbol) return;
  if (!indexed) await doIndex();
  showLoading("Computing blast radius...");
  try {
    const data = await api("/impact", { symbol });
    const el = $("#impact-results");
    let html = "";
    if (data.matches?.length) {
      html += `<div class="trace-panel"><h4>Matches</h4><div class="impact-list">`;
      html += data.matches
        .map((m) => `<div class="impact-item match">${escapeHtml(m)}</div>`)
        .join("");
      html += `</div></div>`;
    }
    if (data.impacted?.length) {
      html += `<div class="trace-panel" style="border-left-color:var(--danger)"><h4>Potentially impacted (${data.impacted.length})</h4><div class="impact-list">`;
      html += data.impacted
        .slice(0, 50)
        .map((m) => `<div class="impact-item">${escapeHtml(m)}</div>`)
        .join("");
      html += `</div></div>`;
    } else {
      html += `<div class="empty"><p>No inbound dependencies found.</p></div>`;
    }
    el.innerHTML = html;
  } catch (e) {
    toast(e.message, true);
  } finally {
    hideLoading();
  }
}

async function doDocs() {
  if (!indexed) await doIndex();
  showLoading("Generating architecture docs...");
  try {
    const data = await api("/docs", {});
    $("#docs-results").innerHTML = `<div class="docs-render">${marked.parse(data.markdown)}</div>`;
    // Re-render mermaid blocks inside docs
    const blocks = $("#docs-results").querySelectorAll("code.language-mermaid");
    for (const block of blocks) {
      const parent = block.parentElement;
      const id = `mmd-${Math.random().toString(36).slice(2)}`;
      const div = document.createElement("div");
      div.className = "mermaid";
      div.id = id;
      div.textContent = block.textContent;
      parent.replaceWith(div);
    }
    await mermaid.run({ querySelector: "#docs-results .mermaid" });
  } catch (e) {
    toast(e.message, true);
  } finally {
    hideLoading();
  }
}

async function doDiagram() {
  if (!indexed) await doIndex();
  const symbol = $("#diagram-input").value.trim() || null;
  showLoading("Building diagram...");
  try {
    const data = await api("/diagram", { symbol });
    const el = $("#diagram-results");
    el.innerHTML = `<h3 style="margin:0 0 1rem;font-size:0.9rem;color:var(--text-muted)">${escapeHtml(data.title)}</h3><div class="mermaid" id="main-diagram">${escapeHtml(data.mermaid)}</div>`;
    await mermaid.run({ nodes: [$("#main-diagram")] });
  } catch (e) {
    toast(e.message, true);
  } finally {
    hideLoading();
  }
}

async function doIssue() {
  const num = parseInt($("#issue-input").value, 10);
  if (!num) return;
  if (!indexed) await doIndex();
  showLoading(`Fetching issue #${num}...`);
  try {
    const data = await api("/issue", { number: num });
    const iss = data.issue;
    let html = `
      <div class="issue-header">
        <h3>#${iss.number} ${escapeHtml(iss.title)}</h3>
        <div class="meta">${iss.state} · labels: ${(iss.labels || []).join(", ") || "—"}</div>
        <p style="margin:0.75rem 0 0;font-size:0.85rem;color:var(--text-muted)">${escapeHtml((iss.body || "").slice(0, 600))}</p>
      </div>
      <p style="font-size:0.78rem;color:var(--text-dim)">Query: ${escapeHtml(data.query)}</p>
    `;
    if (data.analysis) {
      html += `<div class="msg assistant" style="max-width:100%;margin-bottom:1rem"><div class="role">Analysis</div><div class="content">${marked.parse(data.analysis)}</div></div>`;
    }
    const container = document.createElement("div");
    container.id = "issue-hits";
    $("#issue-results").innerHTML = html;
    $("#issue-results").appendChild(container);
    renderBundle(container, data);
  } catch (e) {
    toast(e.message, true);
  } finally {
    hideLoading();
  }
}

// --- Tabs ---

$$(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    $$(".tab").forEach((t) => t.classList.remove("active"));
    $$(".panel").forEach((p) => p.classList.remove("active"));
    tab.classList.add("active");
    $(`#panel-${tab.dataset.panel}`).classList.add("active");
  });
});

// --- Init ---

async function loadHealth() {
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    const llmHint = data.llm
      ? ""
      : data.env_file
        ? " (key missing in .env)"
        : " (create .env in project root)";
    $("#status-pills").innerHTML = `
      <span class="pill on">API online</span>
      <span class="pill ${data.llm ? "on" : "off"}" title="${data.env_file || "no .env found"}">LLM ${data.llm ? "ready" : "offline"}${llmHint}</span>
      <span class="pill ${data.github_token ? "on" : "off"}">GitHub ${data.github_token ? "token" : "anon"}</span>
    `;
  } catch {
    $("#status-pills").innerHTML = `<span class="pill off">API offline</span>`;
  }
}

async function loadPopular() {
  const res = await fetch("/api/popular");
  const repos = await res.json();
  $("#popular-chips").innerHTML = repos
    .map(
      (r) =>
        `<button class="chip" data-url="${escapeHtml(r.url)}">${escapeHtml(r.label)}</button>`
    )
    .join("");
  $$(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      $("#repo-input").value = chip.dataset.url;
      indexed = false;
    });
  });
}

$("#btn-index").addEventListener("click", () => doIndex(false));
$("#btn-force").addEventListener("click", () => doIndex(true));
$("#btn-chat").addEventListener("click", doChat);
$("#btn-search").addEventListener("click", doSearch);
$("#btn-impact").addEventListener("click", doImpact);
$("#btn-docs").addEventListener("click", doDocs);
$("#btn-diagram").addEventListener("click", doDiagram);
$("#btn-issue").addEventListener("click", doIssue);

["chat-input", "search-input", "impact-input"].forEach((id) => {
  $(`#${id}`).addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      $(`#btn-${id.replace("-input", "")}`).click();
    }
  });
});

loadHealth();
loadPopular();
