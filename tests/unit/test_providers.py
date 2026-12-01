"""Unit tests for NVIDIA NIM, Groq, and Gemini provider adapters."""

from __future__ import annotations

import json

import httpx
import pytest

from mini_ai_panel.domain.exceptions import (
    AuthenticationError,
    ProviderError,
    ProviderResponseError,
    ProviderTimeoutError,
    RateLimitError,
    SecretNotFoundError,
)
from mini_ai_panel.domain.models import MessageRole, PromptMessage, get_provider_preset
from mini_ai_panel.infrastructure.providers import create_provider


class _FakeSecretStore:
    def __init__(self, data: dict[str, str] | None = None) -> None:
        self.data = data or {}

    def get_secret(self, name: str) -> str:
        if name not in self.data:
            raise SecretNotFoundError(name)
        return self.data[name]

    def set_secret(self, name: str, value: str) -> None:
        self.data[name] = value


def _sample_messages() -> list[PromptMessage]:
    return [
        PromptMessage(role=MessageRole.SYSTEM, content="Be concise."),
        PromptMessage(role=MessageRole.USER, content="Hello"),
    ]


async def test_groq_and_nim_streaming_and_completion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert request.headers["Authorization"] == "Bearer k-123"
        if body.get("stream"):
            sse = (
                'data: {"choices":[{"delta":{"content":"Hi "}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"there"}}]}\n\n'
                'data: {"choices":[]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"Content-Type": "text/event-stream"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Summary OK"}}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    store = _FakeSecretStore({"groq": "k-123", "nvidia-nim": "k-123"})
    try:
        groq = create_provider("groq", store, client=client)
        nim = create_provider("nvidia-nim", store, client=client)

        chunks = [c async for c in groq.stream_chat(_sample_messages())]
        assert "".join(chunks) == "Hi there"
        assert await nim.complete_chat(_sample_messages()) == "Summary OK"
    finally:
        await client.aclose()


async def test_gemini_streaming_and_completion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "g-key"
        if "streamGenerateContent" in str(request.url):
            sse = (
                'data: {"candidates":[{"content":{"parts":[{"text":"Gem "}]}}]}\n\n'
                'data: {"candidates":[{"content":{"parts":[{"text":"OK"}]}}]}\n\n'
            )
            return httpx.Response(200, text=sse)
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": "Complete OK"}]}}]}
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    store = _FakeSecretStore({"gemini": "g-key"})
    try:
        gemini = create_provider("gemini", store, client=client)
        assert gemini.capabilities().image_input is True
        chunks = [c async for c in gemini.stream_chat(_sample_messages())]
        assert "".join(chunks) == "Gem OK"
        assert await gemini.complete_chat(_sample_messages()) == "Complete OK"
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    ("status_code", "expected_exc"),
    [
        (401, AuthenticationError),
        (429, RateLimitError),
        (500, ProviderError),
    ],
)
async def test_provider_http_error_mapping(status_code: int, expected_exc: type[Exception]) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": "secret-should-not-leak"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    store = _FakeSecretStore({"groq": "k-123"})
    try:
        provider = create_provider("groq", store, client=client)
        with pytest.raises(expected_exc):
            async for _ in provider.stream_chat(_sample_messages()):
                pass
    finally:
        await client.aclose()


async def test_provider_timeout_network_and_malformed_json() -> None:
    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    def malformed_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="data: {bad json\n\n")

    t_client = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler))
    m_client = httpx.AsyncClient(transport=httpx.MockTransport(malformed_handler))
    store = _FakeSecretStore({"groq": "k-123"})
    try:
        p_timeout = create_provider("groq", store, client=t_client)
        with pytest.raises(ProviderTimeoutError):
            async for _ in p_timeout.stream_chat(_sample_messages()):
                pass

        p_bad = create_provider("groq", store, client=m_client)
        with pytest.raises(ProviderResponseError):
            async for _ in p_bad.stream_chat(_sample_messages()):
                pass
    finally:
        await t_client.aclose()
        await m_client.aclose()


def test_missing_secret_raises_auth_error() -> None:
    provider = create_provider("nvidia-nim", _FakeSecretStore())
    assert provider.model == "google/gemma-3-4b-it"
    with pytest.raises(AuthenticationError):
        provider.validate_config()


