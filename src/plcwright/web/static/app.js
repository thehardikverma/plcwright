/* PLCwright web UI - plain JavaScript, no build step, no external requests. */
"use strict";

const $ = (s) => document.querySelector(s);
const state = { meta: null, result: null, scenario: 0, apiKey: "", token: "" };
const TOKEN_KEY = "plcwright.token";
const KEY_STORE = "plcwright.session";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* Screen-reader announcements (polite status region). */
function announce(msg) {
  const r = $("#sr-status");
  r.textContent = "";
  setTimeout(() => { r.textContent = msg; }, 30);
}

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isError ? " error" : "");
  t.setAttribute("role", isError ? "alert" : "status");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), isError ? 6000 : 2500);
}

function busy(on, text = "Working…") {
  $("#busy").hidden = !on;
  $("#busy-text").textContent = text;
  $("#run-btn").disabled = on;
}

/* Access token: from the start-up link (#token=...), then this tab's sessionStorage. */
function loadToken() {
  const m = location.hash.match(/(?:^#|&)token=([^&]+)/);
  if (m) {
    state.token = decodeURIComponent(m[1]);
    try { sessionStorage.setItem(TOKEN_KEY, state.token); } catch (e) { /* private mode */ }
    history.replaceState(null, "", location.pathname + location.search);
  } else {
    try { state.token = sessionStorage.getItem(TOKEN_KEY) || ""; } catch (e) { state.token = ""; }
  }
}

function authHeaders(extra = {}) {
  return state.token ? { ...extra, Authorization: `Bearer ${state.token}` } : extra;
}

function askToken() {
  const t = window.prompt("This PLCwright server needs an access token. It was printed in the terminal (or `docker logs`) when the server started. Paste it here:");
  if (!t || !t.trim()) return false;
  state.token = t.trim();
  try { sessionStorage.setItem(TOKEN_KEY, state.token); } catch (e) { /* private mode */ }
  return true;
}

async function api(path, body, retried = false) {
  const opts = body === undefined
    ? { headers: authHeaders() }
    : { method: "POST", headers: authHeaders({ "Content-Type": "application/json" }), body: JSON.stringify(body) };
  let res;
  try { res = await fetch(path, opts); } catch (e) { throw new Error("cannot reach the local server - is it still running?"); }
  if (res.status === 401 && !retried && askToken()) return api(path, body, true);
  let data;
  try { data = await res.json(); } catch (e) { throw new Error(`server returned HTTP ${res.status}`); }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

/* ------------------------------------------------------------ provider settings */
const PREF_KEY = "plcwright.prefs";
const KEYS_KEY = "plcwright.keys";
const STORES = { session: () => sessionStorage, local: () => localStorage };
state.profiles = {};   // provider id -> { api_key, model, base_url, api_version }
state.storage = "memory";
state.adv = { temperature: "0.2", max_tokens: "", effort: "", timeout: "" };
state.fallback = { provider: "", api_key: "", model: "", base_url: "" };

function providerInfo(id) { return state.meta.providers.find((p) => p.id === id); }
function currentId() { return $("#provider").value; }
function maskKey(k) { return k ? (k.length > 8 ? k.slice(0, 3) + "…" + k.slice(-3) : "•••") : ""; }
function jsonOr(s, fallback) { try { return JSON.parse(s) ?? fallback; } catch (e) { return fallback; } }

function loadSaved() {
  const prefs = jsonOr(localStorage.getItem(PREF_KEY), {});
  state.storage = ["session", "local"].includes(prefs.storage) ? prefs.storage : "memory";
  for (const [id, v] of Object.entries(prefs.profiles || {})) if (providerInfo(id)) state.profiles[id] = { api_key: "", ...v };
  Object.assign(state.adv, prefs.adv || {});
  Object.assign(state.fallback, prefs.fallback || {}, { api_key: "" });
  if (STORES[state.storage]) {
    const keys = jsonOr(STORES[state.storage]().getItem(KEYS_KEY), {});
    for (const [id, k] of Object.entries(keys)) {
      if (id === "__fallback") state.fallback.api_key = k;
      else if (providerInfo(id)) (state.profiles[id] ||= {}).api_key = k;
    }
  }
  return prefs.provider;
}

function persist() {
  readForm();
  const profiles = {};
  for (const [id, v] of Object.entries(state.profiles)) profiles[id] = { model: v.model || "", base_url: v.base_url || "", api_version: v.api_version || "" };
  const fb = { provider: state.fallback.provider, model: state.fallback.model, base_url: state.fallback.base_url };
  try {
    localStorage.setItem(PREF_KEY, JSON.stringify({ provider: currentId(), storage: state.storage, profiles, adv: state.adv, fallback: fb }));
    for (const k of Object.keys(STORES)) STORES[k]().removeItem(KEYS_KEY);   // keys are only kept where the user opted in
    if (STORES[state.storage]) {
      const keys = {};
      for (const [id, v] of Object.entries(state.profiles)) if (v.api_key) keys[id] = v.api_key;
      if (state.fallback.api_key) keys.__fallback = state.fallback.api_key;
      if (Object.keys(keys).length) STORES[state.storage]().setItem(KEYS_KEY, JSON.stringify(keys));
    }
  } catch (e) { /* storage blocked: stay in memory */ }
}

function forgetKeys() {
  for (const k of Object.keys(STORES)) { try { STORES[k]().removeItem(KEYS_KEY); } catch (e) { /* ignore */ } }
  for (const v of Object.values(state.profiles)) v.api_key = "";
  state.fallback.api_key = "";
  $("#api-key").value = ""; $("#fb-key").value = "";
  updateProviderUI(); toast("Saved keys removed from this browser");
}

function readForm(id = currentId()) {
  state.profiles[id] = { api_key: $("#api-key").value.trim(), model: $("#model").value.trim(), base_url: $("#base-url").value.trim(), api_version: $("#api-version").value.trim() };
  state.adv = { temperature: $("#temperature").value, max_tokens: $("#max-tokens").value, effort: $("#effort").value, timeout: $("#timeout").value };
  state.fallback = { provider: $("#fb-provider").value, api_key: $("#fb-key").value.trim(), model: $("#fb-model").value.trim(), base_url: $("#fb-url").value.trim() };
}

function fillForm() {
  const p = state.profiles[currentId()] || {};
  $("#api-key").value = p.api_key || ""; $("#model").value = p.model || ""; $("#base-url").value = p.base_url || ""; $("#api-version").value = p.api_version || "";
}

function helpHtml(p) {
  const link = /^https:\/\//.test(p.signup_url || "") ? ` <a href="${esc(p.signup_url)}" target="_blank" rel="noopener noreferrer">Get a key →</a>` : "";
  const free = p.free_tier ? `<br><b>Free tier:</b> ${esc(p.free_tier)}` : "";
  return esc(p.help) + free + link;
}

function updateProviderUI() {
  const p = providerInfo(currentId());
  const offline = p.id === "offline";
  $("#provider-help").innerHTML = helpHtml(p);
  $("#key-row").hidden = offline || !p.key_env;
  $("#model-row").hidden = offline;
  $("#url-row").hidden = offline;
  $("#version-row").hidden = !p.needs_api_version;
  $("#test-btn").hidden = offline;
  $("#model-label").textContent = p.labels.model || "Model";
  $("#url-label").textContent = p.labels.base_url || (p.id === "azure" ? "Endpoint" : "Base URL");
  $("#model").placeholder = p.default_model ? `default: ${p.default_model}` : "pick or type a model";
  $("#base-url").placeholder = p.default_base_url || "https://…";
  $("#key-storage").value = state.storage;
  const envKey = p.env_key;
  $("#api-key").placeholder = envKey ? "using the key from the server environment" : "paste your key";
  const key = ($("#api-key").value || "").trim();
  $("#provider-pill").textContent = offline ? "offline examples" : `${p.title}${key ? " · key " + maskKey(key) : envKey ? " · env key" : ""}`;
  $("#key-note").textContent = state.storage === "memory"
    ? "The key is sent to your local PLCwright server only for the request you make, then forgotten. It is never written to disk or logs."
    : `The key is saved in this browser (${state.storage === "local" ? "localStorage" : "sessionStorage"}) in plain text. Only use this on a computer you trust.`;
  $("#test-result").hidden = true;
}

function providerPayload() {
  readForm();
  const id = currentId(), p = state.profiles[id] || {}, a = state.adv;
  const out = { provider: id, api_key: p.api_key || "", model: p.model || "", base_url: p.base_url || "", api_version: p.api_version || "", reasoning_effort: a.effort || "" };
  if (a.temperature !== "") out.temperature = Number(a.temperature);
  if (a.max_tokens !== "") out.max_tokens = Number(a.max_tokens);
  if (a.timeout !== "") out.timeout = Number(a.timeout);
  return out;
}

function fallbackPayload() {
  const f = state.fallback;
  return f.provider ? [{ provider: f.provider, api_key: f.api_key, model: f.model, base_url: f.base_url }] : [];
}

function fillModels(models) {
  $("#model-list").innerHTML = models.map((m) => `<option value="${esc(m.id || m)}">${esc(m.name && m.name !== m.id ? m.name : "")}</option>`).join("");
}

async function refreshModels(quiet = false) {
  const p = providerInfo(currentId());
  const btn = $("#refresh-models");
  btn.disabled = true;
  try {
    const r = await api("/api/models", { provider: providerPayload() });
    fillModels(r.models);
    if (!$("#model").value && r.suggested) $("#model").placeholder = `suggested: ${r.suggested}`;
    if (!quiet) toast(`${r.models.length} models available from ${p.title}`);
  } catch (e) { if (!quiet) toast(e.message, true); } finally { btn.disabled = false; }
}

async function testConnection() {
  const out = $("#test-result");
  out.hidden = false; out.className = "test-result"; out.textContent = "Testing…";
  $("#test-btn").disabled = true;
  try {
    const r = await api("/api/test", { provider: providerPayload() });
    out.className = "test-result " + (r.ok ? (r.model_found === false ? "warn" : "ok") : "err");
    out.textContent = `${r.ok ? "✓" : "✕"} ${r.message} (${r.latency_ms} ms)`;
    if (r.models && r.models.length) fillModels(r.models);
  } catch (e) { out.className = "test-result err"; out.textContent = "✕ " + e.message; } finally { $("#test-btn").disabled = false; }
}

/* ------------------------------------------------------------ syntax highlight */
const KW = /\b(PROGRAM|END_PROGRAM|VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT|VAR|END_VAR|CONSTANT|RETAIN|IF|THEN|ELSIF|ELSE|END_IF|CASE|OF|END_CASE|FOR|TO|BY|DO|END_FOR|WHILE|END_WHILE|REPEAT|UNTIL|END_REPEAT|EXIT|RETURN|AND|OR|XOR|NOT|MOD)\b/gi;
function highlight(code) {
  const out = [];
  const re = /(\(\*[\s\S]*?\*\)|\/\/[^\n]*)|(\b(?:T|TIME)#[0-9][0-9_.a-zA-Z]*)|(\b(?:TRUE|FALSE)\b)|(\b(?:BOOL|INT|DINT|SINT|UINT|REAL|LREAL|TIME|WORD|BYTE|DWORD)\b)|(\b(?:TON|TOF|TP|R_TRIG|F_TRIG|CTU|CTD|CTUD|SR|RS)\b)|(\b\d+(?:\.\d+)?\b)/gi;
  let last = 0, m;
  while ((m = re.exec(code))) {
    out.push(esc(code.slice(last, m.index)).replace(KW, '<span class="tok-kw">$1</span>'));
    const cls = m[1] ? "com" : m[2] ? "time" : m[3] ? "bool" : m[4] ? "type" : m[5] ? "fb" : "num";
    out.push(`<span class="tok-${cls}">${esc(m[0])}</span>`);
    last = m.index + m[0].length;
  }
  out.push(esc(code.slice(last)).replace(KW, '<span class="tok-kw">$1</span>'));
  return out.join("") + "\n";
}

function lineSeverities() {
  const sev = {};
  const rank = { ERROR: 3, WARNING: 2, INFO: 1 };
  const r = state.result;
  if (!r) return sev;
  for (const m of r.compile.messages || []) {
    const s = m.severity === "error" ? "ERROR" : "WARNING";
    if (m.line && (!sev[m.line] || rank[s] > rank[sev[m.line]])) sev[m.line] = s;
  }
  for (const f of r.findings || []) for (const l of f.lines) if (!sev[l] || rank[f.severity] > rank[sev[l]]) sev[l] = f.severity;
  return sev;
}

function renderEditor() {
  const ta = $("#code");
  const code = ta.value;
  $("#highlight").innerHTML = highlight(code);
  const n = code.split("\n").length;
  const sev = lineSeverities();
  $("#gutter").innerHTML = Array.from({ length: n }, (_, i) => `<div data-line="${i + 1}" class="${sev[i + 1] || ""}" title="${sev[i + 1] ? sev[i + 1] + " on this line" : ""}">${i + 1}</div>`).join("");
  ta.style.height = "auto";
  ta.style.height = ta.scrollHeight + "px";
}

function jumpToLine(line) {
  const ta = $("#code");
  const lines = ta.value.split("\n");
  let pos = 0;
  for (let i = 0; i < line - 1 && i < lines.length; i++) pos += lines[i].length + 1;
  ta.focus();
  ta.setSelectionRange(pos, pos + (lines[line - 1] || "").length);
  const g = $(`#gutter div[data-line="${line}"]`);
  if (g) { g.scrollIntoView({ block: "center", behavior: "smooth" }); g.classList.add("flash"); setTimeout(() => g.classList.remove("flash"), 1500); }
}

/* ------------------------------------------------------------ results */
function badge(cls, text) { return `<span class="badge ${cls}">${esc(text)}</span>`; }

function renderResult(r) {
  state.result = r;
  const firstFail = r.scenarios.findIndex((s) => !s.passed);
  state.scenario = firstFail >= 0 ? firstFail : Math.max(0, r.scenarios.length - 1);  // most specific scenario last
  $("#empty").hidden = true;
  $("#results").hidden = false;
  const sm = r.summary;
  const v = r.error && !r.code ? "fail" : sm.verdict;
  const icon = { pass: "✓", warn: "!", fail: "✕" }[v];
  const head = { pass: "All checks passed", warn: "Passed with warnings", fail: "Needs work" }[v];
  $("#verdict").className = `verdict ${v}`;
  announce(`${head}. Compile ${sm.compile_ok ? "OK" : "failed"}, ${sm.findings.ERROR} safety errors, ${sm.findings.WARNING} warnings, ${sm.scenarios_passed} of ${sm.scenarios_total} scenarios passed.`);
  $("#verdict").innerHTML = `<div class="icon" aria-hidden="true">${icon}</div><div><div class="big">${head}</div>
    <div class="sub">${esc(r.station.title)} · compile ${sm.compile_ok ? "OK" : "failed"} · ${sm.findings.ERROR} safety errors, ${sm.findings.WARNING} warnings · scenarios ${sm.scenarios_passed}/${sm.scenarios_total} · ${(r.elapsed_ms / 1000).toFixed(1)} s</div></div>`;

  const genOk = !!r.code;
  const steps = [
    ["Generate", genOk ? (r.source.startsWith("offline") ? "offline example" : r.source === "user" ? "your code" : `${r.provider.provider} · ${r.provider.model}`) : "failed", genOk ? "ok" : "err"],
    ["Compile", !genOk ? "skipped" : `${r.compile.backend} · ${r.compile.ok ? "OK" : "errors"}`, !genOk ? "skip" : r.compile.ok ? "ok" : "err"],
    ["Safety", !r.compile.ok ? "skipped" : sm.findings.ERROR ? `${sm.findings.ERROR} errors` : sm.findings.WARNING ? `${sm.findings.WARNING} warnings` : "clean", !r.compile.ok ? "skip" : sm.findings.ERROR ? "err" : sm.findings.WARNING ? "warn" : "ok"],
    ["Simulate", !sm.scenarios_total ? "skipped" : `${sm.scenarios_passed}/${sm.scenarios_total} scenarios`, !sm.scenarios_total ? "skip" : sm.scenarios_passed === sm.scenarios_total ? "ok" : "err"],
  ];
  $("#pipeline").innerHTML = steps.map(([t, d, c], i) => `<div class="step"><div class="dot ${c}" aria-hidden="true">${c === "ok" ? "✓" : c === "skip" ? "–" : c === "warn" ? "!" : "✕"}</div><div><div class="t">${i + 1}. ${t}<span class="sr-only"> - ${c === "ok" ? "passed" : c === "skip" ? "skipped" : c === "warn" ? "warnings" : "failed"}</span></div><div class="d">${esc(d)}</div></div></div>`).join("");

  renderUsage(r);
  const notes = (r.notes || []).map((n) => `<div class="note">${esc(n)}</div>`);
  if (r.error) notes.unshift(`<div class="note error">${esc(r.error)}</div>`);
  $("#notes").innerHTML = notes.join("");

  $("#code").value = r.code || "";
  $("#code-source").textContent = r.source.startsWith("offline:") ? `example: ${r.source.slice(8)}` : r.source === "user" ? "edited by you" : "generated";
  renderEditor();
  renderCompile(r);
  renderFindings(r);
  renderScenarios(r);
  renderIO(r.station.id);
  if ($("#station").value === "auto") $("#station").dataset.detected = r.station.id;
}

function renderUsage(r) {
  const u = r.usage || {};
  const chips = [];
  if (r.source === "llm" || (u.calls || 0) > 0) {
    chips.push(`<span class="chip2"><b>${esc(r.provider.provider)}</b> · ${esc(r.provider.model || "")}</span>`);
    chips.push(`<span class="chip2">tokens <b>${(u.input_tokens || 0).toLocaleString()}</b> in / <b>${(u.output_tokens || 0).toLocaleString()}</b> out · ${u.calls || 0} call${u.calls === 1 ? "" : "s"}</span>`);
    if (u.cost_usd !== null && u.cost_usd !== undefined) chips.push(`<span class="chip2" title="${esc(u.cost_note || "")}">est. cost <b>~$${u.cost_usd < 0.01 ? u.cost_usd.toFixed(4) : u.cost_usd.toFixed(3)}</b> (approx.)</span>`);
    else chips.push(`<span class="chip2" title="No price known for this model">cost unknown</span>`);
    const retries = (u.per_call || []).reduce((a, c) => a + (c.retries || 0), 0);
    if (retries) chips.push(`<span class="chip2">${retries} retr${retries === 1 ? "y" : "ies"} after rate limits</span>`);
    if ((u.fallbacks || []).length) chips.push(`<span class="chip2">fell back from ${esc(u.fallbacks.map((f) => f.provider).join(", "))}</span>`);
  }
  $("#usage").innerHTML = chips.join("");
}

function renderCompile(r) {
  const c = r.compile;
  $("#compile-badge").innerHTML = !r.code ? badge("skip", "skipped") : c.ok ? badge("ok", "OK") : badge("err", "ERRORS");
  if (!r.code) { $("#compile").innerHTML = `<p class="muted">No code was generated.</p>`; return; }
  let html = `<div class="backend">${esc(c.backend_note)}</div>`;
  if (c.ok && !c.messages.length) html += `<div class="okline">✓ No compiler errors.</div>`;
  html += c.messages.map((m) => `<div class="msg"><button type="button" class="ln" data-line="${m.line}" ${m.line ? `aria-label="Go to line ${m.line}"` : "disabled"}>${m.line ? "line " + m.line : "—"}</button><div class="body">${badge(m.severity === "error" ? "err" : "warn", m.severity)} ${esc(m.message)} <span class="rule">${esc(m.source)}</span></div></div>`).join("");
  $("#compile").innerHTML = html;
}

function renderFindings(r) {
  const f = r.findings || [];
  const e = f.filter((x) => x.severity === "ERROR").length, w = f.filter((x) => x.severity === "WARNING").length;
  $("#safety-badge").innerHTML = !r.compile.ok ? badge("skip", "skipped") : e ? badge("err", `${e} ERROR${e > 1 ? "S" : ""}`) : w ? badge("warn", `${w} WARNING${w > 1 ? "S" : ""}`) : badge("ok", "CLEAN");
  if (!r.compile.ok) { $("#findings").innerHTML = `<p class="muted">Fix the compile errors first.</p>`; return; }
  if (!f.length) { $("#findings").innerHTML = `<div class="okline">✓ No safety findings. E-stop, latches, timers, interlocks and power-up behaviour look right.</div>`; return; }
  $("#findings").innerHTML = f.map((x) => `<div class="msg"><button type="button" class="ln" data-line="${x.lines[0] || 0}" ${x.lines.length ? `aria-label="Go to line ${x.lines[0]}"` : "disabled"}>${x.lines.length ? "line " + x.lines.join(", ") : "—"}</button>
    <div class="body">${badge(x.severity, x.severity)} ${esc(x.message)} <span class="rule">${esc(x.rule)}</span>${x.hint ? `<div class="hint">Fix: ${esc(x.hint)}</div>` : ""}</div></div>`).join("");
}

function renderScenarios(r) {
  const sc = r.scenarios || [];
  const p = sc.filter((s) => s.passed).length;
  $("#sim-badge").innerHTML = !sc.length ? badge("skip", "skipped") : p === sc.length ? badge("ok", `${p}/${sc.length} PASSED`) : badge("err", `${sc.length - p} FAILED`);
  if (!sc.length) {
    $("#scenario-list").innerHTML = "";
    $("#scenario-detail").innerHTML = `<p class="muted">${r.compile.ok ? "No scenarios apply to this program's I/O. Use the station's I/O names to enable simulation." : "Fix the compile errors first."}</p>`;
    return;
  }
  $("#scenario-list").innerHTML = sc.map((s, i) => `<button type="button" class="scn ${i === state.scenario ? "active" : ""}" data-i="${i}" aria-pressed="${i === state.scenario}"><span class="s ${s.passed ? "ok" : "err"}" aria-hidden="true"></span><span>${esc(s.title)}<span class="sr-only"> - ${s.passed ? "passed" : "failed"}</span></span></button>`).join("");
  renderScenario(sc[state.scenario]);
}

function renderScenario(s) {
  const checks = s.checks.map((c) => `<li><span class="m ${c.passed ? "ok" : "err"}">${c.passed ? "✓" : "✕"}</span><div>${esc(c.name)}<div class="det">${esc(c.detail)}</div></div></li>`).join("");
  const tl = s.timeline.map((e) => e.kind === "event"
    ? `<tr class="event"><td class="t">${(e.t_ms / 1000).toFixed(2)} s</td><td>▶ ${esc(e.text)}</td></tr>`
    : `<tr><td class="t">${(e.t_ms / 1000).toFixed(2)} s</td><td>${typeof e.value === "boolean" ? `<b>${esc(e.signal)}</b> <span class="${e.value ? "on" : "off"}">${e.value ? "ON" : "OFF"}</span>` : esc(e.text)}</td></tr>`).join("");
  $("#scenario-detail").innerHTML = `<h3>${esc(s.title)} ${s.passed ? badge("ok", "PASS") : badge("err", "FAIL")}</h3>
    <p class="desc">${esc(s.description)}</p>${s.error ? `<div class="note error">${esc(s.error)}</div>` : ""}
    <ul class="checks">${checks}</ul><div class="chart" id="chart"></div>
    <div class="timeline" tabindex="0" role="region" aria-label="Event timeline"><table>${tl || '<tr><td class="muted">no signal changes</td></tr>'}</table></div>`;
  drawChart(s);
}

function drawChart(s) {
  const box = $("#chart");
  const sigs = s.signals.filter((n) => (s.series[n] || []).length);
  const W = Math.max(640, box.clientWidth - 4), L = 120, R = 16, ROW = 26, TOP = 22;
  const H = TOP + sigs.length * ROW + 24;
  const T = Math.max(1, s.duration_ms);
  const x = (t) => L + (t / T) * (W - L - R);
  let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Signal chart for ${sigs.map(esc).join(", ")}. The timeline table below lists every change.">`;
  const tick = T > 30000 ? 10000 : T > 10000 ? 2000 : 1000;
  for (let t = 0; t <= T; t += tick) svg += `<line x1="${x(t)}" y1="${TOP - 4}" x2="${x(t)}" y2="${H - 20}" stroke="#1e293b"/><text x="${x(t)}" y="${H - 6}" text-anchor="middle">${t / 1000}s</text>`;
  for (const e of s.timeline.filter((e) => e.kind === "event")) svg += `<g><title>${esc((e.t_ms / 1000).toFixed(2) + " s: " + e.text)}</title><path d="M${x(e.t_ms) - 5} 4 L${x(e.t_ms) + 5} 4 L${x(e.t_ms)} 13 Z" fill="#f59e0b"/><line x1="${x(e.t_ms)}" y1="13" x2="${x(e.t_ms)}" y2="${H - 20}" stroke="#f59e0b" stroke-opacity=".35" stroke-dasharray="3 3"/></g>`;
  sigs.forEach((name, i) => {
    const pts = s.series[name];
    const y0 = TOP + i * ROW, hi = y0 + 4, lo = y0 + ROW - 6;
    svg += `<text x="${L - 8}" y="${y0 + ROW / 2 + 3}" text-anchor="end">${esc(name)}</text>`;
    if (typeof pts[0][1] === "boolean") {
      let d = "", area = "";
      for (let k = 0; k < pts.length; k++) {
        const [t, v] = pts[k];
        const nt = k + 1 < pts.length ? pts[k + 1][0] : T;
        const y = v ? hi : lo;
        d += (k ? `L${x(t)} ${y}` : `M${x(t)} ${y}`) + `L${x(nt)} ${y}`;
        if (v) area += `<rect x="${x(t)}" y="${hi}" width="${Math.max(0.5, x(nt) - x(t))}" height="${lo - hi}" fill="#22c55e" fill-opacity=".18"/>`;
      }
      svg += area + `<path d="${d}" fill="none" stroke="#4ade80" stroke-width="1.6"/>`;
    } else {
      const vals = pts.map((p) => Number(p[1]) || 0);
      const mx = Math.max(1, ...vals), mn = Math.min(0, ...vals);
      const yy = (v) => lo - ((v - mn) / (mx - mn || 1)) * (lo - hi);
      svg += `<polyline points="${pts.map((p) => `${x(p[0])},${yy(Number(p[1]) || 0)}`).join(" ")}" fill="none" stroke="#38bdf8" stroke-width="1.6"/>`;
      svg += `<text x="${W - R}" y="${hi + 8}" text-anchor="end" fill="#38bdf8">${esc(mx.toFixed(mx < 10 ? 1 : 0))}</text>`;
    }
  });
  box.innerHTML = svg + "</svg>";
}

function renderIO(stationId) {
  const st = state.meta.stations.find((s) => s.id === stationId) || state.meta.stations[0];
  const rows = (list) => list.map((s) => `<tr><td>${esc(s.name)}</td><td>${esc(s.type)}</td><td>${esc(s.description)}</td></tr>`).join("");
  $("#io-table").innerHTML = `<p><b>${esc(st.title)}</b> – ${esc(st.summary)}</p><table>
    <tr><td colspan="3" class="dir">Inputs (VAR_INPUT)</td></tr>${rows(st.inputs)}
    <tr><td colspan="3" class="dir">Outputs (VAR_OUTPUT)</td></tr>${rows(st.outputs)}</table>`;
}

/* ------------------------------------------------------------ actions */
function liveNotice(text, cls = "") {
  $("#live-notices").insertAdjacentHTML("beforeend", `<div class="note ${cls}">${esc(text)}</div>`);
}

async function streamRun(body, onEvent, signal) {
  let res = await fetch("/api/run/stream", { method: "POST", headers: authHeaders({ "Content-Type": "application/json" }), body: JSON.stringify(body), signal });
  if (res.status === 401 && askToken()) res = await fetch("/api/run/stream", { method: "POST", headers: authHeaders({ "Content-Type": "application/json" }), body: JSON.stringify(body), signal });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try { msg = (await res.json()).error || msg; } catch (e) { /* keep status */ }
    throw new Error(msg);
  }
  const reader = res.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i);
      buf = buf.slice(i + 2);
      const line = chunk.split("\n").find((l) => l.startsWith("data:"));
      if (line) onEvent(JSON.parse(line.slice(5)));
    }
  }
}

