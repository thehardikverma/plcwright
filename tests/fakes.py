"""A tiny fake network for provider tests: scripted HTTP responses, recorded requests."""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Any


class FakeResponse:
    def __init__(self, body: bytes | list[str]):
        self._lines = [(ln + "\n").encode() for ln in body] if isinstance(body, list) else None
        self._body = b"" if self._lines is not None else body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body if self._lines is None else b"".join(self._lines)

    def __iter__(self):
        return iter(self._lines or [])


class Request:
    def __init__(self, req):
        self.url: str = req.full_url
        self.method: str = req.get_method()
        self.headers = {k.lower(): v for k, v in req.header_items()}
        self.json: dict[str, Any] = json.loads(req.data) if req.data else {}


class FakeNet:
    """Routes are matched by URL substring, first match wins. A route value is a dict (JSON 200),
    a list of lines (streamed body), a callable(Request) -> value, or an Exception to raise.
    Lists of values are consumed one per call (the last one repeats)."""

    def __init__(self) -> None:
        self.routes: list[tuple[str, Any]] = []
        self.requests: list[Request] = []

    def on(self, url_part: str, value: Any) -> FakeNet:
        self.routes.append((url_part, value))
        return self

    def __call__(self, req, timeout):
        r = Request(req)
        self.requests.append(r)
        for part, value in self.routes:
            if part in r.url:
                if isinstance(value, _Seq):
                    v = value.next()
                else:
                    v = value
                if callable(v):
                    v = v(r)
                if isinstance(v, Exception):
                    raise v
                if isinstance(v, dict):
                    return FakeResponse(json.dumps(v).encode())
                if isinstance(v, list):
                    return FakeResponse(v)
                if isinstance(v, bytes):
                    return FakeResponse(v)
                if hasattr(v, "__enter__"):
                    return v
                raise AssertionError(f"bad fake route value {v!r}")
        raise AssertionError(f"no fake route for {r.url}")

    @property
    def last(self) -> Request:
        return self.requests[-1]


class _Seq:
    def __init__(self, items: list[Any]):
        self.items = list(items)

    def next(self) -> Any:
        return self.items.pop(0) if len(self.items) > 1 else self.items[0]


def seq(*items: Any) -> _Seq:
    return _Seq(list(items))


def http_error(status: int, body: str | dict = "", headers: dict | None = None) -> urllib.error.HTTPError:
    text = body if isinstance(body, str) else json.dumps(body)
    return urllib.error.HTTPError("http://fake", status, "err", headers or {}, io.BytesIO(text.encode()))  # type: ignore[arg-type]


def sse(*events: dict | str) -> list[str]:
    """Server-sent-events lines for the given JSON events (strings are sent raw)."""
    out: list[str] = []
    for e in events:
        out.append("data: " + (e if isinstance(e, str) else json.dumps(e)))
        out.append("")
    return out
