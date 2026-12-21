from __future__ import annotations

import pytest
from azure.core.exceptions import ClientAuthenticationError
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from infrastructure.llm import model_builder


@pytest.fixture
def capture(monkeypatch):
    seen: dict = {}

    def fake_init(**kwargs):
        seen.clear()
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(model_builder, "init_chat_model", fake_init)
    return seen


def test_ollama_passes_base_url_no_key(capture) -> None:
    model_builder.build_chat_model(
        provider="ollama", model_name="gemma4:27b", temperature=0.1,
        base_url="http://host:11434",
    )
    assert capture["model"] == "gemma4:27b"
    assert capture["model_provider"] == "ollama"
    assert capture["base_url"] == "http://host:11434"
    assert "api_key" not in capture


def test_openai_maps_to_provider_and_key(capture) -> None:
    model_builder.build_chat_model(
        provider="openai", model_name="gpt-5", temperature=0.2, api_key="sk",
        allow_cloud=True,
    )
    assert capture["model_provider"] == "openai"
    assert capture["api_key"] == "sk"


def test_openai_sets_stream_usage(capture) -> None:
    model_builder.build_chat_model(
        provider="openai", model_name="gpt-5", temperature=0.1, api_key="sk",
        allow_cloud=True,
    )
    assert capture["stream_usage"] is True


def test_gemini_uses_google_genai_and_google_api_key(capture) -> None:
    model_builder.build_chat_model(
        provider="gemini", model_name="gemini-2.5", temperature=0.2, api_key="g",
        allow_cloud=True,
    )
    assert capture["model_provider"] == "google_genai"
    assert capture["google_api_key"] == "g"


def test_azure_foundry_uses_workload_identity_and_no_api_key(monkeypatch) -> None:
    credential = object()
    token_provider = lambda: "mock-token"
    seen: dict = {}
    monkeypatch.setattr(model_builder, "WorkloadIdentityCredential", lambda: credential)

    def fake_bearer_provider(actual_credential, scope):
        seen["credential"] = actual_credential
        seen["scope"] = scope
        return token_provider

    monkeypatch.setattr(model_builder, "get_bearer_token_provider", fake_bearer_provider)
    monkeypatch.setattr(
        model_builder,
        "ChatOpenAI",
        lambda **kwargs: seen.update(kwargs) or object(),
    )

    model_builder.build_chat_model(
        provider="azure_foundry",
        model_name="test-deployment",
        temperature=0.1,
        base_url="https://foundry.example/",
        request_timeout_seconds=45,
        allow_cloud=True,
    )

    assert seen["credential"] is credential
    assert seen["scope"] == "https://cognitiveservices.azure.com/.default"
    assert seen["base_url"] == "https://foundry.example/openai/v1/"
    assert seen["model"] == "test-deployment"
    assert seen["api_key"]() == "mock-token"
    assert seen["timeout"] == 45
    assert seen["max_retries"] == 0
    assert "temperature" not in seen
    assert "api_version" not in seen


@pytest.mark.parametrize(
    ("endpoint", "expected"),
    [
        ("https://acct.openai.azure.com", "https://acct.openai.azure.com/openai/v1/"),
        ("https://acct.openai.azure.com/", "https://acct.openai.azure.com/openai/v1/"),
        ("https://acct.openai.azure.com/openai/v1", "https://acct.openai.azure.com/openai/v1/"),
        ("https://acct.openai.azure.com/openai/v1/", "https://acct.openai.azure.com/openai/v1/"),
    ],
)
def test_azure_foundry_v1_base_url(endpoint: str, expected: str) -> None:
    assert model_builder._azure_foundry_v1_base_url(endpoint) == expected


