"""The publisher does not read the whole window again while nothing changed, and still finds what the earlier
publisher found, which read all of it on every look (some hundred thousand rows, every few seconds, beside Tk)."""

from __future__ import annotations

import json
import os
import random
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.app import review_gateway_publish as publishing
from src.app.review_gateway_protocol import utc_text
from src.app.review_gateway_store import EARLIER_HELD_BACK, SyncLedger
from src.app.site_library_index import LibraryIndex, PreviewCache
from src.app.site_output_library import LibraryItem, key_for
from src.review.stage_groups import FINAL_ONLY, PAIR_THEM

START = datetime(2026, 5, 1, 12, tzinfo=UTC)
HOUR = 3600
DAY = 86400


class _EarlierPublisher(publishing.GatewayPublisher):
    """``candidates`` as it was before: every look reads the whole window, in ``OFFSET`` pages."""

    def candidates(self, limit, *, newer_than=None):
        since = self.window_start() if newer_than is None else newer_than
        now = self._monotonic()
        found = []
        offset = checks = 0
        waiting = False
        while len(found) < limit and checks < publishing.MAX_FILE_CHECKS:
            with self._library.store.connection() as db:
                rows = list(
                    db.execute(
                        "SELECT key, version, body FROM media WHERE enriched = 1 AND timestamp >= ?"
                        " ORDER BY timestamp DESC, key LIMIT ? OFFSET ?",
                        (since, publishing.WINDOW_PAGE, offset),
                    )
                )
            if not rows:
                break
            offset += len(rows)
            known_rows = self._ledger.published_many([str(row["key"]) for row in rows])
            gone = []
            for row in rows:
                key, version = str(row["key"]), str(row["version"])
                known = known_rows.get(key)
                if known is not None and known["version"] == version and not self._retry(known):
                    continue
                deferred = self._deferred.get(key)
                if deferred is not None and deferred[0] == version and now < deferred[2]:
                    waiting = waiting or deferred[1] < 5
                    continue
                item = LibraryItem.from_row(row)
                checks += 1
                if os.path.lexists(self.root / item.path) or not self.root.is_dir():
                    found.append((key, item))
                elif known is not None and known["state"] == "published":
                    self.defer(key, version, publishing.MAX_DEFER_S)
                else:
                    gone.append((key, version, item.path, item.kind))
                if len(found) >= limit or checks >= publishing.MAX_FILE_CHECKS:
                    break
            if gone:
                self._ledger.mark_missing(gone, utc_text(self._now()))
        if newer_than is None and not found and not waiting and checks < publishing.MAX_FILE_CHECKS:
            self._note_caught_up(since)
        return found


class World:
    """An Output folder, its real index written as the index writes it, a clock, and publishers on their own ledgers."""

    def __init__(self, tmp_path) -> None:
        self.root = tmp_path / "output"
        (self.root / "run").mkdir(parents=True)
        previews = PreviewCache((tmp_path / "cache").resolve(), 0)
        self.index = LibraryIndex(self.root, "fixture", previews)
        self.library = SimpleNamespace(root=self.root, store=self.index, start=lambda **_: None)
        self.tmp = tmp_path
        self.clock = START
        self.ticks = 1000.0
        self.reads = 0  # whole reads of the window
        self.ledgers: list[SyncLedger] = []

    def publisher(self, name="new", kind=publishing.GatewayPublisher):
        ledger = SyncLedger(self.tmp / f"{name}.sqlite3")
        ledger.set_meta({"publish_since": str(self.micro(-40 * DAY))})
        self.ledgers.append(ledger)
        found = kind(
            self.library,
            ledger,
            transcode=None,
            now=lambda: self.clock,
            monotonic=lambda: self.ticks,
        )
        window = found._window_pages

        def counted(since):
            self.reads += 1
            return window(since)

        found._window_pages = counted
        return found

    def close(self) -> None:
        for ledger in self.ledgers:
            ledger.close()

    def wait(self, seconds: float) -> None:
        self.clock += timedelta(seconds=seconds)
        self.ticks += seconds

    def micro(self, offset: float = 0) -> int:
        return int((self.clock + timedelta(seconds=offset)).timestamp() * 1_000_000)

    def put(self, name: str, *, age: float = 0, size: int = 1, file=True, enriched=True) -> str:
        """Index ``run/name`` with a file time ``age`` seconds before now, as the index writes a row."""

        path = f"run/{name}"
        if file:
            (self.root / path).write_bytes(b"x")
        item = LibraryItem(path, "image/png", (1, 2, size, 3, 4), recorded_at=self.micro(-age))
        with self.index.connection() as db:
            self.index.write_rows(db, [item.row("", enriched=enriched)])
        return key_for(path)

    def drop(self, key: str) -> None:
        with self.index.connection() as db:
            db.execute("DELETE FROM media WHERE key = ?", (key,))
            self.index.bump(db)