async function runTask() {
  const task = $("#task").value.trim();
  if (!task) { toast("Describe the machine task first.", true); $("#task").focus(); return; }
  const p = providerPayload();
  const info = providerInfo(p.provider);
  if (info.needs_key && !p.api_key && !info.env_key) { toast(`${info.title} needs an API key - paste one or choose Offline / Ollama.`, true); $("#api-key").focus(); return; }
  persist();
  const body = { task, station: $("#station").value, provider: p, fallbacks: fallbackPayload(), repairs: Number($("#repairs").value) };
  if (p.provider === "offline") {
    busy(true, "Verifying example…");
    try { renderResult(await api("/api/run", body)); } catch (e) { toast(e.message, true); } finally { busy(false); }
    return;
  }
  // Live mode: stream the model's answer while it is written.
  const ctl = new AbortController();
  state.abort = ctl;
  $("#run-btn").disabled = true;
  $("#empty").hidden = true; $("#results").hidden = true; $("#live").hidden = false;
  $("#live-title").textContent = `Asking ${info.title}…`;
  $("#live-text").setAttribute("aria-busy", "true");
  announce(`Asking ${info.title}. The answer is streamed below.`);
  $("#live-notices").innerHTML = ""; $("#live-text").textContent = "";
  $("#live-stop").hidden = false;
  let finished = false;
  try {
    await streamRun(body, (ev) => {
      if (ev.type === "token") { const t = $("#live-text"); t.textContent += ev.text; t.scrollTop = t.scrollHeight; }
      else if (ev.type === "reset") $("#live-text").textContent = "";
      else if (ev.type === "provider") $("#live-title").textContent = `Asking ${providerInfo(ev.provider).title}${ev.model ? " · " + ev.model : ""}…`;
      else if (ev.type === "stage") { $("#live-title").textContent = ev.stage === "verify" ? "Compiling, linting and simulating…" : ev.stage === "repair" ? `Fixing ${ev.problems} problem(s) (round ${ev.round})…` : $("#live-title").textContent; announce($("#live-title").textContent); }
      else if (ev.type === "retry") liveNotice(`${ev.kind.replace("_", " ")} - retrying in ${ev.wait} s (attempt ${ev.attempt})`, "warn");
      else if (ev.type === "fallback") liveNotice(`${ev.from} failed (${ev.kind}) - switching to ${ev.to}`, "warn");
      else if (ev.type === "model") liveNotice(`Model '${ev.from}' is not available - using '${ev.to}'`, "warn");
      else if (ev.type === "result") { finished = true; $("#live").hidden = true; renderResult(ev.result); }
      else if (ev.type === "error") { finished = true; liveNotice(ev.error, "error"); $("#live-title").textContent = "Request failed"; toast(ev.error, true); }
    }, ctl.signal);
    if (!finished) { $("#live-title").textContent = "The connection ended early"; toast("The server closed the stream before finishing.", true); }
  } catch (e) {
    if (e.name === "AbortError") { $("#live-title").textContent = "Stopped"; }
    else { liveNotice(e.message, "error"); $("#live-title").textContent = "Request failed"; toast(e.message, true); }
  } finally { $("#run-btn").disabled = false; $("#live-stop").hidden = true; $("#live-text").setAttribute("aria-busy", "false"); state.abort = null; }
}

