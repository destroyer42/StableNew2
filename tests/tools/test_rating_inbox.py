"""RATING-LOOP-1: ``tools/rating_inbox.py``, what still needs attention and what the answers say."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from tools import rating_inbox

pytestmark = pytest.mark.tool_nightly

QUESTION = {"criterion_id": "keep", "label": "Keep it?", "type": "enum"}


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "gateway" / "rating_tasks"
    path.mkdir(parents=True)
    return path


def _write(path: Path, document: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _register(
    folder: Path,
    task_id: str,
    criteria: list[dict[str, Any]],
    clips: list[str],
    *,
    age: float = 0.0,
) -> None:
    items = [{"item_id": "i1", "clips": [{"clip_id": c} for c in clips]}]
    path = _write(folder / f"{task_id}.json", {"criteria": criteria, "items": items, "result": {}})
    if age:
        then = time.time() - age
        os.utime(path, (then, then))


def _answer(folder: Path, task_id: str, answers: list[dict[str, Any]]) -> None:
    outcome = {"reason": "", "reveal": [], "at": "2099-01-01T00:00:00Z", "answers": answers}
    _write(folder / "state" / f"{task_id}.json", {"status": "done", "submissions": {"s": outcome}})


def _one(clip: str, notes: str = "", **values: str) -> dict[str, Any]:
    return {"item_id": "i1", "clip_id": clip, "values": values, "notes": notes}


def test_one_arm_per_item(folder: Path, tmp_path: Path) -> None:
    _register(folder, "one-arm", [QUESTION], ["A"])
    _answer(folder, "one-arm", [_one("A", "soft edges", keep="yes")])
    key = _write(tmp_path / "key.json", {"i1": {"arm": "raw_a", "seed": 1}})
    rating_inbox.write_sidecar(
        folder,
        "one-arm",
        key_file=key,
        arms={"raw_a": "Plain A"},
        score_command="python score.py",
        pass_rule="most are kept",
    )

    text = rating_inbox.report(folder, "one-arm")

    assert "Keep it?\n  Plain A: yes 1" in text
    assert "i1 A [Plain A]: soft edges" in text
    assert "Score with (not run): python score.py" in text and "most are kept" in text


def test_clip_numbered_arms(folder: Path, tmp_path: Path) -> None:
    criteria = [
        {"criterion_id": "same_1", "label": "Clip 1: same?", "type": "enum"},
        {"criterion_id": "same_2", "label": "Clip 2: same?", "type": "enum"},
        {
            "criterion_id": "use",
            "label": "Which would you use?",
            "type": "enum",
            "options": [{"value": v} for v in ("1", "2", "neither")],
        },
    ]
    _register(folder, "two-arms", criteria, ["1", "2"])
    _answer(folder, "two-arms", [_one("", same_1="yes", same_2="no", use="2")])
    key = _write(tmp_path / "key.json", {"i1": {"pair": "p", "arms": ["old", "new"]}})
    rating_inbox.write_sidecar(folder, "two-arms", key_file=key)

    text = rating_inbox.report(folder, "two-arms")

    assert "Clip N: same?\n  new: no 1\n  old: yes 1" in text
    assert "Which would you use?\n  new 1" in text


def test_pairs(folder: Path, tmp_path: Path) -> None:
    criteria = [{"criterion_id": "better", "label": "Looks better?", "type": "choice"}]
    _register(folder, "pairs-set", criteria, ["A", "B"])
    _answer(folder, "pairs-set", [_one("", better="B")])
    key = _write(
        tmp_path / "key.json", {"key": {"i1": {"prompt_id": "p", "A": "full", "B": "small"}}}
    )
    rating_inbox.write_sidecar(folder, "pairs-set", key_file=key)

    assert "Looks better?\n  small 1" in rating_inbox.report(folder, "pairs-set")


def test_without_a_sidecar_the_answers_are_plain(folder: Path) -> None:
    _register(folder, "no-key", [QUESTION], ["A"])
    _answer(folder, "no-key", [_one("A", keep="yes")])

    text = rating_inbox.report(folder, "no-key")

    assert "key is unknown" in text and "Keep it?\n  yes 1" in text


def test_nothing_is_shown_before_the_answers(folder: Path, tmp_path: Path) -> None:
    _register(folder, "open-set", [QUESTION], ["A"])
    key = _write(tmp_path / "key.json", {"i1": {"arm": "secret-arm"}})
    rating_inbox.write_sidecar(folder, "open-set", key_file=key)
    _write(folder / "state" / "open-set.json", {"status": "open"})

    with pytest.raises(ValueError, match="not answered"):
        rating_inbox.report(folder, "open-set")
    assert "secret-arm" not in "\n".join(rating_inbox.status_lines(folder))


def test_status_and_read_marks(folder: Path) -> None:
    _register(folder, "old-answer", [QUESTION], ["A"])
    _write(
        folder / "state" / "old-answer.json",
        {"status": "done", "submissions": {"s": {"reason": "", "at": "2000-01-01T00:00:00Z"}}},
    )
    _register(folder, "new-answer", [QUESTION], ["A"])
    _answer(folder, "new-answer", [])
    _register(folder, "not-sent", [QUESTION], ["A"])
    _write(folder / "waiting" / "not-sent.json", {"reason": "busy", "files_left": 3})

    text = "\n".join(rating_inbox.status_lines(folder))

    assert "new-answer: answered" in text and "not read" in text
    assert "old-answer" not in text  # answered before the read marks existed: only counted
    assert "1 older answered set(s)" in text
    assert "not-sent: waiting to go to the phone" in text and "3 file(s) left" in text
    since = rating_inbox._epoch("1999-01-01T00:00:00Z")
    assert "old-answer" in "\n".join(rating_inbox.status_lines(folder, since))
    assert rating_inbox.main(["--folder", str(folder), "mark-read", "new-answer"]) == 0
    # Read, but nobody wrote what came of it: still listed.
    [left] = [one for one in rating_inbox.status_lines(folder) if one.startswith("new-answer")]
    assert ", read" in left and "not read" not in left
    assert rating_inbox.main(["--folder", str(folder), "mark-read", "not-sent"]) == 1


def test_an_outcome_closes_a_set(folder: Path) -> None:
    _register(folder, "answered", [QUESTION], ["A"])
    _answer(folder, "answered", [])
    base = ["--folder", str(folder), "mark-read", "answered"]

    assert rating_inbox.main([*base, "--outcome", "B is\n the default."]) == 0

    assert rating_inbox.outcome_of(folder, "answered") == "B is the default."
    assert "answered: " not in "\n".join(rating_inbox.status_lines(folder))
    assert rating_inbox.wait(folder, 0) == []
    too_long = "x" * (rating_inbox.OUTCOME_LIMIT + 1)
    assert rating_inbox.main([*base, "--outcome", too_long]) == 1
    assert rating_inbox.outcome_of(folder, "answered") == "B is the default."


def test_status_names_prepared_sets_and_the_longest_waiting_answer_first(folder: Path) -> None:
    now = time.time()
    for task_id, days in (("a-newer", 1.5), ("b-older", 3.5)):
        _register(folder, task_id, [QUESTION], ["A"])
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - days * 86400))
        _write(
            folder / "state" / f"{task_id}.json",
            {"status": "done", "submissions": {"s": {"reason": "", "at": at}}},
        )
    _register(folder, "held", [QUESTION], ["A"])
    _write(folder / "prepared" / "held.json", {"order": 1, "files": {}})

    lines = rating_inbox.status_lines(folder, now - 10 * 86400)

    assert lines[0] == "Prepared, not sent yet (1):" and lines[1].startswith("held: ")
    assert lines[2].startswith("Answered, no outcome written (2)")
    assert lines[3].startswith("b-older: ") and lines[3].endswith("waits 3 days")
    assert lines[4].startswith("a-newer: ") and lines[4].endswith("waits 1 day")


def test_all_names_the_older_sets_too(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _register(folder, "old-answer", [QUESTION], ["A"])
    _write(
        folder / "state" / "old-answer.json",
        {"status": "done", "submissions": {"s": {"reason": "", "at": "2000-01-01T00:00:00Z"}}},
    )
    base = ["--folder", str(folder), "status"]
    assert rating_inbox.main(base) == 0
    assert "old-answer" not in capsys.readouterr().out
    assert rating_inbox.main([*base, "--all"]) == 0
    assert "old-answer: answered" in capsys.readouterr().out


def test_wait_ends_for_an_answered_set(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _register(folder, "later", [QUESTION], ["A"])
    monkeypatch.setattr(rating_inbox.time, "sleep", lambda _s: _answer(folder, "later", []))

    found = rating_inbox.wait(folder, None)

    assert [entry.task_id for entry in found] == ["later"]


def test_wait_ends_for_a_stuck_set_and_not_for_a_read_one(folder: Path) -> None:
    _register(folder, "answered", [QUESTION], ["A"])
    rating_inbox.marks(folder)
    _answer(folder, "answered", [])
    assert rating_inbox.main(["--folder", str(folder), "mark-read", "answered"]) == 0
    assert rating_inbox.wait(folder, 0) == []

    _register(folder, "stuck", [QUESTION], ["A"], age=rating_inbox.STUCK_SECONDS + 60)

    assert [entry.task_id for entry in rating_inbox.wait(folder, 0)] == ["stuck"]


def test_the_hook_lines_are_few_and_write_nothing(folder: Path) -> None:
    assert rating_inbox.hook_lines(folder) == []
    for number in range(9):
        _register(folder, f"stuck-{number}", [QUESTION], ["A"], age=3600)

    lines = rating_inbox.hook_lines(folder)

    assert len(lines) == 5 and lines[-1] == "- and 6 more"
    assert not rating_inbox.marks_path(folder).exists()
