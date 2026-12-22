"""A model catalogue with made-up names and figures (ANALYTICS-2)."""

from __future__ import annotations

from typing import Any

from src.analytics import model_catalogue as mc


def made_up_catalogue(timings: int = 3) -> dict[str, Any]:
    doc = mc.empty_catalogue("2026-01-02T03:04:05Z")
    who = {
        "area": "image",
        "model_id": "m1",
        "model_name": "Model One",
        "origin": "ours",
        "source": "note 1",
    }
    doc["models"] = [
        {"id": "m1", "area": "image", "name": "Model One", "origins": ["ours"], "source": "note 1"},
        {
            "id": "m2",
            "area": "image",
            "name": "Model Two",
            "origins": ["theirs"],
            "source": "note 2",
        },
    ]
    doc["timings"] = [
        {**who, "id": f"t{n}", "stage": f"stage {n}", "seconds": 50.0 - n / 2, "low": 1.0, "high": 60.0,
         "warm_cold": "cold" if n else "warm", "host": "10 GB", "date": "2026-01-01"}
        for n in range(timings)
    ]  # fmt: skip
    doc["ratings"] = [{**who, "id": "r1", "measure": "faces", "result": "good", "score": 4}]
    doc["features"] = [
        {**who, "id": "f1", "feature": "Hands", "state": "tested", "evidence": "a test"}
    ]
    doc["outside"] = [
        {**who, "id": f"o{n}", "feature": f"Trick {n}", "outside": "likely", "test_cost": "settings only",
         "cost_rank": 9 - n}
        for n in range(3)
    ]  # fmt: skip
    doc["gaps"] = [
        {
            "id": "g1",
            "kind": "no_rating",
            "text": "Model Two is unrated",
            "origin": "ours",
            "source": "x",
        }
    ]
    doc["unmatched"] = [{"origin": "ours", "kind": "timing", "name": "Model Three", "source": "x"}]
    assert not mc.validate_catalogue(doc)
    return doc