async function recheck() {
  const code = $("#code").value;
  if (!code.trim()) { toast("Nothing to check.", true); return; }
  busy(true, "Compiling, linting and simulating…");
  try {
    const station = $("#station").value === "auto" ? (state.result ? state.result.station.id : "auto") : $("#station").value;
    renderResult(await api("/api/check", { code, station, task: $("#task").value }));
  } catch (e) { toast(e.message, true); } finally { busy(false); }
}

async function loadExample(id) {
  try {
    const ex = await api(`/api/example?id=${encodeURIComponent(id)}`);
    $("#task").value = ex.task;
    $("#station").value = ex.station;
    renderIO(ex.station);
    busy(true, "Verifying example…");
    renderResult(await api("/api/check", { code: ex.code, station: ex.station, task: ex.task }));
    $("#code-source").textContent = `example: ${ex.id}`;
  } catch (e) { toast(e.message, true); } finally { busy(false); }
}

function download() {
  const code = $("#code").value;
  const m = code.match(/PROGRAM\s+(\w+)/i);
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([code], { type: "text/plain" }));
  a.download = `${m ? m[1] : "program"}.st`;
  a.click();
  URL.revokeObjectURL(a.href);
}

/* Colour theme: follow the system (auto), or force light / dark. theme.js applies the saved choice before first paint. */
const THEME_KEY = "plcwright.theme";
const THEME_NEXT = { auto: "light", light: "dark", dark: "auto" };
const THEME_ICON = { auto: "◐", light: "☀", dark: "☾" };
function currentTheme() {
  const t = document.documentElement.getAttribute("data-theme");
  return t === "light" || t === "dark" ? t : "auto";
}
function renderThemeButton() {
  const t = currentTheme(), name = t[0].toUpperCase() + t.slice(1), next = THEME_NEXT[t];
  const b = $("#theme-btn");
  b.innerHTML = `<span aria-hidden="true">${THEME_ICON[t]}</span> ${name}`;
  b.setAttribute("aria-label", `Colour theme: ${name}. Activate to switch to ${next}.`);
  b.title = t === "auto" ? "Colour theme: following your system setting" : `Colour theme: ${t}`;
}
function setTheme(t) {
  if (t === "auto") document.documentElement.removeAttribute("data-theme"); else document.documentElement.setAttribute("data-theme", t);
  try { if (t === "auto") localStorage.removeItem(THEME_KEY); else localStorage.setItem(THEME_KEY, t); } catch (e) { /* storage blocked */ }
  renderThemeButton();
  announce(`Colour theme: ${t === "auto" ? "following the system" : t}`);
}

