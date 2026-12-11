# Roadmap

PLCwright's goal: **be the open, vendor-neutral safety net around AI-written PLC code** - the thing an automation
engineer runs between "the model wrote something" and "it touches a machine". This page explains where PLCwright
sits among related tools, what we build next and why. Every item links to a GitHub issue, so you can comment, claim
or reprioritise it. (Last reviewed: December 2026.)

!!! note "Status legend"
    **Done** - shipped in a release. **Next** - the current milestone. **Later** - planned, may move.
    Priorities: **P0** do next, **P1** important, **P2** valuable later.

## Where PLCwright fits

PLC AI tooling splits into vendor copilots, research prototypes and open-source toolchains. None of them combine
*bring-your-own-model*, *behavioural simulation* and *safety linting* in a package a student or small integrator can
run for free on a laptop.

| Project | What it is | Licence / cost | How PLCwright differs |
| --- | --- | --- | --- |
| [Siemens Eigen Engineering Agent](https://www.siemens.com/en-us/products/tia-portal/eigen-engineering-agent/) (and the earlier [Industrial Copilot](https://press.siemens.com/global/en/pressrelease/siemens-xcelerator-scaling-roll-out-generative-ai-siemens-industrial-copilot)) | Agent inside TIA Portal V19-V21: SCL/LAD generation, test logic, compile-error fixing, documentation | Commercial, subscription, Siemens only | Open and vendor-neutral; you choose the model; works without TIA Portal. Siemens has the deep project context PLCwright will never have - we compete on openness, transparency and portability |
| [SemaPLC](https://github.com/midea-ai/SemaPLC) | Agent IDE: ST generation, deploy to OpenPLC Runtime in Docker, behaviour verification, ladder + process view; MCP server + CLI | MIT | Closest open project. It needs Node, Docker and an agent framework; PLCwright is a zero-dependency Python tool with a built-in deterministic simulator, a 15-rule safety linter and a scenario test suite per machine |
| [IronPLC](https://github.com/ironplc/ironplc) | Rust IEC 61131-3 compiler, VM, VS Code extension, playground, MCP server, reads PLCopen XML / TwinCAT | MIT | A compiler/runtime, not an AI workflow. A natural *backend* PLCwright could use or interoperate with |
| [plc-toolkit](https://github.com/Adjoint-uk/plc-toolkit) | Headless compiler-in-the-loop CLI and MCP server on the RuSTy compiler, vendor formats on its roadmap | Open source | Compile-only feedback; PLCwright adds simulation and safety checks |
| [PLC Agentics](https://github.com/lucasavilanoriega-ux/plc-agentics) | MCP server with brand conventions and code templates for 7 vendors | Open source | Knowledge/templates, no verification |
| [LLM4PLC](https://arxiv.org/abs/2401.05443) and [Agents4PLC](https://arxiv.org/html/2410.14209) | Research pipelines: LLM + grammar check + compiler + model checker (nuXmv); benchmark of 23 tasks | Papers; Agents4PLC releases the [benchmark](https://github.com/Luoji-zju/Agents4PLC_release), not the framework | Show that verification in the loop lifts success (LLM4PLC reports 47% to 72%). PLCwright is a usable tool and plans [formal verification](https://github.com/thehardikverma/plcwright/issues/18) |
| [PLCverif](https://gitlab.com/plcverif-oss/cern.plcverif) (CERN) | Model-checking platform for Siemens STL/SCL via nuXmv, CBMC, Theta | EPL, free | Gold standard for proofs, but a heavyweight expert tool with no generation or simulation |
| [OpenPLC](https://github.com/Autonomy-Logic/openplc-runtime) and [matiec](https://github.com/beremiz/matiec) | Soft PLC runtime (REST API, Modbus, OPC UA plugins) and the IEC 61131-3 compiler | GPL-3.0 | PLCwright builds on them (matiec for checking, OpenPLC as a deploy target) |

**Positioning in one sentence:** PLCwright is *"pytest and a linter for AI-generated PLC code, with a built-in test
bench"* - it doesn't replace a vendor IDE or a safety engineer, it makes the draft trustworthy enough to review.

**Our edges:** bring-your-own model (13 providers incl. offline/local), zero runtime dependencies, deterministic
simulated machines with scenarios, behavioural safety probes (not just syntax), open Apache-2.0 code, the roadmap
below to connect to real engineering tools.

**What we deliberately don't do:** certify safety functions, replace vendor IDEs, or hide that models make mistakes.

## Done

- **v0.1.0** - task to ST, matiec/built-in compile check, 15 safety rules, simulated stations, CLI and web UI.
- **v0.2.0** - 13 BYOK providers, streaming, retries, fallback chain, cost estimates, live model lists.
- **Review release** (in pull request) - docs site, security hardening of the web server (server-side keys are never sent to
  browser-chosen URLs, input validation, socket timeouts), release pipeline for PyPI.

## Milestone v0.3 - Trust & reach *(next)*

Make PLCwright easy to get, easy to trust and easy for other tools to use.
[Milestone on GitHub](https://github.com/thehardikverma/plcwright/milestone/1).

| Pri | Item | Why | Issue |
| --- | --- | --- | --- |
| P0 | **PyPI release** via trusted publishing | `pip install plcwright` is the lowest-friction start; workflow is ready, needs owner setup ([how](releasing.md)) | [#12](https://github.com/thehardikverma/plcwright/issues/12) |
| P0 | **MCP server** (`plcwright mcp`) | AI agents become safer PLC programmers; table stakes among open competitors | [#11](https://github.com/thehardikverma/plcwright/issues/11) |
| P0 | **PLCopen XML export** (then import) | Output reaches CODESYS, TwinCAT, OpenPLC Editor instead of copy-paste | [#10](https://github.com/thehardikverma/plcwright/issues/10) |
| P0 | **PLCwright-Bench** | A reproducible pass-rate per model; the metric that drives accuracy work and community trust | [#15](https://github.com/thehardikverma/plcwright/issues/15) |
| P1 | Web server hardening: auth token, concurrency cap | Needed before any public hosting | [#4](https://github.com/thehardikverma/plcwright/issues/4), [#5](https://github.com/thehardikverma/plcwright/issues/5) |
| P1 | Parser recursion limit | Crash on nested input | [#6](https://github.com/thehardikverma/plcwright/issues/6) |
| P1 | `install-matiec` and GHCR image | pip users otherwise never get matiec | [#7](https://github.com/thehardikverma/plcwright/issues/7) |
| P1 | Explain and document | Engineers read more code than they write; works offline for the deterministic part | [#14](https://github.com/thehardikverma/plcwright/issues/14) |
| P1 | Test gaps: fuzzing, UI smoke test, mutation testing | A safety tool needs a stronger test suite than normal software | [#9](https://github.com/thehardikverma/plcwright/issues/9) |
| P1 | Hosted demo on Hugging Face Spaces | Try-it link; depends on hardening | [#13](https://github.com/thehardikverma/plcwright/issues/13) |
| P2 | Accessibility pass | Keyboard and screen-reader use, dark mode | [#8](https://github.com/thehardikverma/plcwright/issues/8) |

In parallel (own tracks, tracked in the repo): **generation accuracy** (stricter task adherence and self-checking),
**broader Structured Text** (user-defined function blocks, arrays, structs).

## Milestone v0.4 - Connect & verify

From "simulated" to "provable" and "connected".
[Milestone on GitHub](https://github.com/thehardikverma/plcwright/milestone/2).

| Pri | Item | Why | Issue |
| --- | --- | --- | --- |
| P1 | **Formal verification** of safety properties with replayable counterexamples | Turns probes into proofs; the research shows verifiers in the loop lift success | [#18](https://github.com/thehardikverma/plcwright/issues/18) |
| P1 | **Deploy to OpenPLC Runtime v4** | Run the program on a real soft PLC with logs | [#16](https://github.com/thehardikverma/plcwright/issues/16) |
| P1 | **Modbus TCP / OPC UA plant server** | Hardware-in-the-loop with the same scenarios; bridge to the ROS 2 cell | [#17](https://github.com/thehardikverma/plcwright/issues/17) |
| P1 | **Test-case generation** for the user's own machine | Scenarios for machines that are not one of the built-in stations | [#20](https://github.com/thehardikverma/plcwright/issues/20) |
| P1 | **Ladder view** | Trust builder for electricians and teaching | [#19](https://github.com/thehardikverma/plcwright/issues/19) |
| P1 | **Vendor dialects** (CODESYS, TwinCAT, Siemens SCL) | Code that pastes into real IDEs | [#22](https://github.com/thehardikverma/plcwright/issues/22) |
| P2 | **Functional-safety awareness** (IEC 61508 / ISO 13849) | Honest guidance on what ST can and cannot do for safety | [#21](https://github.com/thehardikverma/plcwright/issues/21) |
| P2 | Community stations | Pick-and-place, mixing, elevator, PID oven | [#24](https://github.com/thehardikverma/plcwright/issues/24) |

## Milestone v1.0 - Virtual commissioning

The original four-stage vision, built on the pieces above.
[Milestone on GitHub](https://github.com/thehardikverma/plcwright/milestone/3).

- **Virtual factory cell** - ROS 2 + Gazebo conveyor, sensors and a pick-and-place arm (MoveIt) driven by the PLC
  program through OpenPLC/Modbus (own track, `integrations/ros2`).
- **Self-commissioning loop** - the agent generates PLC *and* robot code, runs the cell scenarios, reads failures and
  fixes itself.
- **VS Code extension and language server** - diagnostics, simulate and generate in the editor
  ([#23](https://github.com/thehardikverma/plcwright/issues/23)).
- **Real hardware** - ESP32 I/O over Modbus TCP, OpenPLC on a Raspberry Pi, low-cost arms such as the SO-101,
  hardware-in-the-loop test runs.

## Most promising ideas, ranked

1. **MCP server + PLCwright-Bench together.** Agents become the main way people drive tools, and the benchmark makes
   "does it work?" measurable. Cheap to build, high visibility.
2. **PLCopen XML export.** The shortest path from "interesting demo" to "I use this at work".
3. **Counterexample-driven repair.** Formal verification that returns a *replayable* failing timeline to the model is
   the strongest lever on accuracy *and* the clearest differentiator from vendor copilots.
4. **Generated test suites for arbitrary machines.** Today the simulator only knows four stations; validated,
   mutation-checked scenarios generated from the task make the verify-step work for any machine.
5. **Vendor-neutral review of existing code.** `plcwright check` + explain on legacy programs is useful even to
   people who never generate a line with AI.

## Ideas parked for later

- Safety-PLC aware output (F-blocks are explicitly out of scope for AI per vendors; we only warn).
- SFC / graph (sequential function chart) generation, IEC 61499 function blocks.
- HMI/SCADA screen suggestions from the I/O list.
- Digital-twin import (URDF / Gazebo worlds) to derive station contracts automatically.
- Fine-tuned small models for offline/edge use, trained on the benchmark.
- Alarm-management and ISA-88 batch templates.

## How to influence the roadmap

Comment on an issue, start a [discussion](https://github.com/thehardikverma/plcwright/discussions) or send a pull
request - see [Contributing](contributing.md). Items labelled `good first issue` and `help wanted` are the easiest way in.