@pytest.fixture
def world(tmp_path):
    found = World(tmp_path)
    yield found
    found.close()


def keys(publisher, limit=8, **options) -> list[str]:
    return [key for key, _ in publisher.candidates(limit, **options)]


def sent(world, publisher, state="published") -> list[str]:
    """One look, with whatever it finds recorded as ``state``."""

    found = publisher.candidates(8)
    for key, item in found:
        publisher._ledger.mark_published(
            key,
            json.dumps(list(item.version)),
            item.path,
            "",
            item.kind,
            state,
            utc_text(world.clock),
        )
    return [key for key, _ in found]


def settled(world, publisher) -> None:
    """Look until there is nothing left, and check that the next look reads no window."""

    while sent(world, publisher):
        world.wait(5)
    before = world.reads
    world.wait(5)
    assert keys(publisher) == []
    assert world.reads == before


def test_an_unchanged_window_is_read_once(world):
    publisher = world.publisher()
    for number in range(3):
        world.put(f"{number}.png", age=number)
    settled(world, publisher)
    before = world.reads
    for _ in range(20):
        world.wait(5)
        assert keys(publisher) == []
    assert world.reads == before


@pytest.mark.parametrize("age", [0, 5 * HOUR, 2 * DAY])
def test_an_item_that_appears_late_inside_the_window_is_found(world, age):
    publisher = world.publisher()
    world.put("first.png")
    world.put("last.png", age=60 * HOUR)
    settled(world, publisher)

    late = world.put("late.png", age=age)

    assert keys(publisher) == [late]


def test_a_row_that_becomes_readable_or_changes_after_a_quiet_look_is_found(world):
    publisher = world.publisher()
    pending = world.put("pending.png", age=HOUR, enriched=False)
    changed = world.put("changed.png", age=2 * HOUR)
    settled(world, publisher)

    world.put("pending.png", age=HOUR)
    assert keys(publisher) == [pending]
    world.put("changed.png", age=2 * HOUR, size=2)
    assert keys(publisher) == [pending, changed]


def test_a_missing_file_that_returns_is_found_after_a_day_without_reading_the_window(
    world, monkeypatch
):
    monkeypatch.setattr(publishing, "QUIET_REREAD_S", 10 * DAY)
    publisher = world.publisher()
    key = world.put("back.png", file=False)
    settled(world, publisher)
    (world.root / "run" / "back.png").write_bytes(b"x")
    before = world.reads

    world.wait(DAY - 60)
    assert keys(publisher) == []
    world.wait(120)
    assert keys(publisher) == [key]
    assert world.reads == before


def test_a_deferred_item_is_found_when_its_wait_ends_without_reading_the_window(world):
    publisher = world.publisher()
    key = world.put("fails.png")
    assert keys(publisher) == [key]
    publisher.defer(key, json.dumps([1, 2, 1, 3, 4]), 100)
    assert keys(publisher) == []
    before = world.reads

    world.wait(50)
    assert keys(publisher) == []
    world.wait(60)
    assert keys(publisher) == [key]
    assert world.reads == before


def test_an_earlier_version_held_back_is_found_once_it_may_be_sent_again(world):
    publisher = world.publisher()
    publisher._ledger.set_stage_versions(FINAL_ONLY)
    key = world.put("earlier.png")
    assert sent(world, publisher, EARLIER_HELD_BACK) == [key]
    settled(world, publisher)

    publisher._ledger.set_stage_versions(PAIR_THEM)

    assert keys(publisher) == [key]


def test_a_publish_row_deleted_by_any_hand_is_found(world):
    publisher = world.publisher()
    key = world.put("sent.png")
    assert sent(world, publisher) == [key]
    settled(world, publisher)

    other = sqlite3.connect(publisher._ledger.path)
    with closing(other), other:
        other.execute("DELETE FROM published WHERE library_id = ?", (key,))

    assert keys(publisher) == [key]


