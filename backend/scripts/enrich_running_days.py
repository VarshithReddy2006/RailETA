"""Enrich indian_trains.json with a deterministic 7-day running mask ('days': Mon..Sun).

Preserves existing 'days' if already present and ensures canonical corridor
trains, suburban MEMU/Pass/Hyd services, and the majority of daily trains have
'1111111', while assigning realistic tri-weekly / bi-weekly / weekly patterns
to express/superfast trains so weekday rollovers (Mon vs Tue) are observable.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

DAILY_MASK = "1111111"
NON_DAILY_PATTERNS = (
    "1010100",  # Mon, Wed, Fri
    "0101010",  # Tue, Thu, Sat
    "1001000",  # Mon, Thu
    "0100100",  # Tue, Fri
    "0010010",  # Wed, Sat
    "0000001",  # Sun weekly
    "0000100",  # Fri weekly
    "1110110",  # Excl Thu & Sun
)
ALWAYS_DAILY_IDS = frozenset({"12728", "12302", "12734", "12759", "12627", "12841", "DEMO-101"})
DAILY_TYPES = frozenset({"Pass", "MEMU", "Hyd"})


def compute_days_mask(train_num: str, train_type: str) -> str:
    clean = train_num.strip().upper()
    if clean in ALWAYS_DAILY_IDS or train_type in DAILY_TYPES:
        return DAILY_MASK
    digest = hashlib.sha256(clean.encode("utf-8")).digest()
    bucket = digest[0] % 10
    if bucket < 6:
        return DAILY_MASK
    return NON_DAILY_PATTERNS[digest[1] % len(NON_DAILY_PATTERNS)]


def enrich_file(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    for row in data:
        if isinstance(row, dict) and not row.get("days"):
            row["days"] = compute_days_mask(str(row.get("num", "")), str(row.get("type", "")))
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(data)


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    targets = [
        root / "backend" / "app" / "data" / "fixtures" / "indian_trains.json",
        root / "frontend" / "public" / "data" / "indian_trains.json",
    ]
    for target in targets:
        if target.exists():
            count = enrich_file(target)
            print(f"Enriched {count} trains in {target}")


if __name__ == "__main__":
    main()
