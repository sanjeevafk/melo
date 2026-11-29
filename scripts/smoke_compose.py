from __future__ import annotations

import base64
import io
import json
import os
import socket
import subprocess
import sys
import time
import wave
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def _pick_host_port() -> int:
    requested = os.environ.get("MELO_SMOKE_PORT", "").strip()
    if requested:
        return int(requested)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if probe.connect_ex(("127.0.0.1", 8000)) != 0:
            return 8000
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _compose_env() -> dict[str, str]:
    env = dict(os.environ)
    # Guarantee fallback mode even when a local .env contains SARVAM_API_KEY.
    env["SARVAM_API_KEY"] = ""
    if "DOCKER_HOST" not in env:
        probe = subprocess.run(
            ["docker", "info"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if probe.returncode != 0:
            podman_sock = Path(f"/run/user/{os.getuid()}/podman/podman.sock")
            if podman_sock.exists():
                env["DOCKER_HOST"] = f"unix://{podman_sock}"
                env.setdefault("COMPOSE_BAKE", "false")
    return env


def _run_compose(args: list[str], env: dict[str, str]) -> None:
    subprocess.run(
        ["docker", "compose", "--env-file", "/dev/null", *args],
        cwd=ROOT,
        env=env,
        check=True,
    )


def _wait_for_health(
    client: httpx.Client, base_url: str, timeout_s: float = 90.0
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_s
    last_error: str | None = None
    while time.monotonic() < deadline:
        try:
            resp = client.get(f"{base_url}/api/health", timeout=4.0)
            if resp.status_code == 200:
                payload = resp.json()
                if payload.get("ready"):
                    return payload
        except Exception as exc:
            last_error = str(exc)
        time.sleep(2.0)
    raise RuntimeError(f"Service did not become healthy within {timeout_s}s: {last_error}")


def main() -> int:
    env = _compose_env()
    host_port = _pick_host_port()
    env["MELO_HOST_PORT"] = str(host_port)
    base_url = os.environ.get("MELO_SMOKE_URL", f"http://127.0.0.1:{host_port}").rstrip("/")
    print(
        f"Starting docker compose stack in fallback mode on port {host_port} "
        "(SARVAM_API_KEY unset)..."
    )
    try:
        _run_compose(["up", "-d", "--build"], env)

        with httpx.Client(timeout=30.0) as client:
            health = _wait_for_health(client, base_url)
            print(f"Health OK: {health}")
            assert health["mode"] == "fallback", f"Expected fallback mode, got {health['mode']}"
            assert health["language"] == "ta-IN"

            spa = client.get(f"{base_url}/")
            assert spa.status_code == 200 and (
                "melo" in spa.text.casefold() or '<div id="root">' in spa.text
            )

            # Upload a Tamil Class 10 Science note to verify student-uploaded-notes flow
            note_bytes = (
                "# ஒளியியல் மற்றும் ஓம் விதி\n\n"
                "மாறாத வெப்பநிலையில், ஒரு கடத்தியின் வழியே பாயும் மின்னோட்டம் (I) "
                "அதன் மின்னழுத்த வேறுபாட்டிற்கு (V) நேர்விகிதத்தில் இருக்கும் (V = I × R).\n"
            ).encode()
            upload_resp = client.post(
                f"{base_url}/api/upload",
                data={"title": "Smoke Test Tamil Notes"},
                files={"audio": ("smoke_notes.txt", note_bytes, "text/plain")},
            )
            assert upload_resp.status_code == 200, upload_resp.text
            uploaded = upload_resp.json()
            book_id = uploaded["id"]
            print(f"Uploaded notes indexed: id={book_id}, chunks={len(uploaded['chunks'])}")

            # Fetch bundled Tamil sample audio ("ஓம் விதி என்றால் என்ன?")
            samples = client.get(f"{base_url}/api/samples").json()
            ohm_sample = next((s for s in samples if s["id"] == "ohm"), samples[0])
            audio_resp = client.get(f"{base_url}{ohm_sample['audio_url']}")
            assert audio_resp.status_code == 200
            assert audio_resp.content[:4] == b"RIFF"

            # Execute core voice flow: audio in -> transcript -> note retrieval -> spoken WAV out
            voice_resp = client.post(
                f"{base_url}/api/voice-query",
                data={"book_id": book_id, "sample_id": ohm_sample["id"]},
                files={"audio": (f"{ohm_sample['id']}.wav", audio_resp.content, "audio/wav")},
            )
            assert voice_resp.status_code == 200, voice_resp.text

            events = [json.loads(line) for line in voice_resp.text.splitlines() if line.strip()]
            by_type = {ev["type"]: ev for ev in events}
            for required in ("transcript", "context", "answer", "audio", "done"):
                assert required in by_type, f"Missing event {required} in {list(by_type)}"

            transcript = by_type["transcript"]["text"]
            retrieved = by_type["context"]["retrieved"]
            answer = by_type["answer"]["text"]
            assert transcript.strip(), "Empty transcript"
            assert len(retrieved) >= 1, "Expected at least one retrieved note chunk"
            assert answer.strip(), "Empty answer"

            wav_bytes = base64.b64decode(by_type["audio"]["wav_b64"])
            assert wav_bytes[:4] == b"RIFF" and wav_bytes[8:12] == b"WAVE"
            with wave.open(io.BytesIO(wav_bytes), "rb") as wav_in:
                frames = wav_in.getnframes()
                rate = wav_in.getframerate()
                duration_s = frames / max(1, rate)
                assert frames > 0 and duration_s >= 0.5, f"Invalid WAV duration: {duration_s}s"

            print(f"Transcript: {transcript}")
            print(f"Retrieved chunks: {len(retrieved)}")
            print(f"Answer: {answer}")
            print(f"Spoken WAV: {len(wav_bytes)} bytes, {rate} Hz, {duration_s:.2f}s")

            # Verify pre-baked offline ONNX TTS -> Shruti STT -> RAG -> ONNX TTS end-to-end
            tts_resp = client.post(
                f"{base_url}/api/tts",
                json={"text": "ஓம் விதி என்றால் என்ன?"},
            )
            assert tts_resp.status_code == 200, tts_resp.text
            tts_wav = tts_resp.content
            assert tts_wav[:4] == b"RIFF" and tts_wav[8:12] == b"WAVE"
            with wave.open(io.BytesIO(tts_wav), "rb") as tts_in:
                tts_rate = tts_in.getframerate()
                tts_dur = tts_in.getnframes() / max(1, tts_rate)
                assert tts_dur >= 0.8, f"Offline TTS clip too short: {tts_dur}s"

            offline_voice_resp = client.post(
                f"{base_url}/api/voice-query",
                data={"book_id": book_id},
                files={"audio": ("mic_offline.wav", tts_wav, "audio/wav")},
            )
            assert offline_voice_resp.status_code == 200, offline_voice_resp.text
            off_events = [
                json.loads(line)
                for line in offline_voice_resp.text.splitlines()
                if line.strip()
            ]
            off_by_type = {ev["type"]: ev for ev in off_events}
            for required in ("transcript", "context", "answer", "audio", "done"):
                assert required in off_by_type, (
                    f"Missing offline event {required} in {list(off_by_type)}"
                )

            off_transcript = off_by_type["transcript"]["text"]
            off_retrieved = off_by_type["context"]["retrieved"]
            off_wav = base64.b64decode(off_by_type["audio"]["wav_b64"])
            assert "விதி" in off_transcript or "ஓம்" in off_transcript, (
                f"Expected offline STT to recognize Tamil question, got: {off_transcript!r}"
            )
            assert len(off_retrieved) >= 1, "Expected offline STT query to match note chunks"
            with wave.open(io.BytesIO(off_wav), "rb") as off_in:
                off_rate = off_in.getframerate()
                off_dur = off_in.getnframes() / max(1, off_rate)
                assert off_in.getnframes() > 0 and off_dur >= 0.8

            print(
                f"Offline model E2E OK: tts_in=({tts_rate} Hz, {tts_dur:.2f}s) -> "
                f"stt={off_transcript!r} -> out=({len(off_wav)} B, {off_rate} Hz, {off_dur:.2f}s)"
            )
            print("SMOKE TEST PASSED")
        return 0
    finally:
        print("Tearing down docker compose stack...")
        subprocess.run(
            ["docker", "compose", "down", "-v", "--remove-orphans"],
            cwd=ROOT,
            env=env,
            check=False,
        )


if __name__ == "__main__":
    sys.exit(main())
