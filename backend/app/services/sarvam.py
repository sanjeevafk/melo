from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import math
import os
import struct
import subprocess
import sys
import tempfile
import threading
import wave
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

from backend.app.config import settings
from backend.app.prompts import TAMIL_NO_ANSWER, TEMPORAL_GATED_ANSWER, split_sentences
from backend.app.services.audio import validate_wav_duration

logger = logging.getLogger(__name__)


class SarvamServiceError(RuntimeError):
    """Raised when a live Sarvam API call fails."""


@dataclass(frozen=True)
class SampleQuestion:
    id: str
    title_ta: str
    question_ta: str
    answer_ta: str
    keywords: tuple[str, ...]
    question_wav: Path
    question_sha256: str
    answer_wav: Path


def _is_16k_mono_pcm_wav(audio_path: Path) -> bool:
    if audio_path.suffix.lower() != ".wav":
        return False
    try:
        with wave.open(str(audio_path), "rb") as wf:
            return (
                wf.getframerate() == 16_000
                and wf.getnchannels() == 1
                and wf.getsampwidth() == 2
            )
    except (wave.Error, EOFError, OSError):
        return False


def _normalize_to_wav(audio_path: Path) -> tuple[bytes, bool]:
    """Return 16 kHz mono PCM WAV bytes, converting via ffmpeg if needed."""
    if _is_16k_mono_pcm_wav(audio_path):
        return audio_path.read_bytes(), False

    fd, tmp_name = tempfile.mkstemp(prefix="melo-stt-", suffix=".wav")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(audio_path),
                "-ar",
                "16000",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(tmp_path),
            ],
            check=True,
            capture_output=True,
            timeout=20,
        )
        return tmp_path.read_bytes(), True
    finally:
        tmp_path.unlink(missing_ok=True)


