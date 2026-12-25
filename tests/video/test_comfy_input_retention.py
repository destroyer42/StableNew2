from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.video import comfy_input_retention as retention
from src.video.comfy_input_retention import prune_comfy_input
from src.video.managed_comfy_runtime import load_managed_comfy_contract

DAY = 86400.0


def _file(path: Path, age_days: float, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    stamp = time.time() - age_days * DAY
    os.utime(path, (stamp, stamp))
    return path


def test_deletes_only_files_older_than_cutoff(tmp_path: Path) -> None:
    old = _file(tmp_path / "old.png", 8, 100)
    nested = _file(tmp_path / "sub" / "old.mp4", 30, 50)
    fresh = _file(tmp_path / "fresh.png", 6)
    result = prune_comfy_input(tmp_path, max_age_days=7)
    assert (result.deleted, result.bytes_freed, result.skipped) == (2, 150, 0)
    assert not old.exists() and not nested.exists() and fresh.exists()


def test_dry_run_deletes_nothing_but_counts(tmp_path: Path) -> None:
    old = _file(tmp_path / "old.png", 9, 40)
    result = prune_comfy_input(tmp_path, dry_run=True)
    assert (result.deleted, result.bytes_freed, result.dry_run) == (1, 40, True)
    assert old.exists()


def test_keeps_example_png_and_3d_folder(tmp_path: Path) -> None:
    keep_a = _file(tmp_path / "example.png", 400)
    keep_b = _file(tmp_path / "3d" / "model.glb", 400)
    nested_example = _file(tmp_path / "sub" / "example.png", 400)
    result = prune_comfy_input(tmp_path)
    assert keep_a.exists() and keep_b.exists()
    assert not nested_example.exists() and result.deleted == 1


def test_symlink_is_not_followed_or_removed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    victim = _file(outside / "victim.png", 100)
    root = tmp_path / "input"
    root.mkdir()
    link = root / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    file_link = root / "filelink.png"
    try:
        file_link.symlink_to(victim)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    result = prune_comfy_input(root)
    assert victim.exists() and result.deleted == 0
    assert link.is_symlink() and file_link.is_symlink()


def test_root_that_is_a_symlink_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "real"
    victim = _file(real / "old.png", 100)
    root = tmp_path / "input"
    try:
        root.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    assert prune_comfy_input(root).deleted == 0
    assert victim.exists()


def test_path_escape_name_stays_inside_folder(tmp_path: Path) -> None:
    outside = _file(tmp_path / "outside.png", 100)
    root = tmp_path / "input"
    root.mkdir()
    _file(root / "old.png", 100)
    # A root given with ``..`` segments still only sweeps what scandir finds below it.
    result = prune_comfy_input(root / ".." / "input")
    assert result.deleted == 1 and outside.exists()


def test_missing_folder_and_disabled_days_do_nothing(tmp_path: Path) -> None:
    assert prune_comfy_input(tmp_path / "nope").deleted == 0
    old = _file(tmp_path / "old.png", 100)
    assert prune_comfy_input(tmp_path, max_age_days=0).deleted == 0
    assert old.exists()


def test_undeletable_file_is_skipped_not_fatal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = _file(tmp_path / "bad.png", 20)
    good = _file(tmp_path / "good.png", 20)
    real_unlink = os.unlink

    def fake_unlink(path: str, *args: object, **kwargs: object) -> None:
        if str(path).endswith("bad.png"):
            raise PermissionError("locked")
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(retention.os, "unlink", fake_unlink)
    result = prune_comfy_input(tmp_path)
    assert (result.deleted, result.skipped) == (1, 1)
    assert bad.exists() and not good.exists()


def test_stops_when_a_job_starts(tmp_path: Path) -> None:
    for index in range(3):
        _file(tmp_path / f"old{index}.png", 20)
    result = prune_comfy_input(tmp_path, should_continue=lambda: False)
    assert result.aborted and result.deleted == 0


def test_contract_defaults_to_seven_days_and_dir_is_runtime_input() -> None:
    contract = load_managed_comfy_contract()
    assert contract.input_retention_days == 7
    input_dir, days = retention.configured_input_dir_and_days()
    assert days == 7 and input_dir.name == "input"
    assert input_dir.parent == retention._expand(contract.default_runtime_dir)


def test_run_skips_while_busy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    old = _file(tmp_path / "old.png", 30)
    monkeypatch.setattr(retention, "configured_input_dir_and_days", lambda: (tmp_path, 7))
    assert retention.run_input_retention(lambda: True) is None
    assert old.exists()
    result = retention.run_input_retention(lambda: False)
    assert result is not None and result.deleted == 1


def test_schedule_never_runs_under_pytest() -> None:
    calls: list[object] = []
    assert (
        retention.schedule_input_retention(object(), lambda *a, **k: calls.append(a), trigger="t")
        is False
    )
    assert not calls


def test_directory_link_is_not_followed(tmp_path: Path) -> None:
    """An NTFS junction on Windows (no admin needed), a directory symlink elsewhere."""

    import subprocess

    outside = tmp_path / "outside"
    victim = _file(outside / "victim.png", 100)
    root = tmp_path / "input"
    root.mkdir()
    link = root / "junc"
    if os.name == "nt":
        made = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, check=False
        )
        assert made.returncode == 0, made.stderr
    else:
        link.symlink_to(outside, target_is_directory=True)
    result = prune_comfy_input(root)
    assert result.deleted == 0 and victim.exists()
    assert link.exists()
    if os.name == "nt":
        os.rmdir(link)


