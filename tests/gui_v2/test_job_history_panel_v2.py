from __future__ import annotations

import tkinter as tk
from types import SimpleNamespace

import pytest

from src.gui.app_state_v2 import AppStateV2
from src.gui.job_history_panel_v2 import JobHistoryPanelV2
from src.queue.job_history_store import (
    INTERRUPTED_RESTART_ACTION_REQUIRED,
    JobHistoryEntry,
    JobStatus,
)
from src.utils.error_envelope_v2 import UnifiedErrorEnvelope
from tests.helpers.job_helpers import make_test_njr


@pytest.fixture(autouse=True)
def _destroy_panels(monkeypatch):
    """Every panel a test builds is destroyed on teardown: its right-click Menu counts against Tk's menu
    allocation, and leaked ones surfaced as "No more menus can be allocated" later in the run."""

    created: list[JobHistoryPanelV2] = []
    real_init = JobHistoryPanelV2.__init__

    def tracking_init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        created.append(self)

    monkeypatch.setattr(JobHistoryPanelV2, "__init__", tracking_init)
    yield
    for panel in created:
        try:
            panel.destroy()
        except tk.TclError:
            pass  # the test's own root was destroyed first, which took the panel with it


def test_destroying_a_panel_releases_its_menu(tk_root) -> None:
    before = len(tk_root.tk.call("winfo", "children", "."))
    panel = JobHistoryPanelV2(tk_root, controller=DummyController(), app_state=AppStateV2())
    menu = str(panel._history_menu)
    panel.destroy()
    assert not tk_root.tk.call("winfo", "exists", menu)
    assert len(tk_root.tk.call("winfo", "children", ".")) == before


def test_a_half_built_panel_is_destroyed_with_its_parent(tk_root, monkeypatch) -> None:
    """Tk refused the menu, so the constructor stopped part-way; the parent's teardown still reaches the panel."""

    def refused(*_args, **_kwargs):
        raise tk.TclError("No more menus can be allocated.")

    monkeypatch.setattr("src.gui.job_history_panel_v2.tk.Menu", refused)
    parent = tk.Frame(tk_root)
    with pytest.raises(tk.TclError, match="No more menus"):
        JobHistoryPanelV2(parent, controller=DummyController(), app_state=AppStateV2())
    assert parent.winfo_children()
    parent.destroy()
    assert not parent.winfo_exists()


class DummyController:
    def __init__(self) -> None:
        self.refresh_calls = 0
        self.replay_calls = 0
        self.svd_calls: list[str] = []
        self.video_workflow_calls: list[str] = []
        self.movie_clips_calls: list[str] = []
        self.explain_calls: list[str] = []

    def refresh_job_history(self) -> None:
        self.refresh_calls += 1

    def on_replay_history_job_v2(self, job_id: str) -> None:
        self.replay_calls += 1

    def send_history_job_image_to_svd(self, job_id: str) -> None:
        self.svd_calls.append(job_id)

    def send_history_job_image_to_video_workflow(self, job_id: str) -> None:
        self.video_workflow_calls.append(job_id)

    def send_history_job_to_movie_clips(self, job_id: str) -> None:
        self.movie_clips_calls.append(job_id)

    def explain_job(self, job_id: str) -> None:
        self.explain_calls.append(job_id)


def _make_entry(job_id: str, *, replayable: bool = False) -> JobHistoryEntry:
    timestamp = "2025-01-01T12:00:00"
    return JobHistoryEntry(
        job_id=job_id,
        created_at=timestamp,
        status=JobStatus.COMPLETED,
        payload_summary="PackA",
        completed_at=timestamp,
        started_at=timestamp,
        snapshot=(
            {
                "normalized_job": make_test_njr(
                    job_id=job_id,
                    prompt_source="manual",
                    prompt_pack_id="",
                ).to_dict()
            }
            if replayable
            else None
        ),
    )


def test_job_history_panel_labels_interrupted_recovery_distinctly() -> None:
    panel = JobHistoryPanelV2.__new__(JobHistoryPanelV2)
    interrupted = _make_entry("interrupted")
    interrupted.status = JobStatus.FAILED
    interrupted.error_envelope = UnifiedErrorEnvelope(
        error_type=INTERRUPTED_RESTART_ACTION_REQUIRED,
        subsystem="queue_recovery",
        severity="ERROR",
        message="action required",
        cause=None,
        stack="",
        job_id=interrupted.job_id,
        stage=None,
    )
    ordinary_failure = _make_entry("failed")
    ordinary_failure.status = JobStatus.FAILED

    assert panel._get_display_status(interrupted) == "Interrupted"
    assert panel._get_display_status(ordinary_failure) == "Failed"


@pytest.mark.parametrize(
    "outcome, expected",
    [
        (True, "Replay queued as a new job"),
        (False, "Replay was not queued"),
        (RuntimeError("admission"), "Replay failed"),
    ],
)
def test_replay_feedback_reports_admission_outcome(outcome, expected) -> None:
    panel = JobHistoryPanelV2.__new__(JobHistoryPanelV2)
    entry = _make_entry("replay", replayable=True)
    panel._selected_entry = lambda: entry
    panel._selected_job_id = entry.job_id
    messages = []
    panel.replay_status_var = SimpleNamespace(set=messages.append)
    calls = []

    def replay(job_id):
        calls.append(job_id)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    panel.controller = SimpleNamespace(on_replay_history_job_v2=replay)
    panel._on_replay_job()
    assert calls == [entry.job_id]
    assert messages[-1].startswith(expected)


@pytest.mark.gui
def test_job_history_panel_updates_and_opens_folder(tk_root, tmp_path, monkeypatch) -> None:
    controller = DummyController()
    app_state = AppStateV2()
    open_calls: list[str] = []

    def fake_opener(path: str) -> None:
        open_calls.append(path)

    panel = JobHistoryPanelV2(
        tk_root,
        controller=controller,
        app_state=app_state,
        folder_opener=fake_opener,
    )

    entry = _make_entry("job123", replayable=True)
    image_path = tmp_path / "job123" / "image.png"
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b"png")
    entry.result = {
        "artifact": {
            "schema": "stablenew.artifact.v2.6",
            "artifact_type": "image",
            "primary_path": str(image_path),
            "output_paths": [str(image_path)],
        }
    }
    app_state.set_history_items([entry])
    tk_root.update_idletasks()

    children = panel.history_tree.get_children()
    assert children, "Panel should have history entries"

    panel.history_tree.selection_set(children[0])
    panel.history_tree.event_generate("<<TreeviewSelect>>")
    panel.open_btn.invoke()
    panel.replay_btn.invoke()
    panel.svd_btn.invoke()
    panel.video_workflow_btn.invoke()
    panel.movie_clips_btn.invoke()

    assert open_calls, "Open folder should be invoked for selected job"
    assert controller.refresh_calls == 0
    assert controller.replay_calls == 1
    assert controller.svd_calls == ["job123"]
    assert controller.video_workflow_calls == ["job123"]
    assert controller.movie_clips_calls == ["job123"]
    panel.refresh_btn.invoke()
    assert controller.refresh_calls == 1


@pytest.mark.gui
def test_job_history_panel_efficiency_tooltip_summary(tk_root) -> None:
    panel = JobHistoryPanelV2(tk_root, controller=DummyController(), app_state=AppStateV2())
    entry = _make_entry("job-eff")
    entry.result = {
        "metadata": {
            "efficiency_metrics": {
                "elapsed_seconds": 12.5,
                "images_per_minute": 9.6,
                "model_switches": 1,
                "vae_switches": 0,
            }
        }
    }

    text = panel._extract_efficiency_summary(entry)
    assert "elapsed=12.5s" in text
    assert "img/min=9.6" in text
    assert "model_sw=1" in text


@pytest.mark.gui
def test_job_history_panel_disables_image_handoff_for_video_artifacts(tk_root, tmp_path) -> None:
    controller = DummyController()
    app_state = AppStateV2()
    panel = JobHistoryPanelV2(tk_root, controller=controller, app_state=app_state)

    video_path = tmp_path / "run-001" / "clip.mp4"
    video_path.parent.mkdir(parents=True)
    video_path.write_bytes(b"video")
    entry = _make_entry("job-video")
    entry.result = {
        "metadata": {
            "animatediff_artifact": {
                "primary_path": str(video_path),
                "output_paths": [str(video_path)],
                "count": 1,
                "artifacts": [
                    {
                        "schema": "stablenew.artifact.v2.6",
                        "artifact_type": "video",
                        "primary_path": str(video_path),
                        "output_paths": [str(video_path)],
                    }
                ],
            }
        }
    }

    app_state.set_history_items([entry])
    tk_root.update_idletasks()
    children = panel.history_tree.get_children()
    panel.history_tree.selection_set(children[0])
    panel.history_tree.event_generate("<<TreeviewSelect>>")

    assert panel.svd_btn.instate(["disabled"])
    # Video Workflow stays disabled unless the video result exposes a thumbnail/source frame.
    assert panel.video_workflow_btn.instate(["disabled"])
    assert panel.movie_clips_btn.instate(["!disabled"])


