"""Voice agent: POST /v1/voice/query with Sarvam mocked out."""
from __future__ import annotations

import base64
import json

from fastapi.testclient import TestClient
import pytest

from app.api.routes import get_journey_repository
from app.contract import load_openapi_examples
from app.db import JourneyRepository
from app.main import app
from app.schemas import JourneyPlanResponse
from app.services.sarvam_client import SarvamError, Transcription, get_sarvam_client
from app.services.voice_answer import phrase_answer, required_numbers, template_answer
from app.services.voice_intent import extract_intent, find_train_number, resolve_train_name
from tests.test_b6_dynamodb_repo import FakeDynamoTable

_EXAMPLES = load_openapi_examples()
AUDIO = b"x" * 1000
WAV = {"Content-Type": "audio/wav"}


class FakeSarvam:
    def __init__(
        self,
        *,
        transcript: str = "where is train 12302",
        language: str | None = "en-IN",
        intent: dict | None = None,
        phrased: str = "",
        stt_error: SarvamError | None = None,
        tts_error: SarvamError | None = None,
    ) -> None:
        self.transcript = transcript
        self.language = language
        self.intent = intent or {"intent": "train_status", "train_number": "12302"}
        self.phrased = phrased
        self.stt_error = stt_error
        self.tts_error = tts_error
        self.keyterms: list[str] | None = None
        self.stt_language: str | None = None
        self.tts_languages: list[str] = []

    def transcribe(self, audio, *, filename, content_type, language_code="unknown", keyterms=None):
        if self.stt_error:
            raise self.stt_error
        self.keyterms = keyterms
        self.stt_language = language_code
        return Transcription(self.transcript, self.language, 1.0)

    def chat(self, system, user, *, json_mode=False, max_tokens=300):
        if json_mode:
            return json.dumps(self.intent)
        if not self.phrased:
            raise SarvamError("no phrasing configured", 500)
        return self.phrased

    def synthesize(self, text, language_code):
        if self.tts_error:
            raise self.tts_error
        self.tts_languages.append(language_code)
        return b"RIFFfakewav"


@pytest.fixture()
def client():
    table = FakeDynamoTable("raileta-voice-test")
    repo = JourneyRepository(table=table)
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def use(fake) -> None:
    app.dependency_overrides[get_sarvam_client] = lambda: fake


def plan_journey(client: TestClient) -> JourneyPlanResponse:
    resp = client.post("/v1/journeys/plan", json=_EXAMPLES["journey_plan_request_at_risk"])
    assert resp.status_code == 200
    return JourneyPlanResponse.model_validate(resp.json())


def query(client: TestClient, params: str = "", body: bytes = AUDIO, headers: dict | None = None):
    return client.post(f"/v1/voice/query{params}", content=body, headers=headers or WAV)


def test_train_status_by_spoken_train_number(client):
    use(FakeSarvam(phrased="Train 12302 is 35 minutes late."))
    resp = query(client)
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "train_status"
    assert body["train_id"] == "12302"
    assert "35" in body["answer_text"]
    assert body["language_code"] == "en-IN"
    assert base64.b64decode(body["audio_base64"]) == b"RIFFfakewav"
    assert body["audio_mime_type"] == "audio/wav"


def test_phrasing_that_drops_numbers_falls_back_to_template(client):
    use(FakeSarvam(phrased="The train is somewhat delayed."))
    body = query(client).json()
    assert "12302" in body["answer_text"]
    assert "35 minutes late" in body["answer_text"]


def test_phrasing_failure_falls_back_to_template(client):
    use(FakeSarvam())  # chat raises when asked to phrase
    body = query(client).json()
    assert "35 minutes late" in body["answer_text"]


def test_unknown_train_gets_not_found_answer(client):
    use(FakeSarvam(intent={"intent": "train_status", "train_number": "99999"}))
    body = query(client).json()
    assert body["intent"] == "train_status"
    assert "could not find" in body["answer_text"]


