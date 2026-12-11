"""Web-server hardening: SSRF guard, access token, concurrency cap, rate limit, start-up behaviour."""

from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import threading
import urllib.error
import urllib.request

import pytest

from plcwright.llm import NetworkError
from plcwright.llm.http import request_json
from plcwright.web import netguard
from plcwright.web import server as srv
from plcwright.web.netguard import BlockedAddressError, Policy, check_url, enforce, is_internal, parse_allowlist

# --------------------------------------------------------------------------- helpers


class Server:
    def __init__(self, **kw):
        self.httpd = srv.make_server("127.0.0.1", 0, **kw)
        self.port = self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": f"127.0.0.1:{self.port}"}
        if body is not None:
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        raw = r.read()
        data = json.loads(raw) if r.getheader("Content-Type", "").startswith("application/json") else raw
        return r.status, data, r

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def make():
    made = []

    def factory(**kw):
        s = Server(**kw)
        made.append(s)
        return s

    yield factory
    for s in made:
        s.close()


def fake_dns(monkeypatch, table):
    """Resolve names from ``table`` (name -> list of IPs) without touching the network."""

    def resolve(host, port, *a, **k):
        ips = table.get(host.decode() if isinstance(host, bytes) else host)
        if ips is None:
            raise socket.gaierror(socket.EAI_NONAME, "no such host")
        out = []
        for ip in ips:
            fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
            sa = (ip, port or 0, 0, 0) if fam == socket.AF_INET6 else (ip, port or 0)
            out.append((fam, socket.SOCK_STREAM, 6, "", sa))
        return out

    monkeypatch.setattr(netguard, "_original_getaddrinfo", resolve)


CODE = (
    "PROGRAM main\nVAR_INPUT E_STOP : BOOL; END_VAR\nVAR_OUTPUT MOTOR : BOOL; END_VAR\nMOTOR := FALSE;\nEND_PROGRAM\n"
)

# --------------------------------------------------------------------------- address classification


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "::1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",
        "100.100.100.200",
        "0.0.0.0",
        "fd00:ec2::254",
        "fe80::1",
        "224.0.0.1",
        "198.18.0.1",
    ],
)
def test_internal_addresses(ip):
    assert is_internal(ipaddress.ip_address(ip))
    assert not Policy().allows("h", ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "104.18.0.1"])
def test_public_addresses(ip):
    assert not is_internal(ipaddress.ip_address(ip))


def test_mapped_and_bracketed_literals_are_unwrapped():
    with pytest.raises(ValueError, match="loopback"):
        check_url("http://[::ffff:127.0.0.1]:11434/", Policy())
    with pytest.raises(ValueError, match="metadata"):
        check_url("http://169.254.169.254/latest/meta-data/", Policy())
    with pytest.raises(ValueError, match="loopback"):
        check_url("http://LOCALHOST./v1", Policy())
    with pytest.raises(ValueError, match="http"):
        check_url("file:///etc/passwd", Policy())
    check_url("https://api.groq.com/openai/v1", Policy())  # names are checked when resolved, not here


def test_policy_allowlist_and_loopback():
    hosts, nets = parse_allowlist(" gpu-box.lan, 10.0.0.0/8 , http://llm.corp:8000/v1, [fd12::1] ,, ")
    assert hosts == {"gpu-box.lan", "llm.corp"} and len(nets) == 2
    p = Policy(hosts=hosts, networks=nets)
    assert p.allows("gpu-box.lan", ipaddress.ip_address("192.168.5.5"))
    assert p.allows("x", ipaddress.ip_address("10.9.9.9"))
    assert p.allows("x", ipaddress.ip_address("fd12::1"))
    assert not p.allows("x", ipaddress.ip_address("127.0.0.1"))
    assert p.with_loopback(True).allows("x", ipaddress.ip_address("127.0.0.1"))
    assert not p.with_loopback(True).allows("x", ipaddress.ip_address("192.168.0.1"))


def test_from_env_trusts_operator_configured_hosts():
    env = {
        "OLLAMA_HOST": "gpu-box:11434",
        "OPENAI_COMPAT_BASE_URL": "http://vllm.internal:8000/v1",
        "HTTPS_PROXY": "http://proxy.corp:3128",
        "PLCWRIGHT_ALLOWED_UPSTREAMS": "192.168.0.0/16",
    }
    p = netguard.from_env(env, False, ("OLLAMA_HOST", "OPENAI_COMPAT_BASE_URL"))
    assert {"gpu-box", "vllm.internal", "proxy.corp"} <= p.hosts
    assert p.allows("any", ipaddress.ip_address("192.168.1.1")) and not p.allow_loopback


