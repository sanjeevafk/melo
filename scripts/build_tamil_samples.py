from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
import struct
import wave
from dataclasses import dataclass
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SAMPLES_DIR = ROOT / "data" / "tamil_science" / "samples"


@dataclass(frozen=True)
class SampleSpec:
    sample_id: str
    title_ta: str
    question_ta: str
    answer_ta: str
    keywords: tuple[str, ...]
    question_freqs: tuple[float, ...]
    answer_freqs: tuple[float, ...]


SAMPLES: tuple[SampleSpec, ...] = (
    SampleSpec(
        sample_id="reflection",
        title_ta="ஒளி எதிரொளிப்பு விதிகள்",
        question_ta="ஒளி எதிரொளிப்பு விதிகள் என்ன?",
        answer_ta=(
            "ஒளி எதிரொளிப்பில் இரண்டு முக்கிய விதிகள் உள்ளன. "
            "படுகதிர், எதிரொளிப்புக் கதிர் மற்றும் செங்குத்துக்கோடு ஆகிய மூன்றும் ஒரே தளத்தில் அமையும். "
            "மேலும் படுகோணமும் எதிரொளிப்புக் கோணமும் எப்போதும் சமமாக இருக்கும்."
        ),
        keywords=("எதிரொளிப்பு", "படுகோணம்", "படுகதிர்", "reflection"),
        question_freqs=(293.66, 329.63, 392.00, 349.23),
        answer_freqs=(261.63, 293.66, 329.63, 349.23, 392.00, 329.63),
    ),
    SampleSpec(
        sample_id="ohm",
        title_ta="ஓம் விதி",
        question_ta="ஓம் விதி என்றால் என்ன?",
        answer_ta=(
            "மாறாத வெப்பநிலையில், ஒரு கடத்தியின் வழியே பாயும் மின்னோட்டம் "
            "அதன் இரு முனைகளுக்கு இடையே உள்ள மின்னழுத்த வேறுபாட்டிற்கு நேர்விகிதத்தில் இருக்கும். "
            "இதன் சமன்பாடு V சமம் I பெருக்கல் R ஆகும்."
        ),
        keywords=("ஓம்", "மின்னோட்டம்", "மின்னழுத்த", "மின்தடை", "ohm"),
        question_freqs=(349.23, 392.00, 440.00, 392.00),
        answer_freqs=(329.63, 349.23, 392.00, 440.00, 392.00, 349.23),
    ),
    SampleSpec(
        sample_id="photosynthesis",
        title_ta="ஒளிச்சேர்க்கை",
        question_ta="ஒளிச்சேர்க்கை என்றால் என்ன?",
        answer_ta=(
            "பசுந்தாவரங்கள் சூரிய ஒளி மற்றும் பச்சையத்தின் உதவியால் "
            "கார்பன் டை ஆக்சைடு மற்றும் நீரைப் பயன்படுத்தி குளுக்கோஸ் உணவு தயாரிக்கும் நிகழ்வு ஒளிச்சேர்க்கை ஆகும். "
            "இதில் ஆக்சிஜன் வெளியிடப்படுகிறது."
        ),
        keywords=("ஒளிச்சேர்க்கை", "பச்சையம்", "குளுக்கோஸ்", "சூரிய", "photosynthesis"),
        question_freqs=(261.63, 329.63, 392.00, 523.25),
        answer_freqs=(293.66, 349.23, 440.00, 523.25, 440.00, 392.00),
    ),
)

GENERIC_FALLBACK_TEXT = (
    "உங்கள் பாடக்குறிப்புகளின் அடிப்படையில் பதில் தயாரிக்கப்பட்டது. "
    "திரையில் உள்ள விளக்கத்தைப் பார்க்கவும்."
)