def test_the_window_is_read_whole_again_now_and_then(world):
    publisher = world.publisher()
    world.put("one.png")
    settled(world, publisher)
    before = world.reads

    world.wait(publishing.QUIET_REREAD_S)
    assert keys(publisher) == []

    assert world.reads == before + 1


def test_a_window_that_reaches_further_back_is_read_whole(world):
    publisher = world.publisher()
    old = world.put("old.png", age=10 * DAY)
    publisher._ledger.set_meta({"publish_caught_up_at_v2": str(world.micro())})
    assert keys(publisher) == []

    publisher._ledger.set_meta({"publish_caught_up_at_v2": str(world.micro(-11 * DAY))})

    assert keys(publisher) == [old]


def test_a_row_written_while_the_window_is_being_read_is_found_by_the_next_look(world):
    publisher = world.publisher()
    world.put("first.png")
    settled(world, publisher)
    world.put("second.png")
    assert len(sent(world, publisher)) == 1
    late: list[str] = []
    window = publisher._window_pages

    def written_behind_the_read(since):
        yield from window(since)
        if not late:
            late.append(world.put("late.png", age=HOUR))

    publisher._window_pages = written_behind_the_read
    world.wait(publishing.QUIET_REREAD_S)
    assert keys(publisher) == []

    assert keys(publisher) == late


def test_a_rebuilt_index_is_read_whole_whatever_its_revision(world):
    publisher = world.publisher()
    world.put("one.png")
    settled(world, publisher)
    before = world.reads

    with world.index.connection() as db:
        db.execute("UPDATE status SET epoch = 'rebuilt'")
    assert keys(publisher) == []

    assert world.reads == before + 1


