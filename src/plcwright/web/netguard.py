"""Outbound-request policy for the web server (SSRF protection).

The browser chooses which provider URL the server talks to. Without a policy, anyone who can use the UI could make
the server reach cloud metadata endpoints (169.254.169.254), the LAN or services on the server's own loopback
interface. This module blocks such targets *after DNS resolution*:

* :func:`check_url` is a pre-flight check with a friendly error message;
* :func:`enforce` filters every ``socket.getaddrinfo`` result made by the current thread while a request is handled,
  so DNS rebinding (a name that resolves differently on the second lookup) and HTTP redirects to internal addresses
  are blocked too - the addresses that are checked are the addresses that are connected to.

Public addresses are always allowed. Loopback is allowed only for local providers (Ollama, LM Studio) when local
providers are enabled. Anything else internal must be listed by the operator in ``PLCWRIGHT_ALLOWED_UPSTREAMS``
(host names, IP addresses or CIDR networks, comma separated), and the hosts of base URLs configured through the
server's environment (``OLLAMA_HOST``, ``OPENAI_COMPAT_BASE_URL``, ...) are trusted automatically.
"""

from __future__ import annotations

import ipaddress
import socket
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

# Ranges the ``ipaddress`` flags do not all cover on every Python version.
_EXTRA_INTERNAL = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",  # "this network"
        "100.64.0.0/10",  # carrier-grade NAT (also Alibaba Cloud metadata 100.100.100.200)
        "192.0.0.0/24",  # IETF protocol assignments
        "198.18.0.0/15",  # benchmarking
        "fc00::/7",  # unique local (incl. AWS IPv6 metadata fd00:ec2::254)
        "fe80::/10",  # link-local
        "64:ff9b:1::/48",  # local-use NAT64
    )
)


class BlockedAddressError(OSError):
    """Raised (as an OSError, so urllib reports it as a connection failure) when a target is not allowed."""


def _ip(value: str) -> IPAddress | None:
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])  # drop an IPv6 zone id
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address):
        mapped = ip.ipv4_mapped or ip.sixtofour
        if mapped is not None:
            return mapped
    return ip


def is_internal(ip: IPAddress) -> bool:
    """True for loopback, private, link-local (incl. cloud metadata), multicast, reserved and similar addresses."""
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or any(ip.version == n.version and ip in n for n in _EXTRA_INTERNAL)
    )


@dataclass(frozen=True)
class Policy:
    allow_loopback: bool = False
    hosts: frozenset[str] = frozenset()
    networks: tuple[IPNetwork, ...] = ()

    def with_loopback(self, allow: bool) -> Policy:
        return replace(self, allow_loopback=allow)

    def allows(self, host: str, ip: IPAddress) -> bool:
        if not is_internal(ip):
            return True
        if host.lower().rstrip(".") in self.hosts:
            return True
        if any(ip.version == n.version and ip in n for n in self.networks):
            return True
        return self.allow_loopback and ip.is_loopback

    def describe(self, host: str, ip: IPAddress) -> str:
        kind = (
            "loopback"
            if ip.is_loopback
            else "link-local / cloud metadata"
            if ip.is_link_local or str(ip) in ("169.254.169.254", "100.100.100.200")
            else "private or reserved"
        )
        hint = (
            "Local models (Ollama, LM Studio) may use localhost when local providers are enabled "
            "(PLCWRIGHT_ALLOW_LOCAL_PROVIDERS=1). "
            if ip.is_loopback
            else ""
        )
        return (
            f"blocked request to {host} ({ip}, a {kind} address). {hint}"
            "The server operator can allow it with PLCWRIGHT_ALLOWED_UPSTREAMS."
        )


def parse_allowlist(spec: str) -> tuple[frozenset[str], tuple[IPNetwork, ...]]:
    hosts: set[str] = set()
    nets: list[IPNetwork] = []
    for raw in (s.strip() for s in (spec or "").split(",")):
        if not raw:
            continue
        item = urlsplit(raw).hostname or raw if "//" in raw else raw
        try:
            nets.append(ipaddress.ip_network(item.strip("[]"), strict=False))
        except ValueError:
            hosts.add(item.lower().rstrip("."))
    return frozenset(hosts), tuple(nets)


def from_env(env: Mapping[str, str], allow_local: bool, base_url_envs: tuple[str, ...] = ()) -> Policy:
    """Policy from ``PLCWRIGHT_ALLOWED_UPSTREAMS`` plus the hosts of operator-configured base URLs."""
    hosts, nets = parse_allowlist(env.get("PLCWRIGHT_ALLOWED_UPSTREAMS", ""))
    trusted = set(hosts)
    # The operator's own proxies are trusted (with a proxy, urllib connects to the proxy, not the target).
    for var in (*base_url_envs, "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        value = (env.get(var) or "").strip()
        if value:
            host = urlsplit(value if "//" in value else "http://" + value).hostname
            if host:
                trusted.add(host.lower())
    return Policy(allow_loopback=allow_local, hosts=frozenset(trusted), networks=nets)


# -- enforcement -----------------------------------------------------------------------------------------------

_state = threading.local()
_original_getaddrinfo = socket.getaddrinfo
_install_lock = threading.Lock()
_installed = False


def _guarded_getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
    results = _original_getaddrinfo(host, port, *args, **kwargs)
    policy: Policy | None = getattr(_state, "policy", None)
    if policy is None or host is None:
        return results
    name = host.decode() if isinstance(host, bytes) else str(host)
    allowed = []
    blocked: IPAddress | None = None
    for r in results:
        ip = _ip(str(r[4][0]))
        if ip is not None and not policy.allows(name, ip):
            blocked = blocked or ip
            continue
        allowed.append(r)
    if not allowed and blocked is not None:
        raise BlockedAddressError(policy.describe(name, blocked))
    return allowed


def install() -> None:
    """Patch ``socket.getaddrinfo`` once. Threads without an active policy are unaffected."""
    global _installed
    with _install_lock:
        if not _installed:
            socket.getaddrinfo = _guarded_getaddrinfo
            _installed = True


@contextmanager
def enforce(policy: Policy) -> Iterator[None]:
    install()
    previous = getattr(_state, "policy", None)
    _state.policy = policy
    try:
        yield
    finally:
        _state.policy = previous


def check_url(url: str, policy: Policy) -> None:
    """Fast pre-flight check of a provider URL, without DNS. Raises ``ValueError`` with an explanation for IP
    literals and ``localhost`` names that are not allowed. Host names are checked when they are resolved, by
    :func:`enforce`, which is the actual protection."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("base URL must be an http:// or https:// URL with a host name")
    host = parts.hostname.lower().rstrip(".")
    ip = _ip(host)
    if ip is None and (host == "localhost" or host.endswith(".localhost")):
        ip = ipaddress.ip_address("127.0.0.1")
    if ip is not None and not policy.allows(host, ip):
        raise ValueError(policy.describe(host, ip))
