/* PLCwright web UI - the Prove and Chaos tabs (ideas lab). Loaded before app.js; uses its helpers at call time. */
"use strict";

const SIGNAL_PALETTE = { in: "#60a5fa", out: "#4ade80" };

/* ------------------------------------------------------------ program picker (shared by both tabs) */
function fillLabSources() {
  for (const id of ["#prove-src", "#chaos-src"]) {
    const sel = $(id), old = sel.value;
    const hasCode = !!$("#code").value.trim();
    sel.innerHTML = `<option value="editor"${hasCode ? "" : " disabled"}>Code in the Generate &amp; verify tab${hasCode ? "" : " (nothing there yet)"}</option>`
      + `<optgroup label="Passes the normal checks, but has a flaw">${state.meta.samples.map((x) => `<option value="sample:${esc(x.id)}" title="${esc(x.note)}">${esc(x.title)}</option>`).join("")}</optgroup>`
      + `<optgroup label="Built-in examples">${state.meta.examples.map((x) => `<option value="example:${esc(x.id)}">${esc(x.title)}${x.unsafe ? " (unsafe on purpose)" : ""}</option>`).join("")}</optgroup>`;
    // keep the user's own choice; until they choose, follow the editor (code appears there after every run)
    const keep = sel.dataset.touched && old && [...sel.options].some((o) => o.value === old && !o.disabled);
    sel.value = keep ? old : (hasCode ? "editor" : (id === "#prove-src" ? "sample:sorter_restart_bug" : "sample:tank_no_hh"));
  }
}

function labProgram(selId) {
  const v = $(selId).value;
  if (v === "editor") {
    const code = $("#code").value;
    if (!code.trim()) throw new Error("There is no program in the editor yet - pick an example or generate one first.");
    const side = $("#station").value;
    return { code, station: side === "auto" ? (state.result ? state.result.station.id : "auto") : side };
  }
  return { example: v.slice(v.indexOf(":") + 1) };
}

const lines = (id) => $(id).value.split("\n").map((x) => x.trim()).filter(Boolean);

function fmtVals(d, empty = "nothing") {
  const parts = [];
  for (const [k, v] of Object.entries(d || {})) {
    if (typeof v === "boolean") { if (v) parts.push(k); } else if (v) parts.push(`${k}=${typeof v === "number" && !Number.isInteger(v) ? +v.toFixed(3) : v}`);
  }
  return parts.length ? parts.map((p) => `<span class="sig">${esc(p)}</span>`).join(", ") : `<span class="muted">${empty}</span>`;
}

function listBlock(el, items, cls) {
  el.innerHTML = items.map((n) => `<div class="note ${cls || ""}">${esc(n)}</div>`).join("");
}

function statChips(el, chips) {
  el.innerHTML = chips.map(([k, v]) => `<li>${esc(k)} <b>${esc(v)}</b></li>`).join("");
}

/* ------------------------------------------------------------ counterexample on a timeline */
function traceRows(steps) {
  const rows = [];
  const seen = new Set();
  for (const kind of ["in", "out"]) {
    const field = kind === "in" ? "inputs" : "outputs";
    const keys = [];
    for (const s of steps) for (const k of Object.keys(s[field] || {})) if (!keys.includes(k)) keys.push(k);
    for (const k of keys) {
      const vals = steps.map((s) => (s[field] || {})[k]);
      // skip signals that never leave their idle value: they only add noise to a short trace
      if (!vals.some((v) => (typeof v === "boolean" ? v : Number(v) !== 0 && v !== null && v !== undefined && v !== ""))) continue;
      const id = `${kind}:${k}`;
      if (!seen.has(id)) { seen.add(id); rows.push({ kind, name: k, vals }); }
    }
  }
  return rows;
}

