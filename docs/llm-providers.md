# Model providers (bring your own key)

PLCwright never ships or proxies a model. You choose one, bring your own key,
and PLCwright talks to it directly from your computer. Everything uses only the
Python standard library: no vendor SDKs to install.

| Provider | Env var(s) | Get a key | Free tier? | Default model |
| --- | --- | --- | --- | --- |
| **Offline examples** | none | – | free, no network | closest built-in tested example |
| **Google Gemini** | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | yes, rate limited | `gemini-flash-latest` |
| **Groq** | `GROQ_API_KEY` | [console.groq.com/keys](https://console.groq.com/keys) | yes, rate limited (tokens per minute) | `openai/gpt-oss-120b` |
| **OpenAI** | `OPENAI_API_KEY`, optional `OPENAI_BASE_URL`, `OPENAI_MODEL` | [platform.openai.com/api-keys](https://platform.openai.com/api-keys) | no (pay as you go) | `gpt-5-mini` |
| **Anthropic Claude** | `ANTHROPIC_API_KEY` | [console.anthropic.com](https://console.anthropic.com/settings/keys) | no (pay as you go) | `claude-sonnet-4-5` |
| **xAI (Grok)** | `XAI_API_KEY` | [console.x.ai](https://console.x.ai) | no (promotional credits at times) | `grok-4` |
| **Mistral** | `MISTRAL_API_KEY` | [console.mistral.ai](https://console.mistral.ai/api-keys) | yes ("Experiment" tier, rate limited) | `mistral-large-latest` |
| **DeepSeek** | `DEEPSEEK_API_KEY` | [platform.deepseek.com](https://platform.deepseek.com/api_keys) | no, but very cheap | `deepseek-chat` |
| **OpenRouter** | `OPENROUTER_API_KEY` | [openrouter.ai/keys](https://openrouter.ai/keys) | several `:free` models | `openai/gpt-oss-120b` |
| **Together AI** | `TOGETHER_API_KEY` | [api.together.ai](https://api.together.ai/settings/api-keys) | trial credit / some free models | `openai/gpt-oss-120b` |
| **Azure OpenAI** | `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION` | [portal.azure.com](https://portal.azure.com) | Azure trial credit may apply | your deployment name |
| **Ollama** (local) | `OLLAMA_HOST` (default `http://localhost:11434`), `OLLAMA_MODEL` | [ollama.com](https://ollama.com) | free, runs on your computer | `qwen2.5-coder:7b` |
| **LM Studio** (local) | `LMSTUDIO_BASE_URL` (default `http://localhost:1234/v1`), `LMSTUDIO_MODEL` | [lmstudio.ai](https://lmstudio.ai) | free, runs on your computer | whichever model is loaded |
| **OpenAI-compatible** (custom) | `OPENAI_COMPAT_BASE_URL`, `OPENAI_COMPAT_API_KEY`, `OPENAI_COMPAT_MODEL` | your service | depends | pick from the model list |

Free-tier terms change often. Treat the "Free tier?" column as a hint and check
the provider's page. Model names change too: the defaults above are only a
starting point (see *Model lists and defaults*).

Set `PLCWRIGHT_PROVIDER` to choose the CLI default. Without it, the CLI uses
the first provider that has a key (Gemini, Groq, OpenAI, Anthropic, ...), then
Ollama if `OLLAMA_HOST` is set, then offline mode.

## What PLCwright handles for you

- **Streaming.** The CLI (`--stream`, on by default in a terminal) and the web
  UI show the model's answer while it is written (server-sent events in the UI).
- **Reasoning models.** For OpenAI o-series / GPT-5 class models (also on
  Azure), PLCwright sends `max_completion_tokens` instead of `max_tokens`,
  omits `temperature`, uses the `developer` role and passes `reasoning_effort`
  (`--reasoning-effort low|medium|high`). Unknown-parameter rejections from any
  OpenAI-compatible server are handled by dropping or swapping the parameter and
  retrying once.
- **Retries with backoff.** Rate limits (HTTP 429), 5xx errors, timeouts and
  dropped connections are retried (default 3 times) using the wait time the
  provider asks for (`Retry-After` or "try again in 6s"), else exponential
  backoff with jitter.
- **Fallback chain.** If the main provider still fails (bad key, no credit,
  outage, long rate limit), the next provider in the chain answers.
  `--fallback groq,gemini:gemini-2.5-flash` or `PLCWRIGHT_FALLBACK=...`; in the
  web UI use *Backup provider*. The result says which provider really answered.
- **Clear errors.** Bad key, no credit, model not found, rate limit, timeout and
  network problems each get a specific message that never contains your key.
- **Token usage and estimated cost.** Every run reports input/output tokens and
  an *approximate* cost. See *Cost estimates*.
- **Per-provider timeouts.** Cloud defaults to 2 to 5 minutes (reasoning models
  need time), local servers to 10 minutes. Override with `--timeout` or the
  *Timeout* field.

## Model lists and defaults

`plcwright models --provider groq` and the **refresh** button in the web UI
fetch the live list of models your key can use. If you did not choose a model
and the built-in default no longer exists, PLCwright asks the provider for its
list and picks the best match automatically (it tells you which one). If you
chose a model that does not exist, you get an error instead of a silent swap.

`plcwright test --provider <name>` (or **Test connection** in the UI) checks the
key, endpoint and model with the cheapest possible call and reports the latency.

## Settings

| Setting | CLI | Env var | Notes |
| --- | --- | --- | --- |
| Temperature | `--temperature` | `PLCWRIGHT_TEMPERATURE` | default 0.2; ignored by reasoning models |
| Max output tokens | `--max-tokens` | `PLCWRIGHT_MAX_TOKENS` | default depends on the model (4096 to 16000) |
| Reasoning effort | `--reasoning-effort` | `PLCWRIGHT_REASONING_EFFORT` | `minimal`, `low`, `medium`, `high` where supported |
| Timeout (s) | `--timeout` | `PLCWRIGHT_TIMEOUT` | per provider default |
| Azure API version | `--api-version` | `AZURE_OPENAI_API_VERSION` | default `2024-10-21` |
| Fallback chain | `--fallback` | `PLCWRIGHT_FALLBACK` | comma separated `provider[:model]` |

## Cost estimates

Prices live in one data file, [`src/plcwright/llm/data/pricing.json`](https://github.com/thehardikverma/plcwright/blob/main/src/plcwright/llm/data/pricing.json):
US dollars per million input and output tokens, matched by provider and model
name. They are **approximate list prices**, free tiers are not modelled, models
that are not in the file show "cost unknown", and local providers cost 0. OpenRouter
reports the real cost itself and PLCwright uses that. Edit the file, or set
`PLCWRIGHT_PRICING_FILE` to your own copy, to correct or add prices. Your
provider's bill is the source of truth.

## Adding a provider

OpenAI-compatible services need one small file in
`src/plcwright/llm/providers/`: create a `ProviderInfo` (id, title, default
model and URL, key variable, sign-up link, free-tier note) and call
`register(info)`, then list the module in `providers/__init__.py`. See
`groq.py` (12 lines). Services with their own wire format add an adapter
class with `chat()` and `list_models()`, like `anthropic.py`. Add a mocked-HTTP
test to `tests/test_providers.py`.

## Free tiers and privacy

Free tiers usually have rate limits (Groq's free tier allows only a few thousand
tokens per minute, so a repair round may wait a few seconds) and may use your
prompts to improve the provider's products. Don't put confidential plant details
in prompts sent to a cloud provider; use Ollama or LM Studio for fully local
generation.

## How keys are handled

- **CLI**: read from environment variables at run time.
- **Web UI**: a pasted key lives in the page's memory by default. It is sent to
  *your* local PLCwright server with each request, used for that upstream call
  and then dropped. It is never written to disk, logged, or returned in a
  response. Under *Remember the key* you can opt in to `sessionStorage` (this
  tab) or `localStorage` (this device); **Forget saved keys** removes them.
  Non-secret settings (provider, model, advanced options) are remembered
  without the key. If the key field is empty the server falls back to its own
  environment variable for that provider.
- Gemini keys go in the `x-goog-api-key` header and Azure keys in `api-key`,
  never in a URL.
- Error messages, server logs and streamed events are scrubbed of the key and
  of anything that looks like one.
- The test suite never touches the network: every provider is tested against a
  fake HTTP layer.

See [security policy](security.md) for the full threat model.