@pytest.mark.gui
def test_job_history_panel_uses_generic_video_artifact_metadata(tk_root, tmp_path) -> None:
    controller = DummyController()
    app_state = AppStateV2()
    panel = JobHistoryPanelV2(tk_root, controller=controller, app_state=app_state)

    video_path = tmp_path / "run-generic" / "clip.mp4"
    video_path.parent.mkdir(parents=True)
    video_path.write_bytes(b"video")
    entry = _make_entry("job-generic-video")
    entry.result = {
        "metadata": {
            "video_artifacts": {
                "animatediff": {
                    "stage": "animatediff",
                    "backend_id": "animatediff",
                    "artifact_type": "video",
                    "primary_path": str(video_path),
                    "output_paths": [str(video_path)],
                    "count": 1,
                    "artifacts": [
                        {
                            "schema": "stablenew.artifact.v2.6",
                            "artifact_type": "video",
                            "primary_path": str(video_path),
                            "output_paths": [str(video_path)],
                        }
                    ],
                }
            },
            "video_primary_artifact": {
                "stage": "animatediff",
                "backend_id": "animatediff",
                "artifact_type": "video",
                "primary_path": str(video_path),
                "output_paths": [str(video_path)],
                "count": 1,
            },
        }
    }

    app_state.set_history_items([entry])
    tk_root.update_idletasks()
    children = panel.history_tree.get_children()
    panel.history_tree.selection_set(children[0])
    panel.history_tree.event_generate("<<TreeviewSelect>>")

    assert panel._extract_image_count(entry) == "1"
    assert panel._extract_output_folder(entry) == "run-generic"
    assert panel.svd_btn.instate(["disabled"])
    # Without thumbnail/source frame metadata, the workflow handoff must stay disabled.
    assert panel.video_workflow_btn.instate(["disabled"])
    assert panel.movie_clips_btn.instate(["!disabled"])


# ---------------------------------------------------------------------------
# PR-VIDEO-215: video_workflow_artifact key and separate button states
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_panel_video_workflow_artifact_enables_video_workflow_button(tk_root, tmp_path) -> None:
    """Video Workflow button must be ENABLED for workflow-video outputs.

    SVD button must stay DISABLED (video artifacts are not valid SVD inputs).
    """
    controller = DummyController()
    app_state = AppStateV2()
    panel = JobHistoryPanelV2(tk_root, controller=controller, app_state=app_state)

    video_path = tmp_path / "run-workflow" / "clip.mp4"
    thumb_path = tmp_path / "run-workflow" / "frame_001.png"
    video_path.parent.mkdir(parents=True)
    video_path.write_bytes(b"video")
    thumb_path.write_bytes(b"png")

    entry = _make_entry("job-workflow-video")
    entry.result = {
        "video_bundle": {
            "stage": "video_workflow",
            "backend_id": "comfy",
            "primary_path": str(video_path),
            "thumbnail_path": str(thumb_path),
            "manifest_paths": [],
            "output_paths": [str(video_path)],
            "count": 1,
            "artifact_type": "video",
        },
        "metadata": {
            "video_workflow_artifact": {
                "stage": "video_workflow",
                "backend_id": "comfy",
                "artifact_type": "video",
                "primary_path": str(video_path),
                "output_paths": [str(video_path)],
                "count": 1,
                "artifacts": [
                    {
                        "schema": "stablenew.artifact.v2.6",
                        "artifact_type": "video",
                        "primary_path": str(video_path),
                        "output_paths": [str(video_path)],
                    }
                ],
            },
            "video_primary_artifact": {
                "stage": "video_workflow",
                "backend_id": "comfy",
                "artifact_type": "video",
                "primary_path": str(video_path),
                "output_paths": [str(video_path)],
                "thumbnail_path": str(thumb_path),
                "count": 1,
            },
        },
    }

    app_state.set_history_items([entry])
    tk_root.update_idletasks()
    children = panel.history_tree.get_children()
    panel.history_tree.selection_set(children[0])
    panel.history_tree.event_generate("<<TreeviewSelect>>")

    # SVD stays disabled for video results
    assert panel.svd_btn.instate(["disabled"]), "SVD must be disabled for video outputs"
    # Video Workflow should be enabled — we can route the thumbnail as a new input
    assert panel.video_workflow_btn.instate(["!disabled"]), (
        "Video Workflow must be enabled for video outputs"
    )
    assert panel.movie_clips_btn.instate(["!disabled"]), (
        "Movie Clips must be enabled for video outputs"
    )


@pytest.mark.gui
def test_panel_iter_video_artifact_aggregates_includes_video_workflow_artifact(
    tk_root,
) -> None:
    """_iter_video_artifact_aggregates must return video_workflow_artifact entries."""
    panel = JobHistoryPanelV2(tk_root)
    metadata = {
        "video_workflow_artifact": {"stage": "video_workflow", "primary_path": "/out/clip.mp4"},
    }
    aggregates = panel._iter_video_artifact_aggregates(metadata)
    stages = [agg.get("stage") for agg in aggregates]
    assert "video_workflow" in stages


