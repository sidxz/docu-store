from __future__ import annotations

from types import SimpleNamespace

import pytest

from infrastructure.llm import factory
from infrastructure.llm.adapters.langchain_llm_client import LangChainLLMClient


def _settings(**overrides):
    base = {
        "llm_provider": "ollama",
        "llm_model_name": "gemma4:27b",
        "llm_base_url": "http://localhost:11434",
        "llm_api_key": None,
        "llm_temperature": 0.1,
        "llm_reasoning": "off",
        "llm_num_ctx": 32768,
        "openai_api_key": None,
        "anthropic_api_key": None,
        "google_api_key": None,
        "allow_cloud_llm": True,
        "chat_llm_provider": None,
        "chat_llm_model_name": None,
        "chat_llm_base_url": None,
        "chat_llm_api_key": None,
        "chat_llm_temperature": 0.3,
        "chat_llm_reasoning": "off",
        "chat_synthesis_reasoning": None,
        "chat_retrieval_reasoning": None,
        "langfuse_public_key": None,
        "langfuse_secret_key": None,
        "langfuse_host": "",
        "azure_foundry_endpoint": None,
        "azure_foundry_request_timeout_seconds": 60.0,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_create_llm_client_returns_generic_ollama() -> None:
    client = factory.create_llm_client(_settings())
    assert isinstance(client, LangChainLLMClient)
    assert client._spec.provider == "ollama"
    assert client._spec.allow_cloud is True


def test_create_llm_client_resolves_anthropic_key() -> None:
    client = factory.create_llm_client(
        _settings(llm_provider="anthropic", anthropic_api_key="sk-ant"),
    )
    assert client._spec.provider == "anthropic"
    assert client._spec.api_key == "sk-ant"


def test_create_llm_client_configures_foundry_without_an_api_key() -> None:
    client = factory.create_llm_client(
        _settings(
            llm_provider="azure_foundry",
            llm_model_name="test-deployment",
            azure_foundry_endpoint="https://foundry.example/",
            azure_foundry_request_timeout_seconds=45.0,
            llm_api_key="must-not-be-used",
        ),
    )
    assert client._spec.provider == "azure_foundry"
    assert client._spec.model_name == "test-deployment"
    assert client._spec.api_key is None
    assert client._spec.base_url == "https://foundry.example/"
    assert client._spec.request_timeout_seconds == 45.0
    assert factory.server_llm_available(
        _settings(
            llm_provider="azure_foundry",
            azure_foundry_endpoint="https://foundry.example/",
        ),
    )


def test_foundry_chat_ignores_key_and_uses_configured_endpoint() -> None:
    client = factory.create_chat_llm_client(
        _settings(
            chat_llm_provider="azure_foundry",
            chat_llm_api_key="must-not-be-used",
            azure_foundry_endpoint="https://foundry.example/",
        ),
    )
    assert client._spec.provider == "azure_foundry"
    assert client._spec.api_key is None
    assert client._spec.base_url == "https://foundry.example/"


def test_create_chat_llm_client_falls_back_to_batch() -> None:
    client = factory.create_chat_llm_client(_settings(llm_model_name="gemma4:27b"))
    assert isinstance(client, LangChainLLMClient)
    assert client._spec.model_name == "gemma4:27b"  # inherited from batch
    assert client._spec.reasoning == "off"


def test_create_chat_llm_client_reasoning_override() -> None:
    # The container passes a resolved reasoning level for the synthesis client.
    client = factory.create_chat_llm_client(_settings(chat_llm_reasoning="off"), reasoning="high")
    assert client._spec.reasoning == "high"


def test_create_chat_llm_client_reasoning_defaults_to_base() -> None:
    client = factory.create_chat_llm_client(_settings(chat_llm_reasoning="medium"))
    assert client._spec.reasoning == "medium"


def test_create_chat_llm_client_overrides_provider() -> None:
    client = factory.create_chat_llm_client(
        _settings(chat_llm_provider="openai", chat_llm_model_name="gpt-5", openai_api_key="sk"),
    )
    assert client._spec.provider == "openai"
    assert client._spec.model_name == "gpt-5"
    assert client._spec.api_key == "sk"


def test_keyless_cloud_constructs_and_fails_closed_on_first_call() -> None:
    from domain.exceptions import LLMNotConfiguredError

    client = factory.create_llm_client(_settings(llm_provider="anthropic"))
    assert client._spec.api_key is None
    with pytest.raises(LLMNotConfiguredError):
        client._get_llm()


def test_keyless_cloud_chat_client_constructs() -> None:
    client = factory.create_chat_llm_client(_settings(chat_llm_provider="openai"))
    assert client._spec.provider == "openai"
    assert client._spec.api_key is None


def test_cloud_provider_never_gets_env_base_url() -> None:
    client = factory.create_chat_llm_client(
        _settings(chat_llm_provider="openai", openai_api_key="sk", llm_base_url="http://ollama:11434"),
    )
    assert client._spec.base_url is None


def test_ollama_keeps_env_base_url() -> None:
    client = factory.create_llm_client(_settings(llm_base_url="http://ollama:11434"))
    assert client._spec.base_url == "http://ollama:11434"


def test_resolve_api_key_uses_generic_llm_api_key_fallback() -> None:
    client = factory.create_llm_client(
        _settings(llm_provider="openai", openai_api_key=None, llm_api_key="generic-key"),
    )
    assert client._spec.api_key == "generic-key"


def test_create_llm_client_refuses_cloud_when_disabled() -> None:
    with pytest.raises(ValueError, match="disabled"):
        factory.create_llm_client(
            _settings(llm_provider="anthropic", anthropic_api_key="k", allow_cloud_llm=False),
        )


def test_create_chat_llm_client_refuses_cloud_when_disabled() -> None:
    with pytest.raises(ValueError, match="disabled"):
        factory.create_chat_llm_client(
            _settings(chat_llm_provider="openai", openai_api_key="k", allow_cloud_llm=False),
        )


def test_ollama_allowed_when_cloud_disabled() -> None:
    client = factory.create_llm_client(_settings(allow_cloud_llm=False))
    assert client._spec.provider == "ollama"
