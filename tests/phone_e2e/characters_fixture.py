"""CHAR-TRAIN-2B: the ``characters`` section as the PC publishes it, written by hand for the browser journeys.

No browser is imported here, so ``tests/review_gateway_service/test_characters_schema.py`` checks it locally too.
"""

from __future__ import annotations

from typing import Any

_WHY = {
    "reference_sheet": "making pictures at several head angles is not built",
    "training_stills": "making, rating and exporting the pictures is not built",
    "training_clips": "making the clips is not built; only a video LoRA needs them",
    "training": "it waits for a trainer that has passed a test",
    "test_and_use": "it waits for the training step",
}
_TITLES = {
    "set_up": "Set up",
    "reference_sheet": "Reference sheet",
    "training_stills": "Training stills",
    "training_clips": "Training clips",
    "training": "Training",
    "test_and_use": "Test and use",
}


def _step(
    step_id: str, state: str, label: str, detail: str = "", reason: str = ""
) -> dict[str, Any]:
    return {
        "id": step_id,
        "title": _TITLES[step_id],
        "state": state,
        "label": label,
        "detail": detail,
        "available": not reason,
        "reason": reason,
    }


def _waiting_steps() -> list[dict[str, Any]]:
    return [
        _step("set_up", "done", "Done"),
        _step("reference_sheet", "done", "Done"),
        _step("training_stills", "waiting_for_owner", "Waiting for you", "41 of 100 rated"),
        *(
            _step(step_id, "not_started", "Not available yet", reason=_WHY[step_id])
            for step_id in ("training_clips", "training", "test_and_use")
        ),
    ]


def characters_body() -> dict[str, Any]:
    return {
        "characters": [
            {
                "id": "char-a",
                "name": "Character A",
                "done": 2,
                "total": 6,
                "state": "Waiting for you",
                "steps": _waiting_steps(),
            },
            {
                "id": "char-b",
                "name": "Character B",
                "done": 1,
                "total": 6,
                "state": "Next: Reference sheet",
                "steps": [
                    _step("set_up", "done", "Done"),
                    *(
                        _step(step_id, "not_started", "Not available yet", reason=_WHY[step_id])
                        for step_id in _WHY
                    ),
                ],
            },
        ]
    }
