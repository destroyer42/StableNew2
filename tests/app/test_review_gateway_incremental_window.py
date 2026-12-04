"""SYNC-SPEED-3 (2): one new artifact does not make the publisher read the publish window again (hermetic: temporary
roots, the real index and ledger, no gateway). While jobs run the index changes every few seconds, and the window
(some hundred thousand rows) was read whole each time."""

from __future__ import annotations

import json

import pytest

from src.app.review_gateway_protocol import utc_text
from src.app.site_library_index import LibraryIndex, PreviewCache
from tests.app.test_review_gateway_publish_window import (
    World,
    keys,
    sent,
    settled,
)


@pytest.fixture
def world(tmp_path):
    found = World(tmp_path)
    yield found
    found.close()


def rows_read(world, publisher) -> list[int]:
    """How many rows each read of one or more rows by key found (the window is read by ``reads`` instead)."""

    counts: list[int] = []
    due = publisher._due_pages

    def counted(wanted, since):
        pages = list(due(wanted, since))
        counts.append(sum(len(page) for page in pages))
        return iter(pages)

    publisher._due_pages = counted
    return counts


def seed(world, publisher, count=40):
    for number in range(count):
        world.put(f"seed{number}.png", age=number)
    settled(world, publisher)


def test_one_new_artifact_reads_one_row_and_not_the_window(world):
    publisher = world.publisher()
    seed(world, publisher)
    counts = rows_read(world, publisher)
    windows = world.reads

    new = world.put("new.png")
    world.wait(5)

    assert keys(publisher) == [new]
    assert world.reads == windows  # the window was not read
    assert counts == [1]  # the one row was


def test_a_job_that_writes_an_artifact_every_cycle_never_reads_the_window_again(world):
    publisher = world.publisher()
    seed(world, publisher)
    windows = world.reads
    published = []

    for number in range(30):
        world.put(f"job{number}.png")
        world.wait(5)
        published += sent(world, publisher)

    assert len(published) == 30 and len(set(published)) == 30
    assert world.reads == windows


def test_before_the_change_log_each_of_those_cycles_read_the_window(world, monkeypatch):
    """The same run with no change log (what the index could say before): every cycle reads the whole window."""

    publisher = world.publisher()
    seed(world, publisher)
    monkeypatch.setattr(type(world.index), "changed_since", lambda *_a: None)
    windows = world.reads

    for number in range(30):
        world.put(f"job{number}.png")
        world.wait(5)
        assert len(sent(world, publisher)) == 1

    assert world.reads - windows == 30


def test_artifacts_beyond_the_limit_are_offered_on_later_looks_without_reading_the_window(world):
    publisher = world.publisher()
    seed(world, publisher)
    windows = world.reads
    new = {world.put(f"burst{number}.png", age=number) for number in range(5)}
    offered: list[str] = []

    for _ in range(6):
        world.wait(5)
        for key, item in publisher.candidates(2):  # two at a time: the rest must not be forgotten
            offered.append(key)
            publisher._ledger.mark_published(
                key,
                json.dumps(list(item.version)),
                item.path,
                "",
                item.kind,
                "published",
                utc_text(world.clock),
            )

    assert sorted(offered) == sorted(new)  # each once
    assert world.reads == windows


def test_an_artifact_written_while_the_window_is_read_is_not_missed(world):
    publisher = world.publisher()
    seed(world, publisher)
    first = world.put("a.png")
    real = publisher._window_pages
    late: list[str] = []

    def writing(since):
        for page in real(since):
            if not late:
                late.append(
                    world.put("late.png")
                )  # the index writes while the window is being read
            yield page

    publisher._window_pages = writing
    world.wait(5)
    publisher._quiet = None  # a whole read
    assert first in keys(publisher)
    publisher._window_pages = real
    world.wait(5)

    assert late[0] in keys(publisher)


def test_a_revision_the_change_log_does_not_have_is_answered_by_reading_the_window(world):
    publisher = world.publisher()
    seed(world, publisher)
    windows = world.reads
    world.index._changes.clear()  # forgotten (or written by another process)
    new = world.put("new.png")
    with world.index.connection() as db:
        world.index.bump(db)  # a revision nobody logged the keys of... then another one forgotten
    world.index._changes.clear()
    world.wait(5)

    assert keys(publisher) == [new]
    assert world.reads == windows + 1


def test_a_rebuilt_index_is_read_whole(world, tmp_path):
    publisher = world.publisher()
    seed(world, publisher)
    windows = world.reads
    with world.index.connection() as db:
        db.execute("UPDATE status SET epoch = 'another'")
    world.wait(5)

    assert keys(publisher) == []
    assert world.reads == windows + 1


# -- the change log ---------------------------------------------------------------------------------------------------


def make_index(tmp_path) -> LibraryIndex:
    root = tmp_path / "output"
    root.mkdir()
    return LibraryIndex(root, "fixture", PreviewCache((tmp_path / "cache").resolve(), 0))


def revision(index) -> tuple[str, int]:
    with index.connection() as db:
        epoch, number = db.execute("SELECT epoch, revision FROM status").fetchone()
    return str(epoch), int(number)


def test_the_change_log_names_the_rows_written_after_a_revision(tmp_path):
    index = make_index(tmp_path)
    epoch, start = revision(index)
    with index.connection() as db:
        index.bump(db, ["a", "b"])
        index.bump(db)  # a deletion: no key
        index.bump(db, ["c"])
    _epoch, end = revision(index)

    assert index.changed_since(epoch, start, end) == {"a", "b", "c"}
    assert index.changed_since(epoch, start + 1, end) == {"c"}
    assert index.changed_since(epoch, end, end) == set()
    assert index.changed_since("another epoch", start, end) is None


def test_the_change_log_says_nothing_it_cannot_know(tmp_path):
    index = make_index(tmp_path)
    epoch, start = revision(index)
    with index.connection() as db:
        index.bump(db, ["a"])
        db.execute("UPDATE status SET revision = revision + 1")  # another writer's revision
        index.bump(db, ["c"])
    _epoch, end = revision(index)

    assert index.changed_since(epoch, start, end) is None
    assert index.changed_since(epoch, start + 2, end) == {"c"}


def test_the_change_log_is_bounded(tmp_path, monkeypatch):
    from src.app import site_library_index

    monkeypatch.setattr(site_library_index, "_CHANGE_LOG_KEYS", 10)
    index = make_index(tmp_path)
    epoch, start = revision(index)
    with index.connection() as db:
        for number in range(20):
            index.bump(db, [f"k{number}a", f"k{number}b"])
    _epoch, end = revision(index)

    assert len(index._changes) <= 6
    assert index.changed_since(epoch, start, end) is None  # the oldest were forgotten
    assert index.changed_since(epoch, end - 2, end) == {"k18a", "k18b", "k19a", "k19b"}