async function init() {
  loadToken();
  renderThemeButton();
  $("#theme-btn").addEventListener("click", () => setTheme(THEME_NEXT[currentTheme()]));
  state.meta = await api("/api/meta");
  document.title = `${state.meta.name} – AI automation engineer`;
  $("#brand-name").textContent = state.meta.name;
  $("#version").textContent = "v" + state.meta.version;
  const mp = $("#matiec-pill");
  mp.textContent = state.meta.matiec ? "matiec compiler" : "built-in checker";
  mp.className = "pill " + (state.meta.matiec ? "ok" : "off");
  mp.title = state.meta.matiec ? "Compile checks use matiec (IEC 61131-3)" : "matiec not found - using the built-in parser. See README to build matiec.";
  for (const s of state.meta.stations) $("#station").insertAdjacentHTML("beforeend", `<option value="${esc(s.id)}">${esc(s.title)}</option>`);
  for (const p of state.meta.providers) {
    $("#provider").insertAdjacentHTML("beforeend", `<option value="${esc(p.id)}">${esc(p.title)}</option>`);
    if (p.id !== "offline") $("#fb-provider").insertAdjacentHTML("beforeend", `<option value="${esc(p.id)}">${esc(p.title)}</option>`);
  }
  $("#example-chips").innerHTML = state.meta.examples.map((e) => `<button type="button" class="chip ${e.unsafe ? "danger" : ""}" data-id="${esc(e.id)}" title="${esc(e.task)}">${esc(e.title)}</button>`).join("");

  const savedProvider = loadSaved();
  $("#provider").value = providerInfo(savedProvider || "") ? savedProvider : (state.meta.env_provider || "offline");
  $("#temperature").value = state.adv.temperature; $("#max-tokens").value = state.adv.max_tokens; $("#effort").value = state.adv.effort; $("#timeout").value = state.adv.timeout;
  $("#fb-provider").value = state.fallback.provider; $("#fb-key").value = state.fallback.api_key; $("#fb-model").value = state.fallback.model; $("#fb-url").value = state.fallback.base_url;
  $("#fb-fields").hidden = !state.fallback.provider;
  if (state.fallback.provider) $("#backup").open = true;
  fillForm();
  updateProviderUI();
  renderIO("conveyor");

  initLab();

  state.prev = currentId();
  $("#provider").addEventListener("change", () => { readForm(state.prev); state.prev = currentId(); fillForm(); $("#model-list").innerHTML = ""; updateProviderUI(); persist(); });
  for (const sel of ["#api-key", "#model", "#base-url", "#api-version", "#temperature", "#max-tokens", "#effort", "#timeout", "#fb-key", "#fb-model", "#fb-url"]) {
    $(sel).addEventListener("input", () => { updateProviderUI(); });
    $(sel).addEventListener("change", persist);
  }
  $("#fb-provider").addEventListener("change", () => { $("#fb-fields").hidden = !$("#fb-provider").value; persist(); });
  $("#key-storage").addEventListener("change", (e) => { state.storage = e.target.value; persist(); updateProviderUI(); });
  $("#forget-btn").addEventListener("click", forgetKeys);
  $("#test-btn").addEventListener("click", testConnection);
  $("#refresh-models").addEventListener("click", () => refreshModels(false));
  $("#live-stop").addEventListener("click", () => state.abort && state.abort.abort());
  $("#toggle-key").addEventListener("click", () => { const k = $("#api-key"); k.type = k.type === "password" ? "text" : "password"; $("#toggle-key").textContent = k.type === "password" ? "show" : "hide"; $("#toggle-key").setAttribute("aria-pressed", String(k.type !== "password")); });
  $("#provider-pill").addEventListener("click", () => { $("#provider-card").scrollIntoView({ behavior: "smooth" }); $("#provider").focus(); });
  $("#station").addEventListener("change", (e) => e.target.value !== "auto" && renderIO(e.target.value));
  $("#run-btn").addEventListener("click", runTask);
  $("#task").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) runTask(); });
  $("#recheck-btn").addEventListener("click", recheck);
  $("#copy-btn").addEventListener("click", async () => { try { await navigator.clipboard.writeText($("#code").value); toast("Copied"); } catch (e) { toast("Copy failed - select the code and copy manually", true); } });
  $("#download-btn").addEventListener("click", download);
  $("#code").addEventListener("input", () => { renderEditor(); $("#code-source").textContent = "edited - press Re-verify"; });
  $("#code").addEventListener("scroll", (e) => { $(".highlight").scrollLeft = e.target.scrollLeft; });
  $("#code").addEventListener("keydown", (e) => {
    // Tab indents; Esc first lets the next Tab move focus out (no keyboard trap).
    if (e.key === "Escape") { state.tabEscapes = true; return; }
    if (e.key === "Tab" && !state.tabEscapes && !e.shiftKey) { e.preventDefault(); const t = e.target, s = t.selectionStart; t.setRangeText("    ", s, t.selectionEnd, "end"); renderEditor(); }
    else state.tabEscapes = false;
  });
  $("#example-chips").addEventListener("click", (e) => { const b = e.target.closest(".chip"); if (b) loadExample(b.dataset.id); });
  document.addEventListener("click", (e) => {
    const ln = e.target.closest(".ln");
    if (ln && Number(ln.dataset.line)) jumpToLine(Number(ln.dataset.line));
    const scn = e.target.closest("#scenario-list .scn");
    if (scn) {
      state.scenario = Number(scn.dataset.i);
      renderScenarios(state.result);
      const again = document.querySelector(`.scn[data-i="${state.scenario}"]`);
      if (again) again.focus();  // re-rendering must not drop keyboard focus
    }
  });
  window.addEventListener("resize", () => { if (state.result && state.result.scenarios.length) drawChart(state.result.scenarios[state.scenario]); });
}

init().catch((e) => toast("Failed to start: " + e.message, true));
