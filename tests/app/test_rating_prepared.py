"""TO-RATE-FLOW: prepared sets open by themselves, and an empty To rate list says why. Placeholders only."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from src.app.daily_ten_source import phone_sets_text
from src.app.rating_waiting import note_waiting, outlook, outlook_text
from src.app.review_gateway_ratings import ENCODE_SECONDS_PER_CYCLE, RatingTaskSync
from src.video.rating_prepared import OPEN_SETS_LIMIT, prepared_sets
from src.video.video_eval_rating_task import RatingSpecError, register_rating_task
from tests.app.test_review_gateway_ratings import Env
from tools import rating_inbox
from tools.review_gateway_rating import main as rating_tool

ANSWERS = [("p01", "", {"motion_better": "A"}), ("p02", "", {"motion_better": "B"})]


@pytest.fixture
def env(tmp_path: Path):
    made = Env(tmp_path)
    made.phone()
    yield made


def prepare(env: Env, task_id: str, order: int | None = None) -> None:
    """A question set with one picture of its own, held back."""

    picture = env.root / f"{task_id}.png"
    if not picture.exists():
        from PIL import Image

        Image.new("RGB", (20, 20), "#335577").save(picture)
    register_rating_task(question(env, task_id), env.folder, prepared=True, order=order)


def question(env: Env, task_id: str) -> dict:
    return {
        "schema": "stablenew.rating-set.v1",
        "task_id": task_id,
        "title": task_id,
        "kind": "choice",
        "created_at": "2026-11-27T12:00:00Z",
        "root": str(env.root),
        "criteria": [
            {
                "criterion_id": "pick",
                "label": "Pick one",
                "type": "enum",
                "required": True,
                "options": [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}],
            }
        ],
        "items": [{"item_id": "q1", "context": "Which?", "reference": f"{task_id}.png"}],
        "result": {"adapter": "answer_file", "path": str(env.root / f"{task_id}-answer.json")},
    }


def finish(env: Env, task_id: str) -> None:
    env.answer_and_submit(task_id, [("q1", "", {"pick": "a"})])


def on_phone(env: Env) -> set[str]:
    return {task["task_id"] for task in env.tasks() if task["state"] == "open"}


def phone_outlook(env: Env) -> dict:
    return env.rig.phone.get("/api/rating/tasks").json()["outlook"]


def seen(env: Env) -> None:
    """The PC asks for the outbox, as its reader does all the time."""

    assert env.rig.sync.get("/sync/v1/outbox").status_code == 200


def test_three_open_and_the_next_follows_in_order_when_one_is_finished(env: Env) -> None:
    assert OPEN_SETS_LIMIT == 3
    for task_id in ("set-e", "set-d", "set-c", "set-b"):
        prepare(env, task_id)
    prepare(env, "set-a", order=0)  # registered last, stated first
    env.step()
    assert on_phone(env) == {"set-a", "set-e", "set-d"}
    env.step()
    assert [one.task_id for one in prepared_sets(env.folder)] == ["set-c", "set-b"]

    finish(env, "set-e")
    env.step()  # the answers come in and the next set goes out in the same step
    assert on_phone(env) == {"set-a", "set-d", "set-c"}


def test_a_set_registered_the_old_way_opens_at_once_and_takes_a_place(env: Env) -> None:
    for task_id in ("set-a", "set-b", "set-c", "set-d"):
        prepare(env, task_id)
    env.step()
    register_rating_task(question(env, "set-d"), env.folder)  # the prepared one, opened by hand
    env.step()
    assert on_phone(env) == {"set-a", "set-b", "set-c", "set-d"}
    finish(env, "set-a")
    prepare(env, "set-e")
    env.step()
    assert "set-e" not in on_phone(env)  # three are still open

    with pytest.raises(RatingSpecError, match="already registered and open"):
        prepare(env, "set-b")


def test_the_daily_ten_takes_no_place(env: Env) -> None:
    (env.root / "daily-ten-2026-12-23.png").write_bytes(b"")
    from PIL import Image

    Image.new("RGB", (20, 20)).save(env.root / "daily-ten-2026-12-23.png")
    for task_id in ("set-a", "set-b", "set-c", "set-d"):
        prepare(env, task_id)
    env.step()
    register_rating_task(question(env, "daily-ten-2026-12-23"), env.folder)
    env.step()
    assert on_phone(env) == {"set-a", "set-b", "set-c", "daily-ten-2026-12-23"}
    finish(env, "set-a")
    env.step()
    assert on_phone(env) == {"set-b", "set-c", "set-d", "daily-ten-2026-12-23"}


def test_a_set_whose_files_are_gone_or_changed_is_skipped_and_blocks_nothing(
    env: Env, capsys
) -> None:
    for task_id in ("set-a", "set-b", "set-c", "set-d", "set-e", "set-f"):
        prepare(env, task_id)
    picture = (env.root / "set-a.png").read_bytes()
    (env.root / "set-a.png").unlink()
    (env.root / "set-b.png").write_bytes(picture + b"changed")
    env.step()
    assert on_phone(env) == {"set-c", "set-d", "set-e"}

    assert rating_tool(["--folder", str(env.folder), "list"]) == 0
    listed = capsys.readouterr().out
    assert "set-a  choice  1 item(s)  skipped: its files are gone" in listed
    assert "set-b  choice  1 item(s)  skipped: its files changed after it was prepared" in listed
    assert "set-c  choice  1 item(s)  open" in listed
    assert "set-f  choice  1 item(s)  prepared, place 3 (order 6)" in listed
    states = {entry.task_id: entry for entry in rating_inbox.sets(env.folder)}
    assert states["set-f"].state == "prepared"
    assert "its files are gone" in states["set-a"].detail

    # The gone files are back: it is next again. The changed one needs a new registration.
    (env.root / "set-a.png").write_bytes(picture)
    finish(env, "set-c")
    env.step()
    assert on_phone(env) == {"set-a", "set-d", "set-e"}
    prepare(env, "set-b")
    finish(env, "set-d")
    env.step()
    assert on_phone(env) == {"set-a", "set-b", "set-e"}


def test_a_restart_opens_nothing_twice(env: Env) -> None:
    for task_id in ("set-a", "set-b", "set-c", "set-d"):
        prepare(env, task_id)
    env.transport.fail.add(
        "/sync/v1/rating-tasks"
    )  # opened, then the gateway fails: nothing is sent
    with pytest.raises(Exception):  # noqa: B017 - what the sync worker backs off on
        env.step()
    assert [one.task_id for one in prepared_sets(env.folder)] == ["set-d"]
    env.ratings = RatingTaskSync(env.folder, env.ledger, monotonic=lambda: env.time)
    env.step()
    env.step()
    assert on_phone(env) == {"set-a", "set-b", "set-c"}
    assert [one.task_id for one in prepared_sets(env.folder)] == ["set-d"]


def test_a_marker_that_cannot_be_read_holds_its_set_back(env: Env) -> None:
    prepare(env, "set-a")
    (env.folder / "prepared" / "set-a.json").write_text("{", encoding="utf-8")
    env.step()
    assert on_phone(env) == set()
    assert outlook(env.folder)["detail"] == "not_valid"


def test_the_tool_prepares_and_withdraws(env: Env, tmp_path: Path, capsys) -> None:
    prepare(env, "set-a")
    source = tmp_path / "set.json"
    source.write_text(json.dumps(question(env, "set-a")), encoding="utf-8")
    folder = ["--folder", str(env.folder)]
    assert rating_tool([*folder, "register", str(source), "--order", "4"]) == 1
    assert rating_tool([*folder, "register", str(source), "--prepared", "--order", "4"]) == 0
    assert "prepared set-a" in capsys.readouterr().out
    assert [one.order for one in prepared_sets(env.folder)] == [4]
    assert rating_tool([*folder, "withdraw", "set-a"]) == 0
    assert not list((env.folder / "prepared").iterdir())


def test_the_phone_is_told_why_nothing_is_there(env: Env) -> None:
    seen(env)
    assert "outlook" not in env.rig.phone.get("/api/rating/tasks").json()  # as with an older PC
    env.step()
    assert phone_outlook(env)["reason"] == "none_prepared"
    calls = len(env.transport.calls)
    env.step()  # said once
    assert ("POST", "/sync/v1/rating-outlook") not in env.transport.calls[calls:]

    prepare(env, "set-a")
    (env.root / "set-a.png").unlink()
    env.step()
    assert phone_outlook(env) == {
        "reason": "skipped",
        "detail": "files_gone",
        "preparing": 0,
        "files_left": 0,
        "away_since": None,
    }

    env.clock.now += timedelta(minutes=5)
    assert phone_outlook(env)["away_since"]
    seen(env)
    assert phone_outlook(env)["away_since"] is None
    env.clock.now += timedelta(hours=1)
    seen(env)  # the PC is there but no longer says why: an older one is back
    assert "outlook" not in env.rig.phone.get("/api/rating/tasks").json()


def test_a_set_being_made_ready_is_counted(env: Env) -> None:
    seen(env)
    env.register_pairs()
    env.step(busy=True)
    assert phone_outlook(env)["reason"] == "preparing"
    assert phone_outlook(env)["files_left"] == 3


def test_an_older_gateway_is_not_sent_the_outlook(env: Env) -> None:
    env.client.features = frozenset(env.client.features) - {"rating_outlook"}
    env.step()
    assert ("POST", "/sync/v1/rating-outlook") not in env.transport.calls


def test_no_new_clip_copy_starts_late_in_a_cycle(env: Env) -> None:
    """Submitted answers are asked for once a cycle, so a cycle must not go on making copies."""

    env.register_pairs()
    encode = env.ratings._video_encoder

    def slow(source: Path, target: Path, cancelled) -> bool:
        env.time += ENCODE_SECONDS_PER_CYCLE * 0.6
        return encode(source, target, cancelled)

    env.ratings._video_encoder = slow
    env.ratings.step(env.client, busy=False, cancel=Event())
    assert len(env.encoded) == 2
    env.step()
    assert len(env.encoded) == 4


@pytest.mark.parametrize(
    ("reason", "left", "words"),
    [
        ("queued", 2, "A set is being made ready: 2 files left."),
        ("busy", 1, "A set is being made ready: 1 file left."),
        ("refused", 0, "A set could not be sent: the phone site did not accept it."),
    ],
)
def test_the_pc_says_the_same_reason(tmp_path: Path, reason: str, left: int, words: str) -> None:
    assert phone_sets_text(None, tmp_path) == "No set is prepared."
    (tmp_path / "demo-one.json").write_text("{}", encoding="utf-8")
    note_waiting(tmp_path, "demo-one", reason, files_left=left)
    assert phone_sets_text(None, tmp_path) == words

    status = SimpleNamespace(state="offline", ratings_reached_at="2026-12-23T10:00:00Z")
    app = SimpleNamespace(review_gateway_sync=SimpleNamespace(status=lambda: status))
    assert "not been in touch since 2026-12-23T10:00:00Z" in phone_sets_text(app, tmp_path)


def test_phone_and_pc_use_the_same_words() -> None:
    root = Path(__file__).resolve().parents[2] / "services/review_gateway/review_gateway/static"
    text = (root / "core/labels/rating.js").read_text(encoding="utf-8")
    labels = json.loads(text.split("/* labels:begin */")[1].split("/* labels:end */")[0])
    for left, name in ((0, "why_preparing"), (1, "why_preparing_one"), (7, "why_preparing_many")):
        found = {"reason": "preparing", "files_left": left}
        assert outlook_text(found) == labels[name].replace("{n}", str(left))
    for reason in ("opening", "none_prepared"):
        assert outlook_text({"reason": reason, "files_left": 0}) == labels[f"why_{reason}"]
    details = {
        "refused": ("refused", "not_published", "failed", "gateway_old", "files_gone"),
        "skipped": ("files_gone", "files_changed", "not_valid"),
    }
    for reason, codes in details.items():
        for code in codes:
            found = {"reason": reason, "detail": code, "files_left": 0}
            assert outlook_text(found) == labels[f"why_{reason}"].replace(
                "{why}", labels[f"detail_{code}"]
            )
