"""Thin Sarvam AI client: speech-to-text, chat (JSON), and text-to-speech.

The API key is read from ``SARVAM_API_KEY`` and is never logged.
"""
from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path
import sys
import threading
from dataclasses import dataclass

import httpx

logger = logging.getLogger("raileta.sarvam")

BASE_URL = "https://api.sarvam.ai"
STT_MODEL = "saaras:v4"
CHAT_MODEL = "sarvam-105b-conversations"
TTS_MODEL = "bulbul:v3"
TTS_SPEAKER = "priya"
TTS_SAMPLE_RATE = 16000

# Languages that have a Bulbul voice. STT understands more languages than this.
TTS_LANGUAGES = frozenset(
    {"bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN"}
)

_STT_MAX_KEYTERMS = 50
_STT_MAX_KEYTERM_LEN = 64


class SarvamError(Exception):
    """A Sarvam call failed. ``status`` is the HTTP status, or None for network errors."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status

    @property
    def is_client_error(self) -> bool:
        """True when Sarvam rejected our input (bad audio, too long), not an outage."""
        return self.status is not None and 400 <= self.status < 500 and self.status not in (402, 403, 429)


@dataclass(frozen=True)
class Transcription:
    transcript: str
    language_code: str | None
    language_probability: float | None


class SarvamClient:
    def __init__(self, api_key: str, *, timeout_seconds: float = 6.5) -> None:
        self._client = httpx.Client(
            base_url=BASE_URL,
            headers={"api-subscription-key": api_key},
            timeout=httpx.Timeout(timeout_seconds, connect=3.0),
        )

    def _post(self, path: str, **kwargs) -> dict:
        last_error: SarvamError | None = None
        for _attempt in range(2):
            try:
                resp = self._client.post(path, **kwargs)
            except httpx.TimeoutException as exc:
                last_error = SarvamError(f"timeout calling {path}: {type(exc).__name__}")
                break  # Retrying after a timeout risks breaching the 29s API Gateway/Lambda cap.
            except httpx.HTTPError as exc:
                last_error = SarvamError(f"network error calling {path}: {type(exc).__name__}")
                continue
            if resp.status_code == 200:
                return resp.json()
            last_error = SarvamError(f"{path} returned HTTP {resp.status_code}", resp.status_code)
            if resp.status_code < 500:
                break  # Retrying a 4xx will not help.
        logger.warning("sarvam call failed path=%s status=%s", path, getattr(last_error, "status", None))
        raise last_error  # type: ignore[misc]

    def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        content_type: str,
        language_code: str = "unknown",
        keyterms: list[str] | None = None,
    ) -> Transcription:
        data: dict[str, str] = {"model": STT_MODEL, "mode": "transcribe", "language_code": language_code}
        terms = [t[:_STT_MAX_KEYTERM_LEN] for t in (keyterms or []) if t][:_STT_MAX_KEYTERMS]
        if terms:
            data["keyterms"] = json.dumps(terms, ensure_ascii=False)
        body = self._post(
            "/speech-to-text",
            files={"file": (filename, audio, content_type)},
            data=data,
        )
        return Transcription(
            transcript=(body.get("transcript") or "").strip(),
            language_code=body.get("language_code"),
            language_probability=body.get("language_probability"),
        )

    def chat(self, system: str, user: str, *, json_mode: bool = False, max_tokens: int = 300) -> str:
        payload: dict = {
            "model": CHAT_MODEL,
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        body = self._post("/v1/chat/completions", json=payload)
        try:
            return (body["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise SarvamError("chat response had an unexpected shape") from exc

    def synthesize(self, text: str, language_code: str) -> bytes:
        body = self._post(
            "/text-to-speech",
            json={
                "text": text[:2500],
                "language_code": language_code,
                "model": TTS_MODEL,
                "speaker": TTS_SPEAKER,
                "speech_sample_rate": TTS_SAMPLE_RATE,
            },
        )
        try:
            return base64.b64decode("".join(body["audios"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise SarvamError("tts response had an unexpected shape") from exc


_CLIENT_CACHE: dict[str, SarvamClient] = {}
_CLIENT_LOCK = threading.Lock()


def _read_local_dotenv_sarvam_key() -> str:
    """Read SARVAM_API_KEY from repo-root .env during local uvicorn runs (never in Lambda/pytest)."""
    if "pytest" in sys.modules or os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "").strip():
        return ""
    candidates = (
        Path(__file__).resolve().parents[3] / ".env",
        Path.cwd() / ".env",
    )
    for env_path in candidates:
        try:
            if not env_path.is_file():
                continue
            for line in env_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped.startswith("SARVAM_API_KEY="):
                    val = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                    if val:
                        return val
        except OSError:
            continue
    return ""


def get_sarvam_client() -> SarvamClient | None:
    """FastAPI dependency. Returns None when no key is configured."""
    key = os.environ.get("SARVAM_API_KEY", "").strip() or _read_local_dotenv_sarvam_key()
    if not key:
        return None
    with _CLIENT_LOCK:
        client = _CLIENT_CACHE.get(key)
        if client is None:
            client = _CLIENT_CACHE[key] = SarvamClient(key)
        return client
