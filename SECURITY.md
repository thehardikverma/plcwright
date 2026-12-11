# Security policy

## Safety disclaimer – read this first

PLCwright produces **draft** PLC programs. Large language models make mistakes,
and the built-in safety linter and simulator can only catch the problems they
were written to look for. Passing every check does **not** make a program safe.

- **Every generated program must be reviewed, tested and approved by a
  qualified automation engineer before it runs on real equipment.**
- Emergency stops and other safety functions must be implemented with
  hardwired, safety-rated components (safety relays / safety PLCs) according
  to EN ISO 13850, EN ISO 13849-1, IEC 62061 and local regulations – never
  only in standard PLC logic.
- Commission new logic on a simulator or a test bench first, with energy
  isolated from anything that can move or hurt someone.

The software is provided "AS IS", without warranty of any kind (see the
Apache-2.0 [LICENSE](https://github.com/thehardikverma/plcwright/blob/main/LICENSE), sections 7 and 8).

## API key handling

PLCwright is bring-your-own-key. Its design goals for keys:

| Where | What happens |
| --- | --- |
| CLI | Keys are read from environment variables when needed. Nothing is written to disk. |
| Web UI (browser) | The pasted key lives in JavaScript memory by default and is gone when the page reloads. Under "Remember the key" you can opt in to `sessionStorage` (cleared when the tab closes) or `localStorage` (stays on this device until you press "Forget saved keys"). Both are plain text, so only use them on a computer you trust. It is never put in cookies, and non-secret settings are stored separately from keys. |
| Web server | The key arrives in the JSON body of a request to *your* server, is used for that request's upstream call and discarded. The request log contains only the method and path. Responses report only `has_key: true/false`. |
| Upstream calls | Keys are sent in headers (`Authorization` / `x-goog-api-key`), never in URLs. Any error text from the provider is scrubbed of the key before it is shown. |
| Repository | `.env` files are git-ignored; only `.env.example` (no values) is tracked. |

### Running the web UI safely

- The server binds to `127.0.0.1` by default. Only use `--host 0.0.0.0` inside
  a container or on a trusted network.
- **Access token.** On a non-loopback address the server generates a random
  access token at start-up and prints it together with a ready-to-open link
  (`http://host:8765/#token=...`; the UI moves it into `sessionStorage` and
  removes it from the address bar). Every `/api/*` call then needs
  `Authorization: Bearer <token>`; the page itself and `/healthz` stay public.
  Set your own with `--token` / `PLCWRIGHT_TOKEN` (also works on loopback).
  `--no-auth` turns it off - only do that behind a reverse proxy that
  authenticates. Anyone with the token can use the UI and any API keys in the
  server's environment.
- **Limits.** At most `PLCWRIGHT_MAX_CONCURRENT` (default 4) runs, checks,
  proofs, chaos tests, model lists and connection tests execute at once, and each client address
  may start `PLCWRIGHT_RATE_LIMIT` (default 60) of them per minute. Excess
  requests get HTTP 429 with `Retry-After`. `0` disables either limit. Client
  sockets time out after 60 s. The proof and chaos endpoints (`/api/prove`,
  `/api/chaos`) also cap their own work per request (60 s / depth 500 and
  120 s / 200 random runs at most, 20 entries per list).
- **Outbound requests (SSRF protection).** The browser chooses provider URLs,
  so the server only connects to **public** addresses by default. Loopback,
  private (RFC 1918, unique-local IPv6), link-local / cloud-metadata
  (`169.254.169.254`, `fd00:ec2::254`, `100.100.100.200`), carrier-grade NAT,
  multicast and reserved addresses are refused. The check runs *when names are
  resolved*, for every connection the request makes, so DNS rebinding and
  redirects to internal addresses are blocked too.
  - Ollama and LM Studio may use `localhost` when local providers are enabled:
    automatically when the server is bound to loopback, otherwise with
    `--allow-local-providers` / `PLCWRIGHT_ALLOW_LOCAL_PROVIDERS=1`
    (`=0` turns it off on loopback too). Other providers never get localhost
    this way.
  - Operators can allow internal targets with `PLCWRIGHT_ALLOWED_UPSTREAMS`:
    comma-separated host names, IP addresses or CIDR networks, e.g.
    `PLCWRIGHT_ALLOWED_UPSTREAMS=host.docker.internal,10.20.0.0/16`. Hosts of
    base URLs set in the server's environment (`OLLAMA_HOST`,
    `OPENAI_COMPAT_BASE_URL`, ...) and of `HTTP(S)_PROXY` are trusted
    automatically.
  - With an HTTP(S) proxy configured, the proxy resolves the target, so egress
    rules must also be enforced there. Some networks (fake-IP DNS) resolve
    every name into `198.18.0.0/15`; allow that range explicitly if so.
  - The CLI is not restricted: it runs as you, with your own configuration.
- Requests whose `Host` header is not localhost (or the bound host, or a name
  in `PLCWRIGHT_ALLOWED_HOSTS`) are rejected, which blocks DNS-rebinding
  attacks on the server itself. POSTs must be `application/json`, so other
  websites cannot submit forms to it. A strict Content-Security-Policy is sent
  and the UI makes no third-party requests.
- A key set in the *server's* environment is only used for the provider's default
  or operator-configured endpoint. If a browser asks for a different base URL
  without supplying its own key, the request is refused, so a client cannot make
  the server send its key to a host of its choosing.

## Supported versions

Only the latest release receives security fixes during the 0.x series.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private vulnerability
reporting ("Security" tab → "Report a vulnerability") on this repository.
Include steps to reproduce and the impact. We aim to acknowledge reports
within 7 days.

Safety-relevant bugs in the linter or simulator (for example an unsafe
program that is reported as passing) are welcome as normal issues unless they
expose users to a security risk.
