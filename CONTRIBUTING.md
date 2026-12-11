# Contributing to PLCwright

Thanks for helping! PLCwright aims to make PLC programming safer and easier to
learn. Contributions of all sizes are welcome: new stations and scenarios,
safety rules, Structured Text features, providers, UI polish, docs and
translations.

## Ground rules

- Be kind – see the [Code of Conduct](https://github.com/thehardikverma/plcwright/blob/main/CODE_OF_CONDUCT.md).
- Never commit API keys, `.env` files or proprietary PLC code.
- Safety-related changes (linter rules, simulator checks, prompts) need tests
  that show both an unsafe program being caught and a safe one passing.

## Development setup

```bash
git clone https://github.com/thehardikverma/plcwright.git
cd plcwright
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
bash scripts/build_matiec.sh       # optional, Linux/macOS/WSL; enables matiec tests
```

Run the checks before opening a pull request:

```bash
pytest --cov                       # tests (matiec tests are skipped if it isn't built)
ruff check src tests scripts       # lint
ruff format src tests scripts      # format
mypy                               # types
```

Regenerate the README screenshots after UI changes (needs Playwright and a
Chromium/Chrome):

```bash
pip install -e ".[screenshots]" && python -m playwright install chromium
plcwright serve &  python scripts/screenshots.py
```

## Project layout

See the [architecture overview](https://thehardikverma.github.io/plcwright/architecture/). In short: `st/` (language),
`compiler/` (matiec), `safety/` (linter), `sim/` + `stations/` (simulation),
`llm/` (providers + prompts), `pipeline.py`, `cli.py`, `web/`.

## Adding a model provider

A provider is a small file in `src/plcwright/llm/providers/`. For an
OpenAI-compatible service, create a `ProviderInfo` (id, title, default model,
base URL, key env var, sign-up URL, free-tier note) and call `register(info)` -
`groq.py` is the template - then add the module name to the list in
`providers/__init__.py`. A service with its own wire format adds an adapter
class with `chat()` and `list_models()` (see `anthropic.py`). Add its prices to
`llm/data/pricing.json` and a test with the fake network in
`tests/test_providers.py`. Tests must never make real network calls.

## Pull requests

1. Open an issue first for larger changes so we can agree on the approach.
2. Keep PRs focused; add tests and update docs / `CHANGELOG.md`.
3. The runtime has **no third-party dependencies** – please keep it that way
   (dev tools are fine).
4. CI must be green (lint, types, tests on Linux/macOS/Windows, matiec, Docker).

## Releasing (maintainers)

1. Update `version` in `pyproject.toml` and `src/plcwright/__init__.py`.
2. Move the "Unreleased" notes in `CHANGELOG.md` under the new version.
3. Tag `vX.Y.Z` and create a GitHub release; that publishes to PyPI (see the
   [releasing guide](https://thehardikverma.github.io/plcwright/releasing/)).

## Documentation

The docs site (MkDocs Material) is built from `docs/` and deployed on every merge to `main`.
Preview it with `pip install -e ".[docs]" && mkdocs serve`; CI runs `mkdocs build --strict`,
so broken links fail the build. Larger plans live on the [roadmap](https://thehardikverma.github.io/plcwright/ROADMAP/).
