"""Build the facts for a voice answer from our own data, then phrase them in the user's language.

Facts always come from RailETA services. The chat model only phrases them, and its output is
rejected in favour of a fixed template if it drops any number from the facts.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import timedelta, timezone
from typing import Any

from app.schemas import JourneyPlanResponse, SourceType, TrainUpdatesResponse
from app.schemas.voice import VoiceIntentName
from app.services.data_provider import load_routes_fixture
from app.services.sarvam_client import SarvamClient, SarvamError
from app.services.voice_intent import to_ascii_digits

logger = logging.getLogger("raileta.voice")

_IST = timezone(timedelta(hours=5, minutes=30))

LANGUAGE_NAMES = {
    "hi-IN": "Hindi", "en-IN": "English", "bn-IN": "Bengali", "gu-IN": "Gujarati",
    "kn-IN": "Kannada", "ml-IN": "Malayalam", "mr-IN": "Marathi", "od-IN": "Odia",
    "pa-IN": "Punjabi", "ta-IN": "Tamil", "te-IN": "Telugu", "ur-IN": "Urdu",
    "as-IN": "Assamese", "ne-IN": "Nepali",
}

_NUMBER_KEYS = ("delay_minutes", "destination_delay_minutes", "buffer_p50_minutes")


def build_facts(
    intent: VoiceIntentName,
    *,
    journey: JourneyPlanResponse | None,
    updates: TrainUpdatesResponse | None,
    train_id: str | None,
) -> dict[str, Any]:
    """Collect the facts needed to answer ``intent``. Pure; no network calls."""
    if intent == "unknown":
        return {"kind": "unknown"}

    if intent in ("train_status", "train_delay"):
        if (
            journey is not None
            and journey.train_id == train_id
            and journey.sections
            and (journey.source.type == SourceType.SIMULATED or updates is None or not updates.updates)
        ):
            first_sec = journey.sections[0]
            last_sec = journey.sections[-1]
            return {
                "kind": "train_status",
                "train": journey.train_id,
                "last_station": first_sec.station_code,
                "delay_minutes": first_sec.delay_minutes_p50,
                "destination": journey.destination_station,
                "destination_delay_minutes": last_sec.delay_minutes_p50,
                "simulated": journey.source.type == SourceType.SIMULATED,
                "data_source": journey.source.type.value,
            }
        if updates is None or not updates.updates:
            route = load_routes_fixture()["routes"].get(train_id) if train_id else None
            if route is not None and not str(train_id).startswith("DEMO-"):
                return {
                    "kind": "no_live_updates",
                    "train": train_id,
                    "train_name": route["train_name"],
                    "origin": route["origin_station"],
                    "destination": route["destination_station"],
                    "data_source": SourceType.HISTORICAL.value,
                }
            return {"kind": "train_not_found", "train": train_id}
        latest = max(updates.updates, key=lambda u: u.observed_at)
        facts: dict[str, Any] = {
            "kind": "train_status",
            "train": updates.train_id,
            "last_station": latest.station_code,
            "delay_minutes": latest.delay_minutes,
            "simulated": updates.source_type == SourceType.SIMULATED,
            "data_source": updates.source_type.value,
        }
        if journey is not None and journey.train_id == updates.train_id and journey.sections:
            facts["destination"] = journey.destination_station
            facts["destination_delay_minutes"] = journey.sections[-1].delay_minutes_p50
        return facts

    if journey is None:
        return {"kind": "need_journey"}
    simulated = journey.source.type == SourceType.SIMULATED
    base = {"simulated": simulated, "data_source": journey.source.type.value, "train": journey.train_id}

    if intent == "connection_risk":
        if journey.connection is None:
            return {"kind": "no_connection", **base}
        c = journey.connection
        return {
            "kind": "connection_risk",
            "risk": c.risk_band.value,
            "buffer_p50_minutes": c.buffer_p50_minutes,
            "buffer_p90_minutes": c.buffer_p90_minutes,
            **base,
        }

    # alternatives
    if not journey.alternatives:
        return {"kind": "no_alternatives", **base}
    return {
        "kind": "alternatives",
        "options": [
            {"train": a.train_name, "departs_ist": a.departure_at.astimezone(_IST).strftime("%H:%M")}
            for a in journey.alternatives[:2]
        ],
        **base,
    }


def required_numbers(facts: dict[str, Any]) -> list[str]:
    """Numbers (as ASCII strings) that a faithful answer must contain."""
    numbers = [
        str(abs(int(facts[k])))
        for k in _NUMBER_KEYS
        if isinstance(facts.get(k), int) and not isinstance(facts.get(k), bool) and facts[k] != 0
    ]
    if facts.get("kind") in ("train_status", "no_live_updates") and facts.get("train") and str(facts["train"]).isdigit():
        numbers.append(str(facts["train"]))
    return numbers


def _late_en(d: int) -> str:
    if d > 0:
        return f"{d} minutes late"
    if d < 0:
        return f"{-d} minutes early"
    return "on time"


def _late_hi(d: int) -> str:
    if d > 0:
        return f"{d} मिनट देरी से"
    if d < 0:
        return f"{-d} मिनट पहले"
    return "समय पर"


_RISK_EN = {
    "SAFE": "Your connection looks safe.",
    "AT_RISK": "Your connection is at risk.",
    "HIGH_RISK": "You are likely to miss your connection.",
    "DEPARTED": "Your connecting train has already departed.",
}
_RISK_HI = {
    "SAFE": "आपका कनेक्शन सुरक्षित लग रहा है।",
    "AT_RISK": "आपके कनेक्शन को खतरा है।",
    "HIGH_RISK": "आपकी कनेक्टिंग ट्रेन छूटने की संभावना है।",
    "DEPARTED": "आपकी कनेक्टिंग ट्रेन निकल चुकी है।",
}


def template_answer(facts: dict[str, Any], language_code: str | None) -> str:
    """Deterministic fallback answer. Hindi and English only; other languages get English."""
    hi = language_code == "hi-IN"
    kind = facts["kind"]
    sim = (" (सिमुलेटेड डेटा)" if hi else " (simulated data)") if facts.get("simulated") else ""

    if kind == "train_status":
        if hi:
            text = f"ट्रेन {facts['train']} {facts['last_station']} पर थी और {_late_hi(facts['delay_minutes'])} चल रही है।"
            if "destination_delay_minutes" in facts:
                text += f" {facts['destination']} पर अनुमान: {_late_hi(facts['destination_delay_minutes'])}।"
        else:
            text = f"Train {facts['train']} was last seen at {facts['last_station']}, running {_late_en(facts['delay_minutes'])}."
            if "destination_delay_minutes" in facts:
                text += f" Expected at {facts['destination']}: {_late_en(facts['destination_delay_minutes'])}."
        return text + sim
    if kind == "no_live_updates":
        if hi:
            return (
                f"ट्रेन {facts['train']} ({facts['train_name']}) {facts['origin']} से "
                f"{facts['destination']} के बीच चलती है, लेकिन अभी कोई लाइव अपडेट उपलब्ध नहीं है।"
            )
        return (
            f"Train {facts['train']} ({facts['train_name']}) runs from {facts['origin']} to "
            f"{facts['destination']}, but no live delay updates are available right now."
        )
    if kind == "train_not_found":
        return "मुझे इस ट्रेन की जानकारी नहीं मिली।" if hi else "I could not find information for that train."
    if kind == "connection_risk":
        band = (_RISK_HI if hi else _RISK_EN)[facts["risk"]]
        buf = int(facts["buffer_p50_minutes"])
        if buf < 0:
            tail = (
                f" कनेक्शन बफर {-buf} मिनट कम है।"
                if hi
                else f" Connection buffer is short by {-buf} minutes."
            )
        else:
            tail = f" बफर {buf} मिनट।" if hi else f" Expected buffer is {buf} minutes."
        return band + tail + sim
    if kind == "no_connection":
        return "इस यात्रा में कोई कनेक्टिंग ट्रेन नहीं जोड़ी गई है।" if hi else "No connecting train was added to this journey."
    if kind == "alternatives":
        listing = ", ".join(f"{o['train']} {o['departs_ist']}" for o in facts["options"])
        return (f"विकल्प: {listing}।" if hi else f"Alternatives: {listing}.") + sim
    if kind == "no_alternatives":
        return "अभी कोई वैकल्पिक ट्रेन नहीं मिली।" if hi else "No alternative trains are available right now."
    if kind == "need_journey":
        return (
            "पहले अपनी यात्रा की योजना बनाइए, फिर मैं कनेक्शन के बारे में बता सकता हूँ।"
            if hi
            else "Please plan your journey first, then I can answer about connections and alternatives."
        )
    return (
        "माफ़ कीजिए, मैं समझ नहीं पाया। ट्रेन नंबर के साथ पूछिए, जैसे 12627 कहाँ है?"
        if hi
        else "Sorry, I didn't understand. Try asking where a train is, for example: where is train 12627?"
    )


_PHRASE_SYSTEM = (
    "You are a railway assistant speaking aloud. Using ONLY the JSON facts, answer the passenger in "
    "{language}, in at most 30 words, in plain spoken sentences. Write every number as ASCII digits. "
    "Never add facts that are not in the JSON. If simulated is true, say briefly that the data is simulated. "
    "Output the answer text only."
)


def _numbers_present(answer: str, numbers: list[str]) -> bool:
    ascii_answer = to_ascii_digits(answer)
    return all(re.search(rf"(?<!\d){re.escape(n)}(?!\d)", ascii_answer) for n in numbers)


def phrase_answer_for_voice(
    client: SarvamClient, facts: dict[str, Any], language_code: str | None
) -> tuple[str, str]:
    """Phrase facts in ``language_code`` and return ``(answer_text, tts_language_code)``.

    Falls back to a deterministic Hindi/English template if the LLM fails or drops numbers;
    when that fallback produces English for another regional language, ``tts_language_code``
    is ``"en-IN"`` so TTS speaks English clearly.
    """
    fallback = template_answer(facts, language_code)
    fallback_tts_lang = "hi-IN" if language_code == "hi-IN" else "en-IN"
    if facts["kind"] in ("unknown", "need_journey"):
        return fallback, fallback_tts_lang
    language = LANGUAGE_NAMES.get(language_code or "", "English")
    try:
        text = client.chat(
            _PHRASE_SYSTEM.format(language=language),
            json.dumps(facts, ensure_ascii=False),
            max_tokens=160,
        )
    except SarvamError:
        return fallback, fallback_tts_lang
    if not text or len(text) > 600 or not _numbers_present(text, required_numbers(facts)):
        logger.info("phrased answer rejected; using template kind=%s", facts["kind"])
        return fallback, fallback_tts_lang
    return text, (language_code or "en-IN")


def phrase_answer(client: SarvamClient, facts: dict[str, Any], language_code: str | None) -> str:
    """Ask the model to phrase the facts; use the template if the result is unusable."""
    text, _ = phrase_answer_for_voice(client, facts, language_code)
    return text
