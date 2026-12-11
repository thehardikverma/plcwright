"""Tiny JSON API + static file server built on the standard library.

Security model (it is a local developer tool):
- binds to 127.0.0.1 by default;
- rejects requests whose Host header is not the bound host or localhost
  (DNS-rebinding protection) and non-JSON POSTs (cross-site requests);
- API keys arrive in the request body, are used for that one request and are
  never stored, logged or echoed back.
"""

from __future__ import annotations

import ipaddress
import json
import os
import sys
import threading
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any
from urllib.parse import parse_qs, urlparse

from .. import PROJECT_NAME, __version__
from ..compiler import find_iec2c
from ..examples import EXAMPLES, get_example
from ..llm import PROVIDERS, LLMError, ProviderConfig, config_from_env, redact
from ..pipeline import run
from ..stations import STATIONS

MAX_BODY = 256 * 1024
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/static/favicon.svg": ("favicon.svg", "image/svg+xml"),
}


def _static(name: str) -> bytes:
    return resources.files(__package__).joinpath("static").joinpath(name).read_bytes()


def meta() -> dict:
    env = config_from_env()
    return {
        "name": PROJECT_NAME,
        "version": __version__,
        "matiec": bool(find_iec2c()),
        "stations": [s.to_dict() for s in STATIONS.values()],
        "examples": [e.to_dict() for e in EXAMPLES],
        "providers": [
            {
                "id": p.id,
                "title": p.title,
                "needs_key": p.needs_key,
                "default_model": p.default_model,
                "default_base_url": p.default_base_url,
                "help": p.help,
            }
            for p in PROVIDERS.values()
        ],
        # Tell the UI which providers have a server-side key, never the key itself.
        "env_provider": env.provider if env.provider != "offline" else None,
        "env_keys": {p.id: bool(config_from_env(p.id).api_key) for p in PROVIDERS.values() if p.needs_key},
    }


def provider_from_request(data: dict) -> ProviderConfig:
    p = data.get("provider") or {}
    if not isinstance(p, dict):
        raise ValueError('"provider" must be an object like {"provider": "groq", "api_key": "...", "model": "..."}')
    if any(not isinstance(p.get(k) or "", str) for k in ("provider", "api_key", "model", "base_url")):
        raise ValueError("provider fields must be strings")
    pid = (p.get("provider") or "offline").strip()
    key = (p.get("api_key") or "").strip()
    if pid in PROVIDERS and PROVIDERS[pid].needs_key and not key:
        env = config_from_env(pid)  # fall back to a server-side env var key
        key = env.api_key
    return ProviderConfig(pid, key, (p.get("model") or "").strip(), (p.get("base_url") or "").strip())


class Handler(BaseHTTPRequestHandler):
    server_version = f"{PROJECT_NAME}/{__version__}"
    allowed_hosts: set = set()

    # -- quiet, key-free logging: method + path only ---------------------------
    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[{self.log_date_time_string()}] {self.command} {urlparse(self.path).path}\n")

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return host in self.allowed_hosts

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj: Any) -> None:
        self._send(status, json.dumps(obj, default=str).encode(), "application/json")

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "host not allowed"})
        url = urlparse(self.path)
        if url.path in STATIC:
            name, ctype = STATIC[url.path]
            return self._send(HTTPStatus.OK, _static(name), ctype)
        if url.path == "/api/meta":
            return self._json(HTTPStatus.OK, meta())
        if url.path == "/api/example":
            q = parse_qs(url.query)
            try:
                return self._json(HTTPStatus.OK, get_example(q.get("id", [""])[0]).to_dict(with_code=True))
            except ValueError as e:
                return self._json(HTTPStatus.NOT_FOUND, {"error": str(e)})
        if url.path == "/healthz":
            return self._json(HTTPStatus.OK, {"ok": True})
        self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "host not allowed"})
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "send application/json"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "request too large"})
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
        path = urlparse(self.path).path
        secret = ((data.get("provider") or {}).get("api_key") or "") if isinstance(data.get("provider"), dict) else ""
        try:
            if path == "/api/run":
                task = str(data.get("task") or "").strip()
                if not task:
                    return self._json(HTTPStatus.BAD_REQUEST, {"error": "describe the machine task first"})
                if len(task) > 4000:
                    return self._json(HTTPStatus.BAD_REQUEST, {"error": "task is too long (max 4000 characters)"})
                cfg = provider_from_request(data)
                repairs = max(0, min(3, int(data.get("repairs", 1))))
                r = run(task, cfg, data.get("station") or "auto", max_repairs=repairs)
                return self._json(HTTPStatus.OK, r.to_dict())
            if path == "/api/check":
                code = str(data.get("code") or "")
                if not code.strip():
                    return self._json(HTTPStatus.BAD_REQUEST, {"error": "no code to check"})
                r = run(str(data.get("task") or ""), station=data.get("station") or "auto", code=code)
                return self._json(HTTPStatus.OK, r.to_dict())
        except (LLMError, ValueError) as e:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": redact(str(e), secret)})
        except Exception as e:  # pragma: no cover - last-resort guard
            sys.stderr.write(redact(traceback.format_exc(), secret))
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": redact(f"internal error: {e}", secret)})
        self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})


def make_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    allowed = {"localhost", "127.0.0.1", "::1", host.lower()}
    # Extra host names (e.g. a LAN name or reverse proxy), comma separated.
    allowed |= {h.strip().lower() for h in os.environ.get("PLCWRIGHT_ALLOWED_HOSTS", "").split(",") if h.strip()}
    handler = type("BoundHandler", (Handler,), {"allowed_hosts": allowed})
    return ThreadingHTTPServer((host, port), handler)


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    httpd = make_server(host, port)
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0', '::') else host}:{httpd.server_port}/"
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
    print(f"{PROJECT_NAME} {__version__} web UI running at {url}  (Ctrl+C to stop)")
    if not loopback:
        print(
            "WARNING: listening on a non-loopback address. Anyone who can reach this port can use the UI "
            "(and any server-side API keys in your environment).",
            file=sys.stderr,
        )
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        httpd.server_close()
