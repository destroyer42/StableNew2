"""LEARNING-DAILY-TEN between the PC and the phone, through the real gateway app in process (the RG-170 rig)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from src.app import review_gateway_ratings
from src.app.daily_ten_source import daily_ten_of, prepare_for, recent_pictures
from src.app.site_library_index import index_for
from src.learning.daily_ten import DailyTen
from tests.app.test_review_gateway_ratings import Env
from tests.learning.daily_ten_samples import Rig, picture


class Both:
    """The phone rig and a daily ten over the same rating folder."""

    def __init__(self, tmp_path: Path) -> None:
        self.env = Env(tmp_path / "sync")
        self.rig = Rig(tmp_path / "pc", folder=self.env.folder)
        self.env.ratings._prepare = prepare_for(self.rig.daily)

    def ratings(self) -> dict[str, int]:
        found = {}
        if self.rig.records.is_file():
            for line in self.rig.records.read_text(encoding="utf-8").splitlines():
                marks = json.loads(line)["metadata"]
                if marks.get("record_kind") == "review_tab_feedback":
                    assert marks["review_scores_item"] not in found, "rated twice"
                    found[marks["review_scores_item"]] = marks["user_rating"]
        return found


@pytest.fixture
def both(tmp_path: Path) -> Both:
    return Both(tmp_path)


def test_the_days_set_reaches_the_phone_once_and_never_while_a_job_runs(both: Both) -> None:
    both.rig.add(12)
    both.env.phone()
    both.env.step(busy=True)
    assert both.env.tasks() == []
    both.env.step()
    both.env.step()
    [task] = both.env.tasks()
    assert (task["state"], task["total"]) == ("open", 10)
    shown = json.dumps(both.env.task(task["task_id"]))
    assert shown.count("Prompt: a red teapot on a table") == 10
    for secret in (".png", str(both.rig.output), "common", "Euler"):
        assert secret not in shown, secret


def test_a_partly_answered_set_counts_what_was_answered_once(both: Both) -> None:
    both.rig.add(12)
    both.env.phone()
    both.env.step()
    [task] = both.env.tasks()
    answers = [("i01", "c1", {"overall": "5"}), ("i02", "c1", {"overall": "2", "face": "1"})]
    both.env.answer_and_submit(task["task_id"], [*answers, ("i03", "c1", {"face": "3"})])
    both.env.transport.fail.add("/sync/v1/rating-acks")  # the same answers are read again
    both.env.step()
    both.env.step()
    assert both.ratings() == {"i01": 5, "i02": 2}
    assert [t["state"] for t in both.env.tasks()] == ["done"]
    assert both.rig.daily.view().task_id == ""


def test_an_item_rated_on_the_pc_is_done_on_the_phone_and_keeps_its_rating(both: Both) -> None:
    both.rig.add(12)
    both.env.phone()
    both.env.step()
    [task] = both.env.tasks()
    task_id = task["task_id"]
    both.rig.daily.rate(task_id, "i01", {"overall": 4})
    both.env.step()
    items = both.env.task(task_id)["items"]
    assert [item["item_id"] for item in items if item.get("rated")] == ["i01"]
    assert both.env.tasks()[0]["answered"] == 1

    both.env.answer_and_submit(
        task_id, [("i01", "c1", {"overall": "1"}), ("i02", "c1", {"overall": "3"})]
    )
    both.env.step()
    assert both.ratings() == {"i01": 4, "i02": 3}


def test_a_set_closed_on_the_pc_is_done_on_the_phone(both: Both) -> None:
    both.rig.add(3)
    both.env.phone()
    both.env.step()
    both.rig.daily.finish(both.env.tasks()[0]["task_id"])
    both.env.step()
    assert [task["state"] for task in both.env.tasks()] == ["done"]


def test_an_older_gateway_gets_the_set_without_the_new_fields(both: Both, monkeypatch) -> None:
    both.rig.add(3)
    both.env.client.features = frozenset(both.env.client.features) - {
        review_gateway_ratings.PARTIAL_FEATURE
    }
    sent: list[dict] = []
    post = both.env.client.post_rating_task
    monkeypatch.setattr(both.env.client, "post_rating_task", lambda m: (sent.append(m), post(m))[1])
    both.env.step()
    assert sent and all("partial" not in manifest for manifest in sent)
    assert not any("rated" in item for manifest in sent for item in manifest["items"])


def test_a_failing_pick_does_not_stop_the_other_sets(both: Both) -> None:
    def broken(busy: bool, cancel: Event) -> None:
        raise OSError("locked")

    both.env.ratings._prepare = broken
    both.env.register_pairs()
    both.env.phone()
    both.env.step()
    assert [task["task_id"] for task in both.env.tasks()] == ["demo-pairs"]


def test_recent_pictures_come_from_the_output_index_by_time(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STABLENEW_SITE_LIBRARY_CACHE_DIR", str(tmp_path / "cache"))
    root = (tmp_path / "output").resolve()
    new = picture(root / "run" / "new.png", 1)
    index = index_for(root)
    with index.connection() as db:
        now = int(datetime.now(UTC).timestamp() * 1_000_000)
        old = now - 40 * 86_400 * 1_000_000
        rows = (
            ("a", "run/new.png", "image", now, "{}", 1),
            ("b", "run/old.png", "image", old, "{}", 1),
            ("c", "run/clip.mp4", "video", now, "{}", 1),
            ("d", "_archive/run/gone.png", "image", now, "{}", 1),
            ("e", "run/input.png", "image", now, '{"role": "retained_source"}', 1),
        )
        db.executemany(
            "INSERT INTO media (key, path, version, sidecar, kind, name, timestamp, source, prompt,"
            " tags, body, enriched, folder) VALUES (?, ?, '', '', ?, '', ?, '', '', '', ?, ?, '')",
            rows,
        )
    assert recent_pictures(root, datetime.now(UTC) - timedelta(days=14)) == [new]


def test_the_phone_sync_and_the_window_share_one_daily_ten(tmp_path: Path) -> None:
    from src.app.runtime_stack import build_review_gateway_sync

    app = SimpleNamespace(_config_manager=None, job_service=SimpleNamespace(runner=None))
    sync = build_review_gateway_sync(
        app, state_dir=tmp_path / "state", records_path=tmp_path / "records.jsonl"
    )
    daily = daily_ten_of(app)
    assert isinstance(daily, DailyTen)
    assert daily.folder == sync._ratings.folder
    assert daily.records == tmp_path / "records.jsonl"
    assert sync._ratings._prepare is not None
    assert not daily.folder.exists()  # starting the app picks nothing
