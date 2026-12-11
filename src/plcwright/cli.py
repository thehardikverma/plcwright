"""Command-line interface."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import os
import sys
from pathlib import Path

from . import PROJECT_NAME, __version__
from .compiler import find_iec2c
from .examples import EXAMPLES, get_example
from .llm import (
    PROVIDERS,
    LLMError,
    ProviderConfig,
    config_from_env,
    key_from_env,
    list_models,
    parse_fallbacks,
    test_connection,
)
from .pipeline import PipelineResult, resolve_station, run
from .stations import STATIONS, get_station

_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def c(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


SEV = {"ERROR": "31;1", "WARNING": "33;1", "INFO": "36"}


def print_result(r: PipelineResult, show_code: bool = True, timeline: bool = False) -> None:
    print(c(f"== {PROJECT_NAME} {__version__} ==", "1"))
    if r.task:
        print(f"Task     : {r.task}")
    print(f"Station  : {r.station.title}")
    model = f" / {r.provider['model']}" if r.provider.get("model") else ""
    print(f"Source   : {r.source}  (provider: {r.provider['provider']}{model})")
    for n in r.notes:
        print(c(f"note: {n}", "2"))
    if r.error and not r.code:
        print(c(f"\nERROR: {r.error}", "31;1"))
        return
    if show_code:
        print(c("\n-- Structured Text --", "1"))
        for i, line in enumerate(r.code.splitlines(), 1):
            print(c(f"{i:4d} ", "2") + line)
    print(c("\n-- Compile check --", "1"))
    print(f"backend: {r.compile.backend} - {r.compile.backend_note}")
    print(c("OK", "32;1") if r.compile.ok else c("FAILED", "31;1"))
    for m in r.compile.messages:
        print(f"  line {m.line}: {m.severity}: {m.message}")
    print(c("\n-- Safety lint --", "1"))
    if not r.findings:
        print(c("no findings", "32"))
    for f in r.findings:
        lines = ",".join(map(str, f.lines)) or "-"
        print(f"  {c(f.severity.ljust(7), SEV[f.severity])} {f.rule} line {lines}: {f.message}")
        if f.hint:
            print(c(f"          fix: {f.hint}", "2"))
    print(c("\n-- Simulation --", "1"))
    if r.error:
        print(c(r.error, "31"))
    for s in r.scenarios:
        mark = c("PASS", "32;1") if s.passed else c("FAIL", "31;1")
        print(f"  {mark} {s.title}: {s.description}")
        if s.error:
            print(c(f"       {s.error}", "31"))
        for ch in s.checks:
            print(f"       {'✓' if ch.passed else '✗'} {ch.name} - {ch.detail}")
        if timeline:
            for ev in s.trace.changes():
                print(c(f"         {ev['t_ms'] / 1000:7.2f} s  {ev['text']}", "2"))
    if r.usage and r.usage.get("calls"):
        u = r.usage
        cost = f", est. cost ${u['cost_usd']:.4f} (approximate)" if u.get("cost_usd") is not None else ""
        print(
            c(
                f"\nTokens   : {u['input_tokens']} in / {u['output_tokens']} out "
                f"({u['calls']} model call{'s' if u['calls'] != 1 else ''}){cost}",
                "2",
            )
        )
    sm = r.summary()
    color = {"pass": "32;1", "warn": "33;1", "fail": "31;1"}[sm["verdict"]]
    print(
        c(f"\nVERDICT: {sm['verdict'].upper()}", color)
        + f"  (compile {'ok' if sm['compile_ok'] else 'failed'}, {sm['findings']['ERROR']} errors, "
        f"{sm['findings']['WARNING']} warnings, scenarios {sm['scenarios_passed']}/{sm['scenarios_total']})"
    )


def _cfg(args) -> ProviderConfig:
    cfg = config_from_env(args.provider, args.model, args.base_url)
    names = ("temperature", "max_tokens", "timeout", "reasoning_effort", "api_version")
    over = {n: getattr(args, n) for n in names if getattr(args, n, None) is not None}
    if over:  # replace() re-validates the values
        cfg = dataclasses.replace(cfg, model="" if cfg.model_is_default else cfg.model, **over)
    return cfg


def cmd_run(args) -> int:
    task = " ".join(args.task).strip()
    if not task:
        print(
            'error: describe the machine task, e.g. plcwright run "start the conveyor with START ..."', file=sys.stderr
        )
        return 2
    try:
        cfg = _cfg(args)
        spec = args.fallback if args.fallback is not None else os.environ.get("PLCWRIGHT_FALLBACK", "")
        backups = parse_fallbacks(spec, cfg)
        stream = args.stream if args.stream is not None else (sys.stderr.isatty() and not args.json)
        on_event = _progress(stream) if cfg.provider != "offline" else None
        r = run(
            task,
            cfg,
            args.station,
            max_repairs=args.repairs,
            use_matiec=not args.no_matiec,
            fallbacks=backups,
            on_event=on_event,
            stream_tokens=stream,
        )
    except (LLMError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return _emit(r, args)


def _progress(stream: bool):
    """Progress to stderr (stdout stays clean for --json): retries, fallbacks and live tokens."""
    state = {"open": False}

    def close() -> None:
        if state["open"]:
            sys.stderr.write("\n")
            state["open"] = False

    def on_event(ev: dict) -> None:
        t = ev.get("type")
        if t == "token" and stream:
            if not state["open"]:
                sys.stderr.write(c("-- model output (streaming) --\n", "2"))
                state["open"] = True
            sys.stderr.write(ev["text"])
            sys.stderr.flush()
            return
        if t == "reset":
            close()
            return
        close()
        if t == "retry":
            print(
                c(f"  {ev['provider']}: {ev['kind']} - retrying in {ev['wait']} s (attempt {ev['attempt']})", "33"),
                file=sys.stderr,
            )
        elif t == "fallback":
            print(c(f"  {ev['from']} failed ({ev['kind']}) - switching to {ev['to']}", "33"), file=sys.stderr)
        elif t == "model":
            print(c(f"  model '{ev['from']}' unavailable - using '{ev['to']}'", "33"), file=sys.stderr)
        elif t == "stage" and ev.get("stage") == "repair":
            print(c(f"  fixing {ev['problems']} problem(s) (round {ev['round']})...", "2"), file=sys.stderr)

    return on_event


def cmd_models(args) -> int:
    try:
        cfg = config_from_env(args.provider)
        models = list_models(cfg)
    except (LLMError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for m in models:
        print(m.id + (f"  ({m.context} ctx)" if m.context else ""))
    print(f"\n{len(models)} models. Default for {cfg.provider}: {cfg.info.default_model or '(choose one)'}")
    return 0


def cmd_test(args) -> int:
    try:
        cfg = _cfg(args)
    except (LLMError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    res = test_connection(cfg)
    print(("OK   " if res["ok"] else "FAIL ") + res["message"] + f"  ({res['latency_ms']} ms)")
    return 0 if res["ok"] else 1


def cmd_check(args) -> int:
    path = Path(args.file)
    if not path.is_file():
        print(f"error: {path} not found", file=sys.stderr)
        return 2
    code = path.read_text(encoding="utf-8")
    try:
        r = run(args.task or "", station=args.station, code=code, use_matiec=not args.no_matiec)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return _emit(r, args)


def _emit(r: PipelineResult, args) -> int:
    if getattr(args, "output", None) and r.code:
        Path(args.output).write_text(r.code, encoding="utf-8")
    if args.json:
        print(json.dumps(r.to_dict(include_series=False), indent=2, default=str))
    else:
        print_result(r, show_code=not getattr(args, "no_code", False), timeline=args.timeline)
        if getattr(args, "output", None) and r.code:
            print(f"saved program to {args.output}")
    if r.error and not r.code:
        return 2  # nothing was produced (bad key, provider down, ...): a usage-level failure
    return 0 if r.verdict != "fail" else 1


def cmd_examples(args) -> int:
    if args.show:
        try:
            print(get_example(args.show).code, end="")
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        return 0
    for ex in EXAMPLES:
        print(f"{ex.id:22s} [{ex.station:10s}] {ex.title}{'  (unsafe demo)' if ex.unsafe else ''}")
    print("\nshow one:  plcwright examples --show conveyor_sorting")
    return 0


def cmd_stations(args) -> int:
    if args.io:
        try:
            st = get_station(args.io)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"{st.title}\n{st.summary}\n\n{st.io_table()}")
        return 0
    for st in STATIONS.values():
        print(f"{st.id:11s} {st.title}")
    print("\nI/O contract:  plcwright stations --io conveyor")
    return 0


def cmd_serve(args) -> int:
    from .web.server import serve

    serve(
        args.host,
        args.port,
        open_browser=args.open,
        token=args.token,
        no_auth=args.no_auth,
        allow_local_providers=True if args.allow_local_providers else None,
    )
    return 0


def cmd_doctor(args) -> int:
    from .compiler.matiec import install_hint

    print(f"{PROJECT_NAME} {__version__}  (Python {sys.version.split()[0]})")
    iec = find_iec2c()
    print(f"matiec iec2c : {iec if iec else 'not found (built-in checker will be used)'}")
    if not iec:
        print(f"  hint: {install_hint()}")
    cfg = config_from_env()
    print(f"provider     : {cfg.provider} {('model ' + cfg.model) if cfg.model else ''}")
    for p in PROVIDERS.values():
        if p.key_env and p.needs_key:
            print(f"  {p.key_env:22s}: {'set' if key_from_env(p) else 'not set'}   ({p.title})")
    print(f"  {'OLLAMA_HOST':22s}: {os.environ.get('OLLAMA_HOST') or 'not set (default http://localhost:11434)'}")
    print(f"  {'PLCWRIGHT_FALLBACK':22s}: {os.environ.get('PLCWRIGHT_FALLBACK') or 'not set'}")
    return 0


def cmd_install_matiec(args) -> int:
    from .compiler.install import InstallError, install_matiec

    try:
        exe = install_matiec(Path(args.dest) if args.dest else None, ref=args.ref or "")
    except InstallError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"ok: {exe}")
    if find_iec2c() != exe:
        print(f"PLCwright will not find it automatically; set MATIEC_PATH={exe}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="plcwright", description=f"{PROJECT_NAME}: plain English -> safe, tested PLC code."
    )
    p.add_argument("--version", action="version", version=f"{PROJECT_NAME} {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, with_provider=True):
        sp.add_argument("--station", default="auto", help=f"station: auto, {', '.join(STATIONS)}")
        sp.add_argument("--json", action="store_true", help="machine-readable JSON output")
        sp.add_argument("--timeline", action="store_true", help="print the full simulation timeline")
        sp.add_argument("--no-matiec", action="store_true", help="skip matiec, use the built-in checker")
        sp.add_argument("--no-code", action="store_true", help="don't print the program")
        if with_provider:
            sp.add_argument(
                "--provider", choices=list(PROVIDERS), help="LLM provider (default: from env, else offline)"
            )
            sp.add_argument("--model", help="model name override")
            sp.add_argument("--base-url", help="API base URL (endpoint for Azure; any OpenAI-compatible server)")
            sp.add_argument("--repairs", type=int, default=1, help="automatic repair rounds (default 1)")
            sp.add_argument("-o", "--output", help="save the generated program to this .st file")
            sp.add_argument("--temperature", type=float, help="sampling temperature (default 0.2)")
            sp.add_argument("--max-tokens", type=int, help="max output tokens (default: automatic per model)")
            sp.add_argument("--timeout", type=float, help="request timeout in seconds (default: per provider)")
            sp.add_argument("--reasoning-effort", help="minimal|low|medium|high for reasoning models")
            sp.add_argument("--api-version", help="Azure OpenAI api-version")
            sp.add_argument(
                "--fallback",
                metavar="LIST",
                help="backup providers, e.g. 'groq,gemini:gemini-2.5-flash' (or env PLCWRIGHT_FALLBACK)",
            )
            sp.add_argument(
                "--stream",
                action=argparse.BooleanOptionalAction,
                default=None,
                help="show the model's answer live on stderr (default: on in a terminal)",
            )

    r = sub.add_parser("run", help="generate, check and simulate a program from a task description")
    r.add_argument("task", nargs="+", help="the machine task in plain English")
    common(r)
    r.set_defaults(func=cmd_run)

    md = sub.add_parser("models", help="list the models your key can use")
    md.add_argument("--provider", choices=list(PROVIDERS), required=True)
    md.set_defaults(func=cmd_models)

    tc = sub.add_parser("test", help="test the connection to a provider (key, URL, model)")
    tc.add_argument("--provider", choices=list(PROVIDERS), required=True)
    for a, h in (("--model", "model or deployment"), ("--base-url", "base URL / endpoint")):
        tc.add_argument(a, help=h)
    tc.add_argument("--timeout", type=float)
    tc.add_argument("--api-version")
    tc.set_defaults(func=cmd_test)

    ch = sub.add_parser("check", help="check and simulate an existing .st file")
    ch.add_argument("file")
    ch.add_argument("--task", help="optional task text (helps pick scenario parameters)")
    common(ch, with_provider=False)
    ch.set_defaults(func=cmd_check)

    ex = sub.add_parser("examples", help="list or show built-in example programs")
    ex.add_argument("--show", metavar="ID")
    ex.set_defaults(func=cmd_examples)

    st = sub.add_parser("stations", help="list simulated stations and their I/O contracts")
    st.add_argument("--io", metavar="ID")
    st.set_defaults(func=cmd_stations)

    sv = sub.add_parser("serve", help="start the local web UI")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--open", action="store_true", help="open the browser")
    sv.add_argument(
        "--token",
        help="access token for the API (default: PLCWRIGHT_TOKEN; generated automatically "
        "when --host is not a loopback address)",
    )
    sv.add_argument(
        "--no-auth",
        action="store_true",
        help="no access token even on a non-loopback address (only behind a reverse proxy that authenticates)",
    )
    sv.add_argument(
        "--allow-local-providers",
        action="store_true",
        help="let Ollama / LM Studio use localhost when serving on a non-loopback address",
    )
    sv.set_defaults(func=cmd_serve)

    dr = sub.add_parser("doctor", help="show matiec and provider configuration")
    dr.set_defaults(func=cmd_doctor)

    im = sub.add_parser("install-matiec", help="build the matiec IEC 61131-3 compiler into your user data folder")
    im.add_argument("--dest", help="build folder (default: <user data dir>/matiec)")
    im.add_argument("--ref", help="git branch or tag of matiec to build")
    im.set_defaults(func=cmd_install_matiec)

    from .cli_lab import register as register_lab  # prove / chaos / mcp (ideas lab)

    register_lab(sub)

    from .bridge.cli import add_io_parser

    add_io_parser(sub)
    return p


def main(argv: list | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # never crash on consoles without UTF-8 (old Windows code pages)
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(ValueError, OSError):
                reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    return int(args.func(args))


_ = resolve_station  # public helper re-export
