# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Security
- Web server SSRF protection: provider URLs chosen by the browser may only reach public addresses. Loopback,
  private, link-local / cloud-metadata, CGNAT, multicast and reserved addresses are refused at DNS-resolution time
  (covers DNS rebinding and redirects). Ollama / LM Studio may use localhost when local providers are enabled
  (default on a loopback bind, `--allow-local-providers` otherwise); operators can allow more with
  `PLCWRIGHT_ALLOWED_UPSTREAMS`. (#5)
- Optional access token for `/api/*` (`--token` / `PLCWRIGHT_TOKEN`), generated and printed automatically when the
  server listens on a non-loopback address (`--no-auth` to opt out); the UI reads it from the start-up link or asks
  for it. Concurrency cap (`PLCWRIGHT_MAX_CONCURRENT`, default 4) and per-client rate limit
  (`PLCWRIGHT_RATE_LIMIT`, default 60/min) with HTTP 429 + `Retry-After`. (#4)

### Added
- Structured Text language coverage: user `FUNCTION`s and `FUNCTION_BLOCK`s (instance state across scans,
  `VAR_IN_OUT`, `VAR_TEMP`, nested instances, timers inside FBs), `ARRAY` (multi-dimensional, non-zero bounds,
  initialisers with repeat counts, arrays of structs, run-time bounds checks), `TYPE` with `STRUCT`, enumerations
  (qualified `Type#Value` literals, CASE on enums) and subranges, `STRING` and the string functions, `DATE` / `TOD` /
  `DT` literals and arithmetic, `CASE` lists and ranges, `CONTINUE`, `RETAIN` with warm/cold restart, bit shifts and
  rotations, and every `X_TO_Y` conversion. See `docs/st-support.md` for the support matrix.
- The analyzer type-checks every POU as strictly as matiec does (no implicit INT/DINT mixing, REAL literals, literal
  ranges, bitwise operators only on bit strings, FB outputs read-only, function rules, reserved names including
  matiec's typed library overloads such as `ADD_INT`). It also flags code matiec accepts but cannot turn into
  working C (array inputs to FUNCTIONs, `EXIT` outside a loop). Every message has a line and column.
- Conformance suite (`tests/conformance/`): programs with scripted expectations that must pass in the simulator, be
  analyzer-clean, compile with matiec and match matiec's generated C (built with gcc) variable for variable, scan for
  scan. A negative suite checks that the analyzer and matiec reject the same programs. The shipped examples get the
  same differential test with random inputs.
- The safety linter handles the new constructs: writes through `=>` and `VAR_IN_OUT` count as output writes, and the
  latch, seal-in, timer and loop rules run inside function blocks. `plcwright prove` explores ARRAY/STRUCT state.

### Fixed
- `REAL_TO_INT` and friends now round to nearest with ties to even, and clamp negative values to 0 for unsigned
  targets, matching matiec's runtime (found by the differential test).

### Added
- `plcwright install-matiec` builds matiec into the per-user data folder; matiec is now also found on `PATH`, in
  OpenPLC v3 / Beremiz / Docker locations and the data folder, and `plcwright doctor` explains how to install it. (#7)
- Property-based tests (hypothesis) for the HTTP API and the verification pipeline, browser tests (Playwright) with
  keyboard checks and axe-core accessibility rules in CI, and a CI job that installs matiec the pip-user way. (#9)

### Changed
- Web UI accessibility: skip link, visible focus styles, screen-reader announcements for streaming progress and
  results, labelled regions and controls, pass/fail conveyed in text as well as colour, line links as buttons,
  scenario buttons with `aria-pressed` and kept focus, no keyboard trap in the code editor (Esc then Tab), better
  colour contrast, reduced-motion and forced-colours support. (#8)

### Added
- Documentation site (MkDocs Material) with getting started, concepts, reference, roadmap and releasing guide,
  deployed to GitHub Pages by `.github/workflows/docs.yml`.
- `docs/ROADMAP.md`: positioning against related projects and a prioritised plan with a GitHub issue per item.
- PyPI release workflow using trusted publishing (`.github/workflows/release.yml`), packaging guard tests and a
  `docs` extra.

### Security
- The web server no longer sends a server-side API key to a base URL chosen by the browser; the request is refused
  instead.
- Badly typed request fields (`repairs`, `station`) now return HTTP 400 instead of 500, an over-deeply nested program
  returns 400 instead of crashing the handler, and client sockets time out after 60 s.

## [0.2.0] - 2026-12-11

Bring-your-own-key, properly: 13 providers, streaming, retries, fallback and cost
tracking. Tested live against Groq; every other provider is tested against a
mocked HTTP layer.

### Added
- Provider registry where a provider is one small file. New providers: OpenAI
  (with o-series / GPT-5 reasoning-model handling), Anthropic Claude (native
  Messages API), xAI, Mistral, DeepSeek, OpenRouter, Together AI, Azure OpenAI
  (endpoint + deployment + api-version), LM Studio and a generic
  OpenAI-compatible provider, next to Gemini, Groq and Ollama.
- Live model lists (`plcwright models`, a refresh button in the UI) and a
  connection test (`plcwright test`, "Test connection" in the UI). If the default
  model has been retired, a current one is picked automatically.
- Streaming of the model's answer in the CLI and, via server-sent events
  (`/api/run/stream`), in the web UI with a Stop button.
- Token usage and an approximate cost estimate for every run, from one editable
  price table (`llm/data/pricing.json`).
- Retries with backoff that honour `Retry-After` and "try again in 6s" hints, an
  automatic fallback chain to backup providers (`--fallback`, web UI "Backup
  provider"), per-provider timeouts, and clear errors for a bad key, no credit,
  unknown model and rate limits.
- Settings: temperature, max tokens, reasoning effort, timeout, API version.
- Key storage choice in the web UI: page memory only (default), `sessionStorage`
  or `localStorage` (opt-in) plus "Forget saved keys". Keys are scrubbed from
  logs, errors and streamed events.
- `plcwright test`, `plcwright models`, `--provider`, `--model`, `--base-url`,
  `--fallback`, `--stream/--no-stream` and the other CLI options for the above.
- `docs/llm-providers.md` lists every provider with sign-up links, free tiers and
  environment variables; a complete `.env.example`.

### Fixed (found by running real Groq models)
- Rate limits (HTTP 429) were not retried. A 429 that mentions billing is a rate
  limit, not "no credit"; the wait is parsed from `Retry-After` and message text
  (including `6.0975s` and `5m42s` forms).
- The prompt now keeps models from adding features the task did not ask for
  (diverters, batch counters, alarms), tells them how a RESET latch works, and
  the repair prompt says to delete unrequested features instead of patching them.
- The emergency-stop scenario presses RESET when the program has a RESET input,
  batch scenarios only run when the task asks for counting, and stations such as
  the traffic light that are meant to resume by themselves no longer trigger
  SAF015. The SAF015 hint explains clearing pending latches and timers.
- Reply handling: code fences, `<think>` blocks and truncated replies.
- The CLI exits with code 2 when no key is available or nothing could be generated.
- A provider switch in the UI no longer overwrites the new provider's saved settings.

### Changed
- GitHub Actions use the Node 24 versions (`checkout@v7`, `setup-python@v7`,
  `cache@v6`).
- The test suite is hermetic: provider variables are cleared and the network is
  blocked unless a test opts in with a fake network.

## [0.1.0] - 2026-12-11

First public release – stage 1 of the roadmap ("PLC copilot").

### Added
- Pipeline: plain-English task → IEC 61131-3 Structured Text → compile check →
  safety lint → simulation, with an optional automatic repair loop that feeds
  compiler, linter and simulator problems back to the model.
- Bring-your-own-key LLM providers: Google Gemini, Groq, any OpenAI-compatible
  endpoint and local Ollama, plus an offline mode using built-in examples.
  Standard-library HTTP only; keys are never stored or logged.
- matiec (OpenPLC's IEC 61131-3 compiler) integration with error locations,
  and a built-in parser/analyzer fallback when matiec is not installed.
- Structured Text lexer, parser, semantic analyzer and scan-cycle interpreter
  with TON, TOF, TP, R_TRIG, F_TRIG, CTU, CTD, CTUD, SR and RS.
- Safety linter with 15 rules (SAF001–SAF015) combining static analysis and
  dynamic probes: e-stop override and no auto-restart, power-up state, stop
  dominance, double coils, latches without reset, seal-ins without stop,
  timer misuse, interlocks, input writes, unbounded loops.
- Four simulated stations with plant models and scripted scenarios: conveyor
  (pause, flow, sorting, batch counting), tank level control (hysteresis and
  high-high trip), pedestrian crossing and star-delta motor starter.
- Eight example programs, including a deliberately unsafe one for the linter.
- CLI (`plcwright run | check | examples | stations | serve | doctor`) with
  text and JSON output.
- Local web UI: provider/key settings, editor with highlighting and finding
  markers, compile and safety panels, scenario list with signal charts and
  event timeline.
- Docs, tests (pytest, ~92 % coverage), ruff + mypy configuration, GitHub
  Actions CI, Dockerfile with matiec, issue/PR templates.

[Unreleased]: https://github.com/thehardikverma/plcwright/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/thehardikverma/plcwright/releases/tag/v0.1.0
