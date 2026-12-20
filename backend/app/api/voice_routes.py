"""POST /v1/voice/query: spoken question in, spoken answer out (Sarvam STT, chat, TTS)."""
from __future__ import annotations

import base64
import logging
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from app.api.routes import (
    _http_error,
    _load_updates_for_route,
    get_journey,
    get_journey_repository,
)
from app.db import JourneyRepository
from app.schemas import JourneyPlanResponse, TrainUpdatesResponse
from app.schemas.voice import VoiceQueryResponse, VoiceTextQueryRequest
from app.services.data_provider import DataProviderError
from app.services.sarvam_client import TTS_LANGUAGES, SarvamClient, SarvamError, get_sarvam_client
from app.services.voice_answer import build_facts, phrase_answer_for_voice, template_answer
from app.services.voice_intent import extract_intent, extract_intent_offline, resolve_station_in_journey

logger = logging.getLogger("raileta.voice")

voice_router = APIRouter()

_MIN_AUDIO_BYTES = 200
_AUDIO_EXTENSIONS = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/x-m4a": "m4a",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/aac": "aac",
}
_LANGUAGE_PATTERN = r"^(unknown|[a-z]{2,3}-IN)$"
_JOURNEY_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
_STT_KEYTERM_LIMIT = 50


async def read_audio_body(request: Request) -> bytes:
    """Read the raw request body (the size cap is enforced by PayloadSizeLimitMiddleware)."""
    return await request.body()


def _base_content_type(request: Request) -> str:
    return request.headers.get("content-type", "").split(";")[0].strip().lower()


def _keyterms(journey: JourneyPlanResponse | None) -> list[str]:
    if journey is None:
        return []
    terms = [journey.train_id]
    terms += [s.station_name for s in journey.sections]
    return list(dict.fromkeys(terms))[:_STT_KEYTERM_LIMIT]


def _resolve_transcript_response(
    *,
    transcript: str,
    lang: str,
    pending_intent: Literal["catch_up"] | None,
    journey: JourneyPlanResponse | None,
    sarvam: SarvamClient | None,
    warnings: list[str],
) -> VoiceQueryResponse:
    train_id: str | None = None
    if not transcript.strip():
        intent = "unknown"
        facts = {"kind": "unknown"}
        answer = template_answer(facts, lang)
        tts_lang = "hi-IN" if lang == "hi-IN" else "en-IN"
    else:
        parsed = (
            extract_intent(sarvam, transcript, pending_intent=pending_intent, journey=journey)
            if sarvam is not None
            else extract_intent_offline(transcript, pending_intent=pending_intent, journey=journey)
        )
        intent = parsed.intent
        is_status = intent in ("train_status", "train_delay")
        if is_status:
            train_id = (
                None
                if parsed.unresolved_name
                else (parsed.train_number or (journey.train_id if journey else None))
            )
        elif intent in ("connection_risk", "alternatives", "catch_up") and journey is not None:
            train_id = journey.train_id
        updates: TrainUpdatesResponse | None = None
        if is_status and train_id:
            try:
                updates = _load_updates_for_route(train_id)
            except DataProviderError:
                updates = None
        missed_station_code: str | None = None
        missed_station_spoken: str | None = None
        if intent == "catch_up" and journey is not None and parsed.station_name:
            missed_station_spoken = parsed.station_name
            missed_station_code = resolve_station_in_journey(parsed.station_name, journey)
        facts = build_facts(
            intent,
            journey=journey,
            updates=updates,
            train_id=train_id,
            missed_station_code=missed_station_code,
            missed_station_spoken=missed_station_spoken,
        )
        if sarvam is not None:
            answer, tts_lang = phrase_answer_for_voice(sarvam, facts, lang)
        else:
            answer = template_answer(facts, lang)
            tts_lang = "hi-IN" if lang == "hi-IN" else "en-IN"

    audio_b64: str | None = None
    audio_mime: str | None = None
    if sarvam is not None:
        if lang in TTS_LANGUAGES:
            try:
                audio_b64 = base64.b64encode(sarvam.synthesize(answer, tts_lang)).decode("ascii")
                audio_mime = "audio/wav"
            except SarvamError:
                warnings.append("TTS_UNAVAILABLE")
        else:
            warnings.append("NO_VOICE_FOR_LANGUAGE")

    return VoiceQueryResponse(
        transcript=transcript,
        language_code=lang,
        intent=intent,
        answer_text=answer,
        audio_base64=audio_b64,
        audio_mime_type=audio_mime,
        journey_id=journey.journey_id if journey else None,
        train_id=train_id,
        data_source=facts.get("data_source"),
        awaiting=(
            "missed_station"
            if facts["kind"] in ("ask_missed_station", "unknown_missed_station")
            else None
        ),
        warnings=warnings,
    )


