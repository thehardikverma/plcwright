<div align="center">

# PLCwright

**An open-source AI automation engineer.**
Describe a machine in plain English – get IEC 61131-3 Structured Text that is
compile-checked, safety-linted and tested against a simulated machine.

[![Docs](https://img.shields.io/badge/docs-mkdocs%20material-526cfe.svg)](https://thehardikverma.github.io/plcwright/)
[![CI](https://github.com/thehardikverma/plcwright/actions/workflows/ci.yml/badge.svg)](https://github.com/thehardikverma/plcwright/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-261230.svg)](https://github.com/astral-sh/ruff)
[![Typed: mypy](https://img.shields.io/badge/typed-mypy-2a6db2.svg)](https://mypy-lang.org/)
![Runtime deps: 0](https://img.shields.io/badge/runtime%20deps-0-success.svg)

![PLCwright demo](docs/images/demo.gif)

**[Documentation](https://thehardikverma.github.io/plcwright/)** · [Getting started](https://thehardikverma.github.io/plcwright/getting-started/) · [Roadmap](docs/ROADMAP.md) · [Discussions](https://github.com/thehardikverma/plcwright/discussions)

</div>

> [!WARNING]
> PLCwright writes **drafts**. A qualified automation engineer must review and test every program before it runs on
> real equipment, and emergency stops must always be hardwired safety circuits. See [SECURITY.md](SECURITY.md).

## Why

Programming and commissioning machines is slow and needs scarce specialists. LLMs can write PLC code, but code you
can't trust is worse than no code. PLCwright wraps the model in the checks an automation engineer would do:

1. **Generate** Structured Text from your description – with *your* model: OpenAI, Claude, Gemini, Groq, xAI,
   Mistral, DeepSeek, OpenRouter, Together, Azure OpenAI, Ollama, LM Studio or any OpenAI-compatible server.
   No key? Offline mode uses built-in, tested examples.
2. **Compile** with [matiec](https://github.com/beremiz/matiec), the IEC 61131-3 compiler behind OpenPLC
   (with a built-in parser fallback), and show errors on the right line.
3. **Lint for safety**: 15 rules that combine static analysis with probes that actually run your program –
   e-stop must drop every actuator in the same scan and must not auto-restart, nothing moves at power-up, STOP beats
   START, no double coils, latches have resets, timers are used correctly, interlocks hold.
4. **Simulate** the program in a scan-cycle interpreter against a machine model – conveyor, tank, traffic light or
   star-delta starter – with scripted scenarios and pass/fail checks, a signal chart and an event timeline.
5. **Repair**: problems from all three checks are fed back to the model automatically (configurable rounds).

Everything runs locally, the runtime has **zero third-party dependencies**, and it's free.

## Quickstart

You need Python 3.10+ ([python.org](https://www.python.org/downloads/) – on Windows tick *"Add python.exe to PATH"*).

```bash
git clone https://github.com/thehardikverma/plcwright.git
cd plcwright
python -m venv .venv
# Linux/macOS:            source .venv/bin/activate
# Windows (PowerShell):   .venv\Scripts\Activate.ps1
pip install -e .

plcwright serve --open          # web UI on http://localhost:8765 (tabs: Generate & verify, Prove, Chaos)
```

Or from the command line:

```bash
plcwright run "Start the conveyor with START, stop on STOP or emergency stop. When the box sensor sees a box, stop for 2 seconds, then restart."
plcwright check my_program.st --timeline
plcwright examples                    # list built-in examples
plcwright stations --io conveyor      # print a station's I/O contract
plcwright doctor                      # show compiler + provider setup
```

Without a key this runs in **offline mode**: it picks the closest built-in example and verifies it, so you can see the
whole pipeline immediately.

### Use your own model (BYOK)

PLCwright is bring-your-own-key: **13 providers**, no accounts with us, no proxy. In the web UI open
**Model provider**, pick one, paste a key, press **Test connection** and **refresh** to list the models your key can
use. The key stays in the page's memory unless you opt in to saving it, and the server never stores or logs it.
For the CLI, set an environment variable:

| Provider | Key variable | Free option |
| --- | --- | --- |
| Google Gemini | `GEMINI_API_KEY` | yes – [Google AI Studio](https://aistudio.google.com/apikey) |
| Groq | `GROQ_API_KEY` | yes – [console.groq.com](https://console.groq.com/keys) |
| OpenAI (incl. o-series / GPT-5 reasoning models) | `OPENAI_API_KEY` | no |
| Anthropic Claude | `ANTHROPIC_API_KEY` | no |
| xAI (Grok) · Mistral · DeepSeek | `XAI_API_KEY` · `MISTRAL_API_KEY` · `DEEPSEEK_API_KEY` | Mistral: yes |
| OpenRouter · Together AI | `OPENROUTER_API_KEY` · `TOGETHER_API_KEY` | `:free` models on OpenRouter |
| Azure OpenAI | `AZURE_OPENAI_API_KEY` + `_ENDPOINT` + `_DEPLOYMENT` | trial credit |
| Ollama · LM Studio (local) | none – `OLLAMA_HOST` / `LMSTUDIO_BASE_URL` | yes – runs on your PC |
| Any OpenAI-compatible server | `OPENAI_COMPAT_BASE_URL` (+ key, model) | depends |

```bash
export GROQ_API_KEY=gsk_...                 # Windows PowerShell: $env:GROQ_API_KEY="gsk_..."
plcwright test --provider groq              # check key, endpoint and model
plcwright models --provider groq            # list the models your key can use
plcwright run "fill the tank between the low and high switches, stop at high-high" --provider groq
plcwright run "traffic light with pedestrian button" --provider ollama --model qwen2.5-coder:7b
plcwright run "star-delta starter" --provider openai --model gpt-5-mini --reasoning-effort low
plcwright run "sort tall boxes" --provider groq --fallback gemini,ollama   # backup providers
```

What you get on top of the plain API call: **live streaming** of the answer (CLI and web UI), **retries with
backoff** that honour rate-limit hints, an automatic **fallback chain**, clear errors for bad keys, missing credit
and unknown models, **token usage and an estimated cost** for every run (approximate list prices kept in one
[data file](src/plcwright/llm/data/pricing.json)), and per-provider timeouts and advanced settings. Full details,
sign-up links and free-tier notes: [docs/llm-providers.md](docs/llm-providers.md) and [.env.example](.env.example).

### Install matiec (recommended)

Without matiec, PLCwright uses its own parser and type checker. matiec adds full IEC 61131-3 checking.

- **Linux / macOS / WSL**: `plcwright install-matiec` (needs `git build-essential autoconf automake libtool bison flex`;
  on macOS `brew install autoconf automake libtool bison flex`). It builds into your user data folder
  (`~/.local/share/plcwright/matiec` on Linux), which PLCwright finds automatically. In a source checkout
  `bash scripts/build_matiec.sh` does the same into `tools/matiec/`.
- PLCwright also finds matiec on `PATH`, in `MATIEC_PATH`, and where OpenPLC v3, Beremiz or the Docker image put it.
  `plcwright doctor` shows what was found and what to do if nothing was.
- **Windows**: run the script inside [WSL](https://learn.microsoft.com/windows/wsl/install), use Docker (below), or point
  `MATIEC_PATH` at an existing `iec2c.exe` build. Everything else works natively on Windows.

### Docker

```bash
docker build -t plcwright .
docker run --rm -p 127.0.0.1:8765:8765 plcwright                       # offline
docker run --rm -p 127.0.0.1:8765:8765 -e GEMINI_API_KEY=... plcwright # with a server-side key
```

The image includes matiec. Because the server listens on `0.0.0.0` inside the container, it prints an **access token**
and a link with it (`http://localhost:8765/#token=...`) at start-up - open that link, or see `docker logs`. Pass
`-e PLCWRIGHT_TOKEN=...` to choose your own. To use Ollama running on the host, add
`-e OLLAMA_HOST=http://host.docker.internal:11434` (Linux: also `--add-host=host.docker.internal:host-gateway`).
See [SECURITY.md](SECURITY.md) for the access token, rate limits and outbound-request rules.

## Screenshots

| Result overview | Safety findings on an unsafe program |
| --- | --- |
| ![Result](docs/images/ui-result.png) | ![Unsafe](docs/images/ui-unsafe.png) |

| Conveyor pause scenario | Tank level control |
| --- | --- |
| ![Simulation](docs/images/ui-simulation.png) | ![Tank](docs/images/ui-tank.png) |

| Bring your own key | Pedestrian crossing |
| --- | --- |
| ![Provider settings](docs/images/ui-provider.png) | ![Traffic](docs/images/ui-traffic.png) |

| Star-delta starter | Dark theme (follows your system, with a toggle) |
| --- | --- |
| ![Star-delta](docs/images/ui-star-delta.png) | ![Dark theme](docs/images/ui-dark.png) |

| Prove: the shortest input sequence that breaks a rule | Chaos: faults tried, findings and safety score |
| --- | --- |
| ![Prove](docs/images/ui-prove.png) | ![Chaos](docs/images/ui-chaos.png) |


## Simulated stations

| Station | I/O (main) | Scenarios |
| --- | --- | --- |
| `conveyor` | START_PB, STOP_PB, E_STOP, RESET_PB, BOX_SENSOR, TALL_SENSOR → MOTOR, DIVERTER, lamps, BOX_COUNT | power-up, start/stop, e-stop + no auto-restart, stop dominance, box pause, flow, sorting, batch |
| `tank` | LEVEL_LOW/HIGH/HH, LEVEL_PCT → PUMP, OUTLET_VALVE, ALARM | level control with hysteresis, failed high switch → high-high trip |
| `traffic` | PED_BUTTON, FAULT → car and pedestrian lamps | idle, pedestrian request with all-red clearance, fault flashing yellow |
| `star_delta` | START/STOP/E_STOP, OVERLOAD → MAIN_K, STAR_K, DELTA_K | star→delta changeover with dead-time, overload trip, interlock |

Details: [docs/stations.md](docs/stations.md). Example programs live in
[`src/plcwright/examples/`](src/plcwright/examples/).

## Safety rules

| | |
| --- | --- |
| SAF001 | emergency-stop input missing or unused |
| SAF002 | an actuator can stay ON while E-STOP is active |
| SAF003 | output written in several places (double coil) |
| SAF004 / SAF005 | latch without reset / seal-in without stop |
| SAF006 | timer never called, called conditionally, `IN := TRUE`, called twice, zero preset |
| SAF007 | output ON at power-up |
| SAF008 | START wins over STOP |
| SAF009 | program writes a physical input |
| SAF010 | interlocked outputs ON together |
| SAF011 | WHILE/REPEAT in the scan |
| SAF012 / SAF013 | unused input / I/O outside the station contract |
| SAF014 | runtime error while probing |
| SAF015 | machine restarts by itself after E-STOP release |

Full descriptions: [docs/safety-rules.md](docs/safety-rules.md).

## How it works

```
task ─► LLM (BYOK) or offline example ─► Structured Text
         │                                   │
         │      ┌───────────── matiec / built-in compile check
         │      ├───────────── safety linter (static rules + dynamic probes)
         │      └───────────── scan-cycle simulator + station plant + scenarios
         │                                   │
         └──── automatic repair loop ◄── problems ──► CLI / web UI / JSON
```

The simulator is a deterministic Python interpreter for an IEC 61131-3 ST subset (see
[docs/st-support.md](docs/st-support.md)) running on simulated time, so a 2 s timer really takes 2 s of plant time
and results are reproducible. Architecture: [docs/architecture.md](docs/architecture.md).

## Roadmap

The full, prioritised plan - with competitor comparison and a GitHub issue for every item - is in
[docs/ROADMAP.md](docs/ROADMAP.md) ([site](https://thehardikverma.github.io/plcwright/ROADMAP/)). Summary:

| Milestone | Theme | Highlights |
| --- | --- | --- |
| **v0.3 - Trust & reach** *(next)* | Easy to get, easy to trust, usable by other tools | PyPI release, **MCP server** for AI agents, **PLCopen XML export** (CODESYS / TwinCAT / OpenPLC Editor), PLCwright-Bench accuracy benchmark, web-server hardening, `install-matiec`, explain & document, hosted demo |
| **v0.4 - Connect & verify** | From simulated to provable and connected | **Formal verification** with replayable counterexamples, deploy to **OpenPLC Runtime**, Modbus / OPC UA plant server (hardware-in-the-loop), generated test suites, ladder view, CODESYS / TwinCAT / SCL dialects, functional-safety guidance |
| **v1.0 - Virtual commissioning** | The original vision | ROS 2 + Gazebo factory cell, self-commissioning loop (agent writes PLC *and* robot code and fixes itself against the cell), VS Code extension, real hardware (ESP32, Raspberry Pi, SO-101) |

In progress on their own tracks: generation accuracy, a broader Structured Text subset (user-defined function blocks,
arrays) and the ROS 2 cell. Vote, comment or claim items in the
[issue tracker](https://github.com/thehardikverma/plcwright/issues) or start a
[discussion](https://github.com/thehardikverma/plcwright/discussions); see [CONTRIBUTING.md](CONTRIBUTING.md).

## Development

```bash
pip install -e ".[dev]"
pytest --cov          # tests
ruff check src tests scripts && ruff format --check src tests scripts
mypy
pip install -e ".[docs]" && mkdocs serve   # preview the docs site
```

## License and credits

Apache License 2.0 – see [LICENSE](LICENSE) and [NOTICE](NOTICE).

PLCwright stands on the shoulders of [matiec](https://github.com/beremiz/matiec) (GPL-3.0, used as an external
program, not bundled in the package), [OpenPLC](https://autonomylogic.com/) and [Beremiz](https://beremiz.org/).
IEC 61131-3 is a standard of the International Electrotechnical Commission; this project is not affiliated with the
IEC, OpenPLC or any PLC vendor.