function drawTrace(box, steps, opts = {}) {
  const rows = traceRows(steps);
  const n = steps.length;
  const L = 150, R = 16, ROW = 26, TOP = 24, BOT = 24;
  const cw = Math.max(54, Math.min(120, (box.clientWidth - L - R - 4) / Math.max(1, n)));
  const W = L + n * cw + R, H = TOP + Math.max(1, rows.length) * ROW + BOT;
  const x = (i) => L + i * cw;
  const label = opts.label || "Signal trace";
  let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}: ${n} scans, signals ${rows.map((r) => esc(r.name)).join(", ") || "none active"}. The table below lists every scan.">`;
  if (opts.bad) svg += `<rect x="${x(n - 1)}" y="${TOP - 6}" width="${cw}" height="${H - TOP - BOT + 12}" fill="#dc2626" fill-opacity=".22"/>`;
  for (let i = 0; i <= n; i++) svg += `<line x1="${x(i)}" y1="${TOP - 6}" x2="${x(i)}" y2="${H - BOT + 6}" stroke="#1e293b"/>`;
  for (let i = 0; i < n; i++) {
    svg += `<text x="${x(i) + cw / 2}" y="${H - 6}" text-anchor="middle">scan ${i + 1}</text>`;
    const ev = steps[i].timer_events || [];
    if (ev.length) svg += `<g><title>${esc(ev.join("; "))}</title><path d="M${x(i) + 6} 4 L${x(i) + 18} 4 L${x(i) + 12} 14 Z" fill="#f59e0b"/><text x="${x(i) + 22}" y="12" text-anchor="start">timer</text></g>`;
  }
  rows.forEach((r, ri) => {
    const y0 = TOP + ri * ROW, hi = y0 + 4, lo = y0 + ROW - 6;
    const colour = SIGNAL_PALETTE[r.kind];
    svg += `<text x="${L - 8}" y="${y0 + ROW / 2 + 3}" text-anchor="end">${r.kind === "in" ? "in " : "out "}${esc(r.name)}</text>`;
    if (r.vals.every((v) => typeof v === "boolean" || v === undefined)) {
      let d = "";
      r.vals.forEach((v, i) => {
        const y = v ? hi : lo;
        d += (i ? `L${x(i)} ${y}` : `M${x(i)} ${y}`) + `L${x(i + 1)} ${y}`;
        if (v) svg += `<rect x="${x(i)}" y="${hi}" width="${cw}" height="${lo - hi}" fill="${colour}" fill-opacity=".2"/>`;
      });
      svg += `<path d="${d}" fill="none" stroke="${colour}" stroke-width="1.8"/>`;
    } else {
      r.vals.forEach((v, i) => { svg += `<text x="${x(i) + cw / 2}" y="${y0 + ROW / 2 + 4}" text-anchor="middle" fill="${colour}">${esc(typeof v === "number" && !Number.isInteger(v) ? +v.toFixed(2) : v)}</text>`; });
    }
  });
  if (!rows.length) svg += `<text x="${L}" y="${TOP + 16}">every signal stays off in this trace</text>`;
  box.innerHTML = svg + "</svg>";
}

function traceTable(steps, opts = {}) {
  const timed = steps.some((s) => s.t_ms !== undefined);
  const body = steps.map((s, i) => {
    const last = opts.bad && i === steps.length - 1;
    const ev = (s.timer_events || []).map((e) => `<span class="ev">▶ ${esc(e)}</span>`).join("<br>");
    return `<tr class="${last ? "bad" : ""}"><td class="n">${timed ? ((s.t_ms || 0) / 1000).toFixed(2) + " s" : i + 1}</td><td>${fmtVals(s.inputs)}</td><td>${ev || '<span class="muted">-</span>'}</td><td>${fmtVals(s.outputs)}${last ? ` <b>← ${esc(opts.badText || "rule broken here")}</b>` : ""}</td></tr>`;
  }).join("");
  return `<table><thead><tr><th scope="col" class="n">${timed ? "Time" : "Scan"}</th><th scope="col">Inputs ON</th><th scope="col">Timer events</th><th scope="col">Outputs ON</th></tr></thead><tbody>${body}</tbody></table>`;
}

/* ------------------------------------------------------------ Prove */
const PROVE_LABEL = { proved: "PROVED", bounded: "BOUNDED", violated: "VIOLATED", error: "ERROR" };
const PROVE_BADGE = { proved: "proved", bounded: "bounded", violated: "violated", error: "violated" };

function reachLabel(r) { return r.reachable === true ? ["REACHABLE", "reach-yes"] : r.reachable === false ? ["UNREACHABLE", "warn"] : ["NOT FOUND", "bounded"]; }

