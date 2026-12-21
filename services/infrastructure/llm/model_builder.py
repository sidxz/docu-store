"""Single construction point for LangChain chat models across all providers.

Wraps LangChain's ``init_chat_model`` so every LLM adapter (text + tool-calling)
builds models the same way, and so cloud providers can be hard-disabled for
confidential deployments.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import structlog
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import WorkloadIdentityCredential, get_bearer_token_provider
from langchain.chat_models import init_chat_model
from langchain_openai import ChatOpenAI

from application.services.llm_providers import TAMU_AI_BASE_URL
from domain.exceptions import LLMAuthError, LLMNotConfiguredError

if TYPE_CHECKING:
    from langchain_core.language_models.chat_models import BaseChatModel

log = structlog.get_logger(__name__)

# Providers that run locally and are always allowed (no data leaves the host).
LOCAL_PROVIDERS = frozenset({"ollama"})

# Our config provider names → LangChain init_chat_model provider keys.
_PROVIDER_MAP = {
    "ollama": "ollama",
    "openai": "openai",
    "anthropic": "anthropic",
    "gemini": "google_genai",
    "azure_foundry": "azure_openai",
}

_AZURE_FOUNDRY_SCOPE = "https://cognitiveservices.azure.com/.default"


def _azure_foundry_token_provider() -> Any:
    """Build a refreshable Entra token callback from the pod's projected identity."""
    try:
        credential = WorkloadIdentityCredential()
    except (ClientAuthenticationError, ValueError) as exc:  # ValueError: AZURE_* env not set
        msg = "Azure Foundry Workload Identity credential could not be initialized."
        raise LLMAuthError(msg) from exc

    token_provider = get_bearer_token_provider(credential, _AZURE_FOUNDRY_SCOPE)

    def get_token() -> str:
        try:
            return token_provider()
        except ClientAuthenticationError as exc:
            msg = "Azure Foundry Workload Identity token acquisition failed."
            raise LLMAuthError(msg) from exc

    return get_token


def _validate_azure_foundry_endpoint(endpoint: str) -> None:
    parsed = urlparse(endpoint)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        msg = (
            "AZURE_FOUNDRY_ENDPOINT must be an HTTPS URL without credentials, "
            "query parameters, or a fragment."
        )
        raise ValueError(msg)


def _azure_foundry_v1_base_url(endpoint: str) -> str:
    """Azure OpenAI v1 (versionless) base URL: ``{endpoint}/openai/v1/``."""
    base = endpoint.strip().rstrip("/")
    if not base.endswith("/openai/v1"):
        base = f"{base}/openai/v1"
    return f"{base}/"


def _endpoint_host(provider: str, base_url: str | None) -> str | None:
    """Host we will actually talk to, for the build log.

    When no base_url is passed for ``openai`` the SDK falls back to the process
    env, so a deployment can reroute every call without anything in our config
    saying so. Resolve the same way it does, and log the host only -- a full URL
    can carry credentials.
    """
    if base_url is None and provider == "openai":
        base_url = os.getenv("OPENAI_BASE_URL") or os.getenv("OPENAI_API_BASE")
    return urlparse(base_url).hostname if base_url else None


def _is_openai_gpt5x(model_name: str) -> bool:
    """gpt-5.1 and later (dotted minor version), as an OpenRouter slug or TAMU id too."""
    name = model_name.lower().rsplit("/", 1)[-1].removeprefix("protected.")
    return name.startswith("gpt-5.")


def _reasoning_kwargs(provider: str, reasoning: str | None, model_name: str) -> dict[str, Any]:
    """Translate a normalized reasoning effort to provider-specific init kwargs.

    ``off``/None → no reasoning. The effort string is one of off|low|medium|high.
    """
    if not reasoning or reasoning == "off":
        # PROVIDER QUIRK (OpenAI, observed 2026-08-27 on gpt-5.6-luna): reasoning
        # models apply a default effort when none is sent, and /v1/chat/completions
        # then rejects function tools — "Function tools with reasoning_effort are
        # not supported ... set reasoning_effort to 'none'". Our "off" therefore
        # has to be explicit. Only the gpt-5.x generation documents 'none'; the
        # original gpt-5 family and o-series accept tools with their default
        # effort and are left untouched so existing deployments do not change.
        explicit_off = provider == "openai" and _is_openai_gpt5x(model_name)
        return {"reasoning_effort": "none"} if explicit_off else {}
    by_provider: dict[str, dict[str, Any]] = {
        "ollama": {"reasoning": True},
        # ponytail: fixed 2048-token budget; make it a config knob if a deploy
        # needs deeper thinking. Newer Opus may prefer {"type": "adaptive"}.
        "anthropic": {"thinking": {"type": "enabled", "budget_tokens": 2048}},
        "openai": {"reasoning_effort": reasoning},
        "gemini": {"thinking_budget": 2048},
    }
    return by_provider.get(provider, {})


