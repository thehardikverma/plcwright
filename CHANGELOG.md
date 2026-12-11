# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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
