from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.settings import (
    LLMModelsResponse,
    LLMSettingsRead,
    LLMSettingsUpdate,
    LLMTestRequest,
    LLMTestResult,
)
from app.services.settings import SettingsService

router = APIRouter(prefix="/v1/settings", tags=["settings"])

DbSession = Annotated[Session, Depends(get_db)]


@router.get("/llm", response_model=LLMSettingsRead)
def get_llm_settings(db: DbSession) -> LLMSettingsRead:
    """Returns effective LLM configuration with masked API key."""
    return SettingsService().get_llm_settings(db)


@router.put("/llm", response_model=LLMSettingsRead)
def update_llm_settings(
    payload: LLMSettingsUpdate,
    db: DbSession,
) -> LLMSettingsRead:
    """Persists LLM configuration overrides in app_settings."""
    return SettingsService().update_llm_settings(db, payload)


@router.get("/llm/models", response_model=LLMModelsResponse)
async def list_llm_models(
    db: DbSession,
    provider: Annotated[Optional[str], Query()] = None,
    base_url: Annotated[Optional[str], Query()] = None,
) -> LLMModelsResponse:
    """Fetches available models from the configured or previewed LLM provider."""
    return await SettingsService().list_llm_models(db, provider=provider, base_url=base_url)


@router.post("/llm/test", response_model=LLMTestResult)
async def test_llm_connection(
    db: DbSession,
    payload: Optional[LLMTestRequest] = None,
) -> LLMTestResult:
    """Tests LLM connectivity and structured JSON output."""
    return await SettingsService().test_llm_connection(db, payload=payload)