def synthesize_harmonic_wav(
    path: Path,
    freqs: tuple[float, ...],
    sample_rate: int,
    syllable_s: float = 0.32,
) -> str:
    """Generate a clean, audible multi-syllable harmonic WAV clip and return its SHA-256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = bytearray()
    samples_per_syllable = int(sample_rate * syllable_s)
    gap_samples = int(sample_rate * 0.05)

    for freq in freqs:
        for i in range(samples_per_syllable):
            t = i / sample_rate
            progress = i / samples_per_syllable
            envelope = math.sin(math.pi * progress) ** 0.7
            val = (
                0.62 * math.sin(2 * math.pi * freq * t)
                + 0.25 * math.sin(2 * math.pi * (freq * 2.0) * t)
                + 0.13 * math.sin(2 * math.pi * (freq * 3.0) * t)
            ) * envelope
            pcm = max(-32767, min(32767, int(val * 14000)))
            frames.extend(struct.pack("<h", pcm))
        for _ in range(gap_samples):
            frames.extend(struct.pack("<h", 0))

    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(frames))

    return hashlib.sha256(path.read_bytes()).hexdigest()


def synthesize_sarvam_wav(
    path: Path,
    text: str,
    sample_rate: int,
    api_key: str,
    speaker: str = "ritu",
) -> str:
    """Synthesize real spoken Tamil WAV audio using Sarvam Bulbul v3."""
    url = "https://api.sarvam.ai/text-to-speech"
    headers = {"api-subscription-key": api_key, "Content-Type": "application/json"}
    body = {
        "inputs": [text],
        "target_language_code": "ta-IN",
        "speaker": speaker,
        "pace": 1.0,
        "speech_sample_rate": sample_rate,
        "enable_preprocessing": True,
        "model": "bulbul:v3",
    }
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        audios = resp.json().get("audios") or []
    if not audios:
        raise RuntimeError("Sarvam TTS returned empty audio")
    wav_bytes = base64.b64decode(audios[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(wav_bytes)
    return hashlib.sha256(wav_bytes).hexdigest()


def build_all(from_sarvam: bool = False) -> dict[str, object]:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    api_key = os.environ.get("SARVAM_API_KEY", "").strip()
    if from_sarvam and not api_key:
        raise SystemExit("SARVAM_API_KEY env var is required when using --from-sarvam")

    entries: list[dict[str, object]] = []
    for spec in SAMPLES:
        q_file = f"q_{spec.sample_id}.wav"
        a_file = f"a_{spec.sample_id}.wav"
        if from_sarvam:
            q_sha = synthesize_sarvam_wav(
                SAMPLES_DIR / q_file, spec.question_ta, sample_rate=16_000, api_key=api_key
            )
            a_sha = synthesize_sarvam_wav(
                SAMPLES_DIR / a_file, spec.answer_ta, sample_rate=24_000, api_key=api_key
            )
        else:
            q_sha = synthesize_harmonic_wav(
                SAMPLES_DIR / q_file, spec.question_freqs, sample_rate=16_000, syllable_s=0.30
            )
            a_sha = synthesize_harmonic_wav(
                SAMPLES_DIR / a_file, spec.answer_freqs, sample_rate=24_000, syllable_s=0.34
            )
        entries.append(
            {
                "id": spec.sample_id,
                "title_ta": spec.title_ta,
                "question_ta": spec.question_ta,
                "answer_ta": spec.answer_ta,
                "keywords": list(spec.keywords),
                "question_wav": q_file,
                "question_sha256": q_sha,
                "answer_wav": a_file,
                "answer_sha256": a_sha,
            }
        )

    generic_file = "a_generic.wav"
    if from_sarvam:
        synthesize_sarvam_wav(
            SAMPLES_DIR / generic_file, GENERIC_FALLBACK_TEXT, sample_rate=24_000, api_key=api_key
        )
    else:
        synthesize_harmonic_wav(
            SAMPLES_DIR / generic_file,
            (293.66, 329.63, 349.23, 392.00),
            sample_rate=24_000,
            syllable_s=0.32,
        )

    manifest = {
        "language": "ta-IN",
        "subject": "Class 10 Science",
        "voice_source": "sarvam-bulbul-v3" if from_sarvam else "synthetic-harmonic",
        "samples": entries,
        "generic_answer_wav": generic_file,
    }
    (SAMPLES_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build bundled Tamil Class 10 Science samples")
    parser.add_argument(
        "--from-sarvam",
        action="store_true",
        help="Synthesize real Tamil speech WAVs using SARVAM_API_KEY from env",
    )
    args = parser.parse_args()
    result = build_all(from_sarvam=args.from_sarvam)
    print(
        f"Built {len(result['samples'])} Tamil Class 10 Science samples "
        f"({result['voice_source']}) in {SAMPLES_DIR}"
    )
