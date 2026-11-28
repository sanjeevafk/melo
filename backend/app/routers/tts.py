from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from backend.app.errors import ApiError
from backend.app.schemas import TTSRequest
from backend.app.services.sarvam import SarvamServiceError, get_pipeline

router = APIRouter(prefix="/api", tags=["tts"])


@router.post("/tts")
def tts(req: Request, request: TTSRequest) -> Response:
    pipeline = get_pipeline(getattr(req.app.state, "http_client", None))
    try:
        wav = pipeline.synthesize(request.text)
    except SarvamServiceError as exc:
        raise ApiError(502, "tts_failed", str(exc)) from exc
    except Exception as exc:
        raise ApiError(500, "tts_failed", str(exc)) from exc
    return Response(content=wav, media_type="audio/wav")
