from __future__ import annotations

import wave
from pathlib import Path

UPLOAD_TYPES = {
    "application/epub+zip": ".epub",
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/html": ".html",
    "text/csv": ".csv",
}
UPLOAD_EXTENSIONS = (".txt", ".md", ".pdf", ".docx", ".epub", ".html", ".htm", ".csv")
VOICE_TYPES = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mp4": ".m4a",
}


class MediaValidationError(ValueError):
    """Raised when an uploaded document or voice clip violates format or bounds."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def detect_upload_suffix(filename: str | None, content_type: str | None) -> str | None:
    if filename:
        lower = filename.lower()
        for ext in UPLOAD_EXTENSIONS:
            if lower.endswith(ext):
                return ext
    if content_type:
        clean = content_type.split(";")[0].strip().lower()
        if clean in UPLOAD_TYPES:
            return UPLOAD_TYPES[clean]
    return None


def detect_voice_suffix(filename: str | None, content_type: str | None) -> str:
    clean_type = content_type.split(";")[0].strip().lower() if content_type else ""
    if clean_type:
        if clean_type not in VOICE_TYPES:
            raise MediaValidationError(
                "unsupported_format",
                "Use a WAV, WebM, or Ogg voice clip",
            )
        return VOICE_TYPES[clean_type]
    suffix = Path(filename or "question.wav").suffix.lower()
    if suffix in set(VOICE_TYPES.values()):
        return suffix
    raise MediaValidationError("unsupported_format", "Use a WAV, WebM, or Ogg voice clip")


def validate_wav_duration(wav_path: Path, max_ms: int) -> None:
    """Validate WAV duration in-process without spawning ffprobe."""
    try:
        with wave.open(str(wav_path), "rb") as wav_file:
            rate = wav_file.getframerate()
            frames = wav_file.getnframes()
    except (wave.Error, EOFError, OSError) as exc:
        raise MediaValidationError("unsupported_format", "Could not read the WAV file") from exc

    if rate <= 0:
        raise MediaValidationError("unsupported_format", "Audio duration is unavailable")
    duration_ms = int(round((frames / rate) * 1000))
    if duration_ms > max_ms:
        raise MediaValidationError("clip_too_long", "Voice clip exceeds 20 seconds")
    if duration_ms < 250:
        raise MediaValidationError("mic_empty", "Voice clip is too short")
