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


_WALK = (
    ("type", "Type", "What are you training?"),
    ("reference", "Reference", "The character and its reference picture"),
    ("angles", "Angles", "Angles: the reference sheet"),
    ("pictures", "Pictures", "Make the training pictures"),
    ("rate", "Rate", "Rate: keep or reject"),
    ("clips", "Clips", "Clips"),
    ("train", "Train", "Train"),
    ("test", "Test", "Test, fix and use"),
)


def _choice(choice_id: str, label: str, *, later: bool = False, fixed: bool = False) -> dict:
    return {"id": choice_id, "label": label, "about": "", "later": later, "fixed": fixed}


def _walk(current: int, action: dict[str, Any], *, revision: int = 3) -> dict[str, Any]:
    steps = [
        {"state": "done", "label": "Done", "note": "", "gate": []}
        if number < current
        else {
            "state": "not_started",
            "label": "Not available yet",
            "note": "Not built yet: it waits for the step before.",
            "gate": [{"text": "Kept pictures: 0 of 50", "ok": False}],
        }
        for number in range(1, len(_WALK) + 1)
    ]
    return {
        "revision": revision,
        "type": "character",
        "focus": ["face", "body"],
        "use": "stills",
        "place": f"Step {current} of 8",
        "current": current,
        "next": {"text": "", "button": True, **action},
        "steps": steps,
    }


def coached_body() -> dict[str, Any]:
    """The same characters from a PC with the walkthrough (CTW-1)."""

    body = characters_body()
    body["coach"] = {
        "steps": [
            {
                "id": step_id,
                "short": short,
                "title": title,
                "coach": [f"About {short}."],
                "advice": "",
            }
            for step_id, short, title in _WALK
        ],
        "types": [
            _choice("character", "One character"),
            *(_choice(one, one, later=True) for one in ("face_only", "outfit", "setting", "style")),
        ],
        "focus": [
            _choice("face", "Face", fixed=True),
            *(_choice(one.lower(), one) for one in ("Body", "Hands", "Anatomy")),
        ],
        "uses": [_choice("stills", "Pictures"), _choice("video", "Clips")],
    }
    first, second = body["characters"]
    first["walk"] = _walk(5, {"id": "rate", "label": "Rate in To Rate"})
    first["walk"]["steps"][4].update(
        state="waiting_for_owner", label="Waiting for you", note="41 of 100 rated"
    )
    second["walk"] = _walk(2, {"id": "edit_character", "label": "Finish the set-up"})
    second["walk"]["steps"][1]["gate"] = [
        {"text": "Trigger word", "ok": True, "blocks": True},
        {"text": "Build phrase", "ok": False, "blocks": True},
    ]
    return body


def _row(number: int) -> dict[str, Any]:
    return {"id": f"r{number:03}", "text": f"Close-up, front, look {number}"}


def pictures_body() -> dict[str, Any]:
    """CHAR-TRAIN-3B1: ``char-a`` has a sitting that waits, ``char-b`` a plan of which nothing is queued yet."""

    def view(**changes: Any) -> dict[str, Any]:
        return {
            "run": "",
            "editable": True,
            "made": 100,
            "made_choices": [50, 100, 150],
            "outfits": ["a plain shirt", "a warm coat"],
            "settings": ["a park", "a kitchen"],
            "lines": ["No plan yet."],
            "table": [],
            "next": [],
            "off": [],
            "failed": [],
            "task": "",
            **changes,
        }

    line = {"planned": 20, "front": 10, "three_quarter": 6, "side": 4}
    table = [{"label": "Close-up", **line, "made": 0, "kept": 0, "rejected": 0}]
    planned = view(
        run="run-0001",
        lines=["3 pictures planned."],
        table=table,
        next=[_row(1), _row(2), _row(3)],
        off=[_row(4)],
        failed=[{**_row(5), "reason": "Out of memory"}],
    )
    rating = view(run="run-0001", editable=False, table=table, task="char-pictures-1")
    return {
        "empty": view(),
        "characters": [{"id": "char-a", **rating}, {"id": "char-b", **planned}],
        "left_out": [],
    }


