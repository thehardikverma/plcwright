/* PLCwright web UI - plain JavaScript, no build step, no external requests. */
"use strict";

const $ = (s) => document.querySelector(s);
const state = { meta: null, result: null, scenario: 0, apiKey: "" };
const KEY_STORE = "plcwright.session";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isError ? " error" : "");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), isError ? 6000 : 2500);
}

function busy(on, text = "Working…") {
  $("#busy").hidden = !on;
  $("#busy-text").textContent = text;
  $("#run-btn").disabled = on;
}

async function api(path, body) {
  const opts = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let res;
  try { res = await fetch(path, opts); } catch (e) { throw new Error("cannot reach the local server - is it still running?"); }
  let data;
  try { data = await res.json(); } catch (e) { throw new Error(`server returned HTTP ${res.status}`); }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

/* ------------------------------------------------------------ provider settings */
function providerInfo(id) { return state.meta.providers.find((p) => p.id === id); }

function loadSession() {
  try { return JSON.parse(sessionStorage.getItem(KEY_STORE) || "null"); } catch (e) { return null; }
}

function saveSession() {
  if (!$("#remember-key").checked) { sessionStorage.removeItem(KEY_STORE); return; }
  sessionStorage.setItem(KEY_STORE, JSON.stringify({ provider: $("#provider").value, api_key: state.apiKey, model: $("#model").value, base_url: $("#base-url").value }));
}

function maskKey(k) { return k ? (k.length > 8 ? k.slice(0, 3) + "…" + k.slice(-3) : "•••") : ""; }

function updateProviderUI(resetFields) {
  const p = providerInfo($("#provider").value);
  $("#provider-help").textContent = p.help;
  const offline = p.id === "offline";
  $("#key-row").hidden = !(p.needs_key || p.id === "openai");
  $("#model").closest(".row").hidden = offline;
  $("#base-url").closest(".row").hidden = offline || p.id === "groq" || p.id === "gemini";
  if (resetFields) {
    $("#model").value = p.default_model;
    $("#base-url").value = p.default_base_url;
  }
  $("#model").placeholder = p.default_model || "model id from your provider";
  const envKey = state.meta.env_keys[p.id];
  $("#api-key").placeholder = envKey ? "using key from server environment" : "paste your key";
  const label = offline ? "offline examples" : `${p.title}${state.apiKey ? " · key " + maskKey(state.apiKey) : envKey ? " · env key" : ""}`;
  $("#provider-pill").textContent = label;
}

function providerPayload() {
  return { provider: $("#provider").value, api_key: state.apiKey, model: $("#model").value.trim(), base_url: $("#base-url").value.trim() };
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
  $("#verdict").innerHTML = `<div class="icon">${icon}</div><div><div class="big">${head}</div>
    <div class="sub">${esc(r.station.title)} · compile ${sm.compile_ok ? "OK" : "failed"} · ${sm.findings.ERROR} safety errors, ${sm.findings.WARNING} warnings · scenarios ${sm.scenarios_passed}/${sm.scenarios_total} · ${(r.elapsed_ms / 1000).toFixed(1)} s</div></div>`;

  const genOk = !!r.code;
  const steps = [
    ["Generate", genOk ? (r.source.startsWith("offline") ? "offline example" : r.source === "user" ? "your code" : `${r.provider.provider} · ${r.provider.model}`) : "failed", genOk ? "ok" : "err"],
    ["Compile", !genOk ? "skipped" : `${r.compile.backend} · ${r.compile.ok ? "OK" : "errors"}`, !genOk ? "skip" : r.compile.ok ? "ok" : "err"],
    ["Safety", !r.compile.ok ? "skipped" : sm.findings.ERROR ? `${sm.findings.ERROR} errors` : sm.findings.WARNING ? `${sm.findings.WARNING} warnings` : "clean", !r.compile.ok ? "skip" : sm.findings.ERROR ? "err" : sm.findings.WARNING ? "warn" : "ok"],
    ["Simulate", !sm.scenarios_total ? "skipped" : `${sm.scenarios_passed}/${sm.scenarios_total} scenarios`, !sm.scenarios_total ? "skip" : sm.scenarios_passed === sm.scenarios_total ? "ok" : "err"],
  ];
  $("#pipeline").innerHTML = steps.map(([t, d, c], i) => `<div class="step"><div class="dot ${c}">${c === "ok" ? "✓" : c === "skip" ? "–" : c === "warn" ? "!" : "✕"}</div><div><div class="t">${i + 1}. ${t}</div><div class="d">${esc(d)}</div></div></div>`).join("");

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

function renderCompile(r) {
  const c = r.compile;
  $("#compile-badge").innerHTML = !r.code ? badge("skip", "skipped") : c.ok ? badge("ok", "OK") : badge("err", "ERRORS");
  if (!r.code) { $("#compile").innerHTML = `<p class="muted">No code was generated.</p>`; return; }
  let html = `<div class="backend">${esc(c.backend_note)}</div>`;
  if (c.ok && !c.messages.length) html += `<div class="okline">✓ No compiler errors.</div>`;
  html += c.messages.map((m) => `<div class="msg"><span class="ln" data-line="${m.line}">${m.line ? "line " + m.line : "—"}</span><div class="body">${badge(m.severity === "error" ? "err" : "warn", m.severity)} ${esc(m.message)} <span class="rule">${esc(m.source)}</span></div></div>`).join("");
  $("#compile").innerHTML = html;
}

function renderFindings(r) {
  const f = r.findings || [];
  const e = f.filter((x) => x.severity === "ERROR").length, w = f.filter((x) => x.severity === "WARNING").length;
  $("#safety-badge").innerHTML = !r.compile.ok ? badge("skip", "skipped") : e ? badge("err", `${e} ERROR${e > 1 ? "S" : ""}`) : w ? badge("warn", `${w} WARNING${w > 1 ? "S" : ""}`) : badge("ok", "CLEAN");
  if (!r.compile.ok) { $("#findings").innerHTML = `<p class="muted">Fix the compile errors first.</p>`; return; }
  if (!f.length) { $("#findings").innerHTML = `<div class="okline">✓ No safety findings. E-stop, latches, timers, interlocks and power-up behaviour look right.</div>`; return; }
  $("#findings").innerHTML = f.map((x) => `<div class="msg"><span class="ln" data-line="${x.lines[0] || 0}">${x.lines.length ? "line " + x.lines.join(", ") : "—"}</span>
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
  $("#scenario-list").innerHTML = sc.map((s, i) => `<button class="scn ${i === state.scenario ? "active" : ""}" data-i="${i}"><span class="s ${s.passed ? "ok" : "err"}"></span><span>${esc(s.title)}</span></button>`).join("");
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
    <div class="timeline"><table>${tl || '<tr><td class="muted">no signal changes</td></tr>'}</table></div>`;
  drawChart(s);
}

function drawChart(s) {
  const box = $("#chart");
  const sigs = s.signals.filter((n) => (s.series[n] || []).length);
  const W = Math.max(640, box.clientWidth - 4), L = 120, R = 16, ROW = 26, TOP = 22;
  const H = TOP + sigs.length * ROW + 24;
  const T = Math.max(1, s.duration_ms);
  const x = (t) => L + (t / T) * (W - L - R);
  let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="signal timeline">`;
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
async function runTask() {
  const task = $("#task").value.trim();
  if (!task) { toast("Describe the machine task first.", true); $("#task").focus(); return; }
  const p = providerPayload();
  const info = providerInfo(p.provider);
  if (info.needs_key && !p.api_key && !state.meta.env_keys[p.provider]) { toast(`${info.title} needs an API key - paste one or choose Offline / Ollama.`, true); $("#api-key").focus(); return; }
  busy(true, p.provider === "offline" ? "Verifying example…" : `Asking ${info.title}, then compiling, linting and simulating…`);
  try {
    renderResult(await api("/api/run", { task, station: $("#station").value, provider: p, repairs: Number($("#repairs").value) }));
  } catch (e) { toast(e.message, true); } finally { busy(false); }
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

async function init() {
  state.meta = await api("/api/meta");
  document.title = `${state.meta.name} – AI automation engineer`;
  $("#brand-name").textContent = state.meta.name;
  $("#version").textContent = "v" + state.meta.version;
  const mp = $("#matiec-pill");
  mp.textContent = state.meta.matiec ? "matiec compiler" : "built-in checker";
  mp.className = "pill " + (state.meta.matiec ? "ok" : "off");
  mp.title = state.meta.matiec ? "Compile checks use matiec (IEC 61131-3)" : "matiec not found - using the built-in parser. See README to build matiec.";
  for (const s of state.meta.stations) $("#station").insertAdjacentHTML("beforeend", `<option value="${esc(s.id)}">${esc(s.title)}</option>`);
  for (const p of state.meta.providers) $("#provider").insertAdjacentHTML("beforeend", `<option value="${esc(p.id)}">${esc(p.title)}</option>`);
  $("#example-chips").innerHTML = state.meta.examples.map((e) => `<button class="chip ${e.unsafe ? "danger" : ""}" data-id="${esc(e.id)}" title="${esc(e.task)}">${esc(e.title)}</button>`).join("");

  const saved = loadSession();
  if (saved && providerInfo(saved.provider)) {
    $("#provider").value = saved.provider;
    updateProviderUI(true);
    state.apiKey = saved.api_key || "";
    $("#api-key").value = state.apiKey;
    $("#model").value = saved.model || $("#model").value;
    $("#base-url").value = saved.base_url || $("#base-url").value;
    $("#remember-key").checked = true;
  } else {
    $("#provider").value = state.meta.env_provider || "offline";
    updateProviderUI(true);
  }
  renderIO("conveyor");

  $("#provider").addEventListener("change", () => { state.apiKey = ""; $("#api-key").value = ""; updateProviderUI(true); saveSession(); });
  $("#api-key").addEventListener("input", (e) => { state.apiKey = e.target.value.trim(); updateProviderUI(false); saveSession(); });
  $("#model").addEventListener("change", saveSession);
  $("#base-url").addEventListener("change", saveSession);
  $("#remember-key").addEventListener("change", saveSession);
  $("#toggle-key").addEventListener("click", () => { const k = $("#api-key"); k.type = k.type === "password" ? "text" : "password"; $("#toggle-key").textContent = k.type === "password" ? "show" : "hide"; });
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
    if (e.key === "Tab") { e.preventDefault(); const t = e.target, s = t.selectionStart; t.setRangeText("    ", s, t.selectionEnd, "end"); renderEditor(); }
  });
  $("#example-chips").addEventListener("click", (e) => { const b = e.target.closest(".chip"); if (b) loadExample(b.dataset.id); });
  document.addEventListener("click", (e) => {
    const ln = e.target.closest(".ln");
    if (ln && Number(ln.dataset.line)) jumpToLine(Number(ln.dataset.line));
    const scn = e.target.closest(".scn");
    if (scn) { state.scenario = Number(scn.dataset.i); renderScenarios(state.result); }
  });
  window.addEventListener("resize", () => { if (state.result && state.result.scenarios.length) drawChart(state.result.scenarios[state.scenario]); });
}

init().catch((e) => toast("Failed to start: " + e.message, true));
