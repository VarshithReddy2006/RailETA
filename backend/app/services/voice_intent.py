"""Turn a transcript into a structured railway intent."""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from functools import lru_cache
from typing import get_args

from pydantic import BaseModel, ValidationError

from app.schemas import JourneyPlanResponse
from app.schemas.voice import VoiceIntentName
from app.services.data_provider import load_routes_fixture
from app.services.sarvam_client import SarvamClient, SarvamError

logger = logging.getLogger("raileta.voice")

_INTENTS = tuple(get_args(VoiceIntentName))
# Five digits, optionally split by single spaces, commas or hyphens ("12302", "1 2 3 0 2", "12 302").
_TRAIN_NUMBER_RE = re.compile(r"(?<!\d)((?:\d[ ,-]?){4}\d)(?!\d)")
# Words too common in train names to identify one.
_GENERIC_NAME_WORDS = frozenset(
    {"express", "superfast", "super", "fast", "special", "passenger", "mail", "train", "demo", "the", "exp", "sf"}
)
_GENERIC_STATION_WORDS = frozenset(
    {"station", "junction", "jn", "central", "cantt", "terminus", "road", "town", "city", "deccan", "at", "from", "missed", "it", "on", "the", "my", "stop", "train", "in", "near"}
)

_SYSTEM_PROMPT = (
    "You classify a spoken railway passenger query (any Indian language or English). "
    "Reply with JSON only, with exactly these keys: "
    '{"intent": one of ' + json.dumps(list(_INTENTS)) + ', "train_number": string or null, '
    '"train_name": string or null, "station_name": string or null}. '
    "train_status = where is the train / current location. "
    "train_delay = how late is the train / when will it arrive. "
    "connection_risk = will I miss my connecting train / is my transfer between two trains safe (NOT missing my first train or catching up at a later station). "
    "alternatives = what other train can I take instead. "
    "catch_up = I missed my train at my stop and want to know which later station I can go to to catch up with it / board it downstream. "
    "unknown = anything else, including booking, refunds, or general questions. "
    "train_number is the 5-digit Indian train number only if the passenger said digits, else null. "
    "train_name is the train's name written in English letters (for example Rajdhani, Godavari) "
    "only if the passenger named a train without a number, else null. "
    "station_name is the station name or code written in English letters (for example Kazipet, KZJ, Vijayawada, Secunderabad) "
    "only if the passenger named a specific station, else null."
)


class ParsedIntent(BaseModel):
    intent: VoiceIntentName
    train_number: str | None = None
    train_name: str | None = None
    station_name: str | None = None
    # True when the passenger named a train that we could not match to a known one.
    unresolved_name: bool = False


def to_ascii_digits(text: str) -> str:
    """Convert digits from any script (Devanagari, Telugu, ...) to ASCII 0-9."""
    return "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() else ch for ch in text)


def find_train_number(text: str) -> str | None:
    match = _TRAIN_NUMBER_RE.search(to_ascii_digits(text))
    return re.sub(r"\D", "", match.group(1)) if match else None


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) >= 3 and w not in _GENERIC_NAME_WORDS}


@lru_cache(maxsize=1)
def _train_name_index() -> tuple[tuple[str, frozenset[str]], ...]:
    routes = load_routes_fixture()["routes"]
    return tuple(
        (train_id, frozenset(_words(route["train_name"])))
        for train_id, route in routes.items()
        if train_id.isdigit()  # Skip DEMO-* fixtures.
    )


@lru_cache(maxsize=1)
def _national_train_name_index() -> tuple[tuple[str, frozenset[str]], ...]:
    try:
        from app.services.schedule_engine import get_schedule_index

        return tuple(
            (t.train_id, frozenset(_words(t.train_name)))
            for t in get_schedule_index().trains
            if t.train_id.isdigit()
        )
    except Exception:
        return ()


def resolve_train_name(name: str) -> str | None:
    """Match a spoken train name to a known train id. Returns None if absent or ambiguous."""
    wanted = _words(name)
    if not wanted:
        return None
    matches = [tid for tid, words in _train_name_index() if wanted <= words]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        return None
    nat_matches = [tid for tid, words in _national_train_name_index() if wanted <= words]
    return nat_matches[0] if len(nat_matches) == 1 else None


def _station_words(text: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z]+", text.lower())
        if len(w) >= 2 and w not in _GENERIC_STATION_WORDS
    }