def test_connection_risk_uses_journey_and_passes_keyterms(client):
    journey = plan_journey(client)
    fake = FakeSarvam(intent={"intent": "connection_risk", "train_number": None})
    use(fake)
    body = query(client, f"?journey_id={journey.journey_id}").json()
    assert body["intent"] == "connection_risk"
    assert body["journey_id"] == journey.journey_id
    assert body["train_id"] == journey.train_id
    assert "buffer" in body["answer_text"].lower() or "connection" in body["answer_text"].lower()
    assert journey.train_id in (fake.keyterms or [])


def test_alternatives_without_journey_asks_to_plan_first(client):
    use(FakeSarvam(intent={"intent": "alternatives", "train_number": None}))
    body = query(client).json()
    assert body["intent"] == "alternatives"
    assert "plan your journey" in body["answer_text"]


def test_hindi_template_when_language_is_hindi(client):
    use(FakeSarvam(language="hi-IN", transcript="ट्रेन १२३०२ कहाँ है"))
    body = query(client).json()
    assert body["language_code"] == "hi-IN"
    assert "मिनट" in body["answer_text"]


def test_explicit_language_is_sent_to_stt_and_used(client):
    fake = FakeSarvam(language="en-IN")
    use(fake)
    body = query(client, "?language=ta-IN").json()
    assert fake.stt_language == "ta-IN"
    assert body["language_code"] == "ta-IN"


def test_language_without_voice_returns_text_only(client):
    use(FakeSarvam(language="ur-IN"))
    body = query(client).json()
    assert body["audio_base64"] is None
    assert "NO_VOICE_FOR_LANGUAGE" in body["warnings"]


def test_tts_failure_still_returns_text(client):
    use(FakeSarvam(tts_error=SarvamError("boom", 500)))
    body = query(client).json()
    assert body["audio_base64"] is None
    assert "TTS_UNAVAILABLE" in body["warnings"]
    assert body["answer_text"]


def test_empty_transcript_returns_unknown_answer(client):
    use(FakeSarvam(transcript=""))
    body = query(client).json()
    assert body["intent"] == "unknown"


def test_missing_key_returns_503(client):
    use(None)
    resp = query(client)
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "VOICE_UNAVAILABLE"


def test_unsupported_content_type_returns_415(client):
    use(FakeSarvam())
    resp = query(client, headers={"Content-Type": "application/json"})
    assert resp.status_code == 415


def test_tiny_body_returns_400(client):
    use(FakeSarvam())
    assert query(client, body=b"abc").status_code == 400


def test_codecs_parameter_in_content_type_is_accepted(client):
    use(FakeSarvam(phrased="Train 12302 is 35 minutes late."))
    resp = query(client, headers={"Content-Type": "audio/webm;codecs=opus"})
    assert resp.status_code == 200


def test_oversize_audio_returns_413_and_large_clip_is_allowed(client):
    use(FakeSarvam())
    assert query(client, body=b"x" * (1_048_576 + 1)).status_code == 413
    assert query(client, body=b"x" * 200_000).status_code == 200


def test_stt_rejection_is_422_and_outage_is_502(client):
    use(FakeSarvam(stt_error=SarvamError("too long", 400)))
    assert query(client).status_code == 422
    use(FakeSarvam(stt_error=SarvamError("down", 503)))
    assert query(client).status_code == 502


def test_unknown_journey_returns_404(client):
    use(FakeSarvam())
    assert query(client, "?journey_id=jr_doesnotexist").status_code == 404


def test_other_routes_keep_small_body_limit(client):
    resp = client.post("/v1/journeys/plan", content=b"x" * 40_000, headers={"Content-Type": "application/json"})
    assert resp.status_code == 413


def test_find_train_number_handles_indic_digits():
    assert find_train_number("ट्रेन १२३०२ कहाँ है") == "12302"
    assert find_train_number("train 123 please") is None


def test_required_numbers_skips_zero_delay():
    facts = {"kind": "train_status", "train": "12302", "delay_minutes": 0, "destination_delay_minutes": -5}
    assert required_numbers(facts) == ["5", "12302"]


def test_find_train_number_handles_spaced_digits():
    assert find_train_number("train 1 2 3 0 2 please") == "12302"
    assert find_train_number("train 12 302") == "12302"
    assert find_train_number("at 10 30 or 11 45") is None


