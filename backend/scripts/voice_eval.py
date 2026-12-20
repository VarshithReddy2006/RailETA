"""Phase 3 accuracy check: speak test queries through Sarvam TTS, send them to /v1/voice/query.

Run from the ``backend`` directory (uses real Sarvam credits, roughly 3 calls per case):

    python scripts/voice_eval.py              # all cases
    python scripts/voice_eval.py --lang te-IN # one language

Reads SARVAM_API_KEY from the environment or the repo-root ``.env``. The key is never printed.

Caveat: TTS speech is much cleaner than a real person on a noisy platform, so treat these numbers
as an upper bound. Record real clips and send them with curl to check real-world accuracy.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.services.sarvam_client import SarvamClient  # noqa: E402
from scripts.sarvam_smoke import load_key  # noqa: E402


@dataclass(frozen=True)
class Case:
    lang: str
    text: str
    intent: str
    train: str


STATUS = "train_status"
DELAY = "train_delay"

CASES = [
    # Train status with a spoken number, in every language that has a voice.
    Case("hi-IN", "ट्रेन 12302 कहाँ है?", STATUS, "12302"),
    Case("en-IN", "Where is train 12302?", STATUS, "12302"),
    Case("te-IN", "12302 రైలు ఎక్కడ ఉంది?", STATUS, "12302"),
    Case("ta-IN", "12302 ரயில் எங்கே இருக்கிறது?", STATUS, "12302"),
    Case("ml-IN", "12302 ട്രെയിൻ എവിടെയാണ്?", STATUS, "12302"),
    Case("mr-IN", "12302 ट्रेन कुठे आहे?", STATUS, "12302"),
    Case("kn-IN", "12302 ರೈಲು ಎಲ್ಲಿದೆ?", STATUS, "12302"),
    Case("bn-IN", "12302 ট্রেন কোথায়?", STATUS, "12302"),
    Case("gu-IN", "12302 ટ્રેન ક્યાં છે?", STATUS, "12302"),
    Case("pa-IN", "12302 ਟ੍ਰੇਨ ਕਿੱਥੇ ਹੈ?", STATUS, "12302"),
    Case("od-IN", "12302 ଟ୍ରେନ୍ କେଉଁଠାରେ ଅଛି?", STATUS, "12302"),
    # Delay questions.
    Case("hi-IN", "ट्रेन 12302 कितनी लेट है?", DELAY, "12302"),
    Case("en-IN", "How late is train 12302?", DELAY, "12302"),
    # Train named instead of numbered (tests transliteration and name matching).
    Case("en-IN", "Where is the Rajdhani?", STATUS, "12302"),
    Case("hi-IN", "राजधानी एक्सप्रेस कहाँ है?", STATUS, "12302"),
    Case("te-IN", "రాజధాని ఎక్స్‌ప్రెస్ ఎక్కడ ఉంది?", STATUS, "12302"),
    Case("en-IN", "Where is the Godavari Express?", STATUS, "12728"),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", help="Only run cases for this language code, e.g. te-IN")
    args = parser.parse_args()

    cases = [c for c in CASES if not args.lang or c.lang == args.lang]
    key = load_key()
    os.environ.setdefault("SARVAM_API_KEY", key)
    sarvam = SarvamClient(key)
    client = TestClient(app)

    lang_ok = intent_ok = train_ok = 0
    print(f"{'lang':6} {'detected':9} {'intent':13} {'train':6} {'sec':>5}  heard")
    for case in cases:
        audio = sarvam.synthesize(case.text, case.lang)
        started = time.perf_counter()
        resp = client.post("/v1/voice/query", content=audio, headers={"Content-Type": "audio/wav"})
        took = time.perf_counter() - started
        if resp.status_code != 200:
            print(f"{case.lang:6} HTTP {resp.status_code} {resp.text[:120]}")
            continue
        body = resp.json()
        l, i, t = body["language_code"] == case.lang, body["intent"] == case.intent, body["train_id"] == case.train
        lang_ok, intent_ok, train_ok = lang_ok + l, intent_ok + i, train_ok + t
        flags = f"{'ok ' if l else 'BAD'} {'ok ' if i else 'BAD'} {'ok ' if t else 'BAD'}"
        print(f"{case.lang:6} {str(body['language_code']):9} {body['intent']:13} {str(body['train_id']):6} "
              f"{took:5.1f}  [{flags}] {body['transcript']}")
        print(f"       -> {body['answer_text']}")

    n = len(cases)
    print(f"\nlanguage {lang_ok}/{n}  intent {intent_ok}/{n}  train {train_ok}/{n}")


if __name__ == "__main__":
    main()