@pytest.mark.parametrize(
    ("reasoning", "expected"),
    [(None, "none"), ("off", "none"), ("low", "low"), ("high", "high")],
)
def test_azure_foundry_reasoning_effort_is_always_explicit(
    monkeypatch, reasoning, expected
) -> None:
    seen: dict = {}
    monkeypatch.setattr(model_builder, "WorkloadIdentityCredential", object)
    monkeypatch.setattr(model_builder, "get_bearer_token_provider", lambda *_: lambda: "t")
    monkeypatch.setattr(model_builder, "ChatOpenAI", lambda **kwargs: seen.update(kwargs))

    model_builder.build_chat_model(
        provider="azure_foundry",
        model_name="deployment",
        temperature=0.1,
        base_url="https://foundry.example/",
        reasoning=reasoning,
        allow_cloud=True,
    )

    assert seen["reasoning_effort"] == expected


def test_azure_foundry_constructs_with_installed_langchain_openai(monkeypatch) -> None:
    monkeypatch.setattr(model_builder, "WorkloadIdentityCredential", object)
    monkeypatch.setattr(
        model_builder,
        "get_bearer_token_provider",
        lambda *_: lambda: "mock-token",
    )

    model = model_builder.build_chat_model(
        provider="azure_foundry",
        model_name="test-deployment",
        temperature=0.1,
        base_url="https://foundry.example/",
        request_timeout_seconds=45,
        allow_cloud=True,
    )

    assert isinstance(model, model_builder.ChatOpenAI)
    assert str(model.root_client.base_url) == "https://foundry.example/openai/v1/"
    assert model.model_name == "test-deployment"
    assert model.request_timeout == 45
    assert model.max_retries == 0


def test_azure_foundry_wire_request_is_versionless_v1_with_bearer_and_tools(monkeypatch) -> None:
    import json

    import httpx

    monkeypatch.setattr(model_builder, "WorkloadIdentityCredential", object)
    monkeypatch.setattr(
        model_builder, "get_bearer_token_provider", lambda *_: lambda: "mock-token"
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "id": "c",
                "object": "chat.completion",
                "created": 0,
                "model": "test-deployment",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "ok"},
                    }
                ],
            },
        )

    real_chat_openai = model_builder.ChatOpenAI
    monkeypatch.setattr(
        model_builder,
        "ChatOpenAI",
        lambda **kw: real_chat_openai(
            **kw, http_client=httpx.Client(transport=httpx.MockTransport(handler))
        ),
    )
    model = model_builder.build_chat_model(
        provider="azure_foundry",
        model_name="test-deployment",
        temperature=0.1,
        base_url="https://acct.openai.azure.com/",
        allow_cloud=True,
    )

    def lookup(term: str) -> str:
        """Look something up."""
        return term

    model.bind_tools([lookup]).invoke("hi")

    request = seen[0]
    body = json.loads(request.content)
    assert str(request.url) == "https://acct.openai.azure.com/openai/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer mock-token"
    assert "api-key" not in request.headers
    assert body["model"] == "test-deployment"
    assert body["reasoning_effort"] == "none"
    assert "temperature" not in body
    assert body["tools"]


def test_azure_foundry_sanitizes_credential_initialization_failure(monkeypatch) -> None:
    from domain.exceptions import LLMAuthError

    def unavailable():
        raise ClientAuthenticationError(message="private identity detail")

    monkeypatch.setattr(model_builder, "WorkloadIdentityCredential", unavailable)

    with pytest.raises(LLMAuthError, match="could not be initialized") as error:
        model_builder.build_chat_model(
            provider="azure_foundry",
            model_name="deployment",
            temperature=0.1,
            base_url="https://foundry.example/",
            allow_cloud=True,
        )
    assert "private identity detail" not in str(error.value)