def test_resolve_train_name():
    assert resolve_train_name("Rajdhani") == "12302"
    assert resolve_train_name("godavari express") == "12728"  # DEMO-101 fixture is skipped
    assert resolve_train_name("Garib Rath") == "12740"
    assert resolve_train_name("Express") is None
    assert resolve_train_name("Shatabdi") is None


def test_spoken_train_name_is_resolved(client):
    use(FakeSarvam(
        transcript="where is the rajdhani",
        intent={"intent": "train_status", "train_number": None, "train_name": "Rajdhani"},
        phrased="Train 12302 is 35 minutes late.",
    ))
    body = query(client).json()
    assert body["train_id"] == "12302"
    assert "35" in body["answer_text"]


def test_unknown_train_name_does_not_fall_back_to_journey_train(client):
    journey = plan_journey(client)
    use(FakeSarvam(
        transcript="where is the shatabdi",
        intent={"intent": "train_status", "train_number": None, "train_name": "Shatabdi"},
    ))
    body = query(client, f"?journey_id={journey.journey_id}").json()
    assert body["train_id"] is None
    assert "could not find" in body["answer_text"]


def test_known_train_without_sample_updates_uses_route_info(client):
    use(FakeSarvam(
        transcript="where is garib rath",
        intent={"intent": "train_status", "train_number": None, "train_name": "Garib Rath"},
    ))
    body = query(client).json()
    assert body["train_id"] == "12740"
    assert "12740" in body["answer_text"]
    assert "no live delay updates" in body["answer_text"].lower()


def test_simulated_journey_uses_journey_delays_for_train_status(client):
    journey = plan_journey(client)
    use(FakeSarvam(
        transcript="how late is my train",
        intent={"intent": "train_delay", "train_number": None},
    ))
    body = query(client, f"?journey_id={journey.journey_id}").json()
    assert body["train_id"] == journey.train_id
    assert body["data_source"] == journey.source.type.value


def test_alternatives_phrasing_does_not_require_old_train_number(client):
    journey = plan_journey(client)
    phrased = "You can take Garib Rath departing at 20:15."
    use(FakeSarvam(
        transcript="what other train can I take",
        intent={"intent": "alternatives", "train_number": None},
        phrased=phrased,
    ))
    body = query(client, f"?journey_id={journey.journey_id}").json()
    assert body["answer_text"] == phrased


def test_connection_risk_phrasing_accepts_p50_without_p90():
    facts = {
        "kind": "connection_risk",
        "risk": "AT_RISK",
        "buffer_p50_minutes": 12,
        "buffer_p90_minutes": -5,
        "train": "12728",
        "simulated": True,
    }
    fake = FakeSarvam(phrased="Your connection is at risk with a 12 minute buffer.")
    assert phrase_answer(fake, facts, "en-IN") == fake.phrased


def test_numbers_present_uses_word_boundaries():
    facts = {"kind": "train_status", "train": "12302", "delay_minutes": 5, "last_station": "CNB"}
    fake = FakeSarvam(phrased="Train 12302 is 50 minutes late.")
    out = phrase_answer(fake, facts, "en-IN")
    assert "5 minutes late" in out


def test_negative_buffer_template_reads_short_by_minutes():
    facts = {
        "kind": "connection_risk",
        "risk": "HIGH_RISK",
        "buffer_p50_minutes": -15,
        "buffer_p90_minutes": -30,
        "simulated": False,
    }
    text = template_answer(facts, "en-IN")
    assert "Connection buffer is short by 15 minutes." in text
    assert "-15" not in text


def test_stt_none_language_defaults_to_english_with_tts(client):
    fake = FakeSarvam(language=None, transcript="")
    use(fake)
    body = query(client).json()
    assert body["language_code"] == "en-IN"
    assert body["audio_base64"] is not None
    assert "NO_VOICE_FOR_LANGUAGE" not in body["warnings"]


def test_regional_language_fallback_uses_english_tts(client):
    fake = FakeSarvam(language="en-IN")
    use(fake)
    body = query(client, "?language=ta-IN").json()
    assert body["language_code"] == "ta-IN"
    assert fake.tts_languages == ["en-IN"]


