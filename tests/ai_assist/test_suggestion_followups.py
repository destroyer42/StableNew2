"""AUDIT-09: follow-up records say what happened to a suggestion, in codes only."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.ai_assist.events import USER_ACTIONS, EventLog
from src.ai_assist.framing import FRAME_VERSION
from src.ai_assist.paths import events_path
from src.ai_assist.service import AiAssistService
from src.ai_assist.status import read_status
from tools.ai_suggestion_report import lines, summarise


def _service(path: Path) -> AiAssistService:
    service = AiAssistService.__new__(AiAssistService)
    service._events = EventLog(path)
    return service


@pytest.mark.parametrize("action", sorted(USER_ACTIONS))
def test_each_action_writes_one_content_free_record(tmp_path: Path, action: str) -> None:
    path = tmp_path / "events.jsonl"
    assert _service(path).record_user_action("r1", "prompt_rewrite", action)
    (record,) = EventLog(path).tail(10)
    assert set(record) == {"utc", "request_id", "kind", "user_action", "frame_version"}
    assert record["request_id"] == "r1" and record["user_action"] == action
    assert record["frame_version"] == FRAME_VERSION


@pytest.mark.parametrize(
    "field, value",
    [
        ("user_action", "x" * 81),
        ("user_action", "C:/Users/someone/pack.txt"),
        ("user_action", "a red fox"),
        ("frame_version", "ai_assist.frame/" + "3" * 80),
        ("frame_version", "C:/models/secret.safetensors"),
        ("frame_version", 3),
        ("suggestion_text", "a red fox"),
    ],
)
def test_content_cannot_be_carried(tmp_path: Path, field: str, value: object) -> None:
    path = tmp_path / "events.jsonl"
    with pytest.raises(ValueError):
        EventLog(path).append({"request_id": "r1", field: value})
    assert not path.exists()


def test_a_phone_id_counts_only_when_this_pc_delivered_it(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    service = _service(path)
    log = EventLog(path)
    log.append({"request_id": "phone-abc12345", "kind": "slot_variety", "outcome": "suggestion"})
    assert not service.record_phone_apply("unknown99")
    assert service.record_phone_apply("abc12345")
    assert [r.get("user_action") for r in log.tail(10)] == [None, "applied"]


def test_the_summary_groups_by_surface_kind_and_frame_version() -> None:
    def record(request_id: str, **fields: str) -> dict[str, str]:
        return {
            "request_id": request_id,
            "kind": "slot_variety",
            "frame_version": FRAME_VERSION,
            **fields,
        }

    records = [
        record("d1", outcome="suggestion"),
        record("d1", user_action="applied"),
        record("d1", user_action="applied"),
        record("d1", user_action="undone"),
        record("d2", user_action="dismissed"),
        record("phone-1", outcome="suggestion"),
        record("phone-1", user_action="applied"),
        record("phone-2", outcome="suggestion"),
    ]
    rows = summarise(records)
    assert rows[("desktop", "slot_variety", FRAME_VERSION)] == {
        "total": 2,
        "applied": 1,
        "undone": 1,
        "dismissed": 1,
        "expired": 0,
    }
    assert rows[("phone", "slot_variety", FRAME_VERSION)]["total"] == 2
    assert rows[("phone", "slot_variety", FRAME_VERSION)]["applied"] == 1
    assert "1 of 2, 50%" in "\n".join(lines(rows))


def test_status_reads_past_a_follow_up_to_the_last_outcome(tmp_path: Path) -> None:
    log = EventLog(events_path(tmp_path))
    log.append({"request_id": "r1", "kind": "prompt_rewrite", "outcome": "suggestion"})
    _service(events_path(tmp_path)).record_user_action("r1", "prompt_rewrite", "applied")
    assert read_status(tmp_path).last_outcome == "suggestion"