def test_azure_foundry_sanitizes_token_acquisition_failure(monkeypatch) -> None:
    from domain.exceptions import LLMAuthError

    def unavailable():
        raise ClientAuthenticationError(message="private identity detail")

    monkeypatch.setattr(model_builder, "WorkloadIdentityCredential", object)
    monkeypatch.setattr(model_builder, "get_bearer_token_provider", lambda *_: unavailable)
    monkeypatch.setattr(model_builder, "ChatOpenAI", lambda **kwargs: kwargs)

    model = model_builder.build_chat_model(
        provider="azure_foundry",
        model_name="deployment",
        temperature=0.1,
        base_url="https://foundry.example/",
        allow_cloud=True,
    )
    with pytest.raises(LLMAuthError, match="token acquisition failed") as error:
        model["api_key"]()
    assert "private identity detail" not in str(error.value)


def test_azure_foundry_requires_endpoint(capture) -> None:
    from domain.exceptions import LLMNotConfiguredError

    with pytest.raises(LLMNotConfiguredError, match="AZURE_FOUNDRY_ENDPOINT"):
        model_builder.build_chat_model(
            provider="azure_foundry",
            model_name="deployment",
            temperature=0.1,
            allow_cloud=True,
        )
    assert capture == {}


def test_azure_foundry_rejects_non_https_or_credential_endpoints(capture) -> None:
    for endpoint in (
        "http://foundry.example/",
        "https://user:password@foundry.example/",
        "https://foundry.example/?token=secret",
    ):
        with pytest.raises(ValueError, match="HTTPS URL"):
            model_builder.build_chat_model(
                provider="azure_foundry",
                model_name="deployment",
                temperature=0.1,
                base_url=endpoint,
                allow_cloud=True,
            )
    assert capture == {}


def test_azure_foundry_rejects_api_key_auth(capture) -> None:
    with pytest.raises(ValueError, match="Workload Identity"):
        model_builder.build_chat_model(
            provider="azure_foundry",
            model_name="deployment",
            temperature=0.1,
            api_key="must-not-be-used",
            base_url="https://foundry.example/",
            allow_cloud=True,
        )
    assert capture == {}


