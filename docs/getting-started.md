# Getting started

## 1. Install

You need Python 3.10 or newer ([python.org](https://www.python.org/downloads/); on Windows tick *"Add python.exe to
PATH"*). PLCwright has no runtime dependencies.

=== "Linux / macOS"

    ```bash
    git clone https://github.com/thehardikverma/plcwright.git
    cd plcwright
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -e .
    ```

=== "Windows (PowerShell)"

    ```powershell
    git clone https://github.com/thehardikverma/plcwright.git
    cd plcwright
    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -e .
    ```

=== "Docker"

    ```bash
    docker build -t plcwright .
    docker run --rm -p 127.0.0.1:8765:8765 plcwright
    ```

    The image already contains matiec. The server prints an access token and a link
    (`http://localhost:8765/#token=...`) when it starts - open that link (or read it with `docker logs`).

!!! note "PyPI"
    A `pip install plcwright` release is planned; see the [roadmap](ROADMAP.md) and [releasing](releasing.md).

Check the setup with:

```bash
plcwright doctor
```

## 2. Your first run (no key needed)

```bash
plcwright run "Start the conveyor with START, stop on STOP or emergency stop. When the box sensor sees a box, stop for 2 seconds, then restart." --timeline
```

Without an API key PLCwright runs in **offline mode**: it picks the closest built-in, tested example and sends it
through the same compile check, safety lint and simulation you get with a model. You will see a verdict
(`PASS`, `WARN` or `FAIL`), the Structured Text, findings with line numbers and the result of every simulated scenario.

Prefer a browser?

```bash
plcwright serve --open      # http://localhost:8765
```

The web UI has three tabs: **Generate & verify** (the pipeline above), **Prove** (check safety rules for *every*
input sequence and see the counterexample on a timeline) and **Chaos** (inject stuck sensors, broken wires, bounce and
power loss and read the findings and safety score); see [the lab features](lab/README.md#in-the-web-ui-the-prove-and-chaos-tabs).
The theme follows your system's light or dark setting; the button in the top bar switches between *Auto*, *Light* and
*Dark* and remembers the choice in this browser.

## 3. Use your own model

PLCwright is bring-your-own-key. Set a key for any [supported provider](llm-providers.md):

```bash
export GROQ_API_KEY=gsk_...          # Windows PowerShell: $env:GROQ_API_KEY="gsk_..."
plcwright test --provider groq       # check key, endpoint and model
plcwright models --provider groq     # list the models your key can use
plcwright run "fill the tank between the low and high switches, stop at high-high" --provider groq
```

Free options: Google Gemini and Groq both have free API tiers, Mistral offers a free tier, and Ollama / LM Studio run
models locally with no key at all. In the web UI open **Model provider**, pick one, paste the key and press
**Test connection** - the key stays in the page's memory unless you opt in to saving it.

## 4. Check a program you already have

```bash
plcwright check my_program.st --timeline
plcwright check my_program.st --station tank --json
```

`check` never calls a model. It compiles, lints and simulates your Structured Text against a
[station](stations.md); the exit code is non-zero when the verdict is `FAIL`, so it works in CI.

## 5. Install matiec (recommended)

Without matiec PLCwright uses its own parser and type checker. matiec adds full IEC 61131-3 checking.

- **Linux / macOS / WSL**: `plcwright install-matiec` (needs `git build-essential autoconf automake libtool bison flex`;
  macOS: `brew install autoconf automake libtool bison flex`). It builds into your user data folder, which PLCwright
  finds automatically. In a source checkout `bash scripts/build_matiec.sh` builds into `tools/matiec/` instead.
- **Windows**: run the script inside [WSL](https://learn.microsoft.com/windows/wsl/install), use Docker, or point
  `MATIEC_PATH` at an existing `iec2c.exe`.

PLCwright also looks on `PATH`, in `MATIEC_PATH` and in the folders OpenPLC v3, Beremiz and the Docker image use.
`plcwright doctor` reports which backend is active and, if matiec is missing, the exact next step.

## Command overview

| Command | What it does |
| --- | --- |
| `plcwright run "<task>"` | Generate, compile, lint, simulate (and repair) |
| `plcwright check file.st` | Verify existing code, no model involved |
| `plcwright serve` | Web UI and JSON API on `127.0.0.1:8765` |
| `plcwright prove` / `chaos` / `mcp` | [Lab features](lab/README.md): safety proofs, fault injection, MCP server |
| `plcwright examples` | List the built-in example programs |
| `plcwright stations [--io <id>]` | List stations / print an I/O contract |
| `plcwright models` / `test` | List provider models / test a connection |
| `plcwright doctor` | Show compiler and provider setup |
| `plcwright install-matiec` | Build the matiec compiler into your user data folder |

Run any command with `--help` for all options.

## Troubleshooting

??? question "`plcwright: command not found`"
    The virtual environment is not active, or its `Scripts`/`bin` folder is not on `PATH`. Activate it again, or run
    `python -m plcwright ...`.

??? question "The result says 'matiec (iec2c) not found'"
    That is informational: the built-in checker was used. Install matiec as above for authoritative checking.

??? question "My model's program fails with SAF or scenario errors"
    That is the point of the checks. Increase repairs (`--repairs 3`), try a stronger model, or add detail about
    stop/emergency behaviour to the task. See [Concepts](concepts.md#the-repair-loop).

??? question "The page asks for an access token"
    The server is listening on a non-loopback address (for example in Docker), so it protects its API with a token.
    It was printed when the server started, together with a link that already contains it. See the
    [security policy](security.md#running-the-web-ui-safely).

??? question "'blocked request to ... (a private or loopback address)'"
    The web server only contacts public addresses unless allowed (SSRF protection). Local Ollama / LM Studio work
    out of the box when the server runs on `127.0.0.1`; elsewhere use `--allow-local-providers` or list the host in
    `PLCWRIGHT_ALLOWED_UPSTREAMS`. Details in the [security policy](security.md#running-the-web-ui-safely).

??? question "The browser says 'host not allowed'"
    Requests whose `Host` header is not localhost or the bound host are rejected (DNS-rebinding protection). Add extra
    names with `PLCWRIGHT_ALLOWED_HOSTS=my-box.local`. See the [security policy](security.md).
