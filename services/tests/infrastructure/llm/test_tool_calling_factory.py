from __future__ import annotations

from types import SimpleNamespace

import pytest

from infrastructure.llm import factory
from infrastructure.llm.adapters.tool_calling_adapter import (
    NativeToolCallingAdapter,
    ReactToolCallingAdapter,
)


def _settings(**overrides):
    base = {
        "llm_provider": "ollama",
        "llm_model_name": "gemma4:27b",
        "llm_base_url": "http://localhost:11434",
        "llm_api_key": None,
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
        "chat_agent_tool_calling_mode": "auto",
        "langfuse_public_key": None,
        "langfuse_secret_key": None,
        "langfuse_host": "",
        "azure_foundry_endpoint": "https://foundry.example/",
        "azure_foundry_request_timeout_seconds": 45.0,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_auto_uses_native_for_ollama() -> None:
    adapter = factory.create_tool_calling_llm_client(_settings())
    assert isinstance(adapter, NativeToolCallingAdapter)
    assert adapter.supports_native_tools is True


def test_explicit_react_uses_react() -> None:
    adapter = factory.create_tool_calling_llm_client(
        _settings(chat_agent_tool_calling_mode="react"),
    )
    assert isinstance(adapter, ReactToolCallingAdapter)
    assert adapter.supports_native_tools is False


def test_native_for_anthropic_under_auto() -> None:
    adapter = factory.create_tool_calling_llm_client(
        _settings(chat_llm_provider="anthropic", anthropic_api_key="k"),
    )
    assert isinstance(adapter, NativeToolCallingAdapter)
    assert adapter._spec.provider == "anthropic"


def test_retrieval_reasoning_knob_applied() -> None:
    adapter = factory.create_tool_calling_llm_client(_settings(chat_retrieval_reasoning="high"))
    assert adapter._spec.reasoning == "high"


def test_retrieval_reasoning_inherits_base_when_unset() -> None:
    adapter = factory.create_tool_calling_llm_client(
        _settings(chat_llm_reasoning="medium", chat_retrieval_reasoning=None),
    )
    assert adapter._spec.reasoning == "medium"


def test_tool_calling_refuses_cloud_when_disabled() -> None:
    with pytest.raises(ValueError, match="disabled"):
        factory.create_tool_calling_llm_client(
            _settings(chat_llm_provider="anthropic", anthropic_api_key="k", allow_cloud_llm=False),
        )


def test_tool_calling_client_is_retrieval_lane() -> None:
    adapter = factory.create_tool_calling_llm_client(_settings())
    assert adapter._lane == "retrieval"


def test_keyless_cloud_tool_adapter_constructs_without_env_base_url() -> None:
    adapter = factory.create_tool_calling_llm_client(
        _settings(chat_llm_provider="openai", llm_base_url="http://ollama:11434"),
    )
    assert adapter._spec.api_key is None
    assert adapter._spec.base_url is None


def test_foundry_tool_adapter_uses_workload_identity_configuration() -> None:
    adapter = factory.create_tool_calling_llm_client(
        _settings(
            chat_llm_provider="azure_foundry",
            chat_llm_model_name="test-deployment",
        ),
    )

    assert isinstance(adapter, NativeToolCallingAdapter)
    assert adapter._spec.provider == "azure_foundry"
    assert adapter._spec.model_name == "test-deployment"
    assert adapter._spec.api_key is None
    assert adapter._spec.base_url == "https://foundry.example/"
    assert adapter._spec.request_timeout_seconds == 45.0
