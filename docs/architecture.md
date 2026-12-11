# Architecture

PLCwright is a pipeline of small, independent stages. Each stage is a plain
Python module with no global state, so later stages of the roadmap (a ROS 2 /
Gazebo cell, a fully autonomous fix loop, real hardware) can reuse them.

```
           task (plain English)
                  │
        ┌─────────▼─────────┐   llm/        prompts.py   - system prompt + station I/O contract
        │ 1. Generate       │               providers/   - one small file per provider (13) over 4 wire protocols
        │                   │               chain.py     - streaming, retry/backoff, fallback chain, model auto-pick
        │                   │   examples/   offline mode: closest tested example
        └─────────┬─────────┘
                  │ Structured Text
        ┌─────────▼─────────┐   compiler/   matiec.py    - runs matiec `iec2c`, parses errors
        │ 2. Compile check  │   st/         parser + analyzer fallback when matiec is missing
        └─────────┬─────────┘
                  │ AST (st/ast.py)
        ┌─────────▼─────────┐   safety/     linter.py    - static rules + dynamic probes (SAF001-SAF015)
        │ 3. Safety lint    │
        └─────────┬─────────┘
        ┌─────────▼─────────┐   sim/        core.py      - scan loop, events, trace, check helpers
        │ 4. Simulate       │   stations/   conveyor, tank, traffic, star_delta: I/O contract,
        └─────────┬─────────┘               plant physics and test scenarios
                  │
        pipeline.py ── PipelineResult (JSON) ──► cli.py  /  web/server.py + web/static (UI)
                  ▲                                              │
                  └──────── repair loop: problems fed back to the LLM (stage-3 seed)
```

## Modules

| Module | Responsibility |
| --- | --- |
| `st/lexer.py`, `st/parser.py`, `st/ast.py` | Tokenise and parse the supported IEC 61131-3 ST subset into an AST with line numbers. |
| `st/analyzer.py` | Semantic checks (undeclared names, type mismatches, bad FB parameters). Used as the compile fallback. |
| `st/interpreter.py`, `st/stdlib.py` | Scan-cycle interpreter and the standard FBs (TON, TOF, TP, R_TRIG, F_TRIG, CTU, CTD, CTUD, SR, RS) on a simulated clock. |
| `compiler/matiec.py` | Locates and runs matiec, normalises its error messages, falls back to the analyzer. |
| `safety/linter.py` | Safety rules. Static rules walk the AST; dynamic probes execute the program with randomised inputs (e-stop, power-up, stop dominance, interlocks). |
| `stations/*` | A station = I/O contract + safety metadata (e-stop, safe outputs, interlocks) + plant model + scenarios. |
| `sim/core.py` | Runs a scenario: applies operator/plant events, writes inputs, scans the program, steps the plant, records a trace, evaluates checks. |
| `llm/providers/*` | Provider registry. Each provider is a small file (`ProviderInfo` + `register`); wire protocols (OpenAI chat incl. reasoning models and Azure, Anthropic Messages, Gemini, Ollama) are shared adapters with `chat()` (optionally streaming) and `list_models()`. |
| `llm/http.py` | `urllib` client: JSON and SSE/NDJSON streaming, typed errors (auth, quota, rate limit, model not found, timeout, ...), key redaction. The only place that touches the network, which makes it a single seam for the fake network in tests. |
| `llm/chain.py` | Retry with backoff (honours `Retry-After`), fallback chain across providers, model auto-pick, connection test. |
| `llm/pricing.py`, `llm/data/pricing.json` | Approximate cost estimates from one editable price table. |
| `llm/prompts.py`, `llm/extract.py` | Prompts built from the station contract; pulls the PROGRAM out of a reply (fences, `<think>` blocks, truncation). |
| `pipeline.py` | Orchestrates the stages and the optional repair loop; returns a serialisable `PipelineResult`. |
| `cli.py`, `web/` | User interfaces. The web server is the standard library `http.server`; the UI is plain HTML/CSS/JS with no external requests (themes in CSS variables, Prove and Chaos tabs in `static/lab.js`). `web/lab.py` validates and caps the `/api/prove` and `/api/chaos` requests and calls `formal/` and `chaos/`; `web/netguard.py` is the outbound-request guard. |

## Why an interpreter instead of compiling matiec's C output?

matiec is used for what it is best at: authoritative IEC 61131-3 syntax and
type checking. Running its generated C would need a C toolchain and the
OpenPLC runtime on every user's machine (hard on Windows). The interpreter is
pure Python, deterministic (simulated time, not wall-clock), fast enough to
run thousands of scans per probe, and gives precise line numbers for
runtime errors. The trade-off is that it supports a subset of ST (see
[Structured Text support](st-support.md)); the system prompt keeps
generated code inside that subset.

## Adding a station

1. Create `src/plcwright/stations/<name>.py` with a `Plant` subclass (`reset`,
   `sensors`, `step`, optional `event`/`state`) and a `Station` subclass
   (`inputs`, `outputs`, `estop`, `safe_outputs`, `interlocks`, `keywords`,
   `prompt_notes`, `scenarios()`).
2. Register it in `stations/__init__.py`.
3. Add an example program in `examples/` and an `Example` entry.
4. Add tests: the example must pass every scenario and have no safety
   errors, and at least one broken variant must fail.

## Data flow of a run

`PipelineResult.to_dict()` is the single contract between the core and the
interfaces: task, station, provider (never the key), code, compile result,
findings, scenarios (checks, compact timeline, chart series), repair
attempts, notes, summary and verdict (`pass`/`warn`/`fail`).