# --------------------------------------------------------------------------- resolution-time enforcement


def test_enforce_blocks_rebinding_names_and_filters_mixed_answers(monkeypatch):
    fake_dns(monkeypatch, {"evil.test": ["169.254.169.254"], "mixed.test": ["10.0.0.5", "93.184.216.34"]})
    netguard.install()
    with enforce(Policy()):
        with pytest.raises(BlockedAddressError, match="metadata"):
            socket.getaddrinfo("evil.test", 80)
        assert [r[4][0] for r in socket.getaddrinfo("mixed.test", 80)] == ["93.184.216.34"]
        with pytest.raises(socket.gaierror):
            socket.getaddrinfo("nope.test", 80)
    # outside a policy (other threads, the CLI) nothing is filtered
    assert socket.getaddrinfo("evil.test", 80)[0][4][0] == "169.254.169.254"


def test_enforce_is_per_thread(monkeypatch):
    fake_dns(monkeypatch, {"evil.test": ["10.0.0.1"]})
    netguard.install()
    seen = []
    with enforce(Policy()):
        t = threading.Thread(target=lambda: seen.append(socket.getaddrinfo("evil.test", 80)[0][4][0]))
        t.start()
        t.join()
    assert seen == ["10.0.0.1"]


def _real_urlopen(monkeypatch):
    """Use real urllib (no proxies). Safe here: DNS is faked and the guard refuses before connecting."""
    from plcwright.llm import http as llm_http

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    monkeypatch.setattr(llm_http, "_urlopen", lambda req, timeout: opener.open(req, timeout=timeout))


def test_blocked_resolution_surfaces_as_a_clear_network_error(monkeypatch):
    """End to end through urllib: the request fails before any connection is made."""
    _real_urlopen(monkeypatch)
    fake_dns(monkeypatch, {"rebind.test": ["127.0.0.1"]})
    netguard.install()
    with enforce(Policy()), pytest.raises(NetworkError, match=r"blocked request to rebind\.test"):
        request_json("http://rebind.test:9/v1/models", headers={}, timeout=5, label="test")