def test_attach_registers_queue_empty_and_runs_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.controller.job_service import JobService

    triggers: list[str] = []
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.setattr(
        retention, "schedule_input_retention", lambda _js, _sp, *, trigger: triggers.append(trigger)
    )
    registered: dict[str, object] = {}

    class FakeService:
        def register_callback(self, event: str, callback: object) -> None:
            registered[event] = callback

    retention.attach_input_retention(FakeService(), lambda *a, **k: None)
    assert triggers == ["startup"]
    registered[JobService.EVENT_QUEUE_EMPTY]()
    assert triggers == ["startup", "queue_idle"]


def _waiting(status: str, *names: str) -> SimpleNamespace:
    record = SimpleNamespace(to_dict=lambda: {"stages": [{"references": list(names)}]})
    return SimpleNamespace(status=status, _normalized_record=record, snapshot=None)


def test_a_file_a_waiting_job_names_is_kept_and_the_list_is_logged_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    held, free = "a" * 64, "b" * 64
    reference = _file(tmp_path / f"stablenew_klein_{held[:32]}.png", 30)
    left_over = _file(tmp_path / f"stablenew_klein_{free[:32]}.png", 30)
    start = _file(tmp_path / "start.png", 30)
    jobs = [_waiting("queued", held), _waiting("running", "C:/pictures/start.png")]
    jobs.append(_waiting("completed", free))
    queue = SimpleNamespace(
        list_jobs=lambda status_filter: [job for job in jobs if job.status == status_filter.value]
    )
    service = SimpleNamespace(job_queue=queue)
    monkeypatch.setattr(retention, "configured_input_dir_and_days", lambda: (tmp_path, 7))
    logged_before: list[str] = []
    real_unlink = os.unlink
    monkeypatch.setattr(
        retention.os,
        "unlink",
        lambda path: (logged_before.append(caplog.text), real_unlink(path)),
    )

    with caplog.at_level("INFO"):
        result = retention.run_input_retention(
            lambda: False, waiting=lambda: retention._unfinished_jobs(service)
        )

    assert result is not None and result.deleted == 1
    assert reference.exists() and start.exists() and not left_over.exists()
    assert f"will delete: {left_over.name}" in logged_before[0]


def test_nothing_is_deleted_when_the_waiting_jobs_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = _file(tmp_path / "old.png", 30)
    monkeypatch.setattr(retention, "configured_input_dir_and_days", lambda: (tmp_path, 7))

    assert (
        retention.run_input_retention(
            lambda: False, waiting=lambda: retention._unfinished_jobs(object())
        )
        is None
    )
    assert old.exists()
