"""Tiny JSON API + static file server built on the standard library.

Security model (it is a local developer tool):
- binds to 127.0.0.1 by default;
- rejects requests whose Host header is not the bound host or localhost
  (DNS-rebinding protection) and non-JSON POSTs (cross-site requests);
- API keys arrive in the request body, are used for that one request and are
  never stored, logged or echoed back;
- optional access token for /api/* (generated automatically when binding to a
  non-loopback address), a cap on concurrent runs and a per-client rate limit;
- outbound provider requests are restricted to public addresses unless allowed
  (SSRF protection, see netguard.py).
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import sys
import threading
import time
import traceback
import webbrowser
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from secrets import token_urlsafe
from typing import Any
from urllib.parse import parse_qs, urlparse

from .. import PROJECT_NAME, __version__
from ..compiler import find_iec2c
from ..examples import EXAMPLES, get_example
from ..llm import (
    PRICING_DISCLAIMER,
    PROVIDERS,
    ConfigError,
    LLMError,
    ProviderConfig,
    config_from_env,
    key_from_env,
    list_models,
    pick_model,
    redact,
    test_connection,
)
from ..pipeline import run
from ..st import STSyntaxError
from ..stations import STATIONS
from . import lab, netguard

MAX_BODY = 256 * 1024
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/static/lab.js": ("lab.js", "text/javascript; charset=utf-8"),
    "/static/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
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
        "samples": [x.to_dict() for x in lab.SAMPLES],
        "providers": [
            {**p.to_dict(), "env_key": bool(key_from_env(p)) if p.needs_key else False} for p in PROVIDERS.values()
        ],
        "env_provider": env.provider if env.provider != "offline" else None,
        "env_fallback": os.environ.get("PLCWRIGHT_FALLBACK", ""),
        "pricing_note": PRICING_DISCLAIMER,
    }


_STR_FIELDS = ("provider", "api_key", "model", "base_url", "reasoning_effort", "api_version")


def _number(p: dict, key: str, kind: type) -> Any:
    v = p.get(key)
    if v in (None, ""):
        return None
    try:
        return kind(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number") from None


def provider_from_request(p: Any) -> ProviderConfig:
    """Build a config from the JSON the browser sends. Keys live only for this request."""
    if not isinstance(p, dict):
        raise ValueError('"provider" must be an object like {"provider": "groq", "api_key": "...", "model": "..."}')
    if any(not isinstance(p.get(k) or "", str) for k in _STR_FIELDS):
        raise ValueError("provider fields must be strings")
    pid = (p.get("provider") or "offline").strip()
    if pid not in PROVIDERS:
        raise ConfigError(f"unknown provider '{pid}'")
    info = PROVIDERS[pid]
    env = os.environ
    env_base = env.get(info.base_url_env, "") if info.base_url_env else ""
    req_base = (p.get("base_url") or "").strip()
    base = req_base or env_base
    key = (p.get("api_key") or "").strip()
    if not key:
        # A server-side env key is only a fallback for the endpoints the operator configured. Never send it to a
        # base URL the browser picked, or any client could point the server at its own host and read the key.
        trusted = {u.rstrip("/") for u in (env_base, info.default_base_url, "") if u is not None}
        if req_base.rstrip("/") in trusted:
            key = key_from_env(info)
        elif key_from_env(info):
            raise ConfigError(
                "refusing to send the server's API key to a custom base URL; paste your own key or "
                "leave the base URL empty"
            )
    model = (p.get("model") or "").strip() or (env.get(info.model_env, "") if info.model_env else "")
    temperature = _number(p, "temperature", float)
    return ProviderConfig(
        pid,
        key,
        model,
        base,
        temperature=0.2 if "temperature" not in p else temperature,
        max_tokens=_number(p, "max_tokens", int),
        timeout=_number(p, "timeout", float),
        reasoning_effort=(p.get("reasoning_effort") or "").strip(),
        api_version=(p.get("api_version") or "").strip()
        or (env.get("AZURE_OPENAI_API_VERSION", "") if pid == "azure" else ""),
    )


def fallbacks_from_request(data: dict) -> list[ProviderConfig]:
    raw = data.get("fallbacks") or []
    if not isinstance(raw, list) or len(raw) > 3:
        raise ValueError('"fallbacks" must be a list of at most 3 provider objects')
    return [c for c in (provider_from_request(x) for x in raw) if c.provider != "offline"]


def _secrets(data: dict) -> list[str]:
    out = []
    for p in [data.get("provider"), *(data.get("fallbacks") or [])]:
        if isinstance(p, dict) and isinstance(p.get("api_key"), str) and p["api_key"].strip():
            out.append(p["api_key"].strip())
    return out


def _scrub(text: str, secrets: list[str]) -> str:
    for sec in secrets:
        text = redact(text, sec)
    return redact(text)


def _station(data: dict) -> str:
    station = data.get("station") or "auto"
    if not isinstance(station, str):
        raise ValueError('"station" must be a station id or "auto"')
    return station


class RateLimiter:
    """Sliding one-minute window per client address for the expensive endpoints."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def retry_after(self, client: str, now: float | None = None) -> float:
        """0 if the request may go ahead (and records it), else seconds until it may."""
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.setdefault(client, deque())
            while q and now - q[0] >= 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return max(1.0, 60 - (now - q[0]))
            q.append(now)
            if len(self._hits) > 10_000:  # forget idle clients
                for k in [k for k, v in self._hits.items() if not v]:
                    del self._hits[k]
            return 0.0


