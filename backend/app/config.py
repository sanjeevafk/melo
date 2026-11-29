from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _env_str(*keys: str, default: str = "") -> str:
    for key in keys:
        val = os.environ.get(key)
        if val is not None and val.strip():
            return val.strip()
    return default


def _env_int(*keys: str, default: int) -> int:
    raw = _env_str(*keys)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(*keys: str, default: float) -> float:
    raw = _env_str(*keys)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_path(*keys: str, default: Path) -> Path:
    raw = _env_str(*keys)
    return Path(raw) if raw else default


@dataclass
class Settings:
    """Runtime settings loaded strictly from environment variables (no secret files)."""

    host: str = field(default_factory=lambda: _env_str("MELO_HOST", "HOST", default="0.0.0.0"))
    port: int = field(default_factory=lambda: _env_int("MELO_PORT", "PORT", default=8000))
    data_dir: Path = field(
        default_factory=lambda: _env_path("MELO_DATA_DIR", "DATA_DIR", default=REPO_ROOT / "data")
    )

    # Sarvam AI configuration — SARVAM_API_KEY is read strictly from process env.
    sarvam_base_url: str = field(
        default_factory=lambda: _env_str("SARVAM_BASE_URL", default="https://api.sarvam.ai")
    )
    sarvam_language: str = field(
        default_factory=lambda: _env_str("SARVAM_LANGUAGE", default="ta-IN")
    )
    sarvam_stt_model: str = field(
        default_factory=lambda: _env_str("SARVAM_STT_MODEL", default="saaras:v3")
    )
    sarvam_tts_model: str = field(
        default_factory=lambda: _env_str("SARVAM_TTS_MODEL", default="bulbul:v3")
    )
    sarvam_tts_speaker: str = field(
        default_factory=lambda: _env_str("SARVAM_TTS_SPEAKER", default="ritu")
    )
    sarvam_llm_model: str = field(
        default_factory=lambda: _env_str("SARVAM_LLM_MODEL", default="sarvam-105b-conversations")
    )
    sarvam_timeout_seconds: float = field(
        default_factory=lambda: _env_float("SARVAM_TIMEOUT", default=30.0)
    )

    max_upload_bytes: int = field(
        default_factory=lambda: _env_int("MELO_MAX_UPLOAD_BYTES", default=20 * 1024 * 1024)
    )
    max_voice_bytes: int = field(
        default_factory=lambda: _env_int("MELO_MAX_VOICE_BYTES", default=2 * 1024 * 1024)
    )
    max_voice_duration_ms: int = field(
        default_factory=lambda: _env_int("MELO_MAX_VOICE_DURATION_MS", default=20_000)
    )
    offline_stt_dir: Path = field(
        default_factory=lambda: _env_path(
            "MELO_OFFLINE_STT_DIR", default=Path("/opt/models/shruti-tamil")
        )
    )
    offline_tts_dir: Path = field(
        default_factory=lambda: _env_path(
            "MELO_OFFLINE_TTS_DIR", default=Path("/opt/models/indic-tiny-tts-tamil")
        )
    )
    cors_origins: list[str] = field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]
    )

    @property
    def sarvam_api_key(self) -> str:
        return os.environ.get("SARVAM_API_KEY", "").strip()

    @property
    def is_fallback(self) -> bool:
        return not bool(self.sarvam_api_key)

    @property
    def active_sarvam_key(self) -> str:
        return self.sarvam_api_key

    @property
    def notes_dir(self) -> Path:
        return self.data_dir / "books"

    @property
    def books_dir(self) -> Path:
        return self.notes_dir

    @property
    def tamil_assets_dir(self) -> Path:
        candidate = self.data_dir / "tamil_science"
        if candidate.exists():
            return candidate
        return REPO_ROOT / "data" / "tamil_science"

    @property
    def samples_dir(self) -> Path:
        return self.tamil_assets_dir / "samples"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "melo.db"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.notes_dir.mkdir(parents=True, exist_ok=True)

    def book_dir(self, book_id: str) -> Path:
        return self.notes_dir / book_id


settings = Settings()
