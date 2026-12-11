# Concepts

This page explains the ideas behind PLCwright so its results make sense. For module-level detail see the
[architecture](architecture.md).

## Structured Text and the scan cycle

A PLC does not run a program once; it repeats a **scan cycle** forever: read all inputs, run the program from top to
bottom, write all outputs. [Structured Text](st-support.md) (ST) is one of the five IEC 61131-3 languages and
looks like Pascal. Two consequences shape everything PLCwright checks:

- Inputs are a *snapshot* for the whole scan, and outputs only change when the scan ends.
- State lives in variables and function blocks (timers, counters, edge detectors) that keep their values between scans.

## The pipeline

```mermaid
flowchart LR
    T[Task in plain English] --> G[Generate<br/>LLM or offline example]
    G --> C[Compile check<br/>matiec / built-in]
    C --> S[Safety lint<br/>static + probes]
    S --> M[Simulate<br/>station + scenarios]
    M --> V{Verdict}
    C -. problems .-> R[Repair loop]
    S -. problems .-> R
    M -. problems .-> R
    R --> G
```

Each stage is independent, so the same checks also run on code you wrote yourself (`plcwright check`).

### 1. Generate

The prompt contains the **station's I/O contract** (exact input/output names and types), the supported ST subset and
the safety conventions. The reply is parsed for the `PROGRAM`, ignoring Markdown fences and hidden reasoning blocks.
Without a model, offline mode picks the closest built-in example. See [providers](llm-providers.md).

### 2. Compile check

[matiec](https://github.com/beremiz/matiec) is the authority when installed. Its messages are normalised to
`line / column / severity`. Without it, PLCwright's own parser and type analyzer are used and the result says so.

### 3. Safety lint

Fifteen [rules](safety-rules.md) in two families:

- **Static rules** inspect the AST: a latch without a reset, an output written in several places (double coil), a timer
  called conditionally.
- **Dynamic probes** *run* the program in the interpreter with scripted and randomised inputs: does the e-stop drop
  every actuator in the same scan? Does the machine restart by itself when the e-stop is released? Are interlocked
  outputs ever on together?

### 4. Simulate

A **station** is a model of a small machine plus its test scenarios. The simulator advances *simulated* time, not wall
clock time, so a 2 s timer takes exactly 2 s of plant time, runs fast and is perfectly reproducible. Each scenario
applies operator and plant events (press START, a box arrives, a level switch fails) and evaluates checks over the
recorded trace. Results include a signal chart and an event timeline.

### 5. Verdict

| Verdict | Meaning |
| --- | --- |
| `pass` | Compiles, no safety warnings or errors, every scenario passed |
| `warn` | Compiles and nothing failed, but there are warnings or no scenario applied to your I/O names |
| `fail` | Compile error, a safety ERROR, a failed scenario, or a provider error |

!!! tip "'warn' because no scenario applied"
    Scenarios need the station's I/O names. If your program uses different names the simulator cannot drive it. Use
    `plcwright stations --io <id>` to see the contract.

## The repair loop

When any stage reports a problem and repairs are enabled (`--repairs N`, default 1, web UI up to 3), PLCwright sends
the findings back to the model together with its previous code and asks for a corrected program. Every attempt is
recorded in the result, so you can see what was fixed and what was not. Repair makes the model *converge*, but it does
not make it *right*: the checks only cover what they were written to cover.

## What a green result means (and does not)

A `pass` means: the code is valid ST, none of the implemented rules fired, and the simulated machine behaved in all
the scenarios that were run. It does **not** mean the program is correct for your real machine, free of races with
real sensors, or safe. See the [security policy](security.md) and the roadmap items on
[formal verification and functional-safety awareness](ROADMAP.md).

## Bring your own key

PLCwright has no backend and no accounts. Keys live in your environment (CLI) or in your browser's memory (web UI) and
go only to the provider you chose. Details and the threat model: [security policy](security.md).