LAB = frozenset({"/api/prove", "/api/chaos"})  # ideas-lab analyses (see lab.py)
HEAVY = frozenset({"/api/run", "/api/run/stream", "/api/check", "/api/models", "/api/test"}) | LAB


class Handler(BaseHTTPRequestHandler):
    server_version = f"{PROJECT_NAME}/{__version__}"
    allowed_hosts: set = set()
    token: str | None = None  # when set, every /api/ call needs "Authorization: Bearer <token>"
    policy: netguard.Policy = netguard.Policy()
    slots: threading.BoundedSemaphore | None = None
    limiter: RateLimiter | None = None
    timeout = 60  # seconds a client may stall while sending a request (slow-loris guard)

    # -- quiet, key-free logging: method + path only ---------------------------
    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[{self.log_date_time_string()}] {self.command} {urlparse(self.path).path}\n")

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return host in self.allowed_hosts

    def _auth_ok(self, path: str) -> bool:
        if not self.token or not path.startswith("/api/"):
            return True
        given = self.headers.get("Authorization") or ""
        given = given[7:].strip() if given[:7].lower() == "bearer " else (self.headers.get("X-PLCwright-Token") or "")
        return hmac.compare_digest(given.encode(), self.token.encode())

    def _deny_auth(self) -> None:
        self._json(
            HTTPStatus.UNAUTHORIZED,
            {"error": "this server needs an access token (printed when the server started)", "kind": "auth"},
            {"WWW-Authenticate": 'Bearer realm="plcwright"'},
        )

    def _send(self, status: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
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
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj: Any, extra: dict[str, str] | None = None) -> None:
        self._send(status, json.dumps(obj, default=str).encode(), "application/json", extra)

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "host not allowed"})
        url = urlparse(self.path)
        if not self._auth_ok(url.path):
            return self._deny_auth()
        if url.path in STATIC:
            name, ctype = STATIC[url.path]
            return self._send(HTTPStatus.OK, _static(name), ctype)
        if url.path == "/api/meta":
            return self._json(HTTPStatus.OK, {**meta(), "auth": bool(self.token)})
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
        path = urlparse(self.path).path
        if not self._auth_ok(path):
            return self._deny_auth()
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
        except (ValueError, RecursionError):
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
        if path not in HEAVY:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        if self.limiter is not None:
            wait = self.limiter.retry_after(self.client_address[0])
            if wait:
                return self._json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"error": f"too many requests - try again in {wait:.0f} s", "kind": "rate_limit"},
                    {"Retry-After": str(int(wait + 0.999))},
                )
        if self.slots is not None and not self.slots.acquire(blocking=False):
            return self._json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"error": "the server is busy with other runs - try again in a few seconds", "kind": "busy"},
                {"Retry-After": "5"},
            )
        try:
            self._dispatch(path, data, _secrets(data))
        finally:
            if self.slots is not None:
                self.slots.release()

    def _upstream_policy(self, cfgs: list[ProviderConfig]) -> netguard.Policy:
        """Pre-flight check of every provider URL, then the policy enforced while the request runs."""
        for c in cfgs:
            if c.provider != "offline" and c.base_url:
                netguard.check_url(c.base_url, self.policy.with_loopback(self.policy.allow_loopback and c.info.local))
        return self.policy.with_loopback(self.policy.allow_loopback and any(c.info.local for c in cfgs))

    def _dispatch(self, path: str, data: dict, secrets: list[str]) -> None:
        try:
            if path in ("/api/run", "/api/run/stream"):
                task = str(data.get("task") or "").strip()
                if not task:
                    return self._json(HTTPStatus.BAD_REQUEST, {"error": "describe the machine task first"})
                if len(task) > 4000:
                    return self._json(HTTPStatus.BAD_REQUEST, {"error": "task is too long (max 4000 characters)"})
                cfg = provider_from_request(data.get("provider") or {})
                backups = fallbacks_from_request(data)
                try:
                    repairs = max(0, min(3, int(data.get("repairs", 1))))
                except (TypeError, ValueError, OverflowError):
                    raise ValueError('"repairs" must be a whole number from 0 to 3') from None
                station = _station(data)
                policy = self._upstream_policy([cfg, *backups])
                if path == "/api/run/stream":
                    return self._stream_run(task, cfg, backups, station, repairs, secrets, policy)
                with netguard.enforce(policy):
                    r = run(task, cfg, station, max_repairs=repairs, fallbacks=backups)
                return self._json(HTTPStatus.OK, json.loads(_scrub(json.dumps(r.to_dict(), default=str), secrets)))
            if path in LAB:
                handler = lab.prove_request if path == "/api/prove" else lab.chaos_request
                return self._json(HTTPStatus.OK, handler(data))
            if path == "/api/check":
                code = data.get("code") or ""
                if not isinstance(code, str) or not code.strip():
                    return self._json(HTTPStatus.BAD_REQUEST, {"error": "no code to check"})
                r = run(str(data.get("task") or ""), station=_station(data), code=code)
                return self._json(HTTPStatus.OK, r.to_dict())
            cfg = provider_from_request(data.get("provider") or {})
            with netguard.enforce(self._upstream_policy([cfg])):
                if path == "/api/models":
                    models = list_models(cfg)
                    return self._json(
                        HTTPStatus.OK,
                        {"models": [m.to_dict() for m in models], "suggested": pick_model(cfg.info, models)},
                    )
                return self._json(HTTPStatus.OK, json.loads(_scrub(json.dumps(test_connection(cfg)), secrets)))
        except RecursionError:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "program is nested too deeply to analyse"})
        except (LLMError, ValueError, STSyntaxError) as e:
            return self._json(
                HTTPStatus.BAD_REQUEST, {"error": _scrub(str(e), secrets), "kind": getattr(e, "kind", "")}
            )
        except Exception as e:  # pragma: no cover - last-resort guard
            sys.stderr.write(_scrub(traceback.format_exc(), secrets))
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": _scrub(f"internal error: {e}", secrets)})

    def _stream_run(
        self,
        task: str,
        cfg: ProviderConfig,
        backups: list[ProviderConfig],
        station: str,
        repairs: int,
        secrets: list[str],
        policy: netguard.Policy,
    ) -> None:
        """Server-sent events: progress + live model tokens, then the final result."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()

        def send(event: dict) -> None:
            line = _scrub(json.dumps(event, default=str), secrets)
            self.wfile.write(f"data: {line}\n\n".encode())
            self.wfile.flush()

        try:
            with netguard.enforce(policy):
                r = run(task, cfg, station, max_repairs=repairs, fallbacks=backups, on_event=send)
            send({"type": "result", "result": r.to_dict()})
        except (BrokenPipeError, ConnectionResetError):
            return  # the browser went away
        except RecursionError:
            send({"type": "error", "error": "program is nested too deeply to analyse", "kind": ""})
        except (LLMError, ValueError) as e:
            send({"type": "error", "error": str(e), "kind": getattr(e, "kind", "")})
        except Exception as e:  # pragma: no cover - last-resort guard
            sys.stderr.write(_scrub(traceback.format_exc(), secrets))
            send({"type": "error", "error": f"internal error: {e}"})


def _env_flag(name: str) -> bool | None:
    v = os.environ.get(name, "").strip().lower()
    if not v:
        return None
    return v in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    v = os.environ.get(name, "").strip()
    if not v:
        return default
    try:
        return max(0, int(v))
    except ValueError:
        raise ConfigError(f"{name} must be a whole number") from None


def is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower() == "localhost"


def make_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    token: str | None = None,
    allow_local_providers: bool | None = None,
    max_concurrent: int | None = None,
    rate_limit: int | None = None,
) -> ThreadingHTTPServer:
    """Build the server. ``None`` options come from the environment:

    * ``PLCWRIGHT_TOKEN`` - access token for ``/api/*`` (no token = no auth);
    * ``PLCWRIGHT_ALLOW_LOCAL_PROVIDERS`` - let Ollama / LM Studio use localhost (default: on when bound to loopback);
    * ``PLCWRIGHT_ALLOWED_UPSTREAMS`` - extra internal hosts / networks provider URLs may use;
    * ``PLCWRIGHT_MAX_CONCURRENT`` (default 4) and ``PLCWRIGHT_RATE_LIMIT`` (runs per client per minute, default 60);
      0 disables either limit.
    """
    allowed = {"localhost", "127.0.0.1", "::1", host.lower()}
    # Extra host names (e.g. a LAN name or reverse proxy), comma separated.
    allowed |= {h.strip().lower() for h in os.environ.get("PLCWRIGHT_ALLOWED_HOSTS", "").split(",") if h.strip()}
    if token is None:
        token = os.environ.get("PLCWRIGHT_TOKEN", "").strip() or None
    if allow_local_providers is None:
        flag = _env_flag("PLCWRIGHT_ALLOW_LOCAL_PROVIDERS")
        allow_local_providers = is_loopback(host) if flag is None else flag
    envs = tuple(p.base_url_env for p in PROVIDERS.values() if p.base_url_env)
    policy = netguard.from_env(os.environ, allow_local_providers, envs)
    netguard.install()
    n = _env_int("PLCWRIGHT_MAX_CONCURRENT", 4) if max_concurrent is None else max_concurrent
    rpm = _env_int("PLCWRIGHT_RATE_LIMIT", 60) if rate_limit is None else rate_limit
    attrs = {
        "allowed_hosts": allowed,
        "token": token,
        "policy": policy,
        "slots": threading.BoundedSemaphore(n) if n else None,
        "limiter": RateLimiter(rpm) if rpm else None,
    }
    handler = type("BoundHandler", (Handler,), attrs)
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
    *,
    token: str | None = None,
    no_auth: bool = False,
    allow_local_providers: bool | None = None,
) -> None:
    loopback = is_loopback(host)
    token = token or os.environ.get("PLCWRIGHT_TOKEN", "").strip() or None
    generated = False
    if not token and not loopback and not no_auth:
        token, generated = token_urlsafe(24), True
    httpd = make_server(host, port, token=token or "", allow_local_providers=allow_local_providers)
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0', '::') else host}:{httpd.server_port}/"
    open_url = f"{url}#token={token}" if token else url
    print(f"{PROJECT_NAME} {__version__} web UI running at {url}  (Ctrl+C to stop)")
    if token:
        print(f"Access token{' (generated for this run)' if generated else ''}: {token}")
        print(f"Open: {open_url}")
    if not loopback:
        print(
            "WARNING: listening on a non-loopback address. "
            + (
                "Anyone with the token can use the UI and any server-side API keys in your environment."
                if token
                else "Authentication is OFF (--no-auth): anyone who can reach this port can use the UI "
                "and any server-side API keys in your environment."
            ),
            file=sys.stderr,
        )
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(open_url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        httpd.server_close()