def resolve_station_in_journey(spoken: str, journey: JourneyPlanResponse) -> str | None:
    """Match a spoken station name or code strictly to one stop on ``journey``."""
    raw = spoken.strip()
    if not raw or not journey.sections:
        return None
    upper_tokens = set(re.findall(r"[A-Za-z0-9]{2,6}", raw.upper()))
    # 1. Exact station code match (e.g. "KZJ", "BZA", "SC").
    code_matches = [
        s.station_code
        for s in journey.sections
        if s.station_code.upper() in upper_tokens
    ]
    if len(code_matches) == 1:
        return code_matches[0]
    if len(code_matches) > 1:
        return None

    # 2. Normalized name-word match (e.g. "Kazipet" -> "KAZIPET JN", "Secunderabad" -> "SECUNDERABAD JN").
    wanted = _station_words(raw)
    if not wanted:
        return None
    exact_matches = [
        s.station_code
        for s in journey.sections
        if _station_words(s.station_name) == wanted
    ]
    if len(exact_matches) == 1:
        return exact_matches[0]

    subset_matches = [
        s.station_code
        for s in journey.sections
        if wanted <= _station_words(s.station_name)
    ]
    return subset_matches[0] if len(subset_matches) == 1 else None


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def extract_intent_offline(
    transcript: str,
    *,
    pending_intent: str | None = None,
    journey: JourneyPlanResponse | None = None,
) -> ParsedIntent:
    """Deterministic keyword/regex intent parser used when Sarvam LLM is unavailable."""
    clean = transcript.strip()
    lower = clean.lower()
    fallback_number = find_train_number(clean)

    if pending_intent == "catch_up" and journey is not None:
        matched = resolve_station_in_journey(clean, journey)
        if matched is not None:
            return ParsedIntent(intent="catch_up", station_name=matched)

    if any(
        kw in lower
        for kw in (
            "catch up",
            "catchup",
            "missed my train",
            "missed train",
            "board later",
            "pakdu",
            "पकड़",
            "छूट",
            "పట్టుకోవచ్చు",
        )
    ):
        station = None
        if journey is not None:
            for sec in journey.sections:
                if sec.station_code.lower() in lower or sec.station_name.lower().split()[0] in lower:
                    station = sec.station_code
                    break
        return ParsedIntent(intent="catch_up", train_number=fallback_number, station_name=station)

    if any(
        kw in lower
        for kw in (
            "alternative",
            "other train",
            "another train",
            "later train",
            "backup",
            "विकल्प",
            "दूसरी ट्रेन",
            "வேறு",
            "వేరే",
            "ಬೇರೆ",
            "മറ്റൊരു",
            "অন্য",
            "दुसरी",
        )
    ):
        return ParsedIntent(intent="alternatives", train_number=fallback_number)

    if any(
        kw in lower
        for kw in (
            "connection",
            "connecting",
            "transfer",
            "miss my",
            "కనెక్షన్",
            "अंदुतुंदा",
            "అందుతుందా",
            "कनेक्शन",
            "கனெக்ஷன்",
        )
    ):
        return ParsedIntent(intent="connection_risk", train_number=fallback_number)

    if any(
        kw in lower
        for kw in (
            "late",
            "delay",
            "eta",
            "arrive",
            "arrival",
            "लेट",
            "देर",
            "ఆలస్యం",
            "లేట్",
            "தாமதம்",
            "താമസം",
            "വൈകി",
            "দেরি",
            "उशीर",
        )
    ):
        return ParsedIntent(intent="train_delay", train_number=fallback_number)

    if (
        any(
            kw in lower
            for kw in (
                "where",
                "status",
                "location",
                "running",
                "कहाँ",
                "स्थित",
                "ఎక్కడ",
                "எங்கே",
                "ಎಲ್ಲಿದೆ",
                "എവിടെ",
                "কোথায়",
                "कुठे",
            )
        )
        or fallback_number
    ):
        return ParsedIntent(intent="train_status", train_number=fallback_number)

    # Try matching known train name words
    matched_name_id = resolve_train_name(clean)
    if matched_name_id is not None:
        return ParsedIntent(intent="train_status", train_number=matched_name_id)

    return ParsedIntent(intent="unknown", train_number=fallback_number)


def extract_intent(
    client: SarvamClient,
    transcript: str,
    *,
    pending_intent: str | None = None,
    journey: JourneyPlanResponse | None = None,
) -> ParsedIntent:
    """Ask the chat model for the intent. Falls back to a regex guess if the reply is unusable."""
    fallback_number = find_train_number(transcript)

    # Fast deterministic path for a short follow-up answering "which station did you miss it at?".
    if (
        pending_intent == "catch_up"
        and journey is not None
        and "?" not in transcript
        and len(transcript.split()) <= 5
    ):
        matched = resolve_station_in_journey(transcript, journey)
        if matched is not None:
            return ParsedIntent(intent="catch_up", station_name=matched)

    user_prompt = transcript
    if pending_intent == "catch_up":
        user_prompt = (
            "Follow-up context: the assistant just asked which station the passenger missed their train at. "
            "If they are answering with a station name/code (even just one word), set intent='catch_up' and "
            "station_name to that station in English letters. Otherwise classify normally.\n"
            f"Passenger said: {transcript}"
        )

    try:
        raw = client.chat(_SYSTEM_PROMPT, user_prompt, json_mode=True, max_tokens=120)
        parsed = ParsedIntent.model_validate(json.loads(_strip_json_fences(raw)))
    except (SarvamError, ValueError, ValidationError, TypeError):
        logger.warning("intent extraction failed; using fallback")
        intent = "train_status" if fallback_number else "unknown"
        return ParsedIntent(intent=intent, train_number=fallback_number)

    number = find_train_number(parsed.train_number or "") or fallback_number
    name = (parsed.train_name or "").strip() or None
    station_name = (parsed.station_name or "").strip() or None
    unresolved = False
    if number is None and name:
        number = resolve_train_name(name)
        unresolved = number is None
    intent = parsed.intent
    if intent == "unknown" and number is not None:
        intent = "train_status"
    return ParsedIntent(
        intent=intent,
        train_number=number,
        train_name=name,
        station_name=station_name,
        unresolved_name=unresolved,
    )