function proveItems(r) {
  return [
    ...r.properties.map((p) => ({ kind: "rule", p, label: PROVE_LABEL[p.status] || p.status.toUpperCase(), cls: PROVE_BADGE[p.status] || "skip" })),
    ...r.reach.map((g) => { const [label, cls] = reachLabel(g); return { kind: "reach", p: g, label, cls }; }),
  ];
}

function renderProve(r) {
  state.prove = { r, items: proveItems(r), sel: 0 };
  const bad = r.properties.filter((p) => p.status === "violated" || p.status === "error").length;
  const proved = r.properties.filter((p) => p.status === "proved").length;
  const bounded = r.properties.filter((p) => p.status === "bounded").length;
  const first = state.prove.items.findIndex((i) => i.kind === "rule" && (i.p.status === "violated" || i.p.status === "error"));
  state.prove.sel = Math.max(0, first);
  const v = bad ? "fail" : r.complete ? "pass" : "warn";
  const head = bad ? `${bad} rule${bad > 1 ? "s" : ""} violated` : r.complete ? "Every rule is proved" : "No violation found (bounded)";
  const how = { complete: "complete search: results are proofs", bounded: "stopped at the depth limit: no proof beyond it", refuted: "stopped early: every rule already has a counterexample", error: "stopped by a runtime error" }[r.stop_reason] || r.stop_reason;
  $("#prove-out").hidden = false;
  $("#prove-verdict").className = `verdict ${v}`;
  $("#prove-verdict").innerHTML = `<div class="icon" aria-hidden="true">${{ pass: "✓", warn: "!", fail: "✕" }[v]}</div><div><div class="big">${head}</div><div class="sub">${esc(r.program)} · ${proved} proved, ${bounded} bounded, ${bad} violated · ${esc(how)}</div></div>`;
  const notes = [...(r.notes || [])];
  if (r.assumptions && r.assumptions.length) notes.push(`Assuming: ${r.assumptions.join("; ")}`);
  listBlock($("#prove-notes"), notes);
  if (r.never_on && r.never_on.length) $("#prove-notes").insertAdjacentHTML("beforeend", `<div class="note error">Never ON in any reachable state: ${esc(r.never_on.join(", "))} - is the output dead?</div>`);
  const combos = Object.values(r.inputs).reduce((a, d) => a * d.length, 1);
  statChips($("#prove-stats"), [["states", r.states.toLocaleString()], ["transitions", r.transitions.toLocaleString()], ["depth", `${r.depth} scans`], ["inputs", `${Object.keys(r.inputs).length} (${combos} combinations per scan)`], ["timers", r.timers.length ? r.timers.join(", ") : "none"], ["time", `${r.seconds.toFixed(2)} s`]]);
  $("#prove-badge").innerHTML = bad ? badge("err", `${bad} VIOLATED`) : r.complete ? badge("ok", "ALL PROVED") : badge("warn", "BOUNDED");
  announce(`Proof finished. ${head}. ${proved} proved, ${bounded} bounded, ${bad} violated.`);
  renderProveList();
}

function renderProveList() {
  const { items, sel } = state.prove;
  $("#prove-list").innerHTML = items.map((it, i) => `<button type="button" class="scn ${i === sel ? "active" : ""}" data-i="${i}" aria-pressed="${i === sel}"><span><span class="name">${esc(it.p.name)}</span><span class="sub">${it.kind === "reach" ? "can it happen?" : esc(it.p.origin === "station" ? "station rule" : it.p.origin === "spec" ? "your plain-English rule" : "your rule")}</span></span><span class="badge ${it.cls}">${it.label}</span></button>`).join("");
  renderProveDetail(items[sel]);
}