def test_entry_supports_video_workflow_handoff_for_image_entry(tmp_path) -> None:
    """Image-type entries should also support Video Workflow handoff."""
    panel = JobHistoryPanelV2.__new__(JobHistoryPanelV2)
    entry = _make_entry("job-img")
    entry.result = {
        "artifact": {
            "schema": "stablenew.artifact.v2.6",
            "artifact_type": "image",
            "primary_path": str(tmp_path / "img.png"),
            "output_paths": [str(tmp_path / "img.png")],
        }
    }
    (tmp_path / "img.png").write_bytes(b"png")
    assert panel._entry_supports_video_workflow_handoff(entry) is True


def test_entry_supports_video_workflow_handoff_for_video_bundle(tmp_path) -> None:
    """Video entries with video_bundle should support Video Workflow handoff."""
    panel = JobHistoryPanelV2.__new__(JobHistoryPanelV2)
    entry = _make_entry("job-vid")
    entry.result = {
        "video_bundle": {
            "primary_path": str(tmp_path / "clip.mp4"),
            "thumbnail_path": str(tmp_path / "frame_001.png"),
        }
    }
    (tmp_path / "frame_001.png").write_bytes(b"png")
    assert panel._entry_supports_video_workflow_handoff(entry) is True


def test_entry_supports_video_workflow_handoff_false_without_usable_output() -> None:
    """History entries with no image source or video thumbnail/frame should be disabled."""
    panel = JobHistoryPanelV2.__new__(JobHistoryPanelV2)
    entry = _make_entry("job-empty")
    entry.result = {
        "video_bundle": {
            "primary_path": "/out/clip.mp4",
            "output_paths": ["/out/clip.mp4"],
        }
    }
    assert panel._entry_supports_video_workflow_handoff(entry) is False


def test_entry_supports_movie_clips_handoff_for_video_bundle_outputs(tmp_path) -> None:
    panel = JobHistoryPanelV2.__new__(JobHistoryPanelV2)
    entry = _make_entry("job-movie")
    entry.result = {
        "video_bundle": {
            "primary_path": str(tmp_path / "clip.mp4"),
            "output_paths": [str(tmp_path / "clip.mp4")],
        }
    }
    (tmp_path / "clip.mp4").write_bytes(b"video")
    assert panel._entry_supports_movie_clips_handoff(entry) is True


def test_entry_supports_image_handoff_false_for_video() -> None:
    """Image-handoff remains False for video artifacts (SVD stays disabled)."""
    panel = JobHistoryPanelV2.__new__(JobHistoryPanelV2)
    entry = _make_entry("job-vid")
    entry.result = {
        "metadata": {
            "video_primary_artifact": {
                "artifact_type": "video",
                "primary_path": "/out/clip.mp4",
                "output_paths": ["/out/clip.mp4"],
                "count": 1,
                "artifacts": [
                    {
                        "schema": "stablenew.artifact.v2.6",
                        "artifact_type": "video",
                        "primary_path": "/out/clip.mp4",
                        "output_paths": ["/out/clip.mp4"],
                    }
                ],
            }
        }
    }
    assert panel._entry_supports_image_handoff(entry) is False


@pytest.mark.gui
def test_job_history_panel_handles_mixed_legacy_entries_without_crashing(tk_root) -> None:
    controller = DummyController()
    app_state = AppStateV2()
    panel = JobHistoryPanelV2(tk_root, controller=controller, app_state=app_state)

    bare_entry = _make_entry("job-bare")
    bare_entry.payload_summary = "portrait study"
    bare_entry.result = {"metadata": "legacy-string"}

    mixed_entry = _make_entry("job-mixed")
    mixed_entry.payload_summary = "studio nude portrait"
    mixed_entry.result = {
        "artifact": {
            "schema": "stablenew.artifact.v2.6",
            "artifact_type": "image",
            "primary_path": "/out/legacy.png",
            "output_paths": ["/out/legacy.png"],
        },
        "metadata": [{"safe_for_work": False}],
    }

    app_state.set_history_items([bare_entry, mixed_entry])
    tk_root.update_idletasks()

    children = panel.history_tree.get_children()
    assert len(children) == 2

    panel.history_tree.selection_set(children[1])
    panel.history_tree.event_generate("<<TreeviewSelect>>")

    assert panel.open_btn.instate(["disabled"])
    assert panel.svd_btn.instate(["disabled"])
