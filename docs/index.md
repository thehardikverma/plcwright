---
hide:
  - navigation
---

# PLCwright

**An open-source AI automation engineer.** Describe a machine in plain English and get IEC 61131-3 Structured Text
that is compile-checked, safety-linted and tested against a simulated machine - with *your own* model (BYOK) or fully
offline.

![PLCwright demo](images/demo.gif)

!!! warning "Drafts, not certified safety software"
    PLCwright writes **drafts**. A qualified automation engineer must review and test every program before it runs on
    real equipment, and emergency stops must always be hardwired safety circuits. See the
    [security and safety policy](security.md).

## What it does

<div class="grid cards" markdown>

- **1. Generate** - plain English to Structured Text with OpenAI, Claude, Gemini, Groq, xAI, Mistral, DeepSeek,
  OpenRouter, Together, Azure OpenAI, Ollama, LM Studio or any OpenAI-compatible server.
  [:octicons-arrow-right-24: Providers](llm-providers.md)
- **2. Compile** - checked by [matiec](https://github.com/beremiz/matiec), the IEC 61131-3 compiler behind OpenPLC,
  with a built-in parser as fallback. [:octicons-arrow-right-24: ST support](st-support.md)
- **3. Safety lint** - 15 rules mixing static analysis with probes that actually run your program.
  [:octicons-arrow-right-24: Safety rules](safety-rules.md)
- **4. Simulate** - a deterministic scan-cycle interpreter against a conveyor, tank, traffic light or star-delta
  starter, with scripted scenarios. [:octicons-arrow-right-24: Stations](stations.md)
- **5. Repair** - problems from all three checks are fed back to the model automatically.
  [:octicons-arrow-right-24: Concepts](concepts.md)

</div>

Everything runs locally, the runtime has **zero third-party dependencies**, and it is free (Apache-2.0).

## Try it in two minutes

```bash
git clone https://github.com/thehardikverma/plcwright.git && cd plcwright
python -m venv .venv && source .venv/bin/activate
pip install -e .
plcwright serve --open
```

No key needed: offline mode picks the closest built-in example and verifies it so you can see the whole pipeline.
Continue with [Getting started](getting-started.md).

## Screenshots

| Result overview | Safety findings on an unsafe program |
| --- | --- |
| ![Result](images/ui-result.png) | ![Unsafe](images/ui-unsafe.png) |

| Conveyor pause scenario | Bring your own key |
| --- | --- |
| ![Simulation](images/ui-simulation.png) | ![Provider settings](images/ui-provider.png) |

| Prove: counterexample on a timeline | Chaos: faults, findings and safety score |
| --- | --- |
| ![Prove](images/ui-prove.png) | ![Chaos](images/ui-chaos.png) |

The UI follows your system's light or dark theme (with a toggle in the top bar):

![Dark theme](images/ui-dark.png)

## Where this is going

PLCwright's [roadmap](ROADMAP.md) turns the simulator into a verifiable, vendor-neutral toolchain: PLCopen XML export
for CODESYS/TwinCAT, an MCP server for AI agents, formal verification of safety properties, real/soft PLC
connectivity and a ROS 2 factory cell. Ideas and contributions are welcome -
[start here](contributing.md) or open a
[discussion](https://github.com/thehardikverma/plcwright/discussions).