def test_redirects_to_internal_addresses_are_blocked(monkeypatch):
    """A reachable host that answers with a redirect to the metadata service: the redirect is not followed."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://meta.test/latest/meta-data/")
            self.end_headers()

        def log_message(self, *a):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=httpd.handle_request, daemon=True).start()
    _real_urlopen(monkeypatch)
    fake_dns(monkeypatch, {"hop.test": ["127.0.0.1"], "meta.test": ["169.254.169.254"]})
    netguard.install()
    try:
        with enforce(Policy(allow_loopback=True)), pytest.raises(NetworkError, match=r"blocked request to meta\.test"):
            request_json(f"http://hop.test:{httpd.server_port}/v1/models", headers={}, timeout=5, label="test")
    finally:
        httpd.server_close()


# --------------------------------------------------------------------------- server: SSRF


def test_server_rejects_internal_base_urls(make, monkeypatch):
    s = make(rate_limit=0)
    for url in ("http://169.254.169.254/v1", "http://10.0.0.8:8000/v1", "http://[::1]:8080/v1"):
        st, d, _ = s.req(
            "POST", "/api/models", {"provider": {"provider": "compatible", "api_key": "k", "base_url": url}}
        )
        assert st == 400 and "blocked" in d["error"], d
    st, d, _ = s.req(
        "POST",
        "/api/run",
        {"task": "motor", "provider": {"provider": "compatible", "api_key": "k", "base_url": "http://127.0.0.1:1/v1"}},
    )
    assert st == 400 and "blocked" in d["error"]
    # a blocked fallback is rejected too
    st, d, _ = s.req(
        "POST",
        "/api/run",
        {
            "task": "motor",
            "provider": {"provider": "offline"},
            "fallbacks": [{"provider": "compatible", "api_key": "k", "base_url": "http://192.168.1.1/v1"}],
        },
    )
    assert st == 400 and "blocked" in d["error"]


def test_local_providers_may_use_localhost_only_when_enabled(make, net):
    net.on("localhost:11434/api/tags", {"models": [{"name": "qwen2.5-coder:7b"}]})
    off = make(rate_limit=0, allow_local_providers=False)
    st, d, _ = off.req("POST", "/api/models", {"provider": {"provider": "ollama"}})
    assert st == 400 and "PLCWRIGHT_ALLOW_LOCAL_PROVIDERS" in d["error"]
    on = make(rate_limit=0, allow_local_providers=True)
    st, d, _ = on.req("POST", "/api/models", {"provider": {"provider": "ollama"}})
    assert st == 200 and d["models"][0]["id"] == "qwen2.5-coder:7b"
    # ...but enabling local providers does not open localhost to the cloud providers
    st, d, _ = on.req(
        "POST", "/api/models", {"provider": {"provider": "openai", "api_key": "k", "base_url": "http://localhost:9/v1"}}
    )
    assert st == 400 and "blocked" in d["error"]


def test_local_providers_default_follows_the_bind_address(monkeypatch):
    monkeypatch.delenv("PLCWRIGHT_ALLOW_LOCAL_PROVIDERS", raising=False)
    h = srv.make_server("127.0.0.1", 0)
    assert h.RequestHandlerClass.policy.allow_loopback is True
    h.server_close()
    monkeypatch.setenv("PLCWRIGHT_ALLOW_LOCAL_PROVIDERS", "0")
    h = srv.make_server("127.0.0.1", 0)
    assert h.RequestHandlerClass.policy.allow_loopback is False
    h.server_close()


def test_operator_allowlist_reaches_the_server(make, monkeypatch, net):
    monkeypatch.setenv("PLCWRIGHT_ALLOWED_UPSTREAMS", "10.0.0.0/8")
    net.on("10.1.1.1:8000/v1/models", {"data": [{"id": "m"}]})
    s = make(rate_limit=0)
    st, d, _ = s.req(
        "POST",
        "/api/models",
        {"provider": {"provider": "compatible", "api_key": "k", "base_url": "http://10.1.1.1:8000/v1"}},
    )
    assert st == 200, d


# --------------------------------------------------------------------------- server: auth


def test_token_protects_the_api_but_not_the_page(make):
    s = make(token="s3cret-token", rate_limit=0)
    assert s.req("GET", "/")[0] == 200
    assert s.req("GET", "/static/app.js")[0] == 200
    assert s.req("GET", "/healthz")[0] == 200
    st, d, r = s.req("GET", "/api/meta")
    assert st == 401 and d["kind"] == "auth" and r.getheader("WWW-Authenticate").startswith("Bearer")
    assert s.req("GET", "/api/meta", headers={"Authorization": "Bearer wrong"})[0] == 401
    assert s.req("POST", "/api/check", {"code": CODE})[0] == 401
    st, d, _ = s.req("GET", "/api/meta", headers={"Authorization": "Bearer s3cret-token"})
    assert st == 200 and d["auth"] is True
    assert s.req("GET", "/api/meta", headers={"X-PLCwright-Token": "s3cret-token"})[0] == 200
    st, d, _ = s.req("POST", "/api/check", {"code": CODE}, headers={"Authorization": "bearer s3cret-token"})
    assert st == 200


def test_no_token_by_default_on_loopback(make, monkeypatch):
    monkeypatch.delenv("PLCWRIGHT_TOKEN", raising=False)
    s = make(rate_limit=0)
    st, d, _ = s.req("GET", "/api/meta")
    assert st == 200 and d["auth"] is False


def test_token_from_environment(make, monkeypatch):
    monkeypatch.setenv("PLCWRIGHT_TOKEN", "env-token")
    s = make(rate_limit=0)
    assert s.req("GET", "/api/meta")[0] == 401
    assert s.req("GET", "/api/meta", headers={"Authorization": "Bearer env-token"})[0] == 200


# --------------------------------------------------------------------------- server: limits


def test_concurrency_cap_returns_429_when_busy(make):
    s = make(max_concurrent=1, rate_limit=0)
    slots = s.httpd.RequestHandlerClass.slots
    assert slots.acquire(blocking=False)  # simulate a long run holding the only slot
    try:
        st, d, r = s.req("POST", "/api/check", {"code": CODE})
        assert st == 429 and d["kind"] == "busy" and r.getheader("Retry-After") == "5"
        assert s.req("GET", "/api/meta")[0] == 200  # cheap endpoints are not capped
    finally:
        slots.release()
    assert s.req("POST", "/api/check", {"code": CODE})[0] == 200


def test_rate_limit_per_client(make):
    s = make(rate_limit=2, max_concurrent=0)
    assert s.req("POST", "/api/check", {"code": CODE})[0] == 200
    assert s.req("POST", "/api/check", {"code": CODE})[0] == 200
    st, d, r = s.req("POST", "/api/check", {"code": CODE})
    assert st == 429 and d["kind"] == "rate_limit" and int(r.getheader("Retry-After")) >= 1


def test_rate_limiter_window():
    rl = srv.RateLimiter(2)
    assert rl.retry_after("a", 0) == 0 and rl.retry_after("a", 1) == 0
    assert rl.retry_after("a", 2) == pytest.approx(58)
    assert rl.retry_after("b", 2) == 0  # per client
    assert rl.retry_after("a", 60.5) == 0  # first hit expired


def test_limits_from_environment(monkeypatch):
    monkeypatch.setenv("PLCWRIGHT_MAX_CONCURRENT", "0")
    monkeypatch.setenv("PLCWRIGHT_RATE_LIMIT", "7")
    h = srv.make_server("127.0.0.1", 0)
    assert h.RequestHandlerClass.slots is None and h.RequestHandlerClass.limiter.per_minute == 7
    h.server_close()
    monkeypatch.setenv("PLCWRIGHT_RATE_LIMIT", "lots")
    with pytest.raises(srv.ConfigError, match="PLCWRIGHT_RATE_LIMIT"):
        srv.make_server("127.0.0.1", 0)
    assert srv._env_flag("NOPE_NOT_SET") is None


def test_unknown_post_path_and_bad_json(make):
    s = make(rate_limit=0)
    assert s.req("POST", "/api/nope", {})[0] == 404
    c = http.client.HTTPConnection("127.0.0.1", s.port)
    c.request("POST", "/api/run", body="[" * 100_000, headers={"Content-Type": "application/json"})
    assert c.getresponse().status in (400, 413)


def test_stream_reports_nesting_errors_as_events(make, monkeypatch):
    def boom(*a, **k):
        raise RecursionError

    monkeypatch.setattr(srv, "run", boom)
    s = make(rate_limit=0)
    st, raw, _ = s.req("POST", "/api/run/stream", {"task": "x", "provider": {"provider": "groq", "api_key": "k"}})
    assert st == 200 and b"nested too deeply" in raw


# --------------------------------------------------------------------------- serve(): start-up


class _Stop(Exception):
    pass


@pytest.fixture
def no_loop(monkeypatch):
    def stop(self, *a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(srv.ThreadingHTTPServer, "serve_forever", stop)
    monkeypatch.delenv("PLCWRIGHT_TOKEN", raising=False)


def test_serve_generates_a_token_on_non_loopback(no_loop, capsys):
    srv.serve("0.0.0.0", 0)
    out, err = capsys.readouterr()
    assert "Access token (generated for this run):" in out and "#token=" in out
    assert "Anyone with the token" in err


def test_serve_no_auth_warns(no_loop, capsys):
    srv.serve("0.0.0.0", 0, no_auth=True)
    out, err = capsys.readouterr()
    assert "Access token" not in out and "Authentication is OFF" in err


def test_serve_loopback_has_no_token_unless_given(no_loop, capsys):
    srv.serve("127.0.0.1", 0)
    assert "Access token" not in capsys.readouterr().out
    srv.serve("127.0.0.1", 0, token="given")
    out = capsys.readouterr().out
    assert "Access token: given" in out and "#token=given" in out


def test_cli_serve_passes_options(monkeypatch):
    from plcwright.cli import main

    seen = {}
    monkeypatch.setattr(srv, "serve", lambda *a, **k: seen.update(args=a, **k))
    assert main(["serve", "--host", "0.0.0.0", "--token", "t", "--allow-local-providers"]) == 0
    assert seen["token"] == "t" and seen["allow_local_providers"] is True and seen["no_auth"] is False
    assert srv.is_loopback("localhost") and srv.is_loopback("::1") and not srv.is_loopback("0.0.0.0")


def test_urlerror_wrapping_keeps_the_reason():
    e = urllib.error.URLError(BlockedAddressError("blocked request to x"))
    assert "blocked request" in str(e.reason)