def test_unknown_intent_clears_train_id(client):
    journey = plan_journey(client)
    use(FakeSarvam(transcript="", intent={"intent": "unknown"}))
    body = query(client, f"?journey_id={journey.journey_id}").json()
    assert body["intent"] == "unknown"
    assert body["train_id"] is None


def test_fenced_json_and_super_fast_name_are_parsed():
    class FencedFake(FakeSarvam):
        def chat(self, system, user, *, json_mode=False, max_tokens=300):
            return '```json\n{"intent": "train_status", "train_name": "Godavari Super Fast"}\n```'

    parsed = extract_intent(FencedFake(), "where is godavari super fast")
    assert parsed.intent == "train_status"
    assert parsed.train_number == "12728"
    assert parsed.unresolved_name is False


def test_payload_size_limit_only_applies_to_exact_voice_path(client):
    resp = client.post("/foo/v1/voice/query", content=b"x" * 40_000, headers={"Content-Type": "application/json"})
    assert resp.status_code == 413


def test_unknown_template_lists_supported_capabilities():
    en = template_answer({"kind": "unknown"}, "en-IN").lower()
    hi = template_answer({"kind": "unknown"}, "hi-IN")
    assert "connection risk" in en and "alternative trains" in en
    assert "कनेक्शन" in hi and "वैकल्पिक" in hi


def test_prompts_reject_catchup_misclassification_and_jargon():
    from app.services.voice_answer import _PHRASE_SYSTEM, _phrase_system_for_kind
    from app.services.voice_intent import _SYSTEM_PROMPT

    assert "catch_up" in _SYSTEM_PROMPT
    assert "percentile" in _PHRASE_SYSTEM.lower()
    assert "short by" in _PHRASE_SYSTEM.lower()

    catchup_prompt = _phrase_system_for_kind("catch_up", "English").lower()
    no_catchup_prompt = _phrase_system_for_kind("no_catchup", "English").lower()
    assert "no live traffic" in catchup_prompt
    assert "optional backup train" in catchup_prompt
    assert "none of the upcoming stations look catchable" not in catchup_prompt
    assert "none of the upcoming stations look catchable" in no_catchup_prompt


def test_catch_up_without_journey_asks_to_plan_first(client):
    use(FakeSarvam(intent={"intent": "catch_up", "train_number": None}))
    body = query(client).json()
    assert body["intent"] == "catch_up"
    assert "plan your journey" in body["answer_text"]


def test_catch_up_with_journey_returns_estimate_and_disclaimer(client):
    journey = plan_journey(client)
    # Turn 1: passenger doesn't name a station -> assistant must ask instead of assuming origin.
    use(FakeSarvam(
        transcript="which station should I go to to catch up with my train",
        intent={"intent": "catch_up", "train_number": None, "station_name": None},
    ))
    turn1 = query(client, f"?journey_id={journey.journey_id}").json()
    assert turn1["intent"] == "catch_up"
    assert turn1["awaiting"] == "missed_station"
    assert "which station" in turn1["answer_text"].lower()
    assert journey.train_id in turn1["answer_text"]

    # Turn 2: short follow-up naming a mid-route stop -> matches directly and returns catch-up estimate.
    missed = journey.sections[1]
    use(FakeSarvam(
        transcript=missed.station_code,
        intent={"intent": "unknown"},  # Ensures fast direct station matching works without LLM guessing.
    ))
    turn2 = query(client, f"?journey_id={journey.journey_id}&pending_intent=catch_up").json()
    assert turn2["intent"] == "catch_up"
    assert turn2["awaiting"] is None
    assert "no live traffic" in turn2["answer_text"].lower()
    assert "ntes" in turn2["answer_text"].lower()


def test_catch_up_single_shot_with_station_skips_clarification(client):
    journey = plan_journey(client)
    missed = journey.sections[0]
    use(FakeSarvam(
        transcript=f"I missed my train at {missed.station_name}, where can I catch up",
        intent={"intent": "catch_up", "train_number": None, "station_name": missed.station_name},
    ))
    body = query(client, f"?journey_id={journey.journey_id}").json()
    assert body["intent"] == "catch_up"
    assert body["awaiting"] is None
    assert "no live traffic" in body["answer_text"].lower()


