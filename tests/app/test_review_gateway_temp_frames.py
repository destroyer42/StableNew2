"""SYNC-SPEED-3 (3): a pass's temporary video frames are not recorded in the sync ledger, and the prune tool removes
the rows that were (hermetic: temporary roots, real index and ledger, no gateway)."""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from src.app.review_gateway_sources import SourceFilter, is_temporary_path
from src.app.site_output_library import LibraryItem, key_for
from tests.app.test_review_gateway_publish_window import World
from tools import review_gateway_prune_temp_rows as prune_tool

RUN = "Reprocess/20261203_101500_A14B_c3fa2de3"
WORK = f"{RUN}/20261203-1015_storyboard-A14B_c3fa2de3_smooth_work"
TEMPORARY = [
    f"{WORK}/frames/frame_000321.png",
    f"{WORK}/rife/rife_input/frame_000160.png",
    f"{WORK}/rife/rife_output/00000320.png",
    f"{RUN}/.ffmpeg_frames_ajous4_9/frame_000321.png",
    "movie_clips/20261128_133734_A14B_2efa4ce0/.asm_hx4g4adn/f000067.png",
    f"{RUN}/{RUN.split('/')[1]}_upscale_work/frames/f1.png",
    "Reprocess/_svd_temp/a.png",
]
KEPT = [
    f"{RUN}/clip.mp4",
    f"{RUN}/hunyuan15_c899e1499f9547aea2dfe1d9d5128cdd_00121_.png",  # a leftover frame, recorded as before
    "Pipeline/20261203_101500_run/image_01.png",
    "Reprocess/20261203_101500_A14B_c3fa2de3/sequence/anchors/seg_1_last.png",  # a working file, not temporary
    "storyboards/347ec7a662a04d8186466fd80cff34f3/root/d_1.png",
    "prepared_video_sources/a.png",
    "my_smooth_work/a.png",  # an owner's folder, not under a route or run folder
    "image.png",
]


@pytest.mark.parametrize("path", TEMPORARY)
def test_a_pass_temporary_folder_is_temporary(path):
    assert is_temporary_path(path) and SourceFilter.is_temporary(path)


@pytest.mark.parametrize("path", KEPT)
def test_everything_else_is_not(path):
    assert not is_temporary_path(path)


@pytest.fixture
def world(tmp_path):
    found = World(tmp_path)
    yield found
    found.close()


def put(world, path: str, *, file: bool = True) -> str:
    full = world.root / path
    if file:
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(b"x")
    item = LibraryItem(path, "image/png", (1, 2, 1, 3, 4), recorded_at=world.micro(-5))
    with world.index.connection() as db:
        world.index.write_rows(db, [item.row("", enriched=True)])
    return key_for(path)


def rows(publisher) -> list[str]:
    with closing(sqlite3.connect(publisher._ledger.path)) as db:
        return [state for (state,) in db.execute("SELECT state FROM published ORDER BY state")]


def test_a_temporary_frame_that_is_gone_leaves_no_ledger_row(world):
    publisher = world.publisher()
    gone = [put(world, path, file=False) for path in TEMPORARY]
    control = put(world, "Pipeline/20261203_101500_run/gone.png", file=False)

    assert [key for key, _ in publisher.candidates(8)] == []

    assert rows(publisher) == [
        "missing"
    ]  # only the ordinary file that vanished is remembered as missing
    assert publisher._ledger.published(control)["state"] == "missing"
    assert all(publisher._ledger.published(key) is None for key in gone)


def test_a_temporary_frame_that_is_there_is_not_offered_and_leaves_no_ledger_row(world):
    publisher = world.publisher()
    for path in TEMPORARY:
        put(world, path)
    keep = put(world, "Pipeline/20261203_101500_run/image_01.png")

    assert [key for key, _ in publisher.candidates(8)] == [keep]

    assert rows(publisher) == []


def test_publishing_a_temporary_frame_records_nothing(world):
    publisher = world.publisher()
    key = put(world, TEMPORARY[0])
    item = LibraryItem(TEMPORARY[0], "image/png", (1, 2, 1, 3, 4))

    assert publisher._publish_one(None, key, item, None, lambda: False) == "temporary"

    assert rows(publisher) == []


def test_a_temporary_frame_already_on_the_phone_is_still_looked_after(world):
    publisher = world.publisher()
    key = put(world, TEMPORARY[0])
    publisher._ledger.mark_published(
        key, "old-version", TEMPORARY[0], "a" * 64, "image", "published", "2026-05-01T11:00:00Z"
    )

    assert [found for found, _ in publisher.candidates(8)] == [
        key
    ]  # a changed file is looked at as before


def test_the_ledger_is_not_grown_by_a_run_of_passes(world):
    publisher = world.publisher()
    for number in range(300):
        put(world, f"{WORK}/frames/frame_{number:06d}.png", file=number % 2 == 0)
        put(world, f"{RUN}/.ffmpeg_frames_x/f{number:06d}.png", file=False)
    real = put(world, "Pipeline/20261203_101500_run/image_01.png")

    assert [key for key, _ in publisher.candidates(8)] == [real]
    world.wait(5)
    assert [key for key, _ in publisher.candidates(8)] == [real]

    assert rows(publisher) == []


# -- the prune tool -------------------------------------------------------------------------------------------------


def seed(ledger) -> None:
    for number, path in enumerate(TEMPORARY):
        ledger.mark_published(
            f"t{number}",
            "v",
            path,
            "",
            "image",
            "missing" if number % 2 else "frame",
            "2026-12-03T10:00:00Z",
        )
    ledger.mark_published(
        "kept-missing", "v", "Pipeline/run/gone.png", "", "image", "missing", "2026-12-03T10:00:00Z"
    )
    ledger.mark_published("kept-frame", "v", KEPT[1], "", "image", "frame", "2026-12-03T10:00:00Z")
    ledger.mark_published(
        "on-phone", "v", TEMPORARY[0], "b" * 64, "image", "published", "2026-12-03T10:00:00Z"
    )


def test_the_prune_tool_counts_and_changes_nothing_by_default(world, capsys):
    publisher = world.publisher()
    seed(publisher._ledger)

    assert prune_tool.main(["--ledger", str(publisher._ledger.path)]) == 0

    assert len(TEMPORARY) == 7 and "7 of 10 ledger rows" in capsys.readouterr().out
    assert len(rows(publisher)) == 10


def test_the_prune_tool_with_apply_removes_only_temporary_rows_that_are_not_on_the_phone(
    world, capsys
):
    publisher = world.publisher()
    seed(publisher._ledger)
    before = publisher._ledger.published_deletions()

    assert prune_tool.main(["--ledger", str(publisher._ledger.path), "--apply"]) == 0

    assert "Removed 7." in capsys.readouterr().out
    left = {
        row[0]
        for row in sqlite3.connect(publisher._ledger.path).execute(
            "SELECT library_id FROM published"
        )
    }
    assert left == {"kept-missing", "kept-frame", "on-phone"}
    assert (
        publisher._ledger.published_deletions() != before
    )  # a running app drops what it remembered
    assert prune_tool.main(["--ledger", str(publisher._ledger.path), "--apply"]) == 0
    assert "Removed 0." in capsys.readouterr().out


def test_the_prune_tool_stops_when_there_is_no_ledger(tmp_path, capsys):
    assert prune_tool.main(["--ledger", str(tmp_path / "none.sqlite3")]) == 1
    assert "Nothing changed" in capsys.readouterr().err
