# Model providers (bring your own key)

PLCwright never ships or proxies a model. You choose one:

| Provider | Key | Get one | Notes |
| --- | --- | --- | --- |
| Offline examples | none | – | Picks the closest built-in, tested example. Great for demos and learning. |
| Google Gemini | `GEMINI_API_KEY` | <https://aistudio.google.com/apikey> | Free tier available. Default model `gemini-flash-latest`. |
| Groq | `GROQ_API_KEY` | <https://console.groq.com/keys> | Free tier available. Default model `openai/gpt-oss-120b`. |
| OpenAI-compatible | `OPENAI_API_KEY` | your provider | Set `OPENAI_BASE_URL` and `OPENAI_MODEL` (OpenAI, OpenRouter, LM Studio, vLLM, llama.cpp server …). Local endpoints may need no key. |
| Ollama | none | <https://ollama.com> | Fully local. `ollama pull qwen2.5-coder:7b`, default host `http://localhost:11434`. |

Model names change often; override with `--model` (CLI), `PLCWRIGHT_MODEL`,
or the Model field in the web UI.

## Free tiers and privacy

Free tiers usually have rate limits and may use your prompts to improve the
provider's products. Don't put confidential plant details in prompts sent to a
cloud provider; use Ollama for fully local generation.

## How keys are handled

- **CLI**: read from environment variables at run time.
- **Web UI**: pasted keys live in the browser tab's memory (optionally
  `sessionStorage` if you tick "remember for this tab"), are sent to *your*
  local PLCwright server with each request, used for that one upstream call and
  then dropped. They are never written to disk, logged, or returned in
  responses. If the field is empty, the server falls back to its own
  environment variable for that provider.
- Gemini keys go in the `x-goog-api-key` header, never in a URL.
- Error messages are scrubbed of the key before they are shown.

See [SECURITY.md](../SECURITY.md) for the full threat model.
