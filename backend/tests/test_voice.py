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