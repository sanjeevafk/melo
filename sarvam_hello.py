from __future__ import annotations

import os
from pathlib import Path

from sarvamai import SarvamAI


def _load_dotenv() -> None:
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def main() -> None:
    _load_dotenv()
    api_key = os.environ.get("SARVAM_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("SARVAM_API_KEY is not set. Paste your key into .env first.")

    client = SarvamAI(api_subscription_key=api_key)
    response = client.chat.completions(
        model="sarvam-105b-conversations",
        messages=[
            {
                "role": "user",
                "content": "வணக்கம்! ஒரு வரியில் உன்னை அறிமுகப்படுத்து.",
            }
        ],
    )
    print(response.choices[0].message.content)


if __name__ == "__main__":
    main()
