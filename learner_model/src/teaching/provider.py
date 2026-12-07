"""Lazy, reusable asynchronous client for the local Ollama generate API."""

from __future__ import annotations

import json
import logging

import httpx

from src.teaching.config import OllamaSettings


logger = logging.getLogger(__name__)


class OllamaUnavailableError(Exception):
    """Ollama or the configured local model could not serve the request."""


class OllamaTimeoutError(Exception):
    """The local model exceeded its configured generation timeout."""


class InvalidOllamaResponseError(Exception):
    """Ollama returned an incomplete or malformed response."""

    def __init__(self, reason: str = "invalid structured response") -> None:
        super().__init__(reason)
        self.reason = reason


class OllamaProvider:
    """Hold configuration immediately, but create the HTTP client on first use."""

    def __init__(
        self,
        settings: OllamaSettings | None = None,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._owns_client = client is None

    @property
    def model_name(self) -> str:
        return (self._settings or OllamaSettings.from_environment()).model

    def _settings_for_request(self) -> OllamaSettings:
        if self._settings is None:
            self._settings = OllamaSettings.from_environment()
        return self._settings

    def _client_for_request(self, settings: OllamaSettings) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=settings.base_url,
                timeout=httpx.Timeout(settings.timeout),
            )
        return self._client

    async def generate(
        self,
        *,
        system: str,
        prompt: str,
        response_schema: dict[str, object] | None = None,
    ) -> str:
        settings = self._settings_for_request()
        client = self._client_for_request(settings)
        body = {
            "model": settings.model,
            "system": system,
            "prompt": prompt,
            "stream": False,
            "format": response_schema or "json",
            "think": False,
            "options": {
                "temperature": settings.temperature,
                "top_p": settings.top_p,
                "num_predict": settings.num_predict,
            },
        }
        try:
            response = await client.post("/api/generate", json=body)
            response.raise_for_status()
        except httpx.TimeoutException as error:
            raise OllamaTimeoutError from error
        except (httpx.HTTPError, OSError) as error:
            raise OllamaUnavailableError from error

        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError) as error:
            raise InvalidOllamaResponseError from error
        if (
            not isinstance(payload, dict)
            or payload.get("done") is not True
            or not isinstance(payload.get("response"), str)
            or not payload["response"].strip()
        ):
            raise InvalidOllamaResponseError
        if payload.get("done_reason") != "stop":
            logger.warning(
                "Local model generation ended abnormally (model=%s, done_reason=%s, generated_tokens=%s, characters=%d)",
                settings.model,
                payload.get("done_reason", "unknown"),
                payload.get("eval_count", "unknown"),
                len(payload["response"]),
            )
        if payload.get("done_reason") == "length":
            raise InvalidOllamaResponseError("local model reached its configured output token limit")
        return payload["response"]

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
