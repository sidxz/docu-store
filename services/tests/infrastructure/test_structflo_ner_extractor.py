"""Provider wiring for the StructfloNERExtractor adapter.

The adapter builds the structflo LLM extractor per call from the effective
config (caller's UserLLMConfig → constructor defaults), forwards base URLs to
providers that accept them, fails closed without a key, and lets provider
failures escape (no `[]`-as-success).
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from application.ports.user_llm_config import UserLLMConfig
from domain.exceptions import LLMAuthError, LLMNotConfiguredError
from infrastructure.llm import llm_context
from infrastructure.ner.structflo_ner_extractor import StructfloNERExtractor


@pytest.fixture
def stub_structflo(monkeypatch):
    """Patch the structflo symbols the adapter imports (init + per-call)."""
    fake_ner_cls = MagicMock(name="NERExtractor")
    monkeypatch.setattr("structflo.ner.NERExtractor", fake_ner_cls)
    monkeypatch.setattr("structflo.ner.fast.FastNERExtractor", MagicMock())
    monkeypatch.setattr("structflo.ner.TB", object())
    return fake_ner_cls


def _kwargs(fake_cls) -> dict:
    _, kwargs = fake_cls.call_args
    return kwargs


def test_init_does_not_build_llm_extractor(stub_structflo):
    StructfloNERExtractor(model_id="gemma3:27b", provider="ollama", model_url="http://ollama:11434")
    stub_structflo.assert_not_called()


def test_ollama_forwards_model_url(stub_structflo):
    ex = StructfloNERExtractor(model_id="medgemma:latest", provider="ollama", model_url="http://ollama:11434")
    ex._llm_extractor()
    kw = _kwargs(stub_structflo)
    assert kw["provider"] == "ollama"
    assert kw["model_url"] == "http://ollama:11434"
    assert kw["model_id"] == "medgemma:latest"


def test_openai_forwards_model_url(stub_structflo):
    ex = StructfloNERExtractor(
        model_id="gpt-4o", provider="openai", api_key="sk-x", model_url="https://openrouter.ai/api/v1", allow_cloud=True,
    )
    ex._llm_extractor()
    kw = _kwargs(stub_structflo)
    assert kw["provider"] == "openai"
    assert kw["api_key"] == "sk-x"
    assert kw["model_url"] == "https://openrouter.ai/api/v1"


def test_gemini_drops_model_url(stub_structflo):
    ex = StructfloNERExtractor(model_id="gemini-2.5", provider="gemini", api_key="g", model_url="http://x", allow_cloud=True)
    ex._llm_extractor()
    assert _kwargs(stub_structflo)["model_url"] is None


def test_unsupported_provider_degrades_to_fast_only(stub_structflo):
    ex = StructfloNERExtractor(model_id="claude-x", provider="anthropic", api_key="k")
    assert ex._llm_extractor() is None
    stub_structflo.assert_not_called()


def test_keyless_cloud_fails_closed(stub_structflo):
    ex = StructfloNERExtractor(model_id="gpt-4o", provider="openai", allow_cloud=True)
    with pytest.raises(LLMNotConfiguredError):
        ex._llm_extractor()
    stub_structflo.assert_not_called()


def test_user_config_overrides_provider_key_url_and_model(stub_structflo):
    ex = StructfloNERExtractor(model_id="gemma3:27b", provider="ollama", model_url="http://ollama:11434", allow_cloud=True)
    cfg = UserLLMConfig(
        provider="openai", api_key="sk-u", base_url="https://openrouter.ai/api/v1", model="gpt-5-mini",
    )
    tok = llm_context.set_user_config(cfg)
    try:
        ex._llm_extractor()
    finally:
        llm_context.reset_user_config(tok)
    kw = _kwargs(stub_structflo)
    assert (kw["provider"], kw["api_key"], kw["model_url"], kw["model_id"]) == (
        "openai", "sk-u", "https://openrouter.ai/api/v1", "gpt-5-mini",
    )


def test_user_config_without_model_keeps_default_model(stub_structflo):
    ex = StructfloNERExtractor(model_id="gemma3:27b", provider="ollama")
    tok = llm_context.set_user_config(UserLLMConfig(provider="ollama"))
    try:
        ex._llm_extractor()
    finally:
        llm_context.reset_user_config(tok)
    assert _kwargs(stub_structflo)["model_id"] == "gemma3:27b"


def test_init_registers_langextract_providers_for_llm_path(stub_structflo, monkeypatch):
    """langextract 1.1.1's explicit-provider factory path skips
    load_builtins_once(), so a fresh worker process has an empty registry and
    every LLM extract dies with InferenceConfigError("ollama"). Adapter init
    must ensure the builtin providers are registered."""
    import langextract.providers as lx_providers
    from langextract.providers import router

    router.clear()
    monkeypatch.setattr(lx_providers, "_builtins_loaded", False)
    try:
        StructfloNERExtractor(model_id="gemma3:27b", provider="ollama", model_url="http://x")
        assert router.resolve_provider("ollama") is not None
    finally:
        lx_providers.load_builtins_once()


async def test_llm_failure_propagates_typed(stub_structflo):
    class _Boom(Exception):
        status_code = 401

    stub_structflo.return_value.extract.side_effect = _Boom("bad key")
    ex = StructfloNERExtractor(model_id="gpt-4o", provider="openai", api_key="sk", allow_cloud=True)
    with pytest.raises(LLMAuthError):
        await ex.extract("some text")


async def test_unknown_llm_failure_still_propagates(stub_structflo):
    stub_structflo.return_value.extract.side_effect = RuntimeError("ollama down")
    ex = StructfloNERExtractor(model_id="gemma3:27b", provider="ollama")
    with pytest.raises(RuntimeError):
        await ex.extract("some text")


async def test_registry_identifiers_survive_the_fast_type_filter():
    """Regex-matched identifiers must reach the caller as compound_name.

    structflo-ner 0.5.0 types CHEMBL and programme identifiers compound_name from
    the deterministic lane. The LLM lane types the same tokens accession_number
    roughly half the time, and the chat planner keeps only compound_name /
    target / gene_name as retrieval filters — so dropping compound_name from
    FAST_TARGET_TYPES leaves an identifier query with no filter at all.
    """
    # Unsupported provider → LLM lane off, so this exercises the fast lane alone.
    extractor = StructfloNERExtractor(model_id="unused", provider="anthropic")

    found = {
        (e.text, e.entity_type)
        for e in await extractor.extract("SACC-3060 and CHEMBL5077530 inhibit DprE1 (Rv3790).")
    }

    assert ("CHEMBL5077530", "compound_name") in found
    assert ("SACC-3060", "compound_name") in found
    assert ("Rv3790", "accession_number") in found


def test_langextract_openai_requests_say_stream_false() -> None:
    """TAMU AI (Open WebUI) streams unless told not to; langextract omits the field."""
    from langextract.providers.openai import OpenAILanguageModel

    from infrastructure.ner.structflo_ner_extractor import send_stream_false

    send_stream_false()
    send_stream_false()  # idempotent
    model = OpenAILanguageModel(model_id="protected.gpt-5.6-luna", api_key="not-a-key")
    params = model._build_chat_completions_params("hi", {})
    assert params["stream"] is False
    assert params["model"] == "protected.gpt-5.6-luna"


def _foundry_extractor(endpoint: str = "https://acct.openai.azure.com/") -> StructfloNERExtractor:
    return StructfloNERExtractor(
        model_id="my-deployment", provider="azure_foundry", model_url=endpoint, allow_cloud=True,
    )


def test_azure_foundry_runs_on_the_openai_provider_with_one_token_callback(
    stub_structflo, monkeypatch,
):
    """Foundry speaks the OpenAI v1 API; langextract has no provider of its own for it."""
    from infrastructure.llm import model_builder

    built = []

    def token_provider():
        built.append(1)
        return lambda: "entra-token"

    monkeypatch.setattr(model_builder, "_azure_foundry_token_provider", token_provider)
    ex = _foundry_extractor()
    assert built == []  # pods without the identity must still build the container

    ex._llm_extractor()
    first = _kwargs(stub_structflo)
    ex._llm_extractor()

    assert first["provider"] == "openai"
    assert first["model_id"] == "my-deployment"
    assert first["model_url"] == "https://acct.openai.azure.com/openai/v1/"
    assert first["api_key"]() == "entra-token"
    assert _kwargs(stub_structflo)["api_key"] is first["api_key"]
    assert built == [1]  # the credential caches tokens, so it is shared across pages


@pytest.mark.parametrize("endpoint", ["http://acct.openai.azure.com", "https://u:p@acct.example"])
def test_azure_foundry_never_sends_a_token_to_an_unsafe_endpoint(stub_structflo, endpoint):
    with pytest.raises(ValueError, match="HTTPS"):
        _foundry_extractor(endpoint)._llm_extractor()
    stub_structflo.assert_not_called()


def test_azure_foundry_without_endpoint_fails_closed(stub_structflo):
    ex = StructfloNERExtractor(model_id="m", provider="azure_foundry", allow_cloud=True)
    with pytest.raises(LLMNotConfiguredError):
        ex._llm_extractor()


async def test_azure_foundry_missing_identity_is_a_typed_auth_error(monkeypatch):
    for name in ("AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_FEDERATED_TOKEN_FILE"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(LLMAuthError):
        await _foundry_extractor().extract("CHEMBL991 shows activity.")


async def test_azure_foundry_returns_activities_over_the_wire(monkeypatch):
    """Real structflo + langextract + openai SDK against a local Foundry-shaped server."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from infrastructure.llm import model_builder

    seen = []
    content = json.dumps({"extractions": [
        {"compound_name": "CHEMBL991", "compound_name_attributes": {}},
        {
            "bioactivity": "8.9",
            "bioactivity_attributes": {
                "value": "8.9", "unit": "µM", "assay_type": "IC50", "compound_name": "CHEMBL991",
            },
        },
    ]})

    class Foundry(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append((self.path, self.headers["authorization"], body["model"]))
            reply = json.dumps({
                "id": "x", "object": "chat.completion", "created": 0, "model": "m",
                "choices": [{
                    "index": 0, "finish_reason": "stop",
                    "message": {"role": "assistant", "content": content},
                }],
            }).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *_args):
            pass

    monkeypatch.setattr(model_builder, "_azure_foundry_token_provider", lambda: lambda: "entra")
    monkeypatch.setattr(model_builder, "_validate_azure_foundry_endpoint", lambda _url: None)
    server = HTTPServer(("127.0.0.1", 0), Foundry)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        entities = await _foundry_extractor(f"http://127.0.0.1:{server.server_port}").extract(
            "CHEMBL991 IC50 8.9 µM",
        )
    finally:
        server.shutdown()
        server.server_close()

    assert seen[0] == ("/openai/v1/chat/completions", "Bearer entra", "my-deployment")
    activity = next(e for e in entities if e.entity_type == "bioactivity")
    assert activity.attributes["compound_name"] == "CHEMBL991"


@pytest.mark.parametrize("provider", ["openai", "gemini", "azure_foundry"])
def test_cloud_provider_is_refused_when_cloud_is_not_allowed(provider: str) -> None:
    """ALLOW_CLOUD_LLM=false: page text must not leave, whichever lane asks."""
    ex = StructfloNERExtractor(
        model_id="m", provider=provider, api_key="k", model_url="https://x.openai.azure.com/"
    )
    with pytest.raises(LLMNotConfiguredError, match="ALLOW_CLOUD_LLM"):
        ex._llm_extractor()