def test_the_pages_of_the_window_neither_skip_nor_repeat_rows_with_one_time(world, monkeypatch):
    monkeypatch.setattr(publishing, "WINDOW_PAGE", 3)
    publisher = world.publisher()
    wanted = [world.put(f"{n}.png", age=n // 7) for n in range(20)]

    found = keys(publisher, 100)

    assert found == sorted(wanted, key=lambda key: (wanted.index(key) // 7, key))


@pytest.mark.parametrize("reread", [600.0, float("inf")], ids=["reread", "never-reread"])
@pytest.mark.parametrize("seed", range(4))
def test_every_look_finds_what_reading_the_whole_window_finds(world, monkeypatch, seed, reread):
    """Both publishers over one changing index: late, changed, pending and removed rows, files that go and come back,
    failures, held-back versions, a rolling window, daily retries and waits that end. Without the periodic whole read
    as well, so that nothing rests on it."""

    monkeypatch.setattr(publishing, "WINDOW_PAGE", 4)
    monkeypatch.setattr(publishing, "MAX_FILE_CHECKS", 6)
    monkeypatch.setattr(publishing, "QUIET_REREAD_S", reread)
    pick = random.Random(seed)
    new = world.publisher("new")
    old = world.publisher("old", _EarlierPublisher)
    sides = (new, old)
    names: list[str] = []
    quiet_looks = 0
    looked_again: list[str] = []  # rows a quiet look went back to
    due_pages = new._due_pages

    def counted_due(wanted, since):
        looked_again.extend(wanted)
        return due_pages(wanted, since)

    new._due_pages = counted_due

    def some_name() -> str:
        return pick.choice(names)

    def change() -> None:
        kind = pick.choice(
            [
                "add",
                "late",
                "pending",
                "ready",
                "version",
                "drop",
                "lose",
                "return",
                "stages",
                "forget",
            ]
        )
        if kind in ("add", "late", "pending") or not names:
            names.append(f"{len(names)}.png")
            age = pick.randrange(0, 100) if kind == "add" else pick.randrange(0, 5 * DAY)
            world.put(names[-1], age=age, file=pick.random() < 0.8, enriched=kind != "pending")
        elif kind in ("ready", "version"):
            world.put(
                some_name(),
                age=pick.randrange(0, 4 * DAY),
                size=pick.randrange(1, 4),
                file=False,
            )
        elif kind == "drop":
            world.drop(key_for(f"run/{some_name()}"))
        elif kind == "lose":
            (world.root / "run" / some_name()).unlink(missing_ok=True)
        elif kind == "return":
            (world.root / "run" / some_name()).write_bytes(b"x")
        elif kind == "forget":
            gone = key_for(f"run/{some_name()}")
            for publisher in sides:
                with publisher._ledger._transaction() as db:
                    db.execute("DELETE FROM published WHERE library_id = ?", (gone,))
        else:
            mode = pick.choice([FINAL_ONLY, PAIR_THEM])
            for publisher in sides:
                publisher._ledger.set_stage_versions(mode)

    for step in range(220):
        if pick.random() < 0.25:
            change()
        elif pick.random() < 0.1:  # a file comes or goes with no word from the index
            if names:
                path = world.root / "run" / some_name()
                if path.exists():
                    path.unlink()
                else:
                    path.write_bytes(b"x")
        world.wait(pick.choice([1, 5, 5, 5, 30, 200, 700, 5 * HOUR, 23 * HOUR]))
        limit = pick.choice([1, 2, 8])
        options = {"newer_than": world.micro(-900)} if pick.random() < 0.08 else {}
        outcomes = [
            pick.choice(["published", "published", "skipped", EARLIER_HELD_BACK, "defer", "left"])
            for _ in range(8)
        ]
        results = []
        for publisher in sides:
            before = world.reads
            found = publisher.candidates(limit, **options)
            quiet_looks += publisher is new and not options and world.reads == before
            for (key, item), outcome in zip(found, outcomes, strict=False):
                version = json.dumps(list(item.version))
                if outcome == "defer":
                    publisher.defer(key, version)
                elif outcome != "left":
                    publisher._ledger.mark_published(
                        key,
                        version,
                        item.path,
                        "",
                        item.kind,
                        outcome,
                        utc_text(world.clock),
                    )
            results.append([key for key, _ in found])
        assert results[0] == results[1], f"step {step}"
        states = [
            [tuple(row) for row in p._ledger._read("SELECT * FROM published ORDER BY library_id")]
            for p in sides
        ]
        assert states[0] == states[1], f"step {step}"
        marks = [p._ledger.get_meta("publish_caught_up_at_v2") for p in sides]
        assert marks[0] == marks[1], f"step {step}"

    assert quiet_looks > 20  # the comparison is not only of whole reads
    if reread == float("inf"):  # the long waits of the other runs make every such look a whole read
        assert looked_again


# -- OUTPUT-INDEX-LIMIT ------------------------------------------------------------------------------------------------


def _limited(world, value: int) -> None:
    with world.index.connection() as db:
        db.execute("UPDATE status SET limited = ?", (value,))


def test_a_limited_index_is_never_caught_up(world):
    publisher = world.publisher()
    _limited(world, 1)
    assert keys(publisher) == []
    assert publisher.window_start() == publisher.publish_since()

    _limited(world, 0)
    world.wait(publishing.QUIET_REREAD_S)
    assert keys(publisher) == []

    assert publisher.window_start() == world.micro(-publishing.BACKFILL_DAYS * DAY)


def test_a_mark_from_before_is_not_trusted_and_nothing_goes_twice(world):
    publisher = world.publisher()
    world.put("sent.png", age=8 * DAY)
    assert len(sent(world, publisher)) == 1
    newer = world.put("newer.png", age=5 * DAY)
    found_late = world.put("late.png", age=6 * DAY)
    # The mark the earlier version wrote while its index was limited.
    publisher._ledger.set_meta(
        {"publish_caught_up_at": str(world.micro()), "publish_caught_up_at_v2": ""}
    )

    assert keys(publisher) == [newer, found_late]


def test_the_first_catch_up_waits_for_videos_still_to_be_read(world):
    publisher = world.publisher()
    item = LibraryItem("run/clip.mp4", "video/mp4", (1, 2, 1, 3, 4), recorded_at=world.micro(-DAY))
    with world.index.connection() as db:
        world.index.write_rows(db, [item.row("", enriched=False)])

    assert keys(publisher) == []
    assert publisher.window_start() == publisher.publish_since()

    with world.index.connection() as db:
        world.index.write_rows(db, [item.row("", enriched=True)])
    (world.root / item.path).write_bytes(b"x")
    assert len(sent(world, publisher)) == 1
    world.wait(5)
    assert keys(publisher) == []
    assert publisher.window_start() > publisher.publish_since()

    # From then on a video waiting for an idle queue holds nothing back, as before.
    later = LibraryItem("run/later.mp4", "video/mp4", (1, 2, 1, 3, 4), recorded_at=world.micro())
    with world.index.connection() as db:
        world.index.write_rows(db, [later.row("", enriched=False)])
    before = publisher._ledger.get_meta("publish_caught_up_at_v2")
    world.wait(publishing.QUIET_REREAD_S)
    assert keys(publisher) == []
    assert publisher._ledger.get_meta("publish_caught_up_at_v2") != before
