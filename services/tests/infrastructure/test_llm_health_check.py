"""In self-serve the LLM health check reports the workspace's provider, not LLM_API_KEY."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from application.ports.user_llm_config import UserLLMProviderEntry
from infrastructure.health.health_checker import InfrastructureHealthChecker


class Store:
    def __init__(self, entry: UserLLMProviderEntry | None) -> None:
        self.entry = entry

    async def get_entry(self, workspace_id):
        return self.entry


def _checker(entry: UserLLMProviderEntry | None) -> InfrastructureHealthChecker:
    return InfrastructureHealthChecker(
        mongo_client=None, vector_store=None, compound_vector_store=None,
        summary_vector_store=None, embedding_generator=None, chemberta_generator=None,
        reranker=None, heartbeat_store=None,
        settings=SimpleNamespace(user_llm_keys_enabled=True, llm_provider="openai", llm_api_key=None),
        llm_store=Store(entry),
    )


async def test_workspace_provider_is_healthy_without_a_server_key() -> None:
    entry = UserLLMProviderEntry(provider="openai", model="m", chat_model="c", key_last4="6_kA", active=True)
    status = await _checker(entry)._check_llm(uuid4())
    assert status.status == "healthy"
    assert status.details["configured_model"] == "m"


async def test_workspace_without_a_provider_is_degraded() -> None:
    status = await _checker(None)._check_llm(uuid4())
    assert status.status == "degraded"
    assert "Settings → AI Provider" in status.error


def _server_checker(**overrides) -> InfrastructureHealthChecker:
    settings = {
        "user_llm_keys_enabled": False,
        "llm_provider": "azure_foundry",
        "llm_model_name": "foundry-model",
        "chat_llm_model_name": None,
        "llm_api_key": None,
        "azure_foundry_endpoint": "https://example.openai.azure.com/",
        "allow_cloud_llm": True,
        **overrides,
    }
    return InfrastructureHealthChecker(
        mongo_client=None, vector_store=None, compound_vector_store=None,
        summary_vector_store=None, embedding_generator=None, chemberta_generator=None,
        reranker=None, heartbeat_store=None, settings=SimpleNamespace(**settings),
    )


def _workload_identity(monkeypatch, tmp_path) -> None:
    token = tmp_path / "token"
    token.write_text("x")
    monkeypatch.setenv("AZURE_CLIENT_ID", "client")
    monkeypatch.setenv("AZURE_TENANT_ID", "tenant")
    monkeypatch.setenv("AZURE_FEDERATED_TOKEN_FILE", str(token))


async def test_foundry_with_workload_identity_is_healthy_without_an_api_key(
    monkeypatch, tmp_path
) -> None:
    _workload_identity(monkeypatch, tmp_path)
    status = await _server_checker()._check_llm(None)
    assert status.status == "healthy"
    assert status.error is None
    assert status.details["provider"] == "azure_foundry"
    assert status.details["configured_model"] == "foundry-model"
    # Configuration was verified; no Foundry request was made.
    assert status.details["verified"] == "configuration"
    assert status.details["inference_verified"] is False


async def test_foundry_without_workload_identity_is_degraded(monkeypatch) -> None:
    for name in ("AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_FEDERATED_TOKEN_FILE"):
        monkeypatch.delenv(name, raising=False)
    status = await _server_checker()._check_llm(None)
    assert status.status == "degraded"
    assert "Workload Identity is not configured" in status.error
    assert status.details["workload_identity_configured"] is False


async def test_foundry_with_unmounted_token_file_is_degraded(monkeypatch, tmp_path) -> None:
    _workload_identity(monkeypatch, tmp_path)
    monkeypatch.setenv("AZURE_FEDERATED_TOKEN_FILE", str(tmp_path / "missing"))
    status = await _server_checker()._check_llm(None)
    assert status.status == "degraded"
    assert "token file is not mounted" in status.error


async def test_foundry_without_endpoint_or_cloud_permission_is_degraded(
    monkeypatch, tmp_path
) -> None:
    _workload_identity(monkeypatch, tmp_path)
    status = await _server_checker(azure_foundry_endpoint=None, allow_cloud_llm=False)._check_llm(
        None
    )
    assert status.status == "degraded"
    assert "AZURE_FOUNDRY_ENDPOINT is not set" in status.error
    assert "ALLOW_CLOUD_LLM=false" in status.error


async def test_ollama_still_probes_the_ollama_server(monkeypatch) -> None:
    import httpx

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"models": [{"name": "gemma4:31b"}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    checker = _server_checker(
        llm_provider="ollama", llm_model_name="gemma4:31b", llm_base_url="http://ollama:11434"
    )
    status = await checker._check_llm(None)
    assert seen == ["http://ollama:11434/api/tags"]
    assert status.status == "healthy"
    assert status.details["provider"] == "ollama"


async def test_cloud_key_providers_still_require_an_api_key() -> None:
    status = await _server_checker(llm_provider="openai")._check_llm(None)
    assert status.status == "degraded"
    assert status.error == "LLM API key not configured"


def _ner_settings(**overrides) -> dict:
    return {
        "ner_llm_provider": None, "ner_llm_model_name": None, "ner_llm_api_key": None,
        "openai_api_key": None, "google_api_key": None, **overrides,
    }


async def test_ner_row_flags_a_provider_that_only_gives_dictionary_matches() -> None:
    status = await _server_checker(**_ner_settings(llm_provider="anthropic"))._check_ner()
    assert status.status == "degraded"
    assert "NER_LLM_PROVIDER" in status.error


async def test_ner_row_uses_the_ner_provider_over_the_main_one() -> None:
    checker = _server_checker(
        **_ner_settings(
            llm_provider="anthropic", ner_llm_provider="openai",
            ner_llm_model_name="ner-model", ner_llm_api_key="k",
        ),
    )
    status = await checker._check_ner()
    assert status.status == "healthy"
    assert status.details["configured_model"] == "ner-model"


async def test_ner_row_flags_a_missing_key_and_missing_workload_identity(monkeypatch) -> None:
    for name in ("AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_FEDERATED_TOKEN_FILE"):
        monkeypatch.delenv(name, raising=False)
    no_key = await _server_checker(**_ner_settings(llm_provider="openai"))._check_ner()
    assert "No API key" in no_key.error
    foundry = await _server_checker(**_ner_settings())._check_ner()
    assert "Workload Identity" in foundry.error


async def test_ner_row_flags_a_cloud_provider_that_is_not_allowed() -> None:
    checker = _server_checker(
        **_ner_settings(llm_provider="openai", openai_api_key="k", allow_cloud_llm=False),
    )
    assert "ALLOW_CLOUD_LLM" in (await checker._check_ner()).error


async def test_unreadable_problem_list_does_not_look_clean(monkeypatch) -> None:
    async def fail(*_a):
        raise ConnectionError

    monkeypatch.setattr("infrastructure.health.health_checker.recent_problems", fail)
    checker = _server_checker(status_log_enabled=True, mongo_db="db")
    (problem,) = await checker._get_problems()
    assert problem.level == "error"
    assert problem.summary == "ConnectionError"