function renderProveDetail(it) {
  const el = $("#prove-detail");
  if (!it) { el.innerHTML = `<p class="muted">No rules to show.</p>`; return; }
  const p = it.p;
  let html = `<h3>${esc(p.name)} <span class="badge ${it.cls}">${it.label}</span></h3><div class="formula" tabindex="0" role="group" aria-label="Rule formula">${esc(p.text)}</div>`;
  if (p.explanation) html += `<p>${esc(p.explanation)}</p>`;
  let steps = [], bad = false, title = "";
  if (it.kind === "rule") {
    html += `<p>${esc(p.detail)}</p>`;
    if (p.status === "violated" || p.status === "error") { steps = p.counterexample; bad = true; title = "Counterexample: the shortest input sequence that breaks the rule"; }
    if (p.status === "violated" && p.confirmed && p.replay.length) html += `<p><b>Confirmed:</b> the timed interpreter reproduces it at t = ${p.replay[p.replay.length - 1].t_ms} ms.</p>`;
  } else {
    html += `<p>${p.reachable === true ? `Yes - it can happen after ${p.witness.length} scan(s).` : p.reachable === false ? "No - this can never happen (unreachable). A rule about it would hold vacuously." : "Not found within the explored depth."}</p>`;
    if (p.reachable && p.witness.length) { steps = p.witness; title = "Witness: an input sequence that makes it happen"; }
  }
  if (steps.length) {
    html += `<h4 class="trace-title">${esc(title)}</h4><div class="chart" id="prove-chart"></div><div class="timeline trace" tabindex="0" role="region" aria-label="${esc(title)}, scan by scan">${traceTable(steps, { bad, badText: "rule broken here" })}</div>`;
    if (it.kind === "rule" && p.replay && p.replay.length) html += `<details class="adv"><summary>Timed replay on the real interpreter</summary><div class="timeline trace" tabindex="0" role="region" aria-label="Timed replay">${traceTable(p.replay, { bad })}</div></details>`;
  }
  el.innerHTML = html;
  if (steps.length) drawTrace($("#prove-chart"), steps, { bad, label: title });
}

async function runProve() {
  let prog;
  try { prog = labProgram("#prove-src"); } catch (e) { toast(e.message, true); return; }
  busy(true, "Exploring every reachable state…");
  $("#prove-btn").disabled = true;
  try {
    const body = { ...prog, properties: lines("#prove-props"), specs: lines("#prove-specs"), reach: lines("#prove-reach"), assume: lines("#prove-assume"), time_limit: Number($("#prove-time").value) || undefined };
    renderProve(await api("/api/prove", body));
  } catch (e) { toast(e.message, true); announce(`Proof failed: ${e.message}`); } finally { busy(false); $("#prove-btn").disabled = false; }
}

/* ------------------------------------------------------------ Chaos */
function renderChaos(r) {
  const errs = r.findings.filter((f) => f.severity === "ERROR").length, warns = r.findings.length - errs;
  const v = !r.baseline_safe || errs ? "fail" : warns ? "warn" : "pass";
  const head = !r.baseline_safe ? "Unsafe even without faults" : errs ? `${errs} safety problem${errs > 1 ? "s" : ""} found` : warns ? "Safe, with design warnings" : "No unsafe behaviour found";
  $("#chaos-out").hidden = false;
  const cls = v === "pass" ? "" : v === "warn" ? "warn" : "err";
  $("#chaos-verdict").className = `verdict ${v}`;
  $("#chaos-verdict").innerHTML = `<div class="icon" aria-hidden="true">${{ pass: "✓", warn: "!", fail: "✕" }[v]}</div><div><div class="big">${esc(head)}</div>
    <div class="score"><span class="big" id="chaos-score-text">Safety score ${Math.round(r.score)}%</span><div class="meter ${cls}" role="meter" aria-label="Safety score" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(r.score)}"><span style="width:${Math.max(0, Math.min(100, r.score))}%"></span></div></div>
    <div class="sub">${esc(r.program)} on the ${esc(r.station)} station · share of faulty runs with no new safety error</div></div>`;
  const notes = [];
  if (!r.baseline_safe) notes.push("The program is already unsafe WITHOUT faults - fix these first: " + r.baseline.flatMap((b) => b.violations.map((x) => `${b.scenario}: ${x.message}`)).join(" | "));
  listBlock($("#chaos-notes"), notes, "error");
  statChips($("#chaos-stats"), [["faulty runs", r.runs], ["random multi-fault", r.fuzz_runs], ["random unsafe", r.fuzz_unsafe], ["seed", r.seed], ["time", `${r.seconds.toFixed(1)} s`]]);

  const rows = r.faults.map((s) => `<tr><th scope="row" class="sig">${esc(s.fault)}</th><td class="num">${s.runs}</td><td class="num ${s.unsafe_runs ? "bad" : ""}">${s.unsafe_runs}${s.unsafe_runs ? '<span class="sr-only"> unsafe</span>' : ""}</td><td class="num">${s.warnings}</td><td class="num">${s.degraded_runs}</td><td class="num">${s.detected_runs}</td></tr>`).join("")
    + (r.fuzz_runs ? `<tr><th scope="row">random multi-fault combinations</th><td class="num">${r.fuzz_runs}</td><td class="num ${r.fuzz_unsafe ? "bad" : ""}">${r.fuzz_unsafe}</td><td class="num">-</td><td class="num">-</td><td class="num">-</td></tr>` : "");
  $("#chaos-faults-table").innerHTML = `<table class="tbl"><caption>Faults tried (${r.faults.length})</caption><thead><tr><th scope="col">Fault</th><th scope="col" class="num">Runs</th><th scope="col" class="num">Unsafe</th><th scope="col" class="num">Warnings</th><th scope="col" class="num">Degraded</th><th scope="col" class="num">Alarm raised</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="help">Unsafe = a safety rule broke. Degraded = a normal scenario check failed. Alarm raised = the program lit its fault lamp.</p>`;

  $("#chaos-badge").innerHTML = errs ? badge("err", `${errs} ERROR${errs > 1 ? "S" : ""}`) : warns ? badge("warn", `${warns} WARNING${warns > 1 ? "S" : ""}`) : badge("ok", "NONE");
  $("#chaos-findings").innerHTML = r.findings.length ? r.findings.map((f) => `<div class="finding"><div class="head">${badge(f.severity, f.severity)}<span class="where">${esc(f.fault)} · ${esc(f.scenario)}</span></div><div>${esc(f.message)}</div>${f.hint ? `<div class="fix"><b>Fix:</b> ${esc(f.hint)}</div>` : ""}</div>`).join("") : `<div class="okline">✓ No findings: the program stayed safe under every fault tried.</div>`;
  announce(`Chaos test finished. ${head}. Safety score ${Math.round(r.score)} percent. ${errs} errors, ${warns} warnings, ${r.runs} faulty runs.`);
}

