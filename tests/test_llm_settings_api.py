import json
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session


def test_get_and_update_llm_settings_masks_api_key(app_client: TestClient, db_session: Session):
    # Initial state from env
    resp = app_client.get("/api/v1/settings/llm")
    assert resp.status_code == 200
    initial = resp.json()
    assert initial["provider"] in ("gemini", "openai_compat")
    assert initial["source"] == "env"
    assert "api_key" not in initial

    # Save openai_compat override with secret API key
    secret_key = "sk-secret-value-9876"
    put_resp = app_client.put(
        "/api/v1/settings/llm",
        json={
            "provider": "openai_compat",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "openai/gpt-4o-mini",
            "timeout_seconds": 45.0,
            "api_key": secret_key,
        },
    )
    assert put_resp.status_code == 200
    saved = put_resp.json()
    assert saved["provider"] == "openai_compat"
    assert saved["base_url"] == "https://openrouter.ai/api/v1"
    assert saved["model"] == "openai/gpt-4o-mini"
    assert saved["timeout_seconds"] == 45.0
    assert saved["effective_timeout_seconds"] == 45.0
    assert saved["has_api_key"] is True
    assert saved["api_key_masked"] == "••••9876"
    assert saved["source"] == "database"
    assert secret_key not in json.dumps(saved)

    # Updating model without passing api_key preserves existing key
    put_resp_2 = app_client.put(
        "/api/v1/settings/llm",
        json={
            "provider": "openai_compat",
            "base_url": "http://localhost:11434",
            "model": "llama3.1:8b",
            "timeout_seconds": 60.0,
            "api_key": "",
        },
    )
    assert put_resp_2.status_code == 200
    saved_2 = put_resp_2.json()
    assert saved_2["base_url"] == "http://localhost:11434/v1"
    assert saved_2["has_api_key"] is True
    assert saved_2["api_key_masked"] == "••••9876"

    # Clearing api_key explicitly removes it
    put_resp_3 = app_client.put(
        "/api/v1/settings/llm",
        json={
            "provider": "openai_compat",
            "base_url": "http://localhost:11434",
            "model": "llama3.1:8b",
            "clear_api_key": True,
        },
    )
    assert put_resp_3.status_code == 200
    saved_3 = put_resp_3.json()
    assert saved_3["has_api_key"] is False
    assert saved_3["api_key_masked"] is None


def test_list_llm_models_and_test_connection_endpoints(app_client: TestClient):
    def mock_handler(request: httpx.Request):
        if request.method == "GET" and str(request.url).endswith("/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "llama3.1:8b"}, {"id": "mistral:7b"}]},
            )
        if request.method == "POST" and str(request.url).endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"status": "ok"}'}}]},
            )
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient

    def mock_async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(mock_handler)
        return real_async_client(*args, **kwargs)

    with patch("httpx.AsyncClient", side_effect=mock_async_client_factory):
        models_resp = app_client.get(
            "/api/v1/settings/llm/models",
            params={"provider": "openai_compat", "base_url": "http://localhost:11434"},
        )
        assert models_resp.status_code == 200
        models_data = models_resp.json()
        assert models_data["provider"] == "openai_compat"
        assert models_data["models"] == ["llama3.1:8b", "mistral:7b"]

        test_resp = app_client.post(
            "/api/v1/settings/llm/test",
            json={
                "provider": "openai_compat",
                "base_url": "http://localhost:11434",
                "model": "llama3.1:8b",
            },
        )
        assert test_resp.status_code == 200
        test_data = test_resp.json()
        assert test_data["ok"] is True
        assert test_data["provider"] == "openai_compat"
        assert test_data["model"] == "llama3.1:8b"
        assert test_data["latency_ms"] >= 0


def test_locale_ui_key_parity():
    root = Path(__file__).resolve().parent.parent
    pl = json.loads((root / "locales" / "pl.json").read_text(encoding="utf-8"))
    en = json.loads((root / "locales" / "en.json").read_text(encoding="utf-8"))
    assert set(pl["ui"].keys()) == set(en["ui"].keys())
