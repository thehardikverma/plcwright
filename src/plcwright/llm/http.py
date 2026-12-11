"""Minimal HTTP client (standard library only) with provider-aware error handling.

* JSON requests and line-streamed responses (SSE / NDJSON).
* HTTP errors become typed :class:`LLMError` subclasses with a helpful message.
* Keys are redacted from every message we produce.
"""

from __future__ import annotations

import json
import re
import socket
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

from .. import __version__
from .errors import (
    AuthError,
    BadRequestError,
    InvalidResponseError,
    LLMError,
    ModelNotFoundError,
    NetworkError,
    QuotaError,
    RateLimitError,
    ServerError,
    TimeoutFailure,
)
from .types import redact

USER_AGENT = f"plcwright/{__version__}"


def _urlopen(req: urllib.request.Request, timeout: float) -> Any:
    """Single seam for tests: patch this to fake the network."""
    return urllib.request.urlopen(req, timeout=timeout)


_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)")
_DUR = r"((?:\d+(?:\.\d+)?\s*(?:ms|h|m|s)(?![a-z]))+)"
_RETRY_HINTS = (
    re.compile(r"(?:try again|retry) in " + _DUR, re.I),
    re.compile(r"retryDelay\"?\s*[:=]\s*\"?" + _DUR, re.I),
)
_NO_CREDIT = re.compile(
    r"insufficient[_ ]quota|exceeded your current quota|credit balance|insufficient (?:credit|funds|balance)"
    r"|payment required|out of credit|no credit|billing (?:hard )?limit|billing.{0,40}(?:not active|disabled|inactive)",
    re.I,
)
_MODEL_MISSING = re.compile(
    r"model[^.]{0,80}(?:not found|does not exist|not exist|unknown|invalid|decommissioned|deprecated|unavailable"
    r"|not supported|no access|not have access)|(?:unknown|invalid|unsupported) model|model_not_found"
    r"|is not found for api version|DeploymentNotFound",
    re.I,
)


def parse_duration(text: str) -> float | None:
    """'6.09s' -> 6.09, '1m6.5s' -> 66.5, '250ms' -> 0.25."""
    total, found = 0.0, False
    for num, unit in _DURATION.findall(text):
        found = True
        total += float(num) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]
    return total if found else None


def _retry_after(headers: Any, message: str) -> float | None:
    try:
        ra = headers.get("retry-after") if headers else None
        if ra and re.fullmatch(r"\d+(?:\.\d+)?", str(ra).strip()):
            return float(str(ra).strip())
    except AttributeError:
        pass
    for rx in _RETRY_HINTS:
        m = rx.search(message)
        if m:
            d = parse_duration(m.group(1))
            if d is not None:
                return d
    return None


def _message_from_body(body: str) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return body.strip()[:500]
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict):
        err = data.get("error", data)
        if isinstance(err, dict):
            msg = err.get("message") or err.get("detail") or err.get("type")
            if msg:
                return str(msg)[:500]
        if isinstance(err, str):
            return err[:500]
        for k in ("message", "detail"):
            if data.get(k):
                return str(data[k])[:500]
    return body.strip()[:500]


def classify_http_error(status: int, body: str, headers: Any, label: str, secret: str) -> LLMError:
    """Map an HTTP error response to a typed, friendly error."""
    msg = redact(_message_from_body(body), secret)
    ra = _retry_after(headers, body)
    prefix = f"{label}: " if label else ""
    kw: dict[str, Any] = {"status": status, "retry_after": ra}
    if status == 401:
        return AuthError(f"{prefix}the API key was rejected (HTTP 401). Check the key. Details: {msg}", **kw)
    # A 429 that says how long to wait is a rate limit, not an empty wallet.
    out_of_credit = bool(_NO_CREDIT.search(body)) and not (status == 429 and ra is not None)
    if status == 402 or (status in (400, 403, 429) and out_of_credit):
        return QuotaError(
            f"{prefix}no credit or billing problem (HTTP {status}). Add credit or use a free-tier provider. "
            f"Details: {msg}",
            **kw,
        )
    if status == 403:
        return AuthError(f"{prefix}access denied (HTTP 403): the key may lack permission for this model. {msg}", **kw)
    if status == 404 or (status in (400, 422) and _MODEL_MISSING.search(body)):
        if _MODEL_MISSING.search(body) or "model" in msg.lower() or "deployment" in msg.lower():
            return ModelNotFoundError(
                f"{prefix}model not found (HTTP {status}). Pick one from the model list. Details: {msg}", **kw
            )
        return BadRequestError(f"{prefix}endpoint not found (HTTP 404). Check the base URL. Details: {msg}", **kw)
    if status == 408:
        return TimeoutFailure(f"{prefix}the provider timed out (HTTP 408)", **kw)
    if status == 429 and re.search(r"request too large", body, re.I):
        return BadRequestError(
            f"{prefix}the request is larger than this model's per-minute limit (HTTP 429), so retrying will not help. "
            f"Lower max tokens, or pick another model. Details: {msg}",
            **kw,
        )
    if status == 429:
        wait = f" Try again in about {ra:.0f} s." if ra else ""
        return RateLimitError(f"{prefix}rate limit reached (HTTP 429).{wait} Details: {msg}", **kw)
    if status >= 500:
        return ServerError(f"{prefix}the provider had an error (HTTP {status}). Details: {msg}", **kw)
    return BadRequestError(f"{prefix}request rejected (HTTP {status}): {msg}", **kw)