def synthesize_fallback_wav(text: str, sample_rate: int = 24_000) -> bytes:
    """Synthesize a clean playable WAV tone sequence scaled to response length."""
    syllables = max(4, min(12, len(text.split()) // 3 + 4))
    tones = (261.63, 293.66, 329.63, 349.23, 392.00, 349.23, 329.63, 293.66)
    syllable_samples = int(sample_rate * 0.24)
    gap_samples = int(sample_rate * 0.04)
    frames = bytearray()

    for idx in range(syllables):
        freq = tones[idx % len(tones)]
        for i in range(syllable_samples):
            t = i / sample_rate
            env = math.sin(math.pi * (i / syllable_samples)) ** 0.7
            val = (
                0.65 * math.sin(2 * math.pi * freq * t)
                + 0.25 * math.sin(2 * math.pi * (freq * 2.0) * t)
            ) * env
            pcm = max(-32767, min(32767, int(val * 13000)))
            frames.extend(struct.pack("<h", pcm))
        for _ in range(gap_samples):
            frames.extend(struct.pack("<h", 0))

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(frames))
    return buffer.getvalue()


_OFFLINE_LOCK = threading.Lock()
_OFFLINE_STT: tuple[Path, Any] | None = None
_OFFLINE_TTS: tuple[Path, Any] | None = None


def _load_offline_stt() -> Any | None:
    global _OFFLINE_STT
    stt_dir = settings.offline_stt_dir
    weights = stt_dir / "shruti-tamil.cact"
    if not weights.is_file():
        return None
    with _OFFLINE_LOCK:
        if _OFFLINE_STT is not None and _OFFLINE_STT[0] == weights:
            return _OFFLINE_STT[1]
        os.environ.setdefault("CACTUS_TELEMETRY", "0")
        from cactus import Whistle

        model = Whistle(str(weights))
        _OFFLINE_STT = (weights, model)
        logger.info("Loaded offline Shruti Tamil STT from %s", weights)
        return model


def _load_offline_tts() -> Any | None:
    global _OFFLINE_TTS
    tts_dir = settings.offline_tts_dir
    if not (tts_dir / "onnx" / "vocoder.onnx").is_file():
        return None
    with _OFFLINE_LOCK:
        if _OFFLINE_TTS is not None and _OFFLINE_TTS[0] == tts_dir:
            return _OFFLINE_TTS[1]
        tts_str = str(tts_dir)
        if tts_str not in sys.path:
            sys.path.insert(0, tts_str)
        from indic_tiny_tts import TinyTTSOnnx

        tts = TinyTTSOnnx.from_pretrained(tts_str, threads=4)
        tts.set_frontend({"cleaner": "inference", "latin_reading": "translit"})
        _OFFLINE_TTS = (tts_dir, tts)
        logger.info("Loaded offline Indic Tiny Tamil ONNX TTS from %s", tts_dir)
        return tts


def warmup_offline_models() -> None:
    """Eagerly load pre-baked offline STT/TTS models when available."""
    try:
        _load_offline_stt()
    except Exception:
        logger.exception("Offline STT warmup failed")
    try:
        _load_offline_tts()
    except Exception:
        logger.exception("Offline TTS warmup failed")


def _transcribe_offline(
    audio_path: Path,
    keywords: list[str] | None = None,
) -> str | None:
    stt = _load_offline_stt()
    if stt is None:
        return None

    wav_bytes, converted = _normalize_to_wav(audio_path)
    if converted:
        fd, tmp_name = tempfile.mkstemp(prefix="melo-16k-", suffix=".wav")
        os.close(fd)
        wav_path = Path(tmp_name)
        wav_path.write_bytes(wav_bytes)
    else:
        wav_path = audio_path

    try:
        with _OFFLINE_LOCK:
            result = stt.transcribe(
                str(wav_path),
                language="ta",
                keywords=keywords or None,
            )
        return str(result.get("text", "")).strip()
    finally:
        if converted:
            wav_path.unlink(missing_ok=True)


def _synthesize_offline(text: str) -> bytes | None:
    tts = _load_offline_tts()
    if tts is None:
        return None

    import numpy as np

    with _OFFLINE_LOCK:
        wav_f32 = tts.synthesize(text[:1200], voice="female")
        sample_rate = int(getattr(tts, "sample_rate", 24_000))

    if wav_f32 is None or len(wav_f32) == 0:
        return None

    pcm = (np.clip(wav_f32, -1.0, 1.0) * 32767.0).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return buffer.getvalue()


class FallbackRepository:
    """Loads bundled Tamil Class 10 Science samples for offline/keyless mode."""

    def __init__(self, samples_dir: Path | None = None) -> None:
        self.samples_dir = samples_dir or settings.samples_dir
        self._samples: list[SampleQuestion] = []
        self._by_sha: dict[str, SampleQuestion] = {}
        self._by_id: dict[str, SampleQuestion] = {}
        self._generic_wav: Path | None = None
        self._load()

    def _load(self) -> None:
        manifest_path = self.samples_dir / "manifest.json"
        if not manifest_path.exists():
            return
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return

        generic_name = payload.get("generic_answer_wav")
        if isinstance(generic_name, str):
            candidate = self.samples_dir / generic_name
            if candidate.exists():
                self._generic_wav = candidate

        for raw in payload.get("samples", []):
            sample_id = str(raw["id"])
            q_wav = self.samples_dir / str(raw["question_wav"])
            a_wav = self.samples_dir / str(raw["answer_wav"])
            item = SampleQuestion(
                id=sample_id,
                title_ta=str(raw["title_ta"]),
                question_ta=str(raw["question_ta"]),
                answer_ta=str(raw["answer_ta"]),
                keywords=tuple(str(k) for k in raw.get("keywords", ())),
                question_wav=q_wav,
                question_sha256=str(raw["question_sha256"]),
                answer_wav=a_wav,
            )
            self._samples.append(item)
            self._by_sha[item.question_sha256] = item
            self._by_id[item.id] = item

    @property
    def samples(self) -> list[SampleQuestion]:
        return list(self._samples)

    def get_sample(self, sample_id: str) -> SampleQuestion | None:
        return self._by_id.get(sample_id)

    def match_exact_sha256(self, audio_bytes: bytes) -> SampleQuestion | None:
        digest = hashlib.sha256(audio_bytes).hexdigest()
        return self._by_sha.get(digest)

    def match_audio(self, audio_bytes: bytes, filename: str = "") -> SampleQuestion | None:
        exact = self.match_exact_sha256(audio_bytes)
        if exact is not None:
            return exact
        lower_name = filename.lower()
        for sample in self._samples:
            if sample.id in lower_name:
                return sample
        return self._samples[0] if self._samples else None

    def match_question_or_excerpts(
        self,
        question: str,
        excerpts: list[str],
        blocked_chunks: int = 0,
    ) -> tuple[str, bytes]:
        q_lower = question.casefold()
        for sample in self._samples:
            has_q = any(kw.casefold() in q_lower for kw in sample.keywords)
            has_ex = bool(excerpts) and any(
                any(kw.casefold() in ex.casefold() for kw in sample.keywords)
                for ex in excerpts
            )
            if has_q and has_ex:
                wav = (
                    sample.answer_wav.read_bytes()
                    if sample.answer_wav.exists()
                    else synthesize_fallback_wav(sample.answer_ta)
                )
                return sample.answer_ta, wav

        if excerpts:
            sentences = split_sentences(excerpts[0])
            chosen: list[str] = []
            total_chars = 0
            for sent in sentences[:4]:
                if chosen and total_chars + len(sent) > 380:
                    break
                chosen.append(sent)
                total_chars += len(sent) + 1
            summary = " ".join(chosen).strip() or excerpts[0][:380].strip()
            answer = f"Document-la irukkara point: {summary}"
            wav = (
                self._generic_wav.read_bytes()
                if self._generic_wav and self._generic_wav.exists()
                else synthesize_fallback_wav(answer)
            )
            return answer, wav

        msg = TEMPORAL_GATED_ANSWER if blocked_chunks > 0 else TAMIL_NO_ANSWER
        return msg, synthesize_fallback_wav(msg)


def create_http_client() -> httpx.Client:
    return httpx.Client(timeout=settings.sarvam_timeout_seconds)


@lru_cache(maxsize=1)
def get_fallback_repo() -> FallbackRepository:
    return FallbackRepository()


class SarvamStudyPipeline:
    """Unified Sarvam STT + LLM + TTS client with offline ONNX/Cactus fallback."""

    def __init__(
        self,
        samples_dir: Path | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.fallback_repo = (
            FallbackRepository(samples_dir=samples_dir) if samples_dir else get_fallback_repo()
        )
        self._http_client = http_client

    def _post(self, url: str, **kwargs: Any) -> httpx.Response:
        if self._http_client is not None:
            resp = self._http_client.post(url, **kwargs)
            resp.raise_for_status()
            return resp
        with create_http_client() as client:
            resp = client.post(url, **kwargs)
            resp.raise_for_status()
            return resp

    @property
    def api_key(self) -> str:
        return settings.sarvam_api_key

    @property
    def is_fallback(self) -> bool:
        return not bool(self.api_key)

    def _headers(self) -> dict[str, str]:
        return {"api-subscription-key": self.api_key}

    def transcribe(
        self,
        audio_path: Path,
        filename: str = "question.wav",
        sample_hint: str | None = None,
        keywords: list[str] | None = None,
    ) -> str:
        if self.is_fallback:
            if sample_hint:
                hinted = self.fallback_repo.get_sample(sample_hint)
                if hinted is not None:
                    return hinted.question_ta

            raw_bytes = audio_path.read_bytes()
            exact = self.fallback_repo.match_exact_sha256(raw_bytes)
            if exact is not None:
                return exact.question_ta

            transcript = _transcribe_offline(audio_path, keywords=keywords)
            if transcript is not None:
                return transcript

            matched = self.fallback_repo.match_audio(raw_bytes, filename=filename)
            if matched is not None:
                return matched.question_ta
            return "ஒளி எதிரொளிப்பு விதிகள் என்ன?"

        wav_bytes, converted = _normalize_to_wav(audio_path)
        if converted:
            fd, tmp_name = tempfile.mkstemp(prefix="melo-dur-", suffix=".wav")
            os.close(fd)
            tmp_wav = Path(tmp_name)
            try:
                tmp_wav.write_bytes(wav_bytes)
                validate_wav_duration(tmp_wav, settings.max_voice_duration_ms)
            finally:
                tmp_wav.unlink(missing_ok=True)

        url = f"{settings.sarvam_base_url.rstrip('/')}/speech-to-text"
        files = {"file": ("question.wav", wav_bytes, "audio/wav")}
        data = {
            "model": settings.sarvam_stt_model,
            "language_code": settings.sarvam_language,
        }
        try:
            payload: dict[str, Any] = self._post(
                url, headers=self._headers(), files=files, data=data
            ).json()
        except Exception as exc:
            raise SarvamServiceError(f"Sarvam STT failed: {exc}") from exc

        return str(payload.get("transcript", "")).strip()

    def expand_query_keywords(self, question: str, book_title: str) -> str:
        """Translate Tamil/Tanglish questions into concise English search terms in Live mode."""
        if self.is_fallback or not question.strip():
            return ""
        url = f"{settings.sarvam_base_url.rstrip('/')}/v1/chat/completions"
        headers = {**self._headers(), "Content-Type": "application/json"}
        payload = {
            "model": settings.sarvam_llm_model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Extract 6 to 10 concise English search keywords and short key phrases "
                        f'for searching a document titled "{book_title}". Translate Tamil or '
                        "Tanglish terms accurately into English search terms (keep proper nouns). "
                        "Reply ONLY with comma-separated search keywords."
                    ),
                },
                {"role": "user", "content": question},
            ],
            "temperature": 0.0,
            "max_tokens": 50,
            "stream": False,
        }
        try:
            data = self._post(url, headers=headers, json=payload).json()
            choices = data.get("choices") or []
            content = choices[0].get("message", {}).get("content", "") if choices else ""
            return str(content).strip()
        except Exception as exc:
            logger.warning("Query keyword expansion skipped: %s", exc)
            return ""

    def answer_from_notes(
        self,
        question: str,
        messages: list[dict[str, str]],
        excerpts: list[str],
        blocked_chunks: int = 0,
    ) -> str:
        if self.is_fallback:
            answer, _ = self.fallback_repo.match_question_or_excerpts(
                question, excerpts, blocked_chunks=blocked_chunks
            )
            return answer

        if not excerpts and blocked_chunks > 0:
            return TEMPORAL_GATED_ANSWER

        url = f"{settings.sarvam_base_url.rstrip('/')}/v1/chat/completions"
        headers = {**self._headers(), "Content-Type": "application/json"}
        payload = {
            "model": settings.sarvam_llm_model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": 220,
            "stream": False,
        }
        try:
            data = self._post(url, headers=headers, json=payload).json()
        except Exception as exc:
            raise SarvamServiceError(f"Sarvam LLM failed: {exc}") from exc

        choices = data.get("choices") or []
        content = choices[0].get("message", {}).get("content", "") if choices else ""
        return str(content).strip()

    def synthesize(
        self,
        text: str,
        question: str = "",
        excerpts: list[str] | None = None,
    ) -> bytes:
        cleaned = text.strip()
        if not cleaned:
            return synthesize_fallback_wav("empty")

        if self.is_fallback:
            offline_wav = _synthesize_offline(cleaned)
            if offline_wav is not None:
                return offline_wav
            _, wav = self.fallback_repo.match_question_or_excerpts(
                question or cleaned, excerpts or []
            )
            return wav

        url = f"{settings.sarvam_base_url.rstrip('/')}/text-to-speech"
        headers = {**self._headers(), "Content-Type": "application/json"}
        # Bulbul v3 takes up to 2500 chars; keep spoken study answers concise.
        body = {
            "inputs": [cleaned[:1200]],
            "target_language_code": settings.sarvam_language,
            "speaker": settings.sarvam_tts_speaker,
            "pace": 1.0,
            "speech_sample_rate": 24000,
            "enable_preprocessing": True,
            "model": settings.sarvam_tts_model,
        }
        try:
            audios = self._post(url, headers=headers, json=body).json().get("audios") or []
        except Exception as exc:
            raise SarvamServiceError(f"Sarvam TTS failed: {exc}") from exc

        if not audios:
            raise SarvamServiceError("Sarvam TTS returned empty audio")
        return base64.b64decode(audios[0])


def get_pipeline(http_client: httpx.Client | None = None) -> SarvamStudyPipeline:
    return SarvamStudyPipeline(http_client=http_client)
