import json

import httpx
import pytest
from sqlalchemy.orm import Session

from app.core.errors import (
    AuthRequiredException,
    RateLimitedException,
    UpstreamErrorException,
)
from app.integrations.llm.factory import create_llm_provider, get_llm_batch_size
from app.integrations.llm.gemini import GeminiLLMClient
from app.integrations.llm.openai_compat import OpenAICompatLLMClient
from app.integrations.llm.utils import normalize_openai_base_url, parse_structured_json
from app.models.settings import AppSetting


def test_normalize_openai_base_url():
    assert normalize_openai_base_url("http://localhost:11434") == "http://localhost:11434/v1"
    assert normalize_openai_base_url("http://localhost:11434/") == "http://localhost:11434/v1"
    assert (
        normalize_openai_base_url("https://openrouter.ai/api/v1/")
        == "https://openrouter.ai/api/v1"
    )
    assert normalize_openai_base_url("http://127.0.0.1:1234/v1") == "http://127.0.0.1:1234/v1"


def test_parse_structured_json_variants():
    fenced = '```json\n{"status": "ok", "score": 0.9}\n```'
    assert parse_structured_json(fenced) == {"status": "ok", "score": 0.9}

    with_prose = 'Here is the JSON you requested:\n{"status": "ok"}\nHope this helps!'
    assert parse_structured_json(with_prose) == {"status": "ok"}

    arr = '[{"index": 0, "match_score": 88}]'
    assert parse_structured_json(arr) == {"evaluations": [{"index": 0, "match_score": 88}]}


@pytest.mark.asyncio
async def test_openai_compat_local_ollama_without_api_key():
    def mock_handler(request: httpx.Request):
        assert str(request.url) == "http://localhost:11434/v1/chat/completions"
        assert "authorization" not in {k.lower() for k in request.headers.keys()}
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "llama3.1:8b"
        assert body["response_format"] == {"type": "json_object"}
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"summary": "Great taste"}'}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))
    llm = OpenAICompatLLMClient(
        base_url="http://localhost:11434",
        api_key=None,
        model="llama3.1:8b",
        client=client,
    )
    result = await llm.generate_structured("Analyze", system_instruction="Be concise")
    assert result == {"summary": "Great taste"}
    assert llm.provider_name == "openai_compat"
    assert llm.model_name == "llama3.1:8b"


@pytest.mark.asyncio
async def test_openai_compat_remote_requires_api_key():
    llm = OpenAICompatLLMClient(
        base_url="https://api.openai.com/v1",
        api_key=None,
        model="gpt-4o-mini",
    )
    llm._api_key = None
    with pytest.raises(AuthRequiredException):
        await llm.generate_structured("Analyze")


@pytest.mark.asyncio
async def test_openai_compat_response_format_400_fallback():
    calls = []

    def mock_handler(request: httpx.Request):
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if len(calls) == 1:
            assert "response_format" in body
            return httpx.Response(400, json={"error": "response_format not supported"})
        assert "response_format" not in body
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '```json\n{"ok": true}\n```'}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))
    llm = OpenAICompatLLMClient(
        base_url="http://localhost:11434/v1",
        model="qwen2.5:7b",
        client=client,
    )
    res = await llm.generate_structured("Ping")
    assert res == {"ok": True}
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status_code,exc_type",
    [
        (401, AuthRequiredException),
        (403, AuthRequiredException),
        (429, RateLimitedException),
        (500, UpstreamErrorException),
    ],
)
async def test_openai_compat_http_error_mapping(status_code: int, exc_type: type):
    def mock_handler(request: httpx.Request):
        return httpx.Response(status_code, json={"error": "upstream failure"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))
    llm = OpenAICompatLLMClient(
        base_url="https://openrouter.ai/api/v1",
        api_key="sk-test-1234",
        model="openai/gpt-4o-mini",
        client=client,
    )
    with pytest.raises(exc_type):
        await llm.generate_structured("Test")


@pytest.mark.asyncio
async def test_openai_compat_timeout_and_invalid_json():
    def timeout_handler(request: httpx.Request):
        raise httpx.ReadTimeout("Timed out", request=request)

    timeout_client = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler))
    llm_timeout = OpenAICompatLLMClient(
        base_url="http://localhost:11434/v1",
        model="llama3.1:8b",
        client=timeout_client,
    )
    with pytest.raises(UpstreamErrorException):
        await llm_timeout.generate_structured("Test")

    def bad_json_handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Not valid JSON at all"}}]},
        )

    bad_client = httpx.AsyncClient(transport=httpx.MockTransport(bad_json_handler))
    llm_bad = OpenAICompatLLMClient(
        base_url="http://localhost:11434/v1",
        model="llama3.1:8b",
        client=bad_client,
    )
    with pytest.raises(UpstreamErrorException) as exc_info:
        await llm_bad.generate_structured("Test")
    assert exc_info.value.details.get("parse_error") is True


@pytest.mark.asyncio
async def test_openai_compat_list_models_and_test_connection():
    def mock_handler(request: httpx.Request):
        if request.method == "GET" and str(request.url).endswith("/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "qwen2.5:14b"}, {"id": "llama3.1:8b"}]},
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"status": "ok"}'}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))
    llm = OpenAICompatLLMClient(
        base_url="http://localhost:11434/v1",
        model="llama3.1:8b",
        client=client,
    )
    models = await llm.list_models()
    assert models == ["llama3.1:8b", "qwen2.5:14b"]

    ping = await llm.test_connection()
    assert ping["ok"] is True
    assert ping["provider"] == "openai_compat"
    assert ping["model"] == "llama3.1:8b"
    assert ping["latency_ms"] >= 0


def test_factory_and_batch_size_with_db_override(db_session: Session, monkeypatch):
    monkeypatch.setattr("app.core.config.settings.LLM_PROVIDER", "gemini")
    monkeypatch.setattr("app.core.config.settings.LLM_TIMEOUT_SECONDS", None)

    default_provider = create_llm_provider(db=db_session)
    assert isinstance(default_provider, GeminiLLMClient)
    assert default_provider.timeout == 15.0
    assert get_llm_batch_size(default_provider) == 12

    db_session.add(
        AppSetting(
            key="llm_config",
            value_json=json.dumps(
                {
                    "provider": "openai_compat",
                    "base_url": "http://localhost:11434",
                    "model": "llama3.1:8b",
                    "api_key": None,
                    "timeout_seconds": None,
                }
            ),
        )
    )
    db_session.commit()

    override_provider = create_llm_provider(db=db_session)
    db_session.close()  # Ensure provider holds plain values with no live ORM reference

    assert isinstance(override_provider, OpenAICompatLLMClient)
    assert override_provider.base_url == "http://localhost:11434/v1"
    assert override_provider.model_name == "llama3.1:8b"
    assert override_provider.timeout == 60.0
    assert get_llm_batch_size(override_provider) == 6