def test_provider_presets_include_efficient_free_models() -> None:
    groq_preset = get_provider_preset("groq")
    nim_preset = get_provider_preset("nim")
    gemini_preset = get_provider_preset("gemini")
    assert groq_preset is not None and "llama-3.1-8b-instant" in groq_preset.models
    assert nim_preset is not None and "google/gemma-3-4b-it" in nim_preset.models
    assert gemini_preset is not None and "gemini-2.5-flash-lite" in gemini_preset.models
    assert get_provider_preset("unknown") is None


async def test_provider_retries_network_errors_and_validation() -> None:
    attempts = 0

    def retry_handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, json={"error": "busy"})
        if "streamGenerateContent" in str(request.url):
            return httpx.Response(
                200, text='data: {"candidates":[{"content":{"parts":[{"text":"OK"}]}}]}\n\n'
            )
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"Recovered"}}]}\n\ndata: [DONE]\n\n'
        )

    def net_err_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    def bad_chunk_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text='data: {"choices":"bad"}\n\n')

    store = _FakeSecretStore({"groq": "k-1", "gemini": "g-1", "empty": "   "})
    r_client = httpx.AsyncClient(transport=httpx.MockTransport(retry_handler))
    n_client = httpx.AsyncClient(transport=httpx.MockTransport(net_err_handler))
    b_client = httpx.AsyncClient(transport=httpx.MockTransport(bad_chunk_handler))
    try:
        groq = create_provider("groq", store, client=r_client)
        assert groq.name == "groq"
        assert groq.model == "llama-3.1-8b-instant"
        assert groq.capabilities().streaming is True
        assert "".join([c async for c in groq.stream_chat(_sample_messages())]) == "Recovered"

        attempts = 0
        gem = create_provider("gemini", store, client=r_client)
        assert "".join([c async for c in gem.stream_chat(_sample_messages())]) == "OK"

        with pytest.raises(ProviderError):
            await create_provider("groq", store, client=n_client).complete_chat(_sample_messages())
        with pytest.raises(ProviderError):
            async for _ in create_provider("groq", store, client=n_client).stream_chat(
                _sample_messages()
            ):
                pass
        with pytest.raises(ProviderError):
            async for _ in create_provider("gemini", store, client=n_client).stream_chat(
                _sample_messages()
            ):
                pass
        with pytest.raises(ProviderError):
            await create_provider("gemini", store, client=n_client).complete_chat(
                _sample_messages()
            )
        with pytest.raises(ProviderResponseError):
            async for _ in create_provider("groq", store, client=b_client).stream_chat(
                _sample_messages()
            ):
                pass
        with pytest.raises(ProviderResponseError):
            await create_provider("groq", store, client=b_client).complete_chat(_sample_messages())
        with pytest.raises(ProviderResponseError):
            await create_provider("gemini", store, client=b_client).complete_chat(
                _sample_messages()
            )

        with pytest.raises(ProviderError):
            create_provider("unsupported", store)

        from mini_ai_panel.infrastructure.providers.adapters import OpenAICompatibleProvider

        with pytest.raises(ProviderError):
            OpenAICompatibleProvider(
                "groq", " ", "https://api.groq.com/openai/v1", store
            ).validate_config()
        with pytest.raises(ProviderError):
            OpenAICompatibleProvider("groq", "m", "http://insecure.local", store).validate_config()
        with pytest.raises(AuthenticationError):
            OpenAICompatibleProvider(
                "empty", "m", "https://api.groq.com/openai/v1", store
            ).validate_config()

        ollama_preset = get_provider_preset("ollama")
        assert ollama_preset is not None and ollama_preset.requires_api_key is False

        def ollama_handler(request: httpx.Request) -> httpx.Response:
            assert "Authorization" not in request.headers
            return httpx.Response(
                200,
                text='data: {"choices":[{"delta":{"content":"Local OK"}}]}\n\ndata: [DONE]\n\n',
            )

        o_client = httpx.AsyncClient(transport=httpx.MockTransport(ollama_handler))
        try:
            ollama = create_provider("ollama", _FakeSecretStore(), client=o_client)
            assert ollama.name == "ollama"
            assert ollama.model == "qwen2.5:1.5b"
            ollama.validate_config()
            assert "".join([c async for c in ollama.stream_chat(_sample_messages())]) == "Local OK"
        finally:
            await o_client.aclose()

        with pytest.raises(ProviderError):
            OpenAICompatibleProvider(
                "ollama",
                "qwen2.5:1.5b",
                "http://example.com/v1",
                _FakeSecretStore(),
                requires_api_key=False,
            ).validate_config()
    finally:
        await r_client.aclose()
        await n_client.aclose()
        await b_client.aclose()
