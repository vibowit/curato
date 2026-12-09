import json
import logging
import time
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppException, AuthRequiredException
from app.core.logging import register_log_secret
from app.integrations.llm.factory import (
    LLM_CONFIG_KEY,
    default_timeout_for_provider,
    resolve_llm_config,
)
from app.integrations.llm.gemini import GeminiLLMClient
from app.integrations.llm.openai_compat import OpenAICompatLLMClient
from app.integrations.llm.utils import normalize_openai_base_url
from app.models.settings import AppSetting
from app.schemas.settings import (
    LLMModelsResponse,
    LLMSettingsRead,
    LLMSettingsUpdate,
    LLMTestRequest,
    LLMTestResult,
)

logger = logging.getLogger("movie_recommend.services.settings")


def mask_api_key(api_key: Optional[str]) -> Optional[str]:
    """Masks an API key for safe display in API responses."""
    if not api_key:
        return None
    if len(api_key) <= 4:
        return "••••"
    return f"••••{api_key[-4:]}"


class SettingsService:
    """Service for reading, updating, and testing LLM configuration stored in app_settings."""

    def get_llm_settings(self, db: Session) -> LLMSettingsRead:
        cfg = resolve_llm_config(db=db)
        return LLMSettingsRead(
            provider=cfg.provider,
            base_url=cfg.base_url,
            model=cfg.model,
            timeout_seconds=cfg.timeout_seconds,
            effective_timeout_seconds=cfg.effective_timeout_seconds,
            has_api_key=bool(cfg.api_key),
            api_key_masked=mask_api_key(cfg.api_key),
            source=cfg.source,
            api_key_source=cfg.api_key_source,
        )

    def update_llm_settings(self, db: Session, payload: LLMSettingsUpdate) -> LLMSettingsRead:
        row = db.execute(
            select(AppSetting).where(AppSetting.key == LLM_CONFIG_KEY)
        ).scalar_one_or_none()

        existing_data: dict = {}
        if row is not None and row.value_json:
            try:
                parsed = json.loads(row.value_json)
                if isinstance(parsed, dict):
                    existing_data = parsed
            except json.JSONDecodeError:
                existing_data = {}

        new_data: dict = {
            "provider": payload.provider,
            "model": payload.model.strip() if payload.model and payload.model.strip() else None,
            "timeout_seconds": payload.timeout_seconds,
        }

        if payload.provider == "openai_compat":
            raw_base = payload.base_url.strip() if payload.base_url else ""
            new_data["base_url"] = (
                normalize_openai_base_url(raw_base)
                if raw_base
                else OpenAICompatLLMClient.DEFAULT_BASE_URL
            )
        else:
            new_data["base_url"] = None

        if payload.clear_api_key:
            new_data["api_key"] = None
        elif payload.api_key is not None and payload.api_key.strip():
            cleaned_key = payload.api_key.strip()
            new_data["api_key"] = cleaned_key
            register_log_secret(cleaned_key)
        elif "api_key" in existing_data:
            new_data["api_key"] = existing_data["api_key"]

        serialized = json.dumps(new_data, ensure_ascii=False)
        if row is None:
            row = AppSetting(key=LLM_CONFIG_KEY, value_json=serialized)
            db.add(row)
        else:
            row.value_json = serialized

        db.commit()
        return self.get_llm_settings(db)

    async def list_llm_models(
        self,
        db: Session,
        provider: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> LLMModelsResponse:
        cfg = resolve_llm_config(db=db)
        eff_provider = (
            "openai_compat"
            if (provider or cfg.provider) == "openai_compat"
            else "gemini"
        )
        eff_api_key = cfg.api_key
        eff_timeout = min(cfg.effective_timeout_seconds, 15.0)

        if eff_provider == "openai_compat":
            eff_base_url = normalize_openai_base_url(
                base_url or cfg.base_url or OpenAICompatLLMClient.DEFAULT_BASE_URL
            )
            client = OpenAICompatLLMClient(
                base_url=eff_base_url,
                api_key=eff_api_key,
                model=cfg.model,
                timeout=eff_timeout,
            )
            models = await client.list_models()
            return LLMModelsResponse(provider=eff_provider, models=models)

        gemini_client = GeminiLLMClient(api_key=eff_api_key, timeout=eff_timeout)
        if eff_api_key:
            async with httpx.AsyncClient(timeout=eff_timeout) as http_client:
                discovered = await gemini_client.discover_models(http_client)
            models = [name for name, _ in discovered] or list(GeminiLLMClient.DEFAULT_MODELS)
        else:
            models = list(GeminiLLMClient.DEFAULT_MODELS)
        return LLMModelsResponse(provider=eff_provider, models=models)

    async def test_llm_connection(
        self,
        db: Session,
        payload: Optional[LLMTestRequest] = None,
    ) -> LLMTestResult:
        cfg = resolve_llm_config(db=db)
        req = payload or LLMTestRequest()

        eff_provider = (
            "openai_compat"
            if (req.provider or cfg.provider) == "openai_compat"
            else "gemini"
        )
        has_form_key = req.api_key is not None and bool(req.api_key.strip())
        eff_api_key = req.api_key.strip() if has_form_key else cfg.api_key
        key_source = "form" if has_form_key else cfg.api_key_source
        register_log_secret(eff_api_key)

        eff_timeout = (
            req.timeout_seconds
            if req.timeout_seconds is not None
            else (
                cfg.timeout_seconds
                if cfg.timeout_seconds is not None
                else default_timeout_for_provider(eff_provider)
            )
        )

        if eff_provider == "openai_compat":
            eff_base_url = normalize_openai_base_url(
                req.base_url or cfg.base_url or OpenAICompatLLMClient.DEFAULT_BASE_URL
            )
            eff_model = (req.model or cfg.model or OpenAICompatLLMClient.DEFAULT_MODEL).strip()
            client = OpenAICompatLLMClient(
                base_url=eff_base_url,
                api_key=eff_api_key,
                model=eff_model,
                timeout=eff_timeout,
            )
            started = time.monotonic()
            try:
                res = await client.test_connection()
                return LLMTestResult(**res)
            except AuthRequiredException as exc:
                return LLMTestResult(
                    ok=False,
                    provider=eff_provider,
                    model=eff_model,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    message=f"{exc.message} (key source: {key_source})",
                )
            except AppException as exc:
                return LLMTestResult(
                    ok=False,
                    provider=eff_provider,
                    model=eff_model,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    message=exc.message,
                )
            except Exception as exc:
                return LLMTestResult(
                    ok=False,
                    provider=eff_provider,
                    model=eff_model,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    message=str(exc),
                )

        eff_model = (req.model or cfg.model or GeminiLLMClient.DEFAULT_MODELS[0]).strip()
        gemini_client = GeminiLLMClient(
            api_key=eff_api_key,
            model=eff_model,
            timeout=eff_timeout,
        )
        started = time.monotonic()
        try:
            await gemini_client.generate_structured(
                prompt='Return a JSON object: {"status": "ok"}',
                system_instruction="Respond only with valid JSON.",
            )
            return LLMTestResult(
                ok=True,
                provider=eff_provider,
                model=gemini_client.model_name,
                latency_ms=int((time.monotonic() - started) * 1000),
                message="Connection successful",
            )
        except AuthRequiredException as exc:
            return LLMTestResult(
                ok=False,
                provider=eff_provider,
                model=gemini_client.model_name,
                latency_ms=int((time.monotonic() - started) * 1000),
                message=f"{exc.message} (key source: {key_source})",
            )
        except AppException as exc:
            return LLMTestResult(
                ok=False,
                provider=eff_provider,
                model=gemini_client.model_name,
                latency_ms=int((time.monotonic() - started) * 1000),
                message=exc.message,
            )
        except Exception as exc:
            return LLMTestResult(
                ok=False,
                provider=eff_provider,
                model=gemini_client.model_name,
                latency_ms=int((time.monotonic() - started) * 1000),
                message=str(exc),
            )
