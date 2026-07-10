"""API response models."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class GuardrailsResponse(BaseModel):
    authorized: bool
    pii_masked: bool
    grounded: bool
    flags: list[str] = []


class ChatResponse(BaseModel):
    request_id: str
    thread_id: str
    answer: str
    route: str
    citations: list[dict[str, Any]] = []
    guardrails: GuardrailsResponse
    model_provider: str | None = None
    timing_ms: dict[str, int] | None = None


class ErrorResponse(BaseModel):
    error: str
    detail: str | None = None
    request_id: str | None = None


class HealthResponse(BaseModel):
    status: str
    app: str
    version: str
    environment: str
    model_provider: str
    model_provider_status: str
    retrieval_provider: str
    retrieval_provider_status: str
