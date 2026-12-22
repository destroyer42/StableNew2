"""Synthetic rating payloads (RG-170). No real eval content: names and text here are placeholders."""

from __future__ import annotations

import struct
import uuid
import zlib
from typing import Any

from tests.review_gateway_service.conftest import SCHEMA_VERSION, Rig, sha

NOW = "2026-11-25T12:00:00Z"
CLIP_A = b"clip-a" * 8
CLIP_B = b"clip-b" * 8
REFERENCE = b"reference" * 4


def media(data: bytes, content_type: str = "video/mp4") -> dict[str, Any]:
    return {"sha256": sha(data), "bytes": len(data), "content_type": content_type}


def pair_task(task_id: str = "demo-pairs", **changes: Any) -> dict[str, Any]:
    task = {
        "schema_version": SCHEMA_VERSION,
        "type": "rating_task",
        "task_id": task_id,
        "title": "Demo A/B",
        "kind": "pairs",
        "state": "open",
        "instructions": "Play both, then choose.",
        "created_at": NOW,
        "criteria": [
            {
                "criterion_id": "motion",
                "label": "Better motion",
                "type": "choice",
                "required": True,
            },
            {"criterion_id": "stable", "label": "More stable", "type": "choice", "required": True},
        ],
        "items": [
            {
                "item_id": item_id,
                "context": "a placeholder request",
                "reference": media(REFERENCE, "image/webp"),
                "clips": [
                    {"clip_id": "A", "label": "A", "media": media(CLIP_A)},
                    {"clip_id": "B", "label": "B", "media": media(CLIP_B)},
                ],
            }
            for item_id in ("p01", "p02")
        ],
    }
    task.update(changes)
    return task


def score_task(task_id: str = "demo-scores") -> dict[str, Any]:
    task = pair_task(task_id, kind="scores", title="Demo scores")
    task["criteria"] = [
        {
            "criterion_id": "fidelity",
            "label": "Looks like the source",
            "type": "score",
            "required": True,
        },
        {
            "criterion_id": "action",
            "label": "Did the action happen?",
            "type": "enum",
            "required": True,
            "options": [
                {"value": "achieved", "label": "Yes"},
                {"value": "not_achieved", "label": "No"},
            ],
        },
        {"criterion_id": "overall", "label": "Overall", "type": "score", "required": False},
    ]
    task["items"] = task["items"][:1]
    return task


def ranking_task(task_id: str = "demo-ranking") -> dict[str, Any]:
    task = pair_task(task_id, kind="ranking", title="Demo ranking")
    task["criteria"] = [
        {"criterion_id": "motion", "label": "Motion", "type": "rank", "required": True}
    ]
    task["items"] = task["items"][:1]
    return task


LETTERS = "ABCDEFGHIJKL"


def grid_picture(item_id: str, clip_id: str) -> bytes:
    """A small, real PNG of one picture of a grid task; its colour differs per item and picture."""

    colour = (ord(clip_id) * 20 % 256, int(item_id[1:]) * 50 % 256, 120)
    rows = b"".join(b"\x00" + bytes(colour) * 8 for _ in range(8))

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def grid_task(
    task_id: str = "demo-grid",
    counts: tuple[int, ...] = (6, 3),
    *,
    checklist: bool = True,
    adherence: bool = True,
    thumbs: bool = False,
) -> dict[str, Any]:
    """A ranking with per-picture criteria (RG-RANK): one item per count, the first with a checklist."""

    def clip(name: str, label: str, values: list[tuple[str, str]]) -> dict[str, Any]:
        return {
            "criterion_id": name,
            "label": label,
            "type": "enum",
            "required": False,
            "scope": "clip",
            "options": [{"value": value, "label": text} for value, text in values],
        }

    task = pair_task(task_id, kind="ranking", title="Demo grid")
    task["criteria"] = [
        {"criterion_id": "rank", "label": "Best first", "type": "rank", "required": True},
        clip("reject", "Reject", [("bad", "Bad"), ("blocked", "Blocked")]),
        clip("anatomy", "Anatomy", [("yes", "Anatomy problem")]),
    ]
    if adherence:
        marks = [("met", "Met"), ("partly", "Partly"), ("missed", "Missed")]
        task["criteria"].append(clip("adherence", "Against the checklist", marks))
    items = []
    for number, count in enumerate(counts, start=1):
        item_id = f"s{number:02d}"
        item: dict[str, Any] = {
            "item_id": item_id,
            "title": f"Scene {number}",
            "context": "a placeholder request",
            "clips": [
                {
                    "clip_id": letter,
                    "label": letter,
                    "media": media(grid_picture(item_id, letter), "image/png"),
                    # Another picture's bytes stand in for the small copy, so that the two addresses differ.
                    **(
                        {"thumb": media(grid_picture("s04", letter), "image/png")} if thumbs else {}
                    ),
                }
                for letter in LETTERS[:count]
            ],
        }
        if checklist and number == 1:
            item["checklist"] = ["one subject", "red door", "no text"]
        items.append(item)
    task["items"] = items
    return task


def choice_task(task_id: str = "demo-choice") -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "rating_task",
        "task_id": task_id,
        "title": "Which step count next?",
        "kind": "choice",
        "state": "open",
        "created_at": NOW,
        "criteria": [
            {
                "criterion_id": "pick",
                "label": "Pick one",
                "type": "enum",
                "required": True,
                "options": [
                    {"value": "hy8", "label": "8 steps", "recommended": True},
                    {"value": "hy12", "label": "12 steps"},
                ],
            }
        ],
        "items": [{"item_id": "q1", "context": "Which should run?"}],
    }


def submission_page() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "rating_submission_page",
        "submissions": [
            {
                "submission_id": str(uuid.uuid4()),
                "task_id": "demo-pairs",
                "device_id": "device-0001",
                "created_at": NOW,
                "answers": [
                    {"item_id": "p01", "clip_id": "", "values": {"motion": "A"}, "notes": ""}
                ],
            }
        ],
    }


def acknowledgement(
    submission_id: str | None = None, outcome: str = "applied", **fields: Any
) -> dict:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "type": "rating_acknowledgement",
        "submission_id": submission_id or str(uuid.uuid4()),
        "outcome": outcome,
        "acknowledged_at": NOW,
    }
    payload.update(fields)
    return payload


BLOBS = {sha(data): data for data in (CLIP_A, CLIP_B, REFERENCE)}
BLOBS.update(
    {
        sha(grid_picture(f"s{number:02d}", letter)): grid_picture(f"s{number:02d}", letter)
        for number in range(1, 5)
        for letter in LETTERS
    }
)


def publish(rig: Rig, task: dict[str, Any]) -> dict[str, Any]:
    """Send a task and the bytes the gateway asks for; returns the final reply."""

    response = rig.sync.post("/sync/v1/rating-tasks", json=task)
    assert response.status_code == 200, response.text
    for digest in response.json()["missing"]:
        uploaded = rig.sync.put(f"/sync/v1/rating-media/{digest}", content=BLOBS[digest])
        assert uploaded.status_code in (200, 201), uploaded.text
    return rig.sync.post("/sync/v1/rating-tasks", json=task).json()
