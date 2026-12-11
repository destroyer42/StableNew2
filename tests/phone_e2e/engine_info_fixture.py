"""PHONE-ENGINE: the ``engine_info`` section as the PC publishes it, written by hand for the browser journeys.

No browser is imported here, so ``tests/review_gateway_service/test_engine_info_schema.py`` can check the same body
against the gateway's schema locally, where the browser job (CI only) cannot run.
"""

from __future__ import annotations

from typing import Any

FULL = "wan22_i2v_a14b_4step_full_picture_v1"
LTX = "ltx25_distilled_i2v_v1"
FOLLOW = "wan_animate2_drive_i2v_v1"
EXPERIMENTAL = "Experimental: Wan-Animate-2 driving video has not been proven on this PC."


def _recent(finished: int, failed: int, rated: int) -> list[dict[str, Any]]:
    ok = [
        {"at": f"2026-12-10T10:{n:02d}:00Z", "ok": True, "rated": n < rated}
        for n in range(finished)
    ]
    bad = [{"at": f"2026-12-09T09:{n:02d}:00Z", "ok": False, "rated": False} for n in range(failed)]
    return ok + bad


def _length(max_s: float, fps: int) -> dict[str, Any]:
    return {"min_s": 1.1, "max_s": max_s, "default_s": 5.1 if max_s > 5.1 else max_s, "fps": fps}


def engine_info_body() -> dict[str, Any]:
    """Three engines: one with no clip yet, one with clips and none rated, and the Follow engine with rated clips."""

    return {
        "engines": [
            {
                "id": FULL,
                "label": "A14B full picture",
                "approved": True,
                "experimental": False,
                "warnings": [],
                "length": _length(7.6, 16),
                "follow": False,
                "align": {"supported": False, "offer": False},
                "results": {
                    "count": 0,
                    "ok": 0,
                    "failed": 0,
                    "rated": 0,
                    "recent": [],
                    "ratings": [],
                },
            },
            {
                "id": LTX,
                "label": "LTX-2.5",
                "approved": False,
                "experimental": True,
                "warnings": ["Experimental: screened once."],
                "length": _length(6.0, 24),
                "follow": False,
                "align": {"supported": False, "offer": False},
                "results": {
                    "count": 3,
                    "ok": 2,
                    "failed": 1,
                    "rated": 0,
                    "recent": _recent(2, 1, 0),
                    "ratings": [],
                },
            },
            {
                "id": FOLLOW,
                "label": "Wan-Animate-2 Driving Video Motion",
                "approved": False,
                "experimental": True,
                "warnings": [EXPERIMENTAL],
                "length": _length(5.0, 24),
                "follow": True,
                "align": {"supported": True, "offer": True},
                "results": {
                    "count": 4,
                    "ok": 4,
                    "failed": 0,
                    "rated": 3,
                    "recent": _recent(4, 0, 3),
                    "ratings": [
                        {"id": "motion", "label": "Motion", "rated": 3, "good": 2, "partly": 0},
                        {"id": "action", "label": "Action", "rated": 2, "good": 1, "partly": 1},
                    ],
                },
            },
        ]
    }
