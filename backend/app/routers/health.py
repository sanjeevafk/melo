from __future__ import annotations

from fastapi import APIRouter

from backend.app.config import settings
from backend.app.db import db_health
from backend.app.schemas import HealthResponse, ProviderStatus

router = APIRouter(tags=["health"])


@router.get("/api/health", response_model=HealthResponse)
@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    database_ready = db_health()
    fallback = settings.is_fallback
    provider_state: ProviderStatus = "fallback" if fallback else "sarvam"
    return HealthResponse(
        ready=database_ready,
        mode="fallback" if fallback else "live",
        language=settings.sarvam_language,
        subject="Personal Document Voice Agent (Tamil / Tanglish)",
        models={
            "stt": provider_state,
            "llm": provider_state,
            "tts": provider_state,
        },
        db="ready" if database_ready else "error",
    )


@router.get("/api/keep-alive")
@router.get("/keep-alive")
@router.get("/ping")
def keep_alive() -> dict[str, str]:
    return {"status": "ok", "app": "melo"}
