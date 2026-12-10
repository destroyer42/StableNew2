"""IG-3 composition: the idle-batch inbox exists only behind its per-user setting, which is off by default."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app import runtime_stack
from src.app.runtime_stack import (
    BATCH_INBOX_ROOTS_SETTING,
    BATCH_INBOX_SETTING,
    batch_inbox_enabled,
    build_batch_inbox_service,
    start_batch_inbox,
)


class Settings:
    def __init__(self, values: dict[str, Any] | None = None, error: Exception | None = None):
        self.values = dict(values or {})
        self.error = error

    def get_setting(self, key: str, default: Any = None) -> Any:
        if self.error is not None:
            raise self.error
        return self.values.get(key, default)


class Runner:
    def __init__(self) -> None:
        self.observer: Any = None

    def set_resource_observer(self, observer: Any) -> None:
        self.observer = observer


def app(**extra: Any) -> Any:
    job_service = SimpleNamespace(runner=Runner(), queue=None, history_store=None)
    return SimpleNamespace(job_service=job_service, **extra)


@pytest.mark.parametrize("value", [None, False, "true", 1, "yes", ["true"]], ids=lambda v: repr(v))
def test_only_a_true_setting_turns_the_inbox_on(value) -> None:
    assert batch_inbox_enabled(Settings({BATCH_INBOX_SETTING: value})) is False
    assert batch_inbox_enabled(Settings({BATCH_INBOX_SETTING: True})) is True


def test_an_unreadable_setting_is_off_and_never_raises() -> None:
    assert batch_inbox_enabled(Settings(error=ValueError("corrupt settings file"))) is False
    assert batch_inbox_enabled(object()) is False


def test_with_the_setting_off_nothing_is_built_or_imported(monkeypatch) -> None:
    for name in ("src.app.batch_inbox.service", "src.app.batch_inbox.planning"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    target = app()

    assert build_batch_inbox_service(target, config_manager=Settings()) is None
    assert start_batch_inbox(target, config_manager=Settings()) is None

    assert "src.app.batch_inbox.service" not in sys.modules
    assert "src.app.batch_inbox.planning" not in sys.modules
    assert target.job_service.runner.observer is None  # the runner is exactly as without the inbox


def test_without_a_job_service_there_is_no_inbox() -> None:
    settings = Settings({BATCH_INBOX_SETTING: True})
    assert (
        build_batch_inbox_service(SimpleNamespace(job_service=None), config_manager=settings)
        is None
    )


def test_with_the_setting_on_the_service_is_composed_with_the_three_planners(tmp_path) -> None:
    output = tmp_path / "output"
    settings = Settings(
        {
            BATCH_INBOX_SETTING: True,
            "output_dir": str(output),
            BATCH_INBOX_ROOTS_SETTING: [str(tmp_path / "subjects")],
        }
    )

    service = build_batch_inbox_service(
        app(), config_manager=settings, inbox_root=tmp_path / "inbox"
    )

    assert service is not None
    assert service.store.root == tmp_path / "inbox"
    assert service.source_roots == (str(tmp_path / "subjects"),)
    assert sorted(service._planners) == ["eval_suite_run", "image_recipe", "video_workflow"]


def test_a_malformed_source_roots_setting_falls_back_to_the_output_root(tmp_path) -> None:
    settings = Settings(
        {BATCH_INBOX_SETTING: True, "output_dir": str(tmp_path), BATCH_INBOX_ROOTS_SETTING: "C:/"}
    )

    service = build_batch_inbox_service(app(), config_manager=settings, inbox_root=tmp_path / "i")

    assert service.source_roots == (str(Path(tmp_path)),)


def test_start_binds_the_peak_observer_and_starts_the_loop(monkeypatch, tmp_path) -> None:
    started: list[Any] = []
    fake = SimpleNamespace(store=SimpleNamespace(root=tmp_path), start=lambda: started.append(1))
    monkeypatch.setattr(runtime_stack, "build_batch_inbox_service", lambda app, **kw: fake)
    target = app()

    assert start_batch_inbox(target, config_manager=Settings()) is fake

    assert started == [1]
    from src.queue.resource_peaks import ResourcePeakObserver

    assert isinstance(target.job_service.runner.observer, ResourcePeakObserver)


def test_a_failing_composition_never_stops_the_app(monkeypatch) -> None:
    def broken(app: Any, **kwargs: Any) -> Any:
        raise RuntimeError("composition failed")

    monkeypatch.setattr(runtime_stack, "build_batch_inbox_service", broken)

    assert start_batch_inbox(app(), config_manager=Settings()) is None


def test_the_eval_manifest_carries_the_inbox_ids_and_is_written_once(tmp_path) -> None:
    from src.video.video_eval_run import (
        EVAL_OUTPUT_FOLDER,
        RUN_MANIFEST_NAME,
        EvalJobPlan,
        EvalRunPlan,
    )
    from src.video.video_eval_suite import EvalSuite

    settings = Settings({BATCH_INBOX_SETTING: True, "output_dir": str(tmp_path)})
    service = build_batch_inbox_service(
        app(), config_manager=settings, inbox_root=tmp_path / "inbox"
    )
    assert service is not None
    sink = service._planners["eval_suite_run"]._manifest_sink
    suite = EvalSuite("s", None, "a" * 64, "", (), (), 1, "base")
    jobs = tuple(
        EvalJobPlan(
            case_id="c",
            arm_id=arm,
            backend="b",
            job_id=f"panel-{arm}",
            seed=1,
            frame_count=9,
            njr=None,
        )
        for arm in ("x", "y")
    )
    plan = EvalRunPlan(run_id="inbox_b1_0", suite=suite, jobs=jobs)

    sink(plan, ("inbox-0", "inbox-1"))
    path = tmp_path / EVAL_OUTPUT_FOLDER / "inbox_b1_0" / RUN_MANIFEST_NAME
    import json

    first = json.loads(path.read_text(encoding="utf-8"))
    assert [job["job_id"] for job in first["jobs"]] == ["inbox-0", "inbox-1"]

    sink(plan, ("other-0", "other-1"))  # a restart re-plans the intent under the same run id
    assert json.loads(path.read_text(encoding="utf-8")) == first
