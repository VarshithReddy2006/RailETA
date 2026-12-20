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
from app.services.catchup import find_catchup_options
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
    missed_station_code: str | None = None,
    missed_station_spoken: str | None = None,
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
                "origin": journey.origin_station,
                "last_station": first_sec.station_code,
                "delay_minutes": first_sec.delay_minutes_p50,
                "destination": journey.destination_station,
                "destination_delay_minutes": last_sec.delay_minutes_p50,
                "is_forecast": journey.source.type == SourceType.SIMULATED,
                "simulated": journey.source.type == SourceType.SIMULATED,
                "data_source": journey.source.type.value,
            }
        if updates is None or not updates.updates:
            route = load_routes_fixture()["routes"].get(train_id) if train_id else None
            if route is not None and not str(train_id).startswith("DEMO-"):
                stops = route.get("stops") or []
                return {
                    "kind": "no_live_updates",
                    "train": train_id,
                    "train_name": route["train_name"],
                    "origin": route["origin_station"],
                    "destination": route["destination_station"],
                    **({"departs_ist": stops[0]["scheduled_departure_hhmm"]} if stops and stops[0].get("scheduled_departure_hhmm") else {}),
                    **({"arrives_ist": stops[-1]["scheduled_arrival_hhmm"]} if stops and stops[-1].get("scheduled_arrival_hhmm") else {}),
                    "data_source": SourceType.HISTORICAL.value,
                }
            if train_id:
                try:
                    from app.services.schedule_engine import get_schedule_index

                    sched_train = get_schedule_index().by_id.get(str(train_id).strip().upper())
                except Exception:
                    sched_train = None
                if sched_train is not None:
                    dep0 = sched_train.stops[0].dep_hhmm or sched_train.stops[0].arr_hhmm if sched_train.stops else None
                    arr1 = sched_train.stops[-1].arr_hhmm or sched_train.stops[-1].dep_hhmm if sched_train.stops else None
                    return {
                        "kind": "no_live_updates",
                        "train": sched_train.train_id,
                        "train_name": sched_train.train_name,
                        "origin": sched_train.origin_station,
                        "destination": sched_train.destination_station,
                        **({"departs_ist": dep0} if dep0 else {}),
                        **({"arrives_ist": arr1} if arr1 else {}),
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

    if intent == "catch_up":
        if missed_station_code:
            if journey.sections and missed_station_code.upper() == journey.sections[-1].station_code.upper():
                return {
                    "kind": "missed_final_stop",
                    "missed_station": journey.sections[-1].station_name,
                    **base,
                }
            return find_catchup_options(journey, missed_station_code=missed_station_code)
        if missed_station_spoken:
            sample_stops = [s.station_name for s in journey.sections[:3]]
            return {
                "kind": "unknown_missed_station",
                "spoken_station": missed_station_spoken,
                "sample_stops": sample_stops,
                **base,
            }
        return {"kind": "ask_missed_station", **base}

    # alternatives
    if not journey.alternatives:
        return {"kind": "no_alternatives", **base}
    return {
        "kind": "alternatives",
        "current_train": journey.train_id,
        "options": [
            {
                "train_id": a.train_id,
                "train_name": a.train_name,
                "departs_ist": a.departure_at.astimezone(_IST).strftime("%H:%M"),
            }
            for a in journey.alternatives[:2]
        ],
        "simulated": simulated,
        "data_source": journey.source.type.value,
    }


def required_numbers(facts: dict[str, Any]) -> list[str]:
    """Numbers (as ASCII strings) that a faithful answer must contain."""
    numbers = [
        str(abs(int(facts[k])))
        for k in _NUMBER_KEYS
        if isinstance(facts.get(k), int) and not isinstance(facts.get(k), bool) and facts[k] != 0
    ]
    if facts.get("kind") == "catch_up" and facts.get("options"):
        first = facts["options"][0]
        if isinstance(first.get("est_road_minutes"), int):
            numbers.append(str(first["est_road_minutes"]))
    alt_trains = facts.get("alternative_trains") or []
    if facts.get("kind") in ("catch_up", "no_catchup") and alt_trains:
        alt_id = str(alt_trains[0].get("train_id") or "")
        if alt_id.isdigit():
            numbers.append(alt_id)
    if facts.get("kind") == "alternatives" and facts.get("options"):
        first_opt_id = str(facts["options"][0].get("train_id") or "")
        if first_opt_id.isdigit():
            numbers.append(first_opt_id)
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
        if facts.get("is_forecast") and facts.get("origin") and facts.get("destination"):
            if hi:
                text = (
                    f"ट्रेन {facts['train']} ({facts['origin']} से {facts['destination']}) "
                    f"शुरुआत में {_late_hi(facts['delay_minutes'])} और {facts['destination']} पर "
                    f"{_late_hi(facts['destination_delay_minutes'])} का अनुमान है।"
                )
            else:
                text = (
                    f"Forecast for train {facts['train']} ({facts['origin']} to {facts['destination']}): "
                    f"expected {_late_en(facts['delay_minutes'])} at start and "
                    f"{_late_en(facts['destination_delay_minutes'])} at {facts['destination']}."
                )
            return text + sim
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
        sched_span = (
            f" ({facts['departs_ist']}–{facts['arrives_ist']})"
            if facts.get("departs_ist") and facts.get("arrives_ist")
            else ""
        )
        if hi:
            return (
                f"ट्रेन {facts['train']} ({facts['train_name']}) {facts['origin']} से "
                f"{facts['destination']}{sched_span} के बीच चलती है, लेकिन अभी कोई लाइव अपडेट उपलब्ध नहीं है।"
            )
        return (
            f"Train {facts['train']} ({facts['train_name']}) runs from {facts['origin']} to "
            f"{facts['destination']}{sched_span}, but no live delay updates are available right now."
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
        listing = ", ".join(
            f"{o.get('train_name') or o.get('train')} ({o['train_id']}) {o['departs_ist']}"
            if o.get("train_id")
            else f"{o.get('train_name') or o.get('train')} {o['departs_ist']}"
            for o in facts["options"]
        )
        return (f"विकल्प: {listing}।" if hi else f"Alternatives: {listing}.") + sim
    if kind == "ask_missed_station":
        return (
            f"आपकी ट्रेन {facts['train']} किस स्टेशन पर छूटी? नाम बताइए, फिर मैं अगला कैच-अप स्टॉप बता सकता हूँ।"
            if hi
            else f"Which station did you miss train {facts['train']} at? Once you tell me, I can suggest the next station to catch up."
        )
    if kind == "unknown_missed_station":
        examples = ", ".join(facts.get("sample_stops") or [])
        if hi:
            tail = f" जैसे: {examples}।" if examples else ""
            return f"मुझे ट्रेन {facts['train']} के रूट पर '{facts['spoken_station']}' नहीं मिला। किस स्टेशन पर छूटी?{tail}"
        tail = f" For example: {examples}." if examples else ""
        return (
            f"I couldn't match '{facts['spoken_station']}' on train {facts['train']}'s route. "
            f"Which station did you miss it at?{tail}"
        )
    if kind == "missed_final_stop":
        return (
            f"{facts['missed_station']} ट्रेन {facts['train']} का अंतिम स्टॉप है, इसके आगे कोई स्टॉप नहीं है। कृपया वैकल्पिक ट्रेन देखें।"
            if hi
            else f"{facts['missed_station']} is the final stop for train {facts['train']}, so there are no later stops to catch up at. Try checking alternative trains."
        )
    if kind == "catch_up":
        top = facts["options"][0]
        alts = facts.get("alternative_trains") or []
        note = (
            " (अनुमानित सड़क समय, लाइव ट्रैफिक नहीं। NTES पर जाँचें और TTE नो-शो नियम ध्यान रखें।)"
            if hi
            else " (rough estimate, no live traffic; confirm on NTES and note TTE no-show rules)."
        )
        alt_text = ""
        if alts:
            alt = alts[0]
            when_hi = "आज" if alt.get("same_day") else "कल"
            when_en = "today" if alt.get("same_day") else "tomorrow"
            alt_text = (
                f" या दूसरी ट्रेन लें: {alt['train_name']} ({alt['train_id']}) {when_hi} {alt['departs_ist']} बजे।"
                if hi
                else f" Or switch to a later train: {alt['train_name']} ({alt['train_id']}) departing {when_en} at {alt['departs_ist']}."
            )
        if hi:
            return (
                f"अनुमान के अनुसार आप ट्रेन {facts['train']} को {top['station_name']} ({top['station_code']}) पर पकड़ सकते हैं — "
                f"लगभग {top['est_road_minutes']} मिनट सड़क समय ({top['est_road_km']} किमी), सबसे जल्दी आगमन {top['train_eta_p10_ist']}।"
                + alt_text
                + note
                + sim
            )
        return (
            f"Next catchable stop estimate for train {facts['train']}: {top['station_name']} ({top['station_code']}), "
            f"about {top['est_road_minutes']} min road estimate ({top['est_road_km']} km), earliest train arrival {top['train_eta_p10_ist']}."
            + alt_text
            + note
            + sim
        )
    if kind == "no_catchup":
        alts = facts.get("alternative_trains") or []
        closest = facts.get("next_closest_stop")
        closest_hi = (
            f" सबसे नज़दीकी स्टॉप {closest['station_name']} ({closest['station_code']}) भी लगभग {abs(int(closest['margin_minutes']))} मिनट कम पड़ रहा है।"
            if closest
            else ""
        )
        closest_en = (
            f" Even the closest stop, {closest['station_name']} ({closest['station_code']}), looks short by about {abs(int(closest['margin_minutes']))} min."
            if closest
            else ""
        )
        if alts:
            alt = alts[0]
            when_hi = "आज" if alt.get("same_day") else "कल"
            when_en = "today" if alt.get("same_day") else "tomorrow"
            alt_hi = f" दूसरी ट्रेन लें: {alt['train_name']} ({alt['train_id']}) {when_hi} {alt['departs_ist']} बजे।"
            alt_en = f" Switch to a later train: {alt['train_name']} ({alt['train_id']}) departing {when_en} at {alt['departs_ist']}."
        else:
            alt_hi = " आज या कल कोई सीधी वैकल्पिक ट्रेन नहीं मिली; कृपया NTES पर देखें।"
            alt_en = " No direct later alternative train was found for today or tomorrow; please check NTES."
        note = (
            " (अनुमानित सड़क समय, लाइव ट्रैफिक नहीं। NTES पर जाँचें।)"
            if hi
            else " (rough estimate, no live traffic; confirm on NTES)."
        )
        if hi:
            return (
                "कोई भी अगला स्टॉप सड़क से समय पर पकड़ना मुश्किल है, आपको दूसरी ट्रेन लेनी चाहिए।"
                + closest_hi
                + alt_hi
                + note
                + sim
            )
        return (
            "None of the upcoming stations look catchable by rough road estimate — you should switch to another train."
            + closest_en
            + alt_en
            + note
            + sim
        )
    if kind == "no_catchup_data":
        return (
            "इस ट्रेन के लिए अगले स्टॉप के निर्देशांक उपलब्ध नहीं हैं, इसलिए मैं कैच-अप स्टॉप का अनुमान नहीं लगा सकता।"
            if hi
            else "I don't have station coordinates for upcoming stops on this trip to estimate a catch-up station."
        ) + sim
    if kind == "no_alternatives":
        return "अभी कोई वैकल्पिक ट्रेन नहीं मिली।" if hi else "No alternative trains are available right now."
    if kind == "need_journey":
        return (
            "पहले अपनी यात्रा की योजना बनाइए, फिर मैं कनेक्शन के बारे में बता सकता हूँ।"
            if hi
            else "Please plan your journey first, then I can answer about connections and alternatives."
        )
    return (
        "माफ़ कीजिए, मैं अभी केवल ट्रेन की स्थिति, देरी, कनेक्शन जोखिम, वैकल्पिक ट्रेन और कैच-अप स्टॉप अनुमान बता सकता हूँ। जैसे पूछिए: ट्रेन 12302 कहाँ है, या ट्रेन छूट गई तो किस स्टेशन पर पकड़ूं?"
        if hi
        else "Sorry, I can only help with train status, delays, connection risk, alternative trains, and catch-up stop estimates. Try asking: where is train 12302, or where can I catch up with my train?"
    )


_PHRASE_SYSTEM = (
    "You are a railway assistant speaking aloud. Using ONLY the JSON facts, answer the passenger in "
    "{language}, in at most 50 words, in plain spoken sentences. Write every number as ASCII digits. "
    "Never add numbers, facts, stations, buffer times, or advice that are not in the JSON. "
    "Never say 'percentile', 'p50', 'p90', 'HISTORICAL', 'HIGH_RISK', 'AT_RISK', or 'minus' — "
    "for negative buffer values in connection_risk, say 'short by' and the positive minutes. "
    "Only mention that data is simulated if 'simulated' is true in the JSON. "
    "Output the answer text only."
)


def _phrase_system_for_kind(kind: str, language: str) -> str:
    base = _PHRASE_SYSTEM.format(language=language)
    if kind == "train_status":
        return (
            base
            + " Only state the train number, route/station, and delay minutes present in the JSON. "
            "If 'destination_delay_minutes' is present, say 'expected delay at destination' (never say 'short'). "
            "Do NOT mention connection buffers or worst-case scenarios."
        )
    if kind == "alternatives":
        return (
            base
            + " List the alternative train options from 'options' with their departure times. "
            "Do NOT confuse 'current_train' with the alternative trains."
        )
    if kind == "catch_up":
        return (
            base
            + " State ONLY options[0] as the next catchable station (with rough road minutes) and, if "
            "alternative_trains is non-empty, mention alternative_trains[0] as an optional backup train "
            "(saying today if same_day is true, else tomorrow). Do NOT say any station is unreachable or "
            "tell the passenger to switch trains. Mention it is a rough estimate with no live traffic and "
            "remind them to check NTES and TTE no-show rules."
        )
    if kind == "no_catchup":
        return (
            base
            + " Clearly say none of the upcoming stations look catchable and recommend switching to another "
            "train. If alternative_trains is non-empty, name alternative_trains[0] (saying today if same_day "
            "is true, else tomorrow). Mention it is a rough estimate with no live traffic and remind them to "
            "check NTES."
        )
    return base


def _collect_allowed_numbers(obj: Any, out: set[str]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, int):
        out.add(str(abs(obj)))
        return
    if isinstance(obj, float):
        text = f"{abs(obj):g}"
        for part in re.findall(r"\d+", text):
            out.add(part)
        return
    if isinstance(obj, str):
        for part in re.findall(r"\d+", to_ascii_digits(obj)):
            out.add(part)
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_allowed_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_allowed_numbers(item, out)


def _numbers_present(answer: str, numbers: list[str]) -> bool:
    ascii_answer = to_ascii_digits(answer)
    return all(re.search(rf"(?<!\d){re.escape(n)}(?!\d)", ascii_answer) for n in numbers)


def _no_hallucinated_numbers(answer: str, facts: dict[str, Any]) -> bool:
    allowed: set[str] = set()
    _collect_allowed_numbers(facts, allowed)
    found = re.findall(r"\d+", to_ascii_digits(answer))
    return all(tok in allowed or tok.lstrip("0") in allowed for tok in found)


_RAW_ENUM_LEAK_RE = re.compile(r"\b(?:HISTORICAL|HIGH_RISK|AT_RISK|SIMULATED)\b")
_BUFFER_WORD_RE = re.compile(
    r"(?:buffer|बफर|ബഫർ|ਬਫਰ|બફર|ಬಫರ್|ବଫର|బఫర్|பஃபர்)", re.IGNORECASE
)


def _sanitize_facts_for_llm(facts: dict[str, Any]) -> dict[str, Any]:
    clean = dict(facts)
    clean.pop("data_source", None)
    if clean.get("kind") == "alternatives":
        clean.pop("current_train", None)
    if clean.get("kind") == "connection_risk":
        risk_labels = {
            "SAFE": "safe",
            "AT_RISK": "at risk",
            "HIGH_RISK": "high risk (likely missed)",
            "DEPARTED": "already departed",
        }
        raw_risk = str(clean.get("risk") or "")
        if raw_risk in risk_labels:
            clean["risk"] = risk_labels[raw_risk]
    return clean


def phrase_answer_for_voice(
    client: SarvamClient, facts: dict[str, Any], language_code: str | None
) -> tuple[str, str]:
    """Phrase facts in ``language_code`` and return ``(answer_text, tts_language_code)``.

    Falls back to a deterministic Hindi/English template if the LLM fails or drops/invents numbers;
    when that fallback produces English for another regional language, ``tts_language_code``
    is ``"en-IN"`` so TTS speaks English clearly.
    """
    fallback = template_answer(facts, language_code)
    fallback_tts_lang = "hi-IN" if language_code == "hi-IN" else "en-IN"
    if facts["kind"] in (
        "unknown",
        "need_journey",
        "train_not_found",
        "ask_missed_station",
        "unknown_missed_station",
        "missed_final_stop",
    ):
        return fallback, fallback_tts_lang
    language = LANGUAGE_NAMES.get(language_code or "", "English")
    llm_facts = _sanitize_facts_for_llm(facts)
    try:
        text = client.chat(
            _phrase_system_for_kind(facts["kind"], language),
            json.dumps(llm_facts, ensure_ascii=False),
            max_tokens=160,
        )
    except SarvamError:
        return fallback, fallback_tts_lang
    check_extra_nums = facts["kind"] in (
        "train_status",
        "no_live_updates",
        "connection_risk",
        "alternatives",
        "catch_up",
        "no_catchup",
    )
    if (
        not text
        or len(text) > 600
        or not _numbers_present(text, required_numbers(facts))
        or (check_extra_nums and not _no_hallucinated_numbers(text, facts))
        or _RAW_ENUM_LEAK_RE.search(text)
        or (facts["kind"] != "connection_risk" and _BUFFER_WORD_RE.search(text))
    ):
        logger.info("phrased answer rejected; using template kind=%s", facts["kind"])
        return fallback, fallback_tts_lang
    return text, (language_code or "en-IN")


def phrase_answer(client: SarvamClient, facts: dict[str, Any], language_code: str | None) -> str:
    """Ask the model to phrase the facts; use the template if the result is unusable."""
    text, _ = phrase_answer_for_voice(client, facts, language_code)
    return text
