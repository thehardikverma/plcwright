# PLCwright ideas lab

What would make PLCwright genuinely different from every other "AI writes PLC code" tool? This
document is the result of a research and brainstorming pass (December 2026): what exists, where
the gaps are, 30 unconventional ideas ranked for a small open-source team, and the order we
recommend building them in. The top ideas already have working prototypes on the
`feat/ideas-lab` branch (see [lab/README.md](lab/README.md)).

## 1. What already exists

| Who | What it does | What it does not do |
| --- | --- | --- |
| **Siemens Eigen Engineering Agent** (GA April 2026, successor of Industrial Copilot) | Agent inside TIA Portal: SCL/LAD generation, test logic, fixing compile errors, legacy-logic explanation, HMI scripts, drive and network setup ([product page](https://www.siemens.com/en-us/products/tia-portal/eigen-engineering-agent/), [press release](https://press.siemens.com/global/en/pressrelease/siemens-launches-eigen-engineering-agent-bringing-purpose-built-ai-industrial)) | Siemens-only, licensed TIA Portal V19+, cloud. "Validation" means self-checks against project standards, not proofs or fault injection. |
| **Beckhoff TwinCAT Chat / TwinCAT 3 CoAgent (TE1700)** | Chat and agents inside TwinCAT for ST generation and refactoring, cloud or local LLMs, MCP for knowledge bases ([CoAgent docs](https://infosys.beckhoff.com/content/1033/te1700_tc3_coagent/19838684043.html)) | TwinCAT-only; no verification or testing stage. |
| **CODESYS AI + CODESYS Development System MCP Server** (Product of the Year 2026) | MCP server so external AI clients can read and write POUs and check compile errors ([CODESYS AI](https://www.codesys.com/products/engineering/ai-supported-engineering/)) | Needs a paid Professional Developer Edition; compile errors only, no behavioural or safety verification. |
| **Rockwell FactoryTalk Design Studio Copilot** | Cloud IDE assistant for Logix code generation and explanation ([comparison](https://wartens.com/news/plc-copilot-vendor-neutral-vs-vendor-ai)) | Rockwell-only, fixed model, no testing. |
| **Market overviews** | [24 copilots compared](https://plcsoftwareindex.com/ai-plc-programming/), [9 tools compared](https://anyautomation.ch/en/best-ai-for-plc-programming): the "Testing" column is "No" for almost every vendor tool | |
| **SemaPLC** (Midea AI, MIT, SPLASH 2026) | Open-source agentic IDE: NL to ST, compiles and runs on OpenPLC in Docker, forces inputs and traces variables, 16-tool MCP server ([repo](https://github.com/midea-ai/SemaPLC), [paper](https://arxiv.org/html/2608.18565v1)) | Closest open-source competitor. Verification is "input-verified" test runs on a live runtime; no exhaustive proofs, no fault models, needs Docker + OpenPLC. |
| **LLM4PLC** (2024) | LLM + grammar checker + compiler + nuXmv model checking loop, LoRA fine-tuning ([arXiv:2401.05443](https://arxiv.org/abs/2401.05443)) | Research pipeline; formal specs hand-written in SMV; needs nuXmv. |
| **Agents4PLC** (2024) | Multi-agent generation with RAG and closed-loop formal verification; benchmark of 23 tasks with SMV properties ([arXiv:2410.14209](https://arxiv.org/abs/2410.14209), [code](https://github.com/luoji-zju/agents4plc_release)) | Research code; verification tools only partially released; specs are expert-written. |
| **CERN PLCverif** (EPL-2.0) | Mature model-checking platform for Siemens PLC code via NuSMV/nuXmv/Theta/CBMC with requirement patterns ([GitLab](https://gitlab.com/plcverif-oss/cern.plcverif), [ICALEPCS 2021](https://proceedings.jacow.org/icalepcs2021/papers/mopv042.pdf)) | Expert tool, Siemens dialects, external solvers; no AI, no plant model, no fault injection. |
| **Trace2ST** (Nov 2026) | Recovers ST from PLC I/O traces with LLM generation + verification ([arXiv:2611.24979](https://arxiv.org/html/2611.24979v1)) | Research; shows that "logs/video to logic" is now feasible. |
| **Mitsubishi Electric** ladder analysis | LLM explains ladder programs in signal-change order using PLC log data ([ADVANCE Vol.193](https://www.advance.mitsubishielectric.com/advance/pdf/2026/193_TR5.pdf)) | In-house research. |
| **"Compilation Is Not Correctness"** (Oct 2026) | Scan-by-scan evaluation shows LLM PLC programs that compile are often wrong ([arXiv:2610.28675](https://arxiv.org/html/2610.28675)) | Confirms the gap PLCwright targets. |
| **LLM test generation for control logic** | ABB research: LLM writes test cases for ST ([arXiv:2405.01874](https://arxiv.org/abs/2405.01874), [code](https://github.com/hkoziolek/LLM-CodeGen-TestGen)) | Tests are only as good as the LLM's imagination; no plant, no faults. |
| **Fault injection for PLC software** | Model-based fault injection in virtual commissioning is a known academic method ([IFAC 2014](http://uamt.fei.stuba.sk/web/sites/subory/intranet/dokumentacia_konferencii/ifac2014/media/files/1238.pdf), [Procedia CIRP 2019](https://doi.org/10.1016/j.procir.2019.02.065)) | Not available in any AI coding tool or open-source PLC toolchain we found. |

### The gaps nobody fills well

1. **Guarantees, not suggestions.** Every vendor copilot stops at "it compiles". Research systems
   prove properties but need nuXmv, hand-written SMV specs and an expert. Nobody ships zero-install,
   automatic safety proofs for every generated program.
2. **Robustness against the real world.** Programs are tested against perfect sensors. Stuck photo-eyes,
   broken E-STOP wires, contact bounce, slow signals, scan jitter and power loss are where real
   accidents and downtime come from, and no AI tool injects them.
3. **Vendor-neutral, free, local.** Vendor tools lock you into one IDE and a licence; SemaPLC needs
   Docker and OpenPLC. PLCwright runs anywhere Python runs, with any LLM or none.
4. **Trust for AI edits.** When an AI changes a working program, nobody proves that only the intended
   behaviour changed.
5. **Shop-floor questions.** Technicians ask "why won't it start?" and "can the diverter fire while the
   belt is stopped?". Tools answer with prose; a model checker can answer with a proof or a concrete
   input sequence.

## 2. Ranked ideas

Score = impact × uniqueness × feasibility for a small open-source team (each 1-5, max 125).
**Status**: ✅ built (round 1: #1, #2, #13; round 2: #3, #5, #8 timed specs, #14), 🟡 partial, ⬜ not started.

| # | Idea | I | U | F | Score | Status |
|---|------|---|---|---|------:|--------|
| 1 | Chaos / fault-injection testing (`plcwright chaos`) | 5 | 5 | 5 | 125 | ✅ |
| 2 | Zero-install formal safety proofs (`plcwright prove`) | 5 | 4 | 5 | 100 | ✅ |
| 3 | Equivalence checking: prove an AI edit changed only what was asked (`plcwright diff-prove`) | 5 | 5 | 4 | 100 | ✅ |
| 4 | Proof- and chaos-guided repair loop | 5 | 4 | 5 | 100 | ⬜ |
| 5 | "Why won't it run?" troubleshooting by reachability queries (`plcwright why`) | 5 | 5 | 4 | 100 | ✅ |
| 6 | Self-hardening: auto-insert diagnostics for chaos findings, re-verify | 5 | 5 | 4 | 100 | ⬜ |
| 7 | Natural-language what-if questions answered with proofs or witnesses | 5 | 5 | 4 | 100 | ⬜ |
| 8 | Natural-language test specs, including timed ones | 5 | 4 | 4 | 80 | 🟡 (timed specs ✅, LLM fallback ⬜) |
| 9 | Safety-case evidence report (requirement → property → proof) | 4 | 5 | 4 | 80 | ⬜ |
| 10 | Time-travel "explain this scan" debugger | 4 | 4 | 4 | 64 | ⬜ |
| 11 | Spec mining: suggest invariants from simulation traces | 4 | 4 | 4 | 64 | ⬜ |
| 12 | Public safety benchmark and leaderboard for LLMs | 4 | 4 | 4 | 64 | ⬜ |
| 13 | MCP server so any AI agent can use PLCwright (`plcwright mcp`) | 4 | 3 | 5 | 60 | ✅ |
| 14 | Counterexample → permanent regression scenario export (`--save-scenario`, `plcwright regress`) | 4 | 3 | 5 | 60 | ✅ |
| 15 | Mutation testing of the scenario suite | 3 | 4 | 5 | 60 | ⬜ |
| 16 | Best-of-N generation selected by proofs | 4 | 3 | 5 | 60 | ⬜ |
| 17 | Legacy code archaeology (PLCopen XML / IL / ladder import) | 5 | 4 | 3 | 60 | ⬜ |
| 18 | Student tutor mode | 3 | 3 | 5 | 45 | ⬜ |
| 19 | Video-to-PLC | 4 | 5 | 2 | 40 | ⬜ |
| 20 | Trace/log-to-PLC (historian CSV → ST + tests) | 4 | 3 | 3 | 36 | ⬜ |
| 21 | Vendor dialect transpiler with equivalence proof | 4 | 3 | 3 | 36 | ⬜ |
| 22 | Energy advisor | 3 | 4 | 3 | 36 | ⬜ |
| 23 | OT security linter | 3 | 4 | 3 | 36 | ⬜ |
| 24 | Commissioning recorder | 3 | 4 | 3 | 36 | ⬜ |
| 25 | Uncertainty heat-map on generated code | 3 | 3 | 4 | 36 | ⬜ |
| 26 | Plant-model learning from data | 4 | 4 | 2 | 32 | ⬜ |
| 27 | Auto-generated web HMI | 3 | 2 | 4 | 24 | ⬜ |
| 28 | Voice / phone operator mode | 2 | 4 | 3 | 24 | ⬜ |
| 29 | Multi-PLC network chaos | 3 | 4 | 2 | 24 | ⬜ |
| 30 | Fieldbus bridges for hardware-in-the-loop | 4 | 2 | 3 | 24 | ⬜ (ROS 2 track) |

### Rationale

**1. Chaos / fault-injection testing.** Real machines fail through their field devices: a photo-eye
gets dirty and sticks, a wire breaks, a contact bounces, a fieldbus adds delay, the cabinet browns out.
`plcwright chaos` replays every station scenario with each fault from a catalogue built from the
program's I/O binding (stuck ON/OFF, wire break, chatter, delay, frozen and noisy analog values, scan
jitter, PLC power blips), plus seeded random multi-fault fuzzing with automatic minimisation. Safety
is judged on the *true* plant and operator signals, not what the PLC saw, so it catches what matters:
an overflow because the high switch stuck, a restart after a power blip, an E-STOP that a broken wire
disables. Each finding comes with a concrete fix. No copilot and no open-source PLC tool we found does
this; academic fault-injection work exists but has never reached practitioners. It is also a teaching
tool: it explains fail-safe wiring (normally-closed E-STOP) and edge-triggered START in context.

**2. Zero-install formal safety proofs.** LLM4PLC, Agents4PLC and PLCverif show that model checking
PLC code works, but they need nuXmv and hand-written SMV specifications. `plcwright prove` is a pure
Python explicit-state model checker built on PLCwright's own interpreter: it explores every reachable
state under every input combination, abstracts IEC timers into "may elapse at any later scan" automata
(sound for any preset and scan time), derives the station's safety rules automatically (E-STOP
de-energises, interlocks, STOP dominance, no unexpected start via a `SINCE` operator), checks
reachability so a proof cannot be vacuous, and replays every counterexample on the real timed
interpreter to say *confirmed* or *possible*. On the built-in examples complete proofs take
milliseconds. The demo `docs/lab/sorter_restart_bug.st` passes PLCwright's lint and all 7 simulation
scenarios, yet `prove` finds in 0.02 s a three-scan sequence in which the belt restarts by itself after
STOP.

**3. Equivalence checking for AI edits.** The killer feature for trust: "make the pause 3 s" should
change only the pause. Run the model checker on the product of the old and new program with shared
inputs and report the first diverging output, optionally limited to "outputs other than X". This is a
small extension of the checker (two machines, one state key) and directly answers the fear of letting an
AI touch a running line. It also enables safe refactoring and vendor-dialect migration (idea 21).
*Built in round 2:* `plcwright diff-prove OLD.st NEW.st [--ignore OUT] [--allow EXPR]`; a changed timer
preset switches to exact timing automatically (see [lab/README.md](lab/README.md)).

**4. Proof- and chaos-guided repair.** Feed counterexamples ("after START, BOX, STOP, then timer
elapsed, MOTOR turned on") and chaos findings into the existing repair loop. Counterexamples are far
more actionable for an LLM than "scenario failed". Agents4PLC showed verification feedback raises pass
rates; we add plant-level fault feedback nobody else has. Coordinate with the accuracy track, which owns
the pipeline.

**5. "Why won't it run?"** A technician's real question. Given the program and a snapshot of inputs and
outputs, ask the checker for the shortest input sequence that makes `MOTOR` TRUE, or which input
conditions currently block it (backward slicing on the IF conditions plus reachability). The answer is
"press RESET first: the high-high latch is still set (line 42)", backed by a witness trace.
*Built in round 2:* `plcwright why FILE TARGET [--state VAR=V] [--fix IN=V]` returns the shortest witness
(with its real time) or a proof of impossibility plus the blocking conditions and their lines.

**6. Self-hardening.** When chaos finds that a stuck sensor causes a hazard, let the LLM propose
standard diagnostic logic (discrepancy timers, plausibility checks between redundant sensors, watchdogs
on expected transitions), then re-run chaos and prove that the original behaviour is unchanged when no
fault is present (idea 3). This loop could make PLCwright output measurably more robust than human first
drafts.

**7. Natural-language what-if questions.** "Can the diverter fire while the belt is stopped?" becomes the
reachability goal `DIVERTER AND NOT MOTOR`; the answer is "no, proved over 39 states" or a concrete
input sequence. LLM translation with the offline pattern translator as a fallback, always showing the
formal property so the user can check the translation.

**8. Natural-language test specs.** Partly built: `--spec "STAR_K and DELTA_K must never be on
together"` is translated offline into a property and proved. Next: timed specs ("motor stops within
100 ms of E-STOP", "the pump never runs longer than 30 s") compiled into simulation scenarios and
bounded-response properties, plus an LLM fallback for sentences the patterns do not cover.
*Built in round 2:* `HELD(x, ms)` and `RESPONDS(trigger, response, ms[, abort])` in the property language,
English patterns such as "after START_PB, MOTOR is on within 100 ms unless E_STOP" and "if LEVEL_HIGH for
2 s then ALARM", checked with exact timing. Still open: the LLM fallback (needs the accuracy track).

**9. Safety-case evidence report.** A PDF/HTML report that traces each requirement sentence to its
formal property, proof result, chaos results and scenario runs, with tool versions and hashes. Engineers
need exactly this for internal sign-off and ISO 13849 / IEC 62061 documentation. Nobody generates it
automatically; we already have all the data.

**10. Time-travel "explain this scan" debugger.** In the web UI, click any moment of the timeline and
see why each output has its value: which statement wrote it, which condition was TRUE, and which input
or timer made it so (dynamic slicing over the interpreter). Step backwards and forwards through scans.
Mitsubishi's research explains ladder logic in signal-change order; this makes that interactive.

**11. Spec mining.** Run the scenarios, mine candidate invariants (Daikon-style: "MOTOR implies NOT
E_STOP", "DIVERTER implies MOTOR"), prove them, and show the proven ones as plain-English documentation
and the unproven ones as questions. That gives automatic properties for programs with no station.

**12. Public safety benchmark.** Tasks + station + properties + chaos catalogue → "pass@1 with proof"
and "chaos score" per model, published as a leaderboard. "Compilation Is Not Correctness" shows the need;
a reproducible leaderboard would put PLCwright on the map for model vendors and researchers.

**13. MCP server.** Built: `plcwright mcp` exposes check, prove, chaos, generate, stations and examples
to Claude Desktop, Cursor, VS Code or any agent. CODESYS and SemaPLC have MCP servers too, but theirs
drive an IDE or a runtime; ours gives agents *verification*, free and vendor-neutral. API keys stay in the
server environment and are never tool arguments.

**14. Counterexample → regression scenario.** Every bug that `prove` or `chaos` finds becomes a
permanent scenario file that the simulator runs on every change, which turns one-off findings into a
growing test suite. *Built in round 2:* `--save-scenario DIR` on `prove`, `why`, `diff-prove` and `chaos`,
replayed with `plcwright regress PROGRAM.st DIR` (PASS/FAIL per file, exit code 1 on failure).

**15. Mutation testing.** Mutate the program (flip AND/OR, drop NOT, change presets) and check that the
scenarios and properties catch each mutant. That measures whether the tests are strong enough, which
matters most for generated tests.

**16. Best-of-N with proofs.** Ask the model for N candidates (cheap with Groq or local models), prove and
chaos-test all of them, and return the best. That trades tokens for reliability without fine-tuning.

**17. Legacy code archaeology.** Import PLCopen XML (TC6), Siemens SCL/AWL exports or Rockwell L5X ST
routines; produce a plain-English description, a state diagram (Mermaid) inferred from the reachable
state graph the checker already builds, and characterisation tests (reachability witnesses for every
output edge). Siemens Eigen "clarifies legacy logic"; nobody generates verified tests and diagrams for
free. The import formats are the hard part, hence F=3.

**18. Student tutor mode.** Line-by-line explanations, "predict the next scan" quizzes generated from
the program, and safety lessons triggered by lint and chaos findings. That fits universities and
self-learners, the project's first audience.

**19. Video-to-PLC.** Film a machine; a vision model (BYOK) turns frames into an event timeline
("cylinder A extends, sensor B lights"), from which a state machine, ST and scenarios are generated. It is
spectacular and unique, but accuracy is limited and a GPU or paid vision API is needed. Build it on top
of idea 20, since a video is just a noisy trace.

**20. Trace/log-to-PLC.** Historian or PLC trace CSV → candidate ST that reproduces the trace, verified
by replay (Trace2ST shows it works). Useful for lost source code and for documenting behaviour.

**21. Vendor dialect transpiler.** ST ↔ Siemens SCL ↔ Rockwell ST ↔ CODESYS, with equivalence checked
on the interpreter (idea 3).

**22-30.** Energy advisor (simulated energy use, idle-shutdown suggestions); OT security linter
(hidden output overrides, logic bombs, unsafe remote writes); commissioning recorder (turn forced I/O
during commissioning into tests); an uncertainty heat-map that highlights lines the model was unsure
about; learning plant models from data; auto web HMI from the I/O table; voice/phone mode for operators
(a fun demo, low value until the core is trusted); multi-PLC network chaos (latency and loss between
controllers); and fieldbus bridges for hardware-in-the-loop (owned by the ROS 2 / I/O-bridge track).

## 3. Recommended sequence

1. **Done (round 1, PR #26):** `prove`, `chaos`, `mcp`, offline English specs.
2. **Done (round 2, this branch):** equivalence checking (#3), "why won't it run?" (#5), timed English
   specs with exact timing (#8, without the LLM fallback), regression scenarios (#14).
3. **Next:**
   - wire counterexamples, `why` answers and chaos findings into the repair loop (#4) once the accuracy
     track's pipeline work has merged;
   - self-hardening (#6): chaos finding → LLM-proposed diagnostics → `chaos` again → `diff-prove` that
     fault-free behaviour is unchanged (all building blocks now exist);
   - the safety-case report (#9) from `prove` + `chaos` + `regress` results.
4. **Then:** what-if questions in plain English (#7, a thin layer over `why`), and the explain-this-scan
   debugger plus Prove/Chaos/Diff tabs in the web UI (#10) after the web hardening track.
4. **Later:** the public benchmark (#12), legacy import (#17), trace-to-ST (#20), then video-to-PLC
   (#19) on top of it.

### Known limits of the prototypes

- `prove` enumerates inputs explicitly (up to 4096 combinations per scan) and keeps every state in
  memory. That is fine for station-sized programs; large programs need symbolic methods (BDD or SMT; z3
  as an optional backend is the natural next step). Counters that count without bound give `bounded`
  results; a counter abstraction would turn many of them into proofs.
- Timer `ET` values are abstracted to 0 or PT; programs that compare `ET` are flagged as approximate.
- `chaos` uses the station plant models, so hazards are limited to what the plants model (tank
  overflow, star-delta short circuit, interlocks, E-STOP, unexpected start).
- English specs use offline patterns; anything else needs the formal syntax until the LLM fallback lands.
- Exact timing (timed specs, `diff-prove` on changed presets) uses one fixed scan time and lets inputs
  change only on that grid; it is exact for that scan time, not for every scan time. Long delays at a
  10 ms scan mean many states, so use `--scan-ms 100` for second-scale timers.
- `diff-prove` in abstract mode links same-named timers (they elapse together), so "equivalent" means
  "equivalent if each timer has the same preset in both versions, for any preset value"; renamed timers
  are treated as unrelated. Programs must have the same input names to be compared meaningfully.
- `why` blockers come from conditions on the assignments that feed the target (up to 5 variables deep),
  evaluated after each scan; they explain most stuck latches and interlocks but are a heuristic, not a
  minimal explanation.
- Regression scenarios replay inputs on a regular scan grid; a reach scenario (`why`) also pins *when*
  the target turns on, so a deliberate timing change makes it fail and it must be re-saved.