async function runChaos() {
  let prog;
  try { prog = labProgram("#chaos-src"); } catch (e) { toast(e.message, true); return; }
  busy(true, "Injecting faults and re-running the scenarios…");
  $("#chaos-btn").disabled = true;
  try {
    const body = { ...prog, faults: lines("#chaos-faults"), fuzz: Number($("#chaos-fuzz").value) || 0, seed: Number($("#chaos-seed").value) || 0, task: $("#task").value };
    renderChaos(await api("/api/chaos", body));
  } catch (e) { toast(e.message, true); announce(`Chaos test failed: ${e.message}`); } finally { busy(false); $("#chaos-btn").disabled = false; }
}

/* ------------------------------------------------------------ tabs */
function selectTab(name, focus = false) {
  for (const t of document.querySelectorAll(".tab")) {
    const on = t.dataset.tab === name;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
    $(`#panel-${t.dataset.tab}`).hidden = !on;
    if (on && focus) t.focus();
  }
  state.tab = name;
  if (name !== "verify") fillLabSources();
  if (name === "prove" && state.prove) renderProveList();  // charts measure their width, so redraw when shown
}

function initLab() {
  fillLabSources();
  const tabs = [...document.querySelectorAll(".tab")];
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => selectTab(t.dataset.tab));
    t.addEventListener("keydown", (e) => {
      const j = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
      if (j === undefined) return;
      e.preventDefault();
      selectTab(tabs[(j + tabs.length) % tabs.length].dataset.tab, true);
    });
  });
  for (const id of ["#prove-src", "#chaos-src"]) $(id).addEventListener("change", (e) => { e.target.dataset.touched = "1"; });
  $("#prove-btn").addEventListener("click", runProve);
  $("#chaos-btn").addEventListener("click", runChaos);
  $("#prove-list").addEventListener("click", (e) => {
    const b = e.target.closest(".scn");
    if (!b) return;
    state.prove.sel = Number(b.dataset.i);
    renderProveList();
    const again = $(`#prove-list .scn[data-i="${state.prove.sel}"]`);
    if (again) again.focus();
  });
  window.addEventListener("resize", () => { if (state.tab === "prove" && state.prove) renderProveList(); });
}
