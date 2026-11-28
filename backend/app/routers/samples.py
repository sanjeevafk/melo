from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse

from backend.app.errors import ApiError
from backend.app.schemas import SampleItem
from backend.app.services.sarvam import get_fallback_repo

router = APIRouter(prefix="/api/samples", tags=["samples"])


@router.get("", response_model=list[SampleItem])
def list_samples() -> list[SampleItem]:
    repo = get_fallback_repo()
    return [
        SampleItem(
            id=sample.id,
            title_ta=sample.title_ta,
            question_ta=sample.question_ta,
            audio_url=f"/api/samples/{sample.id}/audio",
        )
        for sample in repo.samples
    ]


@router.get("/{sample_id}/audio")
def get_sample_audio(sample_id: str) -> FileResponse:
    repo = get_fallback_repo()
    sample = repo.get_sample(sample_id)
    if sample is None or not sample.question_wav.exists():
        raise ApiError(404, "sample_not_found", f"Sample audio not found: {sample_id}")
    return FileResponse(
        path=sample.question_wav,
        media_type="audio/wav",
        filename=f"{sample.id}.wav",
    )