@voice_router.post("/v1/voice/ask-text", response_model=VoiceQueryResponse)
def voice_ask_text(
    body: VoiceTextQueryRequest,
    sarvam: SarvamClient | None = Depends(get_sarvam_client),
    repo: JourneyRepository = Depends(get_journey_repository),
) -> VoiceQueryResponse:
    """Text fallback for Voice Assistant chips & environments without mic/speech API key."""
    journey: JourneyPlanResponse | None = get_journey(body.journey_id, repo) if body.journey_id else None
    text = body.text.strip()
    if body.language == "unknown":
        # Detect Devanagari script for Hindi fallback when language is Auto-detect
        lang = "hi-IN" if any("\u0900" <= ch <= "\u097f" for ch in text) else "en-IN"
    else:
        lang = body.language
    warnings = [] if sarvam is not None else ["TEXT_FALLBACK_NO_SPEECH_KEY"]
    return _resolve_transcript_response(
        transcript=text,
        lang=lang,
        pending_intent=body.pending_intent,
        journey=journey,
        sarvam=sarvam,
        warnings=warnings,
    )


@voice_router.post("/v1/voice/query", response_model=VoiceQueryResponse)
def voice_query(
    request: Request,
    audio: Annotated[bytes, Depends(read_audio_body)],
    language: Annotated[str, Query(pattern=_LANGUAGE_PATTERN)] = "unknown",
    journey_id: Annotated[str | None, Query(pattern=_JOURNEY_ID_PATTERN)] = None,
    pending_intent: Annotated[Literal["catch_up"] | None, Query()] = None,
    sarvam: SarvamClient | None = Depends(get_sarvam_client),
    repo: JourneyRepository = Depends(get_journey_repository),
) -> VoiceQueryResponse:
    started = time.perf_counter()
    if sarvam is None:
        raise _http_error(503, "VOICE_UNAVAILABLE", "Voice assistant is not configured.")

    content_type = _base_content_type(request)
    extension = _AUDIO_EXTENSIONS.get(content_type)
    if extension is None:
        raise _http_error(415, "UNSUPPORTED_AUDIO_TYPE", "Send audio as webm, ogg, mp4, mp3, wav or aac.")
    if len(audio) < _MIN_AUDIO_BYTES:
        raise _http_error(400, "EMPTY_AUDIO", "No audio was received.")

    journey: JourneyPlanResponse | None = get_journey(journey_id, repo) if journey_id else None
    warnings: list[str] = []

    try:
        heard = sarvam.transcribe(
            audio,
            filename=f"query.{extension}",
            content_type=content_type,
            language_code=language,
            keyterms=_keyterms(journey),
        )
    except SarvamError as exc:
        if exc.is_client_error:
            raise _http_error(
                422, "VOICE_AUDIO_REJECTED", "The audio could not be processed. Keep it under 30 seconds."
            ) from exc
        raise _http_error(502, "VOICE_UPSTREAM_ERROR", "Speech service is unavailable. Try again.") from exc

    lang = (heard.language_code or "en-IN") if language == "unknown" else language
    resp = _resolve_transcript_response(
        transcript=heard.transcript,
        lang=lang,
        pending_intent=pending_intent,
        journey=journey,
        sarvam=sarvam,
        warnings=warnings,
    )
    logger.info(
        "voice_query intent=%s lang=%s audio=%s ms=%d",
        resp.intent,
        lang,
        resp.audio_base64 is not None,
        (time.perf_counter() - started) * 1000,
    )
    return resp