def set_body() -> dict[str, Any]:
    """CHAR-TRAIN-3B2: the kept set of ``char-b``, two pictures short, with one early folder."""

    return {
        "characters": [
            {
                "id": "char-b",
                "run": "run-0001",
                "lines": ["48 of 50 kept."],
                "gaps": [{"label": "Close-up", "kept": 8, "wanted": 10, "missing": 2}],
                "missing": [_row(6), _row(7)],
                "missing_text": "Missing 2. You kept 48 of 50 rated pictures.",
                "export": True,
                "export_text": "Copies the 48 kept pictures. This is early.",
                "exports": [
                    {"id": "export-0001", "state": "not_ready", "text": "export-0001: not ready."}
                ],
            }
        ]
    }


def making_body() -> dict[str, Any]:
    """The coached characters with ``char-b`` at the training pictures."""

    body = coached_body()
    body["characters"][1]["walk"] = _walk(
        4, {"id": "make_pictures", "label": "Make the next 3 pictures"}
    )
    return body


def reference_body(*digests: str, revision: int = 3) -> dict[str, Any]:
    """Step 2 of character B (CTW-2): the last of its pictures has a warning. Character A did not fit."""

    good = [{"text": "PNG, a format that works", "ok": True}, {"text": "768 pixels", "ok": True}]
    small = [good[0], {"text": "300 pixels: small", "ok": False}]
    return {
        "characters": [
            {
                "id": "char-b",
                "revision": revision,
                "name": "Character B",
                "trigger": "chr_b",
                "class_word": "woman",
                "build_phrase": "",
                "confirmed_adult": True,
                "confirmed_ai_generated": False,
                "pictures": [
                    {
                        "sha256": digest,
                        "ok": number < len(digests),
                        "checks": good if number < len(digests) else small,
                    }
                    for number, digest in enumerate(digests, start=1)
                ],
            }
        ],
        "left_out": ["char-a"],
        "max_pictures": 8,
        "not_checked": "The face is not checked yet.",
    }


def angles_body() -> dict[str, Any]:
    """Step 3 of character B (CTW-3): one side view is missing. Character A's sitting waits."""

    def action(act: str, label: str, **more: Any) -> dict[str, Any]:
        text = "Queues 4 jobs with Klein edit."
        return {
            "act": act,
            "label": label,
            "text": text,
            "rows": [],
            "angle": "",
            "editor": "",
        } | more

    more = action(
        "more",
        "Make 4 more of the left side",
        angle="side_left",
        rows=[f"side_left-{number}" for number in range(3, 7)],
    )
    table = [
        {"label": "Front", "made": 2, "kept": 1, "rejected": 1},
        {"label": "Side left", "made": 2, "kept": 0, "rejected": 2},
    ]
    lines = ["Made 14 of 14, kept 6, rejected 8."]
    shown = {"run": "run-0001", "lines": lines, "table": table}
    better = action("reference", "Choose a better front picture")
    rate = action("rate", "Rate the angle pictures")
    return {
        "characters": [
            {"id": "char-a", **shown, "actions": [rate], "task": "character-angles-1"},
            {"id": "char-b", **shown, "actions": [more, better], "task": ""},
        ],
        "left_out": [],
    }


def angled_body() -> dict[str, Any]:
    """The coached characters: A waits at step 3 for its rating, B has one angle to make again."""

    body = coached_body()
    first, second = body["characters"]
    first["walk"] = _walk(3, {"id": "rate", "label": "Rate in To Rate"})
    first["walk"]["steps"][2].update(state="waiting_for_owner", label="Waiting for you")
    second["walk"] = _walk(3, {"id": "make_angles", "label": "Make 4 more of the left side"})
    return body
