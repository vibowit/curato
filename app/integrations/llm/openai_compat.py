import json
import logging
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.core.errors import (
    AuthRequiredException,
    RateLimitedException,
    UpstreamErrorException,
)
from app.integrations.llm.utils import normalize_openai_base_url, parse_structured_json

logger = logging.getLogger("movie_recommend.integrations.llm.openai_compat")

LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal", "ollama"}


class OpenAICompatLLMClient:
    """Async client for OpenAI-compatible APIs (Ollama, LM Studio, vLLM, OpenAI, OpenRouter)."""

    DEFAULT_BASE_URL: str = "http://localhost:11434/v1"
    DEFAULT_MODEL: str = "llama3.1:8b"
    DEFAULT_TIMEOUT: float = 60.0

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT,
        client: Optional[httpx.AsyncClient] = None,
    ):
        raw_base = base_url or settings.LLM_BASE_URL or self.DEFAULT_BASE_URL
        self._base_url = normalize_openai_base_url(raw_base)
        raw_key = (
            api_key
            if api_key is not None
            else (settings.LLM_API_KEY.get_secret_value() if settings.LLM_API_KEY else None)
        )
        self._api_key = raw_key.strip() if raw_key and raw_key.strip() else None
        self._model = (model or settings.LLM_MODEL or self.DEFAULT_MODEL).strip()
        self.timeout = timeout
        self._external_client = client

    @property
    def provider_name(self) -> str:
        return "openai_compat"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def base_url(self) -> str:
        return self._base_url

    def _is_local_url(self) -> bool:
        hostname = (urlsplit(self._base_url).hostname or "").lower()
        return hostname in LOCAL_HOSTS

    def _validate_auth(self) -> None:
        if not self._is_local_url() and not self._api_key:
            raise AuthRequiredException(
                message="LLM API key is required for remote OpenAI-compatible endpoints.",
                details={"provider": self.provider_name, "base_url": self._base_url},
            )

    def _build_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        return httpx.AsyncClient(timeout=self.timeout)

    def _raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code in (401, 403):
            raise AuthRequiredException(
                message=(
                    "Authentication failed for OpenAI-compatible API "
                    f"(HTTP {response.status_code})."
                ),
                details={"provider": self.provider_name, "status_code": response.status_code},
            )
        if response.status_code == 429:
            raise RateLimitedException(
                message="Rate limit exceeded for OpenAI-compatible API.",
                details={"provider": self.provider_name, "status_code": 429},
            )
        if response.status_code >= 400:
            logger.error(
                "OpenAI-compatible API returned HTTP %d: %s",
                response.status_code,
                response.text[:200],
            )
            raise UpstreamErrorException(
                message=f"OpenAI-compatible API returned error: HTTP {response.status_code}",
                details={"provider": self.provider_name, "status_code": response.status_code},
            )

    async def generate_structured(
        self, prompt: str, system_instruction: Optional[str] = None
    ) -> Dict[str, Any]:
        """Calls POST {base_url}/chat/completions and parses the response as a JSON dict."""
        self._validate_auth()

        messages: List[Dict[str, str]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})

        url = f"{self._base_url}/chat/completions"
        headers = self._build_headers()
        payload: Dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }

        client = self._get_client()
        try:
            response = await self._post_chat(client, url, headers, payload)
            if response.status_code == 400:
                logger.info(
                    "Model %s rejected response_format (HTTP 400), retrying without it",
                    self._model,
                )
                fallback_payload = {k: v for k, v in payload.items() if k != "response_format"}
                response = await self._post_chat(client, url, headers, fallback_payload)

            if response.status_code != 200:
                self._raise_for_status(response)

            return self._parse_chat_response(response.json())
        finally:
            if self._external_client is None:
                await client.aclose()

    async def _post_chat(
        self,
        client: httpx.AsyncClient,
        url: str,
        headers: Dict[str, str],
        payload: Dict[str, Any],
    ) -> httpx.Response:
        try:
            return await client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise UpstreamErrorException(
                message=f"OpenAI-compatible API timed out after {self.timeout}s",
                details={"provider": self.provider_name, "error": str(exc)},
            ) from exc
        except httpx.RequestError as exc:
            raise UpstreamErrorException(
                message=f"Network error calling OpenAI-compatible API: {exc}",
                details={"provider": self.provider_name, "error": str(exc)},
            ) from exc

    def _parse_chat_response(self, data: Dict[str, Any]) -> Dict[str, Any]:
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise UpstreamErrorException(
                message="OpenAI-compatible API returned no choices in response",
                details={"provider": self.provider_name},
            )

        message = choices[0].get("message") or {}
        raw_text = message.get("content")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise UpstreamErrorException(
                message="OpenAI-compatible API returned empty message content",
                details={"provider": self.provider_name},
            )

        try:
            return parse_structured_json(raw_text)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.error(
                "Failed to parse OpenAI-compatible output as JSON: %s (raw text: %s)",
                exc,
                raw_text[:200],
            )
            raise UpstreamErrorException(
                message="LLM returned response that could not be parsed as JSON object",
                details={"provider": self.provider_name, "error": str(exc), "parse_error": True},
            ) from exc

    async def list_models(self) -> List[str]:
        """Queries GET {base_url}/models and returns a sorted list of model IDs."""
        self._validate_auth()
        url = f"{self._base_url}/models"
        headers = self._build_headers()

        client = self._get_client()
        try:
            try:
                response = await client.get(url, headers=headers)
            except httpx.TimeoutException as exc:
                raise UpstreamErrorException(
                    message=f"Timed out fetching models from {self._base_url}",
                    details={"provider": self.provider_name, "error": str(exc)},
                ) from exc
            except httpx.RequestError as exc:
                raise UpstreamErrorException(
                    message=f"Network error fetching models from {self._base_url}: {exc}",
                    details={"provider": self.provider_name, "error": str(exc)},
                ) from exc

            if response.status_code != 200:
                self._raise_for_status(response)

            data = response.json()
            raw_models = data.get("data", [])
            models = {
                item["id"].strip()
                for item in raw_models
                if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()
            }
            return sorted(models)
        finally:
            if self._external_client is None:
                await client.aclose()

    async def test_connection(self) -> Dict[str, Any]:
        """Performs a lightweight JSON ping to verify model connectivity and structured output."""
        started = time.monotonic()
        await self.generate_structured(
            prompt='Return a JSON object: {"status": "ok"}',
            system_instruction="Respond only with valid JSON.",
        )
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": True,
            "provider": self.provider_name,
            "model": self.model_name,
            "latency_ms": latency_ms,
            "message": "Connection successful",
        }