def test_anthropic_reasoning_enables_thinking_and_forces_temp(capture) -> None:
    model_builder.build_chat_model(
        provider="anthropic", model_name="claude-sonnet-4-6", temperature=0.1,
        api_key="k", reasoning="high", allow_cloud=True,
    )
    assert capture["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert capture["temperature"] == 1.0


def test_cloud_guard_refuses_when_disabled(capture) -> None:
    with pytest.raises(ValueError, match="disabled"):
        model_builder.build_chat_model(
            provider="anthropic", model_name="claude", temperature=0.1,
            api_key="k", allow_cloud=False,
        )


def test_ollama_allowed_when_cloud_disabled(capture) -> None:
    model_builder.build_chat_model(
        provider="ollama", model_name="gemma4:27b", temperature=0.1,
        allow_cloud=False,
    )
    assert capture["model_provider"] == "ollama"


def test_cloud_refused_by_default(capture) -> None:
    # allow_cloud defaults to False (fail-closed) — a forgotten flag must not
    # let a cloud provider through.
    with pytest.raises(ValueError, match="disabled"):
        model_builder.build_chat_model(
            provider="anthropic", model_name="claude", temperature=0.1, api_key="k",
        )


def test_cloud_requires_api_key(capture) -> None:
    from domain.exceptions import LLMNotConfiguredError

    with pytest.raises(LLMNotConfiguredError):
        model_builder.build_chat_model(
            provider="openai", model_name="gpt-5", temperature=0.1, allow_cloud=True,
        )
    assert capture == {}  # never reached init_chat_model


def test_openai_forwards_base_url(capture) -> None:
    model_builder.build_chat_model(
        provider="openai", model_name="gpt-5", temperature=0.1, api_key="sk",
        base_url="https://openrouter.ai/api/v1", allow_cloud=True,
    )
    assert capture["base_url"] == "https://openrouter.ai/api/v1"


def test_gemini_forwards_base_url(capture) -> None:
    model_builder.build_chat_model(
        provider="gemini", model_name="g", temperature=0.1, api_key="g",
        base_url="https://proxy.example/v1", allow_cloud=True,
    )
    assert capture["base_url"] == "https://proxy.example/v1"


def test_cloud_without_base_url_omits_it(capture) -> None:
    model_builder.build_chat_model(
        provider="openai", model_name="gpt-5", temperature=0.1, api_key="sk", allow_cloud=True,
    )
    assert "base_url" not in capture


def test_unknown_provider_raises(capture) -> None:
    with pytest.raises(ValueError, match="Unsupported"):
        model_builder.build_chat_model(
            provider="grok", model_name="x", temperature=0.1,
        )


@pytest.mark.parametrize("env_var", ["OPENAI_BASE_URL", "OPENAI_API_BASE"])
def test_endpoint_host_resolves_the_env_redirect_the_sdk_would_take(env_var, monkeypatch) -> None:
    """No base_url for openai means the SDK reads the process env, so the build log
    must name the host we actually reach -- not nothing.
    """
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    assert model_builder._endpoint_host("openai", None) is None

    monkeypatch.setenv(env_var, "https://openrouter.ai/api/v1")
    assert model_builder._endpoint_host("openai", None) == "openrouter.ai"
    # An explicit base_url wins, and the env never leaks into another provider.
    assert model_builder._endpoint_host("openai", "https://gw.internal/v1") == "gw.internal"
    assert model_builder._endpoint_host("anthropic", None) is None


def test_endpoint_host_logs_no_credentials(monkeypatch) -> None:
    """Host only -- a base URL can carry a key in userinfo or the query string."""
    monkeypatch.setenv("OPENAI_BASE_URL", "https://user:sk-secret@gw.example/v1?token=sk-abc")
    assert model_builder._endpoint_host("openai", None) == "gw.example"


class _FakeCredential:
    """Issues numbered tokens that expire ``ttl`` seconds after issue."""

    def __init__(self, ttl: int) -> None:
        self.ttl = ttl
        self.calls = 0

    def get_token(self, *scopes, **kwargs):
        import time

        from azure.core.credentials import AccessToken

        self.calls += 1
        return AccessToken(f"token-{self.calls}", int(time.time()) + self.ttl)


def _foundry_model(monkeypatch, handler, credential=None):
    import httpx

    monkeypatch.setattr(
        model_builder, "WorkloadIdentityCredential", lambda: credential or _FakeCredential(3600)
    )
    real_chat_openai = model_builder.ChatOpenAI
    monkeypatch.setattr(
        model_builder,
        "ChatOpenAI",
        lambda **kw: real_chat_openai(
            **kw,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ),
    )
    return model_builder.build_chat_model(
        provider="azure_foundry",
        model_name="test-deployment",
        temperature=0.1,
        base_url="https://acct.openai.azure.com/",
        allow_cloud=True,
    )


def _completion(content: str | None = None, tool_args: str | None = None):
    import httpx

    message: dict = {"role": "assistant", "content": content}
    if tool_args is not None:
        message["tool_calls"] = [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "Answer", "arguments": tool_args},
            }
        ]
    return httpx.Response(
        200,
        json={
            "id": "c",
            "object": "chat.completion",
            "created": 0,
            "model": "test-deployment",
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
        },
    )


@pytest.mark.parametrize(("ttl", "expected_tokens"), [(3600, ["token-1", "token-1"]), (60, ["token-1", "token-2"])])
def test_azure_foundry_token_is_cached_until_near_expiry_then_refreshed(
    monkeypatch, ttl, expected_tokens
) -> None:
    credential = _FakeCredential(ttl)
    seen: list[str] = []

    def handler(request):
        seen.append(request.headers["authorization"])
        return _completion("ok")

    model = _foundry_model(monkeypatch, handler, credential)
    model.invoke("one")
    model.invoke("two")

    assert seen == [f"Bearer {token}" for token in expected_tokens]


