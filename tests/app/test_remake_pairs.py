"""PHONE-AGAIN-TAKES-LEFT: a remade take stays paired with its original after a restart.

No GPU, Comfy, FFmpeg or network; a "restart" is a new store object reading the same file.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.take_again import (
    forget_remake,
    pending_remakes,
    prune_remakes,
    remember_remake,
)
from src.state import remake_pairs
from src.state.remake_pairs import MAX_PAIRS, RemakePairStore


def _restart() -> None:
    remake_pairs._stores.clear()


def test_a_pair_survives_a_restart_and_goes_when_it_is_settled() -> None:
    remember_remake("story", "take-1", "take-2")
    remember_remake("story", "take-1", "take-2")
    remember_remake("other", "take-3", "take-4")
    _restart()

    assert pending_remakes("story") == (("take-1", "take-2"),)

    forget_remake("story", "take-1", "take-2")
    _restart()

    assert pending_remakes("story") == ()
    assert pending_remakes("other") == (("take-3", "take-4"),)


@pytest.mark.parametrize("content", [None, b"", b"  \n"])
def test_a_missing_or_empty_file_starts_empty_and_quietly(
    tmp_path: Path, content: bytes | None, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "pairs.json"
    if content is not None:
        path.write_bytes(content)

    with caplog.at_level(logging.WARNING):
        assert RemakePairStore(path).all() == ()

    assert caplog.records == [] and not path.with_name("pairs.json.bad").exists()


@pytest.mark.parametrize(
    "content",
    [
        b"{not json",
        b"\xff\xfe",
        b"[]",
        b'{"version": 1}',
        b'{"version": 9, "pairs": []}',
        b'{"version": 1, "pairs": [["only", "two"]]}',
        b"[" * 100_000,
        b" " * remake_pairs.MAX_BYTES + b"{}",
    ],
    ids=["text", "bytes", "list", "no-pairs", "version", "short-pair", "deep", "huge"],
)
def test_a_damaged_file_is_set_aside_and_logged_once(
    tmp_path: Path, content: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "pairs.json"
    path.write_bytes(content)
    store = RemakePairStore(path)

    with caplog.at_level(logging.WARNING):
        assert store.all() == ()
        assert store.all() == ()

    bad = path.with_name("pairs.json.bad")
    assert len(caplog.records) == 1 and not path.exists()
    assert bad.read_bytes() == content
    store.add("story", "a", "b")
    assert RemakePairStore(path).all() == (("story", "a", "b"),)


def test_an_unreadable_file_is_not_written_over_and_is_read_later(tmp_path: Path) -> None:
    path = tmp_path / "pairs.json"
    path.mkdir()  # opening a folder fails with an OSError on Windows and Linux
    store = RemakePairStore(path)
    store.add("story", "new", "newer")

    assert store.all() == (("story", "new", "newer"),) and path.is_dir()

    path.rmdir()
    RemakePairStore(path).add("story", "a", "b")

    assert store.all() == (("story", "a", "b"), ("story", "new", "newer"))


def test_a_write_that_fails_keeps_the_pair_for_this_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("held")

    monkeypatch.setattr(remake_pairs, "atomic_write_json", refuse)
    store = RemakePairStore(tmp_path / "pairs.json")
    store.add("story", "a", "b")

    assert store.all() == (("story", "a", "b"),)


def test_the_list_is_bounded_and_the_oldest_pair_goes(tmp_path: Path) -> None:
    store = RemakePairStore(tmp_path / "pairs.json")
    for index in range(MAX_PAIRS + 3):
        store.add("story", "a", f"take-{index}")

    kept = RemakePairStore(store.path).all()
    assert len(kept) == MAX_PAIRS and kept[0][2] == "take-3"
    assert store.path.stat().st_size < remake_pairs.MAX_BYTES


def _service(root: Path, takes: dict[str, tuple[str, ...]], jobs: set[str]) -> Any:
    tree = SimpleNamespace(
        takes=[SimpleNamespace(take_id=key, attempts=value) for key, value in takes.items()]
    )
    return SimpleNamespace(
        store=SimpleNamespace(root=root, load=lambda _id: tree),
        job_repository=lambda: SimpleNamespace(get_job=lambda job: job if job in jobs else None),
    )


def test_pruning_drops_only_pairs_nobody_can_settle(tmp_path: Path) -> None:
    (tmp_path / "story.json").write_text("{}", encoding="utf-8")
    takes = {"a": ("j1",), "b": ("gone", "j2"), "c": ("gone",), "waiting": ()}
    service = _service(tmp_path, takes, {"j1", "j2"})
    remember_remake("story", "a", "b")  # both there
    remember_remake("story", "a", "waiting")  # not attempted yet
    remember_remake("story", "a", "c")  # the remake's job is gone
    remember_remake("story", "a", "missing")  # no such take
    remember_remake("deleted", "a", "b")  # no such Storyboard

    prune_remakes(service)
    _restart()

    assert pending_remakes("story") == (("a", "b"), ("a", "waiting"))
    assert pending_remakes("deleted") == ()


def test_pruning_keeps_what_it_cannot_check(tmp_path: Path) -> None:
    def unavailable() -> Any:
        raise RuntimeError("no repository")

    (tmp_path / "story.json").write_text("{}", encoding="utf-8")
    service = _service(tmp_path, {"a": ("j1",), "b": ("j2",)}, set())
    service.job_repository = unavailable
    remember_remake("story", "a", "b")

    prune_remakes(service)
    prune_remakes(_service(tmp_path / "not-there", {}, set()))

    assert pending_remakes("story") == (("a", "b"),)