def test_catch_up_unknown_station_reasks_with_examples(client):
    journey = plan_journey(client)
    use(FakeSarvam(
        transcript="I missed it at Atlantis",
        intent={"intent": "catch_up", "train_number": None, "station_name": "Atlantis"},
    ))
    body = query(client, f"?journey_id={journey.journey_id}").json()
    assert body["intent"] == "catch_up"
    assert body["awaiting"] == "missed_station"
    assert "atlantis" in body["answer_text"].lower()


def test_catch_up_final_stop_has_no_later_stops(client):
    journey = plan_journey(client)
    final_stop = journey.sections[-1]
    use(FakeSarvam(
        transcript=f"I missed it at {final_stop.station_name}",
        intent={"intent": "catch_up", "train_number": None, "station_name": final_stop.station_code},
    ))
    body = query(client, f"?journey_id={journey.journey_id}").json()
    assert body["intent"] == "catch_up"
    assert body["awaiting"] is None
    assert "final stop" in body["answer_text"].lower()


def test_resolve_station_in_journey_matches_code_and_partial_name(client):
    from app.services.voice_intent import resolve_station_in_journey

    journey = plan_journey(client)
    first = journey.sections[0]
    second = journey.sections[1]
    assert resolve_station_in_journey(first.station_code.lower(), journey) == first.station_code
    token = second.station_name.split()[0]
    if token.upper() not in ("NEW", "OLD", "SRI", "EAST", "WEST"):
        assert resolve_station_in_journey(token, journey) == second.station_code
    assert resolve_station_in_journey("Nowhereville", journey) is None


def test_ask_missed_station_hindi_template():
    text = template_answer({"kind": "ask_missed_station", "train": "12728"}, "hi-IN")
    assert "12728" in text and "किस स्टेशन" in text


def test_catch_up_hindi_template_mentions_disclaimer_and_ntes():
    facts = {
        "kind": "catch_up",
        "train": "12728",
        "simulated": True,
        "options": [
            {
                "station_code": "KZJ",
                "station_name": "Kazipet Jn",
                "est_road_minutes": 42,
                "est_road_km": 28.0,
                "train_eta_p10_ist": "19:30",
            }
        ],
    }
    text = template_answer(facts, "hi-IN")
    assert "KZJ" in text and "42" in text and "NTES" in text and "लाइव ट्रैफिक नहीं" in text


def test_catch_up_phrasing_requires_road_minutes():
    facts = {
        "kind": "catch_up",
        "train": "12728",
        "simulated": True,
        "options": [
            {
                "station_code": "KZJ",
                "station_name": "Kazipet Jn",
                "est_road_minutes": 42,
                "est_road_km": 28.0,
                "train_eta_p10_ist": "19:30",
            }
        ],
        "alternative_trains": [
            {
                "train_id": "12740",
                "train_name": "Garib Rath",
                "departs_ist": "20:30",
                "same_day": True,
            }
        ],
    }
    fake = FakeSarvam(phrased="Go to Kazipet Jn (no live traffic, check NTES).")
    out = phrase_answer(fake, facts, "en-IN")
    assert "42 min" in out
    assert "12740" in out
    assert "today" in out.lower()


def test_no_catchup_template_recommends_switching_and_alternative_train():
    facts = {
        "kind": "no_catchup",
        "train": "12728",
        "simulated": True,
        "next_closest_stop": {
            "station_code": "SC",
            "station_name": "SECUNDERABAD JN",
            "margin_minutes": -18,
        },
        "alternative_trains": [
            {
                "train_id": "12740",
                "train_name": "Garib Rath",
                "departs_ist": "20:30",
                "same_day": True,
            }
        ],
    }
    en = template_answer(facts, "en-IN")
    assert "none of the upcoming stations look catchable" in en.lower()
    assert "switch to another train" in en.lower()
    assert "SECUNDERABAD JN" in en and "18 min" in en
    assert "Garib Rath" in en and "12740" in en and "today" in en.lower()

    hi = template_answer(facts, "hi-IN")
    assert "दूसरी ट्रेन" in hi and "12740" in hi and "आज" in hi