def _check_url(url: str) -> None:
    if not url.lower().startswith(("http://", "https://")):
        raise BadRequestError("base URL must start with http:// or https://")


def _open(
    url: str,
    method: str,
    headers: dict[str, str],
    payload: dict[str, Any] | None,
    timeout: float,
    label: str,
    secret: str,
) -> Any:
    _check_url(url)
    data = json.dumps(payload).encode() if payload is not None else None
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json", **headers}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        return _urlopen(req, timeout)
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode(errors="replace")
        except Exception:  # pragma: no cover - defensive
            body = ""
        raise classify_http_error(e.code, body, e.headers, label, secret) from None
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise TimeoutFailure(f"{label}: no answer within {timeout:.0f} s (raise the timeout)") from None
        host = url.split("?")[0].split("/")[2] if "//" in url else url
        raise NetworkError(redact(f"{label}: cannot reach {host}: {reason}", secret)) from None
    except TimeoutError:
        raise TimeoutFailure(f"{label}: no answer within {timeout:.0f} s (raise the timeout)") from None
    except OSError as e:
        raise NetworkError(redact(f"{label}: network error: {e}", secret)) from None


def request_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    method: str | None = None,
    timeout: float = 120,
    label: str = "",
    secret: str = "",
) -> dict[str, Any]:
    resp = _open(
        url, method or ("POST" if payload is not None else "GET"), headers or {}, payload, timeout, label, secret
    )
    try:
        with resp as r:
            raw = r.read()
        out = json.loads(raw.decode("utf-8", errors="replace"))
    except TimeoutError:
        raise TimeoutFailure(f"{label}: no answer within {timeout:.0f} s (raise the timeout)") from None
    except OSError as e:
        raise NetworkError(redact(f"{label}: connection lost: {e}", secret)) from None
    except ValueError:
        raise InvalidResponseError(f"{label}: the server did not return JSON (is the base URL right?)") from None
    if not isinstance(out, (dict, list)):
        raise InvalidResponseError(f"{label}: unexpected response")
    return out if isinstance(out, dict) else {"data": out}


def stream_lines(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 120,
    label: str = "",
    secret: str = "",
) -> Iterator[str]:
    """POST and yield the response body line by line (SSE or NDJSON)."""
    resp = _open(url, "POST", {"Accept": "text/event-stream", **(headers or {})}, payload, timeout, label, secret)
    try:
        with resp as r:
            for raw in r:
                yield raw.decode("utf-8", errors="replace").rstrip("\r\n")
    except TimeoutError:
        raise TimeoutFailure(f"{label}: the stream stalled for {timeout:.0f} s") from None
    except OSError as e:
        raise NetworkError(redact(f"{label}: connection lost while streaming: {e}", secret)) from None


def sse_events(lines: Iterator[str]) -> Iterator[dict[str, Any]]:
    """Decode ``data: {json}`` lines. Stops at ``[DONE]``; skips comments and bad JSON."""
    for line in lines:
        if not line.startswith("data:"):
            continue
        body = line[5:].strip()
        if body == "[DONE]":
            return
        try:
            obj = json.loads(body)
        except ValueError:
            continue
        if isinstance(obj, dict):
            yield obj
