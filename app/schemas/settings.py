from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class LLMSettingsRead(BaseModel):
    """Public representation of active LLM settings (never exposes plaintext API key)."""

    provider: Literal["gemini", "openai_compat"]
    base_url: Optional[str] = None
    model: Optional[str] = None
    timeout_seconds: Optional[float] = None
    effective_timeout_seconds: float
    has_api_key: bool
    api_key_masked: Optional[str] = None
    source: Literal["database", "env"]
    api_key_source: Literal["database", "env", "none"] = "none"


class LLMSettingsUpdate(BaseModel):
    """Payload for updating LLM settings in app_settings."""

    provider: Literal["gemini", "openai_compat"]
    base_url: Optional[str] = None
    model: Optional[str] = None
    timeout_seconds: Optional[float] = Field(default=None, ge=1.0, le=600.0)
    api_key: Optional[str] = None
    clear_api_key: bool = False


class LLMModelsResponse(BaseModel):
    """List of available models for the selected LLM provider."""

    provider: str
    models: List[str]


class LLMTestRequest(BaseModel):
    """Optional preview configuration for testing LLM connectivity before saving."""

    provider: Optional[Literal["gemini", "openai_compat"]] = None
    base_url: Optional[str] = None
    model: Optional[str] = None
    timeout_seconds: Optional[float] = Field(default=None, ge=1.0, le=600.0)
    api_key: Optional[str] = None


class LLMTestResult(BaseModel):
    """Result of an LLM structured-JSON connectivity ping."""

    ok: bool
    provider: str
    model: str
    latency_ms: int
    message: str