class _TamuChatOpenAI(ChatOpenAI):
    """TAMU AI refuses the null content LangChain sends with a tool call (HTTP 422).

    It also answers 400 to any ``temperature`` but 1 on its GPT models, whatever the
    reasoning effort (seen 2026-12-21 on gpt-5.6 and gpt-6), so none is sent.
    """

    def _get_request_payload(self, *args: Any, **kwargs: Any) -> dict:
        payload = super()._get_request_payload(*args, **kwargs)
        payload.pop("temperature", None)
        for message in payload.get("messages", []):
            if message.get("content") is None:
                message["content"] = ""
        return payload


def build_chat_model(
    *,
    provider: str,
    model_name: str,
    temperature: float,
    api_key: str | None = None,
    base_url: str | None = None,
    reasoning: str | None = None,
    num_ctx: int | None = None,
    allow_cloud: bool = False,
    request_timeout_seconds: float = 60.0,
) -> BaseChatModel:
    """Construct a LangChain ``BaseChatModel`` for ``provider``.

    ``allow_cloud`` defaults to False (fail-closed): a caller must opt into
    cloud providers explicitly, so a forgotten flag can never reach the internet.

    Raises:
        ValueError: unknown provider, or a cloud provider while ``allow_cloud``
            is False.
        LLMNotConfiguredError: a cloud provider with no API key (fail closed).

    """
    if provider not in _PROVIDER_MAP:
        msg = f"Unsupported LLM provider: {provider!r}. Valid: {sorted(_PROVIDER_MAP)}"
        raise ValueError(msg)

    is_local = provider in LOCAL_PROVIDERS
    if not is_local and not allow_cloud:
        msg = (
            f"Cloud LLM provider {provider!r} is disabled (ALLOW_CLOUD_LLM=false). "
            f"This deployment permits only local providers: {sorted(LOCAL_PROVIDERS)}."
        )
        raise ValueError(msg)

    if provider == "azure_foundry":
        if api_key is not None:
            msg = "Azure Foundry uses Workload Identity; API-key authentication is not supported."
            raise ValueError(msg)
        if not base_url:
            msg = "AZURE_FOUNDRY_ENDPOINT is required when using azure_foundry."
            raise LLMNotConfiguredError(msg)
        if request_timeout_seconds <= 0:
            msg = "AZURE_FOUNDRY_REQUEST_TIMEOUT_SECONDS must be greater than zero."
            raise ValueError(msg)
        _validate_azure_foundry_endpoint(base_url)
        log.info(
            "llm.model_builder.build",
            provider=provider,
            model=model_name,
            reasoning=reasoning or "off",
            cloud=True,
            endpoint_host=_endpoint_host(provider, base_url),
        )
        # Azure OpenAI v1 contract (no api-version): POST {endpoint}/openai/v1/chat/completions
        # with ``model`` = deployment name and an Entra bearer token as the api_key callback.
        # ``temperature`` is intentionally omitted: Microsoft documents it as unsupported on
        # reasoning models. gpt-5.6 Chat Completions also rejects function tools unless
        # reasoning_effort is "none", so "off" must be sent explicitly (even without tools).
        return ChatOpenAI(
            base_url=_azure_foundry_v1_base_url(base_url),
            model=model_name,
            api_key=_azure_foundry_token_provider(),
            reasoning_effort=reasoning if reasoning and reasoning != "off" else "none",
            stream_usage=True,
            timeout=request_timeout_seconds,
            max_retries=0,
        )

    kwargs: dict[str, Any] = {
        "model": model_name,
        "model_provider": _PROVIDER_MAP[provider],
        "temperature": temperature,
    }

    if is_local:
        kwargs["base_url"] = base_url or "http://localhost:11434"
        # Pin Ollama's context window: it otherwise loads at the model's max,
        # whose KV cache can overflow VRAM and force slow CPU offload.
        if num_ctx:
            kwargs["num_ctx"] = num_ctx
    else:
        if not api_key:
            msg = (
                f"No API key for cloud provider {provider!r} — add one in your LLM "
                "settings or set the provider's key / LLM_API_KEY."
            )
            raise LLMNotConfiguredError(msg)
        # Gemini's LangChain integration expects google_api_key.
        kwargs["google_api_key" if provider == "gemini" else "api_key"] = api_key
        if base_url:
            # OpenAI-compatible gateways (OpenRouter). Only ever set via
            # UserLLMConfig — env base URLs are Ollama URLs (see factory).
            kwargs["base_url"] = base_url

    if provider == "openai":
        # Without this, OpenAI streamed responses report zero token usage.
        kwargs["stream_usage"] = True

    reasoning_kw = _reasoning_kwargs(provider, reasoning, model_name)
    if provider == "anthropic" and reasoning_kw:
        # Anthropic extended thinking requires temperature == 1.
        kwargs["temperature"] = 1.0
    kwargs.update(reasoning_kw)

    log.info(
        "llm.model_builder.build",
        provider=provider,
        model=model_name,
        reasoning=reasoning or "off",
        cloud=not is_local,
        endpoint_host=_endpoint_host(provider, kwargs.get("base_url")),
    )
    if kwargs.get("base_url") == TAMU_AI_BASE_URL:
        del kwargs["model_provider"]
        return _TamuChatOpenAI(**kwargs)
    return init_chat_model(**kwargs)
