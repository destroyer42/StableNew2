"""The sync ledger's lookups by path and by file digest stay indexed: its ``published`` table holds hundreds of
thousands of rows, and the lane sections look items up in it every few seconds on a thread beside Tk."""

from __future__ import annotations

import sqlite3

import pytest

from src.app.review_gateway_store import SyncLedger

#: The two tables as a ledger made before the indexes has them.
OLD_SCHEMA = """
CREATE TABLE published (
    library_id TEXT PRIMARY KEY, version TEXT NOT NULL, rel_path TEXT NOT NULL, sha256 TEXT NOT NULL,
    kind TEXT NOT NULL, state TEXT NOT NULL, at TEXT NOT NULL
);
CREATE INDEX published_digest ON published (sha256);
CREATE TABLE public_digest (
    library_id TEXT PRIMARY KEY, public_sha256 TEXT NOT NULL, file_sha256 TEXT NOT NULL
);
INSERT INTO published VALUES ('old', '1', 'run/a.png', 'aa', 'image', 'published', '2026-01-01T00:00:00Z');
"""


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    db = sqlite3.connect(path)
    db.executescript(OLD_SCHEMA)
    db.close()
    found = SyncLedger(path)
    yield found
    found.close()


def plan_of(ledger: SyncLedger, call) -> list[str]:
    """The query plan steps of every ``SELECT`` that ``call`` runs."""

    db = ledger._connection()
    statements: list[str] = []
    db.set_trace_callback(statements.append)
    try:
        call()
    finally:
        db.set_trace_callback(None)
    selects = [text for text in statements if text.lstrip().upper().startswith("SELECT")]
    assert selects
    return [str(row[3]) for text in selects for row in db.execute(f"EXPLAIN QUERY PLAN {text}")]


def test_an_existing_ledger_finds_a_path_without_scanning_or_sorting(ledger):
    plan = plan_of(ledger, lambda: ledger.published_by_path("run/a.png"))

    assert any(step.startswith("SEARCH published USING INDEX published_path") for step in plan)
    assert not any("SCAN" in step or "TEMP B-TREE" in step for step in plan)
    assert ledger.published_by_path("run/a.png")["library_id"] == "old"


@pytest.mark.parametrize("name", ["published_by_file", "sent_image"])
def test_a_file_digest_is_searched_in_both_tables(ledger, name):
    plan = plan_of(ledger, lambda: getattr(ledger, name)("aa"))

    assert any("published_digest (sha256=?)" in step for step in plan)
    assert any("public_digest_file (file_sha256=?)" in step for step in plan)
    assert not any("SCAN" in step for step in plan)


@pytest.mark.parametrize(
    ("call", "index"),
    [
        (lambda ledger: ledger.published_total(), "published_sent"),
        (lambda ledger: ledger.without_rendition(8), "published_sent"),
        (lambda ledger: ledger.without_input_check(8), "published_sent"),
        (
            lambda ledger: ledger.missing_marked_between("2026-01-01", "2026-02-01"),
            "published_missing",
        ),
    ],
    ids=["total", "without-rendition", "without-input-check", "missing-due"],
)
def test_what_every_cycle_asks_is_answered_from_a_partial_index(ledger, call, index):
    plan = plan_of(ledger, lambda: call(ledger))

    assert any("published" in step and index in step for step in plan), plan
    assert not any(step == "SCAN published" for step in plan), plan


def test_the_missing_rows_of_a_span_of_time_are_those_marked_after_its_start_up_to_its_end(ledger):
    for day in (1, 2, 3):
        ledger.mark_published(f"day{day}", "1", "p", "", "image", "missing", f"2026-02-0{day}")
    ledger.mark_published("sent", "1", "p", "s", "image", "published", "2026-02-02")

    assert ledger.missing_marked_between("2026-02-01", "2026-02-03") == ["day2", "day3"]
    assert ledger.published_total() == 2  # the row of the old ledger and "sent"


def test_a_path_gives_its_newest_published_row(ledger):
    for key, state, at in (
        ("newer", "published", "2026-02-01T00:00:00Z"),
        ("gone", "missing", "2026-03-01T00:00:00Z"),
    ):
        ledger.mark_published(key, "1", "run/a.png", key, "image", state, at)

    assert ledger.published_by_path("run/a.png")["library_id"] == "newer"
    assert ledger.published_by_path("run/other.png") is None


def test_a_file_digest_gives_the_earliest_published_item_as_sent_or_as_on_disk(ledger):
    def add(key, sent, kind, state, day, on_disk=""):
        ledger.mark_published(
            key, "1", f"run/{key}", sent, kind, state, f"2026-02-0{day}T00:00:00Z"
        )
        if on_disk:
            ledger.set_public_digest(key, sent, on_disk)

    add("clip", "sent-clip", "video", "published", 1, on_disk="file")
    add("scrubbed", "sent-image", "image", "published", 2, on_disk="file")
    add("plain", "file", "image", "published", 3)
    add("withdrawn", "file", "image", "missing", 1)

    assert ledger.published_by_file("file")["library_id"] == "clip"
    assert ledger.sent_image("file") == ("scrubbed", "sent-image")
    assert ledger.published_by_file("sent-image")["library_id"] == "scrubbed"
    assert ledger.sent_image("aa") == ("old", "aa")
    assert ledger.published_by_file("nobody") is None
    assert ledger.sent_image("sent-clip") is None
