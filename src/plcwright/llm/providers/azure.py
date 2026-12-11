"""Azure OpenAI: endpoint + deployment name + api-version, key in the ``api-key`` header."""

from __future__ import annotations

from .. import http
from ..errors import ConfigError
from ..types import ModelInfo, ProviderConfig, ProviderInfo
from . import register
from .openai_protocol import OpenAIAdapter

INFO = ProviderInfo(
    "azure",
    "Azure OpenAI",
    "azure",
    default_model="",
    default_base_url="",
    key_env="AZURE_OPENAI_API_KEY",
    base_url_env="AZURE_OPENAI_ENDPOINT",
    model_env="AZURE_OPENAI_DEPLOYMENT",
    help="Endpoint like https://<resource>.openai.azure.com, your deployment name and an api-version.",
    signup_url="https://portal.azure.com",
    free_tier="Azure free-account credit may apply; otherwise pay as you go.",
    token_param="max_completion_tokens",
    labels=(("base_url", "Endpoint"), ("model", "Deployment name")),
)


class AzureAdapter(OpenAIAdapter):
    def url(self, cfg: ProviderConfig) -> str:
        return f"{cfg.base_url}/openai/deployments/{cfg.model}/chat/completions?api-version={cfg.api_version}"

    def headers(self, cfg: ProviderConfig) -> dict[str, str]:
        return {"api-key": cfg.api_key} if cfg.api_key else {}

    def check(self, cfg: ProviderConfig) -> None:
        if not cfg.base_url:
            raise ConfigError("Azure OpenAI: set the endpoint, e.g. https://<resource>.openai.azure.com")
        if not cfg.model:
            raise ConfigError("Azure OpenAI: set the deployment name (the name you gave the model in Azure)")
        if not cfg.api_key:
            raise ConfigError("Azure OpenAI needs an API key (Keys and Endpoint in the Azure portal)")

    def payload(self, cfg: ProviderConfig, messages: list[dict], stream: bool) -> dict:
        p = super().payload(cfg, messages, stream)
        p.pop("model", None)  # the deployment in the URL selects the model
        return p

    def list_models(self, cfg: ProviderConfig) -> list[ModelInfo]:
        if not cfg.base_url or not cfg.api_key:
            raise ConfigError("Azure OpenAI: enter the endpoint and key to list deployments")
        data = http.request_json(
            f"{cfg.base_url}/openai/deployments?api-version={cfg.api_version}",
            headers=self.headers(cfg),
            timeout=30,
            label=INFO.title,
            secret=cfg.api_key,
        )
        rows = data.get("data") or []
        return sorted(
            (ModelInfo(str(r["id"]), str(r.get("model") or "")) for r in rows if isinstance(r, dict) and r.get("id")),
            key=lambda m: m.id,
        )


register(INFO, AzureAdapter())