def test_azure_foundry_streams_with_bearer_token_and_usage(monkeypatch) -> None:
    import json

    import httpx

    seen: list[httpx.Request] = []

    def chunk(delta: dict, finish: str | None = None) -> str:
        data = {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "test-deployment",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        return f"data: {json.dumps(data)}\n\n"

    def handler(request):
        seen.append(request)
        usage = {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "test-deployment",
            "choices": [],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        }
        body = (
            chunk({"role": "assistant", "content": "he"})
            + chunk({"content": "llo"}, "stop")
            + f"data: {json.dumps(usage)}\n\ndata: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    model = _foundry_model(monkeypatch, handler)
    text = "".join(c.content for c in model.stream("hi"))

    body = json.loads(seen[0].content)
    assert text == "hello"
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert seen[0].headers["authorization"] == "Bearer token-1"


@pytest.mark.asyncio
async def test_azure_foundry_async_streaming(monkeypatch) -> None:
    import json

    import httpx

    def handler(request):
        data = {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "test-deployment",
            "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}],
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=f"data: {json.dumps(data)}\n\ndata: [DONE]\n\n",
        )

    model = _foundry_model(monkeypatch, handler)
    assert "".join([c.content async for c in model.astream("hi")]) == "ok"


def test_azure_foundry_structured_output_uses_function_calling(monkeypatch) -> None:
    import json

    from pydantic import BaseModel

    class Answer(BaseModel):
        value: int

    seen: list = []

    def handler(request):
        seen.append(json.loads(request.content))
        return _completion(tool_args='{"value": 7}')

    result = _foundry_model(monkeypatch, handler).with_structured_output(
        Answer, method="function_calling"
    ).invoke("seven")

    assert result == Answer(value=7)
    assert seen[0]["tools"][0]["function"]["name"] == "Answer"
    assert seen[0]["reasoning_effort"] == "none"


def test_azure_foundry_workload_identity_credential_reads_pod_environment(
    monkeypatch, tmp_path
) -> None:
    token_file = tmp_path / "token"
    token_file.write_text("projected-token")
    monkeypatch.setenv("AZURE_CLIENT_ID", "00000000-0000-0000-0000-000000000001")
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000002")
    monkeypatch.setenv("AZURE_FEDERATED_TOKEN_FILE", str(token_file))

    model = model_builder.build_chat_model(
        provider="azure_foundry",
        model_name="test-deployment",
        temperature=0.1,
        base_url="https://acct.openai.azure.com/",
        allow_cloud=True,
    )

    assert isinstance(model, model_builder.ChatOpenAI)
    assert callable(model.openai_api_key)


def test_tamu_gets_no_null_content_with_a_tool_call() -> None:
    llm = model_builder.build_chat_model(
        provider="openai",
        model_name="protected.gpt-5.6-luna",
        temperature=0.0,
        api_key="k",  # pragma: allowlist secret
        base_url=model_builder.TAMU_AI_BASE_URL,
        allow_cloud=True,
    )
    call = {"name": "search", "args": {}, "id": "1"}
    payload = llm._get_request_payload(
        [HumanMessage("q"), AIMessage(content="", tool_calls=[call]), ToolMessage("r", tool_call_id="1")]
    )
    assert [m["content"] for m in payload["messages"]] == ["q", "", "r"]
    assert payload["messages"][1]["tool_calls"][0]["function"]["name"] == "search"


def test_tamu_is_never_sent_a_temperature() -> None:
    """TAMU AI answers 400 to any temperature but 1 on its GPT models (seen 2026-12-21)."""
    llm = model_builder.build_chat_model(
        provider="openai",
        model_name="gpt-6-luna",
        temperature=0.1,
        api_key="k",  # pragma: allowlist secret
        base_url=model_builder.TAMU_AI_BASE_URL,
        allow_cloud=True,
    )
    assert "temperature" not in llm._get_request_payload([HumanMessage("q")])
    # A per-call override (``llm.bind(temperature=...)``) arrives here as a kwarg.
    assert "temperature" not in llm._get_request_payload([HumanMessage("q")], temperature=0.3)
