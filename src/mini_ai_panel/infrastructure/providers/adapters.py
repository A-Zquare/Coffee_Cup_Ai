"""HTTP provider adapters with streaming, cancellation, retries, and normalized errors."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from mini_ai_panel.application.ports import (
    AIProviderProtocol,
    ProviderCapabilities,
    SecretStoreProtocol,
)
from mini_ai_panel.domain.exceptions import (
    AuthenticationError,
    ProviderError,
    ProviderResponseError,
    ProviderTimeoutError,
    RateLimitError,
    SecretNotFoundError,
)
from mini_ai_panel.domain.models import PromptMessage, get_provider_preset

DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)


def _raise_for_status(status_code: int, provider_name: str) -> None:
    """Map HTTP status codes to normalized domain exceptions without leaking secrets."""
    if status_code in (401, 403):
        raise AuthenticationError(
            f"Authentication failed for provider '{provider_name}' (HTTP {status_code})."
        )
    if status_code == 429:
        raise RateLimitError(f"Rate limit exceeded for provider '{provider_name}'.")
    if status_code >= 400:
        raise ProviderError(f"Provider '{provider_name}' returned HTTP {status_code}.")


class BaseHttpProvider:
    """Shared HTTPX lifecycle, TLS verification, and error normalization."""

    def __init__(
        self,
        name: str,
        model: str,
        base_url: str,
        secret_store: SecretStoreProtocol,
        client: httpx.AsyncClient | None = None,
        max_retries: int = 1,
        requires_api_key: bool = True,
    ) -> None:
        self._name = name
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._secret_store = secret_store
        self._external_client = client
        self._max_retries = max_retries
        self._requires_api_key = requires_api_key

    @property
    def name(self) -> str:
        """Provider identifier."""
        return self._name

    @property
    def model(self) -> str:
        """Configured model identifier."""
        return self._model

    @staticmethod
    def _is_loopback_http(url: str) -> bool:
        return url.startswith("http://127.0.0.1") or url.startswith("http://localhost")

    def validate_config(self) -> None:
        """Validate provider configuration and credential availability."""
        if not self._model.strip():
            raise ProviderError(f"Model must be configured for provider '{self._name}'.")
        if not self._base_url.startswith("https://") and not (
            not self._requires_api_key and self._is_loopback_http(self._base_url)
        ):
            raise ProviderError(f"Provider '{self._name}' base URL must use HTTPS.")
        if not self._requires_api_key:
            return
        try:
            key = self._secret_store.get_secret(self._name)
        except SecretNotFoundError as exc:
            raise AuthenticationError(
                f"Missing API key for provider '{self._name}' in secret store."
            ) from exc
        if not key.strip():
            raise AuthenticationError(f"Empty API key for provider '{self._name}'.")

    def _build_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._external_client is not None:
            return self._external_client, False
        return httpx.AsyncClient(verify=True, timeout=DEFAULT_TIMEOUT), True

    def _get_api_key(self) -> str:
        self.validate_config()
        if not self._requires_api_key:
            return ""
        return self._secret_store.get_secret(self._name)


class OpenAICompatibleProvider(BaseHttpProvider):
    """Adapter for OpenAI-compatible SSE endpoints (NVIDIA NIM, Groq, Ollama)."""

    def __init__(
        self,
        name: str,
        model: str,
        base_url: str,
        secret_store: SecretStoreProtocol,
        capabilities: ProviderCapabilities | None = None,
        client: httpx.AsyncClient | None = None,
        max_retries: int = 1,
        requires_api_key: bool = True,
    ) -> None:
        super().__init__(
            name,
            model,
            base_url,
            secret_store,
            client=client,
            max_retries=max_retries,
            requires_api_key=requires_api_key,
        )
        self._caps = capabilities or ProviderCapabilities(
            streaming=True,
            function_calling=True,
            structured_output=True,
            context_length=32768,
        )

    def capabilities(self) -> ProviderCapabilities:
        """Return model/provider capability metadata."""
        return self._caps

    async def stream_chat(self, messages: list[PromptMessage]) -> AsyncIterator[str]:
        """Stream chat tokens over SSE with timeout, retry, and cancellation handling."""
        api_key = self._get_api_key()
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": self._model,
            "messages": [{"role": m.role.value, "content": m.content} for m in messages],
            "stream": True,
        }

        client, owns_client = self._build_client()
        try:
            attempt = 0
            while True:
                try:
                    async with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if resp.status_code in (429, 502, 503) and attempt < self._max_retries:
                            attempt += 1
                            await asyncio.sleep(0.2 * attempt)
                            continue
                        _raise_for_status(resp.status_code, self._name)
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                return
                            token = self._extract_delta(data_str)
                            if token:
                                yield token
                        return
                except httpx.TimeoutException as exc:
                    raise ProviderTimeoutError(f"Request to '{self._name}' timed out.") from exc
                except httpx.HTTPError as exc:
                    raise ProviderError(
                        f"Network error communicating with '{self._name}': {type(exc).__name__}"
                    ) from exc
        finally:
            if owns_client:
                await client.aclose()

    async def complete_chat(self, messages: list[PromptMessage]) -> str:
        """Execute a non-streaming chat completion call."""
        api_key = self._get_api_key()
        url = f"{self._base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": self._model,
            "messages": [{"role": m.role.value, "content": m.content} for m in messages],
            "stream": False,
        }
        client, owns_client = self._build_client()
        try:
            try:
                resp = await client.post(url, headers=headers, json=payload)
            except httpx.TimeoutException as exc:
                raise ProviderTimeoutError(f"Request to '{self._name}' timed out.") from exc
            except httpx.HTTPError as exc:
                raise ProviderError(
                    f"Network error communicating with '{self._name}': {type(exc).__name__}"
                ) from exc

            _raise_for_status(resp.status_code, self._name)
            try:
                data: dict[str, Any] = resp.json()
                return str(data["choices"][0]["message"]["content"])
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise ProviderResponseError(f"Malformed response from '{self._name}'.") from exc
        finally:
            if owns_client:
                await client.aclose()

    def _extract_delta(self, data_str: str) -> str:
        try:
            parsed = json.loads(data_str)
            choices = parsed.get("choices")
            if not isinstance(choices, list):
                raise KeyError("choices")
            if not choices:
                return ""
            delta = choices[0].get("delta", {})
            content = delta.get("content", "")
            return str(content) if content is not None else ""
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProviderResponseError(f"Malformed stream chunk from '{self._name}'.") from exc


class NvidiaNimProvider(OpenAICompatibleProvider):
    """NVIDIA NIM provider adapter."""

    def __init__(
        self,
        secret_store: SecretStoreProtocol,
        model: str = "google/gemma-3-4b-it",
        base_url: str = "https://integrate.api.nvidia.com/v1",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            name="nvidia-nim",
            model=model,
            base_url=base_url,
            secret_store=secret_store,
            capabilities=ProviderCapabilities(
                streaming=True,
                function_calling=True,
                structured_output=True,
                context_length=32768,
            ),
            client=client,
        )


class GroqProvider(OpenAICompatibleProvider):
    """Groq provider adapter."""

    def __init__(
        self,
        secret_store: SecretStoreProtocol,
        model: str = "llama-3.1-8b-instant",
        base_url: str = "https://api.groq.com/openai/v1",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            name="groq",
            model=model,
            base_url=base_url,
            secret_store=secret_store,
            capabilities=ProviderCapabilities(
                streaming=True,
                function_calling=True,
                structured_output=True,
                context_length=32768,
            ),
            client=client,
        )


class GeminiProvider(BaseHttpProvider):
    """Google Gemini Generative Language API adapter."""

    def __init__(
        self,
        secret_store: SecretStoreProtocol,
        model: str = "gemini-2.5-flash",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        client: httpx.AsyncClient | None = None,
        max_retries: int = 1,
    ) -> None:
        super().__init__(
            name="gemini",
            model=model,
            base_url=base_url,
            secret_store=secret_store,
            client=client,
            max_retries=max_retries,
        )

    def capabilities(self) -> ProviderCapabilities:
        """Return Gemini capability profile."""
        return ProviderCapabilities(
            streaming=True,
            function_calling=True,
            structured_output=True,
            image_input=True,
            reasoning_controls=True,
            context_length=131072,
        )

    async def stream_chat(self, messages: list[PromptMessage]) -> AsyncIterator[str]:
        """Stream response text from Gemini SSE endpoint."""
        api_key = self._get_api_key()
        url = f"{self._base_url}/models/{self._model}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
        payload = self._build_payload(messages)

        client, owns_client = self._build_client()
        try:
            attempt = 0
            while True:
                try:
                    async with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if resp.status_code in (429, 502, 503) and attempt < self._max_retries:
                            attempt += 1
                            await asyncio.sleep(0.2 * attempt)
                            continue
                        _raise_for_status(resp.status_code, self._name)
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if not data_str:
                                continue
                            chunk = self._extract_text(data_str)
                            if chunk:
                                yield chunk
                        return
                except httpx.TimeoutException as exc:
                    raise ProviderTimeoutError(f"Request to '{self._name}' timed out.") from exc
                except httpx.HTTPError as exc:
                    raise ProviderError(
                        f"Network error communicating with '{self._name}': {type(exc).__name__}"
                    ) from exc
        finally:
            if owns_client:
                await client.aclose()

    async def complete_chat(self, messages: list[PromptMessage]) -> str:
        """Execute non-streaming Gemini generateContent call."""
        api_key = self._get_api_key()
        url = f"{self._base_url}/models/{self._model}:generateContent"
        headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
        payload = self._build_payload(messages)

        client, owns_client = self._build_client()
        try:
            try:
                resp = await client.post(url, headers=headers, json=payload)
            except httpx.TimeoutException as exc:
                raise ProviderTimeoutError(f"Request to '{self._name}' timed out.") from exc
            except httpx.HTTPError as exc:
                raise ProviderError(
                    f"Network error communicating with '{self._name}': {type(exc).__name__}"
                ) from exc

            _raise_for_status(resp.status_code, self._name)
            return self._extract_text(resp.text)
        finally:
            if owns_client:
                await client.aclose()

    @staticmethod
    def _build_payload(messages: list[PromptMessage]) -> dict[str, Any]:
        system_parts: list[dict[str, str]] = []
        contents: list[dict[str, Any]] = []
        for msg in messages:
            if msg.role.value == "system":
                system_parts.append({"text": msg.content})
            else:
                role = "model" if msg.role.value == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": msg.content}]})
        payload: dict[str, Any] = {"contents": contents}
        if system_parts:
            payload["systemInstruction"] = {"parts": system_parts}
        return payload

    def _extract_text(self, json_text: str) -> str:
        try:
            parsed = json.loads(json_text)
            candidates = parsed["candidates"]
            parts = candidates[0]["content"]["parts"]
            return "".join(str(part.get("text", "")) for part in parts)
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderResponseError(f"Malformed response from '{self._name}'.") from exc


class OllamaProvider(OpenAICompatibleProvider):
    """Local Ollama OpenAI-compatible provider adapter (no API key required)."""

    def __init__(
        self,
        secret_store: SecretStoreProtocol,
        model: str = "qwen2.5:1.5b",
        base_url: str = "http://127.0.0.1:11434/v1",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            name="ollama",
            model=model,
            base_url=base_url,
            secret_store=secret_store,
            capabilities=ProviderCapabilities(
                streaming=True,
                function_calling=True,
                structured_output=True,
                context_length=32768,
            ),
            client=client,
            requires_api_key=False,
        )


def create_provider(
    provider_name: str,
    secret_store: SecretStoreProtocol,
    model: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> AIProviderProtocol:
    """Instantiate a configured AI provider adapter by name."""
    preset = get_provider_preset(provider_name)
    if preset is None:
        raise ProviderError(f"Unsupported AI provider: {provider_name}")
    resolved_model = (model or "").strip() or preset.default_model
    provider_map: dict[
        str, type[OllamaProvider | NvidiaNimProvider | GroqProvider | GeminiProvider]
    ] = {
        "ollama": OllamaProvider,
        "nvidia-nim": NvidiaNimProvider,
        "groq": GroqProvider,
        "gemini": GeminiProvider,
    }
    cls = provider_map[preset.name]
    return cls(secret_store=secret_store, model=resolved_model, client=client)
