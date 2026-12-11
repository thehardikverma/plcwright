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
  a container or on a trusted network. Anyone who can reach the port can use
  the UI **and any API keys set in the server's environment**.
- Requests whose `Host` header is not localhost (or the bound host, or a name
  in `PLCWRIGHT_ALLOWED_HOSTS`) are rejected, which blocks DNS-rebinding
  attacks. POSTs must be `application/json`, so other websites cannot submit
  forms to it. A strict Content-Security-Policy is sent and the UI makes no
  third-party requests.
- A key set in the *server's* environment is only used for the provider's default
  or operator-configured endpoint. If a browser asks for a different base URL
  without supplying its own key, the request is refused, so a client cannot make
  the server send its key to a host of its choosing.
- There is no authentication, request-rate limit or restriction on the base URLs a
  browser may ask the server to contact (known limitations, tracked in
  [#4](https://github.com/thehardikverma/plcwright/issues/4) and
  [#5](https://github.com/thehardikverma/plcwright/issues/5)). Put a reverse proxy
  with authentication in front of it if you need to share it, and do not expose
  it to untrusted networks.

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