def test_no_catchup_phrasing_requires_alternative_train_id():
    facts = {
        "kind": "no_catchup",
        "train": "12728",
        "simulated": True,
        "alternative_trains": [
            {
                "train_id": "12740",
                "train_name": "Garib Rath",
                "departs_ist": "20:30",
                "same_day": False,
            }
        ],
    }
    fake = FakeSarvam(phrased="None of the stops are reachable, take another train.")
    out = phrase_answer(fake, facts, "en-IN")
    assert "12740" in out and "tomorrow" in out.lower()


def test_voice_ask_text_offline_fallback_works_without_sarvam_key(client, monkeypatch):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    app.dependency_overrides[get_sarvam_client] = lambda: None
    res = client.post(
        "/v1/voice/ask-text",
        json={"text": "Where is train 12302?", "language": "unknown"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["intent"] == "train_status"
    assert body["train_id"] == "12302"
    assert "12302" in body["answer_text"]
    assert "TEXT_FALLBACK_NO_SPEECH_KEY" in body["warnings"]

    hi_res = client.post(
        "/v1/voice/ask-text",
        json={"text": "ट्रेन 12302 कितनी लेट है?", "language": "unknown"},
    )
    assert hi_res.status_code == 200
    hi_body = hi_res.json()
    assert hi_body["language_code"] == "hi-IN"
    assert hi_body["intent"] == "train_delay"
    assert "12302" in hi_body["answer_text"]


def test_phrase_answer_rejects_hallucinated_numbers_and_raw_enums():
    facts = {
        "kind": "train_status",
        "train": "12302",
        "last_station": "CNB",
        "delay_minutes": 35,
        "simulated": False,
        "data_source": "HISTORICAL",
    }
    hallucinated = FakeSarvam(
        phrased="Train 12302 is delayed 35 minutes at CNB. Expected buffer 0 minutes, worst case 14 minutes short."
    )
    out = phrase_answer(hallucinated, facts, "hi-IN")
    assert "14" not in out and "बफर" not in out
    assert "12302" in out and "35" in out

    enum_leak = FakeSarvam(
        phrased="Train 12302 is delayed 35 minutes at CNB. Data source is HISTORICAL."
    )
    out2 = phrase_answer(enum_leak, facts, "en-IN")
    assert "HISTORICAL" not in out2
    assert "12302" in out2 and "35" in out2


def test_alternatives_requires_alt_train_id_and_rejects_incoming_train_id():
    facts = {
        "kind": "alternatives",
        "current_train": "12728",
        "options": [
            {"train_id": "17240", "train_name": "Simhadri Express", "departs_ist": "07:10"}
        ],
        "simulated": True,
    }
    bad = FakeSarvam(phrased="Train 12728 is the Simhadri Express departing at 07:10.")
    out = phrase_answer(bad, facts, "en-IN")
    assert "17240" in out
    assert "12728" not in out

    good = FakeSarvam(phrased="You can take Simhadri Express 17240 departing at 07:10.")
    assert phrase_answer(good, facts, "en-IN") == good.phrased


def test_national_schedule_train_12513_resolves_in_voice(client):
    use(FakeSarvam(
        transcript="where is train 12513",
        intent={"intent": "train_status", "train_number": "12513"},
    ))
    body = query(client).json()
    assert body["train_id"] == "12513"
    assert "12513" in body["answer_text"]
    assert "not found" not in body["answer_text"].lower()
    assert "no live delay updates" in body["answer_text"].lower()


def test_offline_intent_handles_regional_examples(client, monkeypatch):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    app.dependency_overrides[get_sarvam_client] = lambda: None

    te_res = client.post("/v1/voice/ask-text", json={"text": "నా కనెక్షన్ అందుతుందా?"})
    assert te_res.status_code == 200
    assert te_res.json()["intent"] == "connection_risk"

    ta_res = client.post("/v1/voice/ask-text", json={"text": "வேறு ரயில் இருக்கிறதா?"})
    assert ta_res.status_code == 200
    assert ta_res.json()["intent"] == "alternatives"