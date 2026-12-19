"""Phase 0 smoke test for the Sarvam API (STT, TTS, chat).

Run from the ``backend`` directory:

    python scripts/sarvam_smoke.py                 # TTS -> STT round trip + chat
    python scripts/sarvam_smoke.py --audio clip.wav  # also transcribe your own recording

Reads SARVAM_API_KEY from the environment or from a repo-root ``.env`` file.
The key is never printed. Output audio is written to ``scripts/_smoke_out/``
(git-ignored).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

import httpx

BASE = "https://api.sarvam.ai"
OUT_DIR = Path(__file__).parent / "_smoke_out"
TIMEOUT = httpx.Timeout(30.0)

# (language_code, text) pairs spoken through TTS, then fed back through STT
# with language auto-detect to check detection works.
SAMPLES = [
    ("hi-IN", "ट्रेन बारह हज़ार छह सौ सत्ताईस अभी नागपुर के पास है और बीस मिनट देरी से चल रही है।"),
    ("te-IN", "మీ రైలు ఇరవై నిమిషాలు ఆలస్యంగా నడుస్తోంది."),
    ("ta-IN", "உங்கள் ரயில் இருபது நிமிடங்கள் தாமதமாக ஓடுகிறது."),
    ("en-IN", "Your train is running twenty minutes late."),
]


def load_key() -> str:
    key = os.environ.get("SARVAM_API_KEY", "").strip()
    if not key:
        for env_path in (Path(__file__).resolve().parents[2] / ".env", Path(".env")):
            if env_path.is_file():
                for line in env_path.read_text(encoding="utf-8").splitlines():
                    if line.startswith("SARVAM_API_KEY="):
                        key = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break
            if key:
                break
    if not key:
        sys.exit("SARVAM_API_KEY not found. Set it in the environment or in the repo-root .env file.")
    return key


def fail(step: str, resp: httpx.Response) -> None:
    print(f"  FAIL {step}: HTTP {resp.status_code} {resp.text[:300]}")


def tts(client: httpx.Client, lang: str, text: str) -> bytes | None:
    t0 = time.perf_counter()
    r = client.post(
        f"{BASE}/text-to-speech",
        json={"text": text, "language_code": lang, "model": "bulbul:v3", "speaker": "priya",
              "speech_sample_rate": 16000},
    )
    if r.status_code != 200:
        fail("TTS", r)
        return None
    audio = base64.b64decode("".join(r.json()["audios"]))
    print(f"  TTS ok  {len(audio):>7} bytes  {time.perf_counter() - t0:.2f}s")
    return audio


def stt(client: httpx.Client, audio: bytes, filename: str, language: str = "unknown") -> dict | None:
    t0 = time.perf_counter()
    r = client.post(
        f"{BASE}/speech-to-text",
        files={"file": (filename, audio)},
        data={"model": "saaras:v4", "mode": "transcribe", "language_code": language},
    )
    if r.status_code != 200:
        fail("STT", r)
        return None
    body = r.json()
    print(f"  STT ok  lang={body.get('language_code')} p={body.get('language_probability')}  "
          f"{time.perf_counter() - t0:.2f}s")
    print(f"  transcript: {body.get('transcript')}")
    return body


def chat(client: httpx.Client) -> None:
    t0 = time.perf_counter()
    r = client.post(
        f"{BASE}/v1/chat/completions",
        json={
            "model": "sarvam-105b-conversations",
            "temperature": 0.1,
            "max_tokens": 200,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": (
                    "Extract the intent from a railway passenger query. Reply with JSON only: "
                    '{"intent": "train_status|train_delay|connection_risk|alternatives|unknown", '
                    '"train_number": string|null, "from_station": string|null, "to_station": string|null}')},
                {"role": "user", "content": "मेरी ट्रेन 12627 कहाँ है?"},
            ],
        },
    )
    if r.status_code != 200:
        fail("CHAT", r)
        return
    content = r.json()["choices"][0]["message"]["content"]
    print(f"  CHAT ok  {time.perf_counter() - t0:.2f}s")
    print(f"  reply: {content}")
    try:
        json.loads(content)
        print("  reply is valid JSON")
    except (TypeError, ValueError):
        print("  WARNING: reply is not valid JSON; the parser needs a fallback")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", help="Path to your own recording to transcribe")
    args = parser.parse_args()

    OUT_DIR.mkdir(exist_ok=True)
    key = load_key()
    with httpx.Client(headers={"api-subscription-key": key}, timeout=TIMEOUT) as client:
        for lang, text in SAMPLES:
            print(f"[{lang}] {text}")
            audio = tts(client, lang, text)
            if audio is None:
                continue
            (OUT_DIR / f"{lang}.wav").write_bytes(audio)
            stt(client, audio, f"{lang}.wav")

        print("[chat] intent extraction")
        chat(client)

        if args.audio:
            path = Path(args.audio)
            print(f"[your audio] {path}")
            stt(client, path.read_bytes(), path.name)


if __name__ == "__main__":
    main()
