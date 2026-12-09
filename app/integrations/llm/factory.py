import json
import logging
from dataclasses import dataclass
from typing import Literal, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import register_log_secret
from app.integrations.llm.base import LLMProvider
from app.integrations.llm.gemini import GeminiLLMClient
from app.integrations.llm.openai_compat import OpenAICompatLLMClient
from app.integrations.llm.utils import normalize_openai_base_url
from app.models.settings import AppSetting

logger = logging.getLogger("movie_recommend.integrations.llm.factory")

LLM_CONFIG_KEY = "llm_config"
DEFAULT_GEMINI_TIMEOUT = 15.0
DEFAULT_OPENAI_COMPAT_TIMEOUT = 60.0


@dataclass(frozen=True)
class ResolvedLLMConfig:
    """Plain immutable DTO representing effective LLM configuration."""

    provider: Literal["gemini", "openai_compat"]
    base_url: Optional[str]
    api_key: Optional[str]
    model: Optional[str]
    timeout_seconds: Optional[float]
    effective_timeout_seconds: float
    source: Literal["database", "env"]
    api_key_source: Literal["database", "env", "none"] = "none"


def default_timeout_for_provider(provider: str) -> float:
    return DEFAULT_OPENAI_COMPAT_TIMEOUT if provider == "openai_compat" else DEFAULT_GEMINI_TIMEOUT


def resolve_llm_config(db: Optional[Session] = None) -> ResolvedLLMConfig:
    """Reads LLM config from AppSetting (within open session) merged with .env defaults."""
    db_data: dict = {}
    source: Literal["database", "env"] = "env"

    if db is not None:
        row = db.execute(
            select(AppSetting).where(AppSetting.key == LLM_CONFIG_KEY)
        ).scalar_one_or_none()
        if row is not None and row.value_json:
            try:
                parsed = json.loads(row.value_json)
                if isinstance(parsed, dict):
                    db_data = parsed
                    source = "database"
            except json.JSONDecodeError:
                logger.warning(
                    "Invalid JSON in app_settings[%s], falling back to env",
                    LLM_CONFIG_KEY,
                )

    raw_provider = db_data.get("provider") or settings.LLM_PROVIDER or "gemini"
    provider: Literal["gemini", "openai_compat"] = (
        "openai_compat" if raw_provider == "openai_compat" else "gemini"
    )

    raw_base_url = db_data.get("base_url") if "base_url" in db_data else settings.LLM_BASE_URL
    if provider == "openai_compat":
        base_url: Optional[str] = normalize_openai_base_url(
            raw_base_url or OpenAICompatLLMClient.DEFAULT_BASE_URL
        )
    else:
        base_url = raw_base_url or None

    env_api_key = (
        settings.LLM_API_KEY.get_secret_value()
        if settings.LLM_API_KEY
        else (
            settings.GEMINI_API_KEY.get_secret_value()
            if provider == "gemini" and settings.GEMINI_API_KEY
            else None
        )
    )
    if "api_key" in db_data:
        raw_key = db_data.get("api_key")
        api_key = raw_key.strip() if isinstance(raw_key, str) and raw_key.strip() else None
        api_key_source: Literal["database", "env", "none"] = "database" if api_key else "none"
    else:
        api_key = env_api_key
        api_key_source = "env" if api_key else "none"

    register_log_secret(api_key)

    if "model" in db_data and db_data.get("model"):
        model: Optional[str] = str(db_data["model"]).strip()
    elif provider == "openai_compat":
        model = settings.LLM_MODEL or OpenAICompatLLMClient.DEFAULT_MODEL
    else:
        model = settings.LLM_MODEL or settings.GEMINI_MODEL or GeminiLLMClient.DEFAULT_MODELS[0]

    raw_timeout = (
        db_data.get("timeout_seconds")
        if "timeout_seconds" in db_data
        else settings.LLM_TIMEOUT_SECONDS
    )
    timeout_seconds = float(raw_timeout) if raw_timeout is not None else None
    effective_timeout = (
        timeout_seconds if timeout_seconds is not None else default_timeout_for_provider(provider)
    )

    return ResolvedLLMConfig(
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        model=model,
        timeout_seconds=timeout_seconds,
        effective_timeout_seconds=effective_timeout,
        source=source,
        api_key_source=api_key_source,
    )


def create_llm_provider(db: Optional[Session] = None) -> LLMProvider:
    """Creates an LLMProvider from AppSetting (if db given) and .env defaults."""
    cfg = resolve_llm_config(db=db)
    if cfg.provider == "openai_compat":
        return OpenAICompatLLMClient(
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            model=cfg.model,
            timeout=cfg.effective_timeout_seconds,
        )
    return GeminiLLMClient(
        api_key=cfg.api_key,
        model=cfg.model,
        timeout=cfg.effective_timeout_seconds,
    )


def get_llm_batch_size(provider: LLMProvider) -> int:
    """Returns candidate batch size tailored to the active LLM provider."""
    if provider.provider_name == "openai_compat":
        return 6
    return 12
