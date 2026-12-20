"""Turn a transcript into a structured railway intent."""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from functools import lru_cache
from typing import get_args

from pydantic import BaseModel, ValidationError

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

_SYSTEM_PROMPT = (
    "You classify a spoken railway passenger query (any Indian language or English). "
    "Reply with JSON only, with exactly these keys: "
    '{"intent": one of ' + json.dumps(list(_INTENTS)) + ', "train_number": string or null, '
    '"train_name": string or null}. '
    "train_status = where is the train / current location. "
    "train_delay = how late is the train / when will it arrive. "
    "connection_risk = will I miss my connecting train / is my transfer safe. "
    "alternatives = what other train can I take. "
    "unknown = anything else. "
    "train_number is the 5-digit Indian train number only if the passenger said digits, else null. "
    "train_name is the train's name written in English letters (for example Rajdhani, Godavari) "
    "only if the passenger named a train without a number, else null."
)


class ParsedIntent(BaseModel):
    intent: VoiceIntentName
    train_number: str | None = None
    train_name: str | None = None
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


def resolve_train_name(name: str) -> str | None:
    """Match a spoken train name to a known train id. Returns None if absent or ambiguous."""
    wanted = _words(name)
    if not wanted:
        return None
    matches = [tid for tid, words in _train_name_index() if wanted <= words]
    return matches[0] if len(matches) == 1 else None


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


def extract_intent(client: SarvamClient, transcript: str) -> ParsedIntent:
    """Ask the chat model for the intent. Falls back to a regex guess if the reply is unusable."""
    fallback_number = find_train_number(transcript)
    try:
        raw = client.chat(_SYSTEM_PROMPT, transcript, json_mode=True, max_tokens=120)
        parsed = ParsedIntent.model_validate(json.loads(_strip_json_fences(raw)))
    except (SarvamError, ValueError, ValidationError, TypeError):
        logger.warning("intent extraction failed; using fallback")
        intent = "train_status" if fallback_number else "unknown"
        return ParsedIntent(intent=intent, train_number=fallback_number)

    number = find_train_number(parsed.train_number or "") or fallback_number
    name = (parsed.train_name or "").strip() or None
    unresolved = False
    if number is None and name:
        number = resolve_train_name(name)
        unresolved = number is None
    return ParsedIntent(intent=parsed.intent, train_number=number, train_name=name, unresolved_name=unresolved)
