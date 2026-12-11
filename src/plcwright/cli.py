"""Command-line interface."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

from . import PROJECT_NAME, __version__
from .compiler import find_iec2c
from .examples import EXAMPLES, get_example
from .llm import PROVIDERS, LLMError, config_from_env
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
    sm = r.summary()
    color = {"pass": "32;1", "warn": "33;1", "fail": "31;1"}[sm["verdict"]]
    print(
        c(f"\nVERDICT: {sm['verdict'].upper()}", color)
        + f"  (compile {'ok' if sm['compile_ok'] else 'failed'}, {sm['findings']['ERROR']} errors, "
        f"{sm['findings']['WARNING']} warnings, scenarios {sm['scenarios_passed']}/{sm['scenarios_total']})"
    )


def _cfg(args):
    cfg = config_from_env(args.provider, args.model, args.base_url)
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
        r = run(task, cfg, args.station, max_repairs=args.repairs, use_matiec=not args.no_matiec)
    except (LLMError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return _emit(r, args)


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

    serve(args.host, args.port, open_browser=args.open)
    return 0


def cmd_doctor(args) -> int:
    print(f"{PROJECT_NAME} {__version__}  (Python {sys.version.split()[0]})")
    iec = find_iec2c()
    print(f"matiec iec2c : {iec if iec else 'not found (built-in checker will be used)'}")
    cfg = config_from_env()
    print(f"provider     : {cfg.provider} {('model ' + cfg.model) if cfg.model else ''}")
    for p in PROVIDERS.values():
        if p.key_env:
            print(f"  {p.key_env:15s}: {'set' if os.environ.get(p.key_env) else 'not set'}")
    print(f"  OLLAMA_HOST    : {os.environ.get('OLLAMA_HOST') or 'not set (default http://localhost:11434)'}")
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
            sp.add_argument("--base-url", help="API base URL (OpenAI-compatible / Ollama)")
            sp.add_argument("--repairs", type=int, default=1, help="automatic repair rounds (default 1)")
            sp.add_argument("-o", "--output", help="save the generated program to this .st file")

    r = sub.add_parser("run", help="generate, check and simulate a program from a task description")
    r.add_argument("task", nargs="+", help="the machine task in plain English")
    common(r)
    r.set_defaults(func=cmd_run)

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
    sv.set_defaults(func=cmd_serve)

    dr = sub.add_parser("doctor", help="show matiec and provider configuration")
    dr.set_defaults(func=cmd_doctor)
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
