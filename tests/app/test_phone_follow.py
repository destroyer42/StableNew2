"""PHONE-MOTION PM-3 on the PC: ``follow_motion``, "Follow a movement" for a picture or a clip.

The composed path: the runtime stack's own actions (real handler, context and admission), the application's real Video
Workflow controller with its one Motion Library, real FFmpeg on clips of a few KB, a stubbed DWPose detector, and a
runner that must never be called. No Comfy, GPU or network. Parity is at controller level: the "desktop" side is the
tab's own steps (inspect, plan, prepare, align, submit) run by hand on the same controller, not a Tk tab.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

import src.controller.video_motion_alignment_controller as alignment_controller
import src.controller.video_workflow_controller as workflow_controller
from src.app.phone_control import follow
from src.app.phone_control.follow import FollowHandler
from src.app.phone_control.plan import ControlContext, SectionSource
from src.app.phone_control.prep_worker import PrepWorker
from src.app.phone_control.sections_follow import follow_engine_section, follow_set
from src.app.review_gateway_protocol import IN_PROGRESS, parse_record
from src.app.review_gateway_store import SyncLedger
from src.app.runtime_stack import _gateway_actions
from src.conditioning.reference_map import pose
from src.controller.job_service import JobService
from src.controller.video_workflow_controller import VideoWorkflowController
from src.pipeline.policy_warnings import accepted_warning_keys
from src.pipeline.video import resolve_ffmpeg_executable
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.video import pose_cache_default as host_default
from src.video.auto_fit_detection import AutoFitDetector
from src.video.container_metadata import resolve_ffprobe_executable
from src.video.driver_intent import driver_seconds, plan_driver_clip, working_cover
from src.video.follow_clip import (
    follow_engine,
    follow_form,
    prepare_follow,
    source_orientation,
)
from src.video.motion_alignment import IDENTITY
from src.video.motion_intent import length_policy
from src.video.motion_library.handoff import plan_driving_handoff
from tests.helpers.experimental_drive import offer_experimental_drive
from tests.helpers.review_gateway_fakes import validate_def

FFMPEG = resolve_ffmpeg_executable()
needs_ffmpeg = pytest.mark.skipif(
    FFMPEG is None or resolve_ffprobe_executable() is None,
    reason="FFmpeg/FFprobe are not installed",
)
RUN = "20261204_101500_portraits"
ANIMATE2 = "wan_animate2_drive_i2v_v1"


def _person(width: int, height: int, fraction: float) -> Any:
    points, scores = np.zeros((pose.KEYPOINTS, 2)), np.zeros(pose.KEYPOINTS)
    cx, top = width / 2, height * (0.5 - fraction / 2)
    shape = {0: (0, 0.0), 5: (0.12, 0.2), 6: (-0.12, 0.2), 11: (0.1, 0.55), 12: (-0.1, 0.55)}
    for joint, (dx, dy) in shape.items():
        points[joint] = (cx + dx * width, top + dy * height * fraction)
        scores[joint] = 0.9
    box = (cx - 0.2 * width, top, cx + 0.2 * width, top + height * fraction)
    return pose.PosePerson(points, scores, 0.9, box)


def _found(images: Any, _cancel: Any) -> list[tuple[Any, ...]]:
    """A person a third of the picture's height in the picture, and larger in the movement."""

    return [
        (_person(i.shape[1], i.shape[0], 0.35 if n == 0 else 0.6),) for n, i in enumerate(images)
    ]


def _nobody(images: Any, _cancel: Any) -> list[tuple[Any, ...]]:
    return [() for _ in images]


def _movie(path: Path, *, size: str = "96x160", frames: int = 60) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(FFMPEG), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=24",
        "-frames:v", str(frames), "-pix_fmt", "yuv420p", "-c:v", "libx264", str(path),
    ]  # fmt: skip
    subprocess.run(command, check=True, capture_output=True, timeout=120)
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Env:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp_path
        self.action = "follow_motion"
        self.root = (tmp_path / "output").resolve()
        self.image = self.root / RUN / "portrait.png"
        self.image.parent.mkdir(parents=True)
        Image.new("RGB", (480, 832), "navy").save(self.image)
        self.digest = _digest(self.image)
        self.repository = JobRepository(tmp_path / "jobs.sqlite3")
        runner = Mock(is_running=lambda: True)
        runner.run_njr.side_effect = AssertionError("a follow reached the runner directly")
        self.jobs = JobService(JobQueue(repository=self.repository), runner=runner)
        self.submitted: list[tuple[Any, ...]] = []
        real_submit = self.jobs.submit_njrs

        def spy(records, policy=None, experiment_snapshots=None):
            self.submitted.append(tuple(records))
            return real_submit(records, policy, experiment_snapshots)

        self.jobs.submit_njrs = spy  # type: ignore[method-assign]
        self.app = SimpleNamespace(job_service=self.jobs, output_dir=str(self.root))
        self.controller = VideoWorkflowController(app_controller=self.app)
        self.app.get_video_workflow_controller = lambda: self.controller
        self.controller.configure_motion_library(tmp_path / "library")
        self.detect(monkeypatch, _found)
        self.asset = self.import_movement(_movie(tmp_path / "moves" / "wave.mp4"), "Wave")
        self.ledger = SyncLedger(tmp_path / "state" / "ledger.sqlite3")
        self.actions = _gateway_actions(
            self.app, self.ledger, self.root, tmp_path / "learning.jsonl"
        )
        self.handler = FollowHandler(PrepWorker())
        compiler = self.actions._compiler
        compiler._extensions = {**compiler._extensions, "follow_motion": self.handler}

    @staticmethod
    def detect(monkeypatch: pytest.MonkeyPatch, keypoints: Any) -> None:
        monkeypatch.setattr(
            alignment_controller,
            "AutoFitDetector",
            lambda: AutoFitDetector(
                keypoints=keypoints, library_root=lambda: "", identity=lambda: "stub"
            ),
        )

    def import_movement(self, clip: Path, name: str) -> str:
        outcome = self.controller.import_motion_video(clip)
        self.controller.annotate_motion_asset(outcome.asset_id, {"good_for_motion": True})
        return outcome.asset_id

    def record(self, params: dict[str, Any], path: Path | None = None) -> Any:
        path = path or self.image
        return parse_record(
            {
                "record_id": str(uuid.uuid4()),
                "idempotency_key": uuid.uuid4().hex,
                "device_id": "phone-device-01",
                "created_at": "2026-12-04T12:00:00Z",
                "target": {"library_id": "a" * 32, "sha256": _digest(path)},
                "kind": "action_request",
                "action_request": {"action": self.action, "params": params},
            }
        )

    def answer(self, record: Any, path: Path | None = None) -> Any:
        """The record's final outcome, asked again as the sync cycle does while the preparation runs."""

        deadline = time.monotonic() + 120
        while True:
            outcome = self.actions.handle(record, path or self.image)
            if outcome.outcome != IN_PROGRESS:
                return outcome
            assert time.monotonic() < deadline, "the preparation did not end"
            time.sleep(0.05)

    def ask(
        self, step: str = "prepare", *, path: Path | None = None, **params: Any
    ) -> tuple[Any, Any]:
        record = self.record({"step": step, **params}, path)
        return record, self.answer(record, path)

    def settings(self, **values: Any) -> dict[str, Any]:
        return {"settings": {"motion_asset": self.asset, **values}}

    def confirm(self, prepared: Any, outcome: Any, *, path: Path | None = None) -> Any:
        summary = outcome.receipt["action_summary"]
        return self.ask(
            "confirm",
            path=path,
            prepared_record=prepared.record_id,
            summary_revision=summary["revision"],
        )[1]

    def queue(self, **params: Any) -> tuple[Any, Any]:
        """Prepare, then confirm: ``(the summary, the confirm's outcome)``."""

        path = params.pop("path", None)
        record, prepared = self.ask(path=path, **params)
        assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
        return prepared.receipt["action_summary"], self.confirm(record, prepared, path=path)

    def finish(self, njr: Any) -> Path:
        """The job completed: its clip and the run manifest that names the job."""

        run = self.root / "Reprocess" / f"{RUN}_{njr.job_id[:8]}"
        (run / "manifests").mkdir(parents=True, exist_ok=True)
        clip = run / "clip.mp4"
        clip.write_bytes(b"clip " + njr.job_id.encode())
        (run / "manifests" / "clip.json").write_text(
            json.dumps({"job_id": njr.job_id, "video_path": clip.name}), encoding="utf-8"
        )
        output = {"video_workflow_artifact": {"output_paths": [str(clip)]}}
        for status, result in (
            (JobStatus.RUNNING, None),
            (JobStatus.COMPLETED, {"metadata": output}),
        ):
            self.repository.record_status_change(
                njr.job_id, status, datetime.now(UTC), result=result
            )
        return clip

    def close(self) -> None:
        self.ledger.close()


@pytest.fixture(autouse=True)
def _declared_host(monkeypatch) -> None:
    # The pose cache starts off here; its 64 GB default is pinned in test_anim_long_phone_follow.py.
    monkeypatch.setattr(host_default, "declared_ram_class", lambda _file=None: "ram_48gb")


@pytest.fixture
def isolated(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "appdata"))
    monkeypatch.delenv("STABLENEW_MOTION_LIBRARY_DIR", raising=False)
    return tmp_path


@pytest.fixture
def env(isolated, monkeypatch):
    environment = Env(isolated, monkeypatch)
    yield environment
    environment.close()


@pytest.fixture
def experimental_drive(monkeypatch) -> None:
    offer_experimental_drive(monkeypatch)


def stage(njr: Any) -> Any:
    return njr.config["video_workflow"]


def meta(njr: Any) -> Any:
    """What the job froze about its workflow (opt-in, library binding, motion source)."""

    return njr.extra_metadata["video_workflow"]


def _result(outcome: Any) -> dict[str, Any]:
    return outcome.receipt["result"]["follow_motion"]


def _wire(record: Any, outcome: Any) -> None:
    """The answer fits the wire schema and names no path of the PC."""

    body = {
        "schema_version": "stablenew.review-gateway-sync.v1",
        "type": "acknowledgement",
        "record_id": record.record_id,
        "outcome": outcome.outcome,
        "acknowledged_at": "2026-12-04T12:00:01Z",
        "receipt": dict(outcome.receipt),
    }
    if outcome.reason:
        body["reason_code"] = outcome.reason
    validate_def(body, "acknowledgement")
    assert "\\\\" not in json.dumps(body)


# -- what the phone is offered ----------------------------------------------------------------------------------------


def test_the_engine_section_fits_the_schema_and_names_no_path(isolated, monkeypatch) -> None:
    engine = follow_engine(workflow_controller.VideoWorkflowController(app_controller=None))
    assert engine is not None and engine.workflow_id == ANIMATE2

    section = follow_engine_section(engine)

    validate_def(dict(section.body), "section_body_follow_engine")
    body = section.body["engine"]
    assert body["experimental"] is False and body["align_supported"] is True
    # ANIM-121-DEFAULT (owner rating 2026-12-06): the picker's Animate-2 is 1.4.0, 121 frames (5 s) at 24 fps;
    # COMFY-0482-PICKER: offered as its ComfyUI 0.48.2 copy 1.6.0 (same graph and length).
    assert body["version"] == "1.6.0"
    assert body["length"]["fps"] == 24 and body["length"]["max_s"] == pytest.approx(
        121 / 24, abs=0.05
    )
    assert body["length"]["max_s"] == 5.0
    assert engine.policy.maximum == 121 and engine.policy.advisory_above == 81
    assert "\\" not in json.dumps(dict(section.body))

    offer_experimental_drive(monkeypatch)
    rollback = follow_engine(workflow_controller.VideoWorkflowController(app_controller=None))
    section = follow_engine_section(rollback)
    validate_def(dict(section.body), "section_body_follow_engine")
    body = section.body["engine"]
    assert body["experimental"] is True and body["align_supported"] is True
    assert body["warnings"], "the experimental warning is shown, never blocking"


def test_an_engine_less_pc_publishes_a_null_engine() -> None:
    section = follow_engine_section(None)

    validate_def(dict(section.body), "section_body_follow_engine")
    assert section.body == {"engine": None}


def test_the_section_is_gated_by_the_feature() -> None:
    sources = FollowHandler(PrepWorker()).section_sources(ControlContext())

    assert sources and all(isinstance(source, SectionSource) for source in sources)
    assert {source.feature for source in sources} == {
        "follow_motion",
        "follow_setting",
        "engine_info",
    }


def test_the_settings_are_scalars_the_phone_can_validate(isolated) -> None:
    engine = follow_engine(workflow_controller.VideoWorkflowController(app_controller=None))

    found = follow_set(engine)

    keys = {entry["key"] for entry in found["settings"]}
    assert {
        "motion_asset",
        "align",
        "frame",
        "frame_s",
        "duration_seconds",
        "prompt",
        "preset",
    } <= keys
    assert {"seed", "smooth"} <= keys


# -- the composed path ------------------------------------------------------------------------------------------------


@needs_ffmpeg
@pytest.mark.parametrize("align", ["fit", "none"])
def test_a_picture_follows_a_movement_as_one_queued_job(
    experimental_drive, env: Env, align: str
) -> None:
    record, prepared = env.ask(**env.settings(align=align, seed=5))
    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    _wire(record, prepared)
    summary = prepared.receipt["action_summary"]
    assert summary["job_count"] == 1 and env.submitted == []
    assert any("7 minutes" in line for line in summary["lines"])

    answer = env.confirm(record, prepared)

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    config = stage(job)
    assert config["workflow_id"] == ANIMATE2 and config["seed"] == 5
    assert config["pose_video_path"] and config["frame_count"] % 4 == 1
    assert ("alignment" in config["motion_source_preparation"]) is (align == "fit")
    assert meta(job)["motion_library_asset"]["asset_id"] == env.asset
    assert meta(job)["experimental_opt_in"] is True


@needs_ffmpeg
def test_the_experimental_warning_is_on_the_summary_and_frozen_in_the_job(
    experimental_drive, env: Env
) -> None:
    summary, answer = env.queue(**env.settings(align="none"))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    titles = [warning["title"] for warning in summary["warnings"]]
    assert any("experimental" in title.lower() for title in titles), titles
    ((job,),) = env.submitted
    assert accepted_warning_keys(job.extra_metadata), (
        "the warning the phone showed is the job's recorded opt-in"
    )
    assert meta(job)["experimental_opt_in"] is True


@needs_ffmpeg
def test_the_approved_drive_queues_with_no_experimental_warning_or_opt_in(env: Env) -> None:
    summary, answer = env.queue(**env.settings(align="none"))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    titles = [warning["title"] for warning in summary["warnings"]]
    assert not any("experimental" in title.lower() for title in titles), titles
    ((job,),) = env.submitted
    assert meta(job)["experimental_opt_in"] is False


@needs_ffmpeg
def test_a_job_built_without_the_opt_in_is_refused(experimental_drive, env: Env) -> None:
    from src.app.phone_control.plan import ActionRefused
    from src.app.site_media_files import SiteOutputError
    from src.app.site_phone_video import build_phone_clip

    engine = follow_engine(env.controller)
    prepared = prepare_follow(
        env.controller,
        engine,
        asset_id=env.asset,
        asset_sha256="",
        start_picture=env.image,
        seconds=None,
        align="none",
    )
    form = follow_form(
        engine, prepared, prompt="", preset_id="", seed=3, smooth=True, requested_seconds=None
    )
    form["experimental_opt_in"] = False

    with pytest.raises((SiteOutputError, ActionRefused, ValueError)):
        build_phone_clip(env.root, env.image, env.digest, engine.spec, form)


def _tab_preparation(env: Env, align: str) -> Any:
    """What the Follow a driving video tab prepares: its steps by hand on the one controller (no Tk, no phone code)."""

    controller = env.controller
    spec = controller.list_workflow_specs()
    engine = next(item for item in spec if item["workflow_id"] == ANIMATE2)
    record = follow_engine(controller).record
    handoff = plan_driving_handoff(controller.motion_library(), env.asset, record)
    facts = controller.inspect_driving_video(handoff.path).facts
    plan = plan_driver_clip(None, length_policy(record.get("frame_count")), driver_seconds(facts))
    form = {
        "workflow_id": engine["workflow_id"],
        "workflow_version": engine["workflow_version"],
        "frame_count": plan.frames,
        "pose_video_path": handoff.path,
    }
    window = {"start": 0.0, "end": None, "unit": "seconds", "fps_conversion": "workflow_rate"}
    if align == "none":
        cover = working_cover(
            record["motion_readiness"]["source_preparation"], source_orientation(env.image)
        )
        request = {**window, **({"cover": list(cover)} if cover else {})}
        return plan, controller.prepare_motion_source(form, request).record
    aligned = {**form, "source_image_path": str(env.image)}
    request = {**window, "intent": IDENTITY}
    loaded = controller.load_alignment_frames(aligned, request, (0,), None)
    fit = controller.detect_alignment_fit(aligned, request, loaded, False, None)
    intent = fit.intent.normalized(loaded.target)
    outcome = controller.prepare_aligned_motion_source(aligned, {**window, "intent": intent}, None)
    return plan, outcome.record


@needs_ffmpeg
@pytest.mark.parametrize("align", ["fit", "none"])
def test_the_phone_prepares_what_the_desktop_tab_prepares(env: Env, align: str) -> None:
    """Equal choices give the tab's NJR inputs: driver length, prepared or aligned record, library binding, seed."""

    env.queue(**env.settings(align=align, seed=11))
    ((phone,),) = env.submitted

    plan, record = _tab_preparation(env, align)

    config = stage(phone)
    assert config["frame_count"] == plan.frames
    assert config["pose_video_sha256"] == record["derived"]["sha256"]
    assert config["motion_source_preparation"]["settings"] == record["settings"]
    assert config["motion_source_preparation"].get("alignment") == record.get("alignment")
    assert meta(phone)["motion_library_asset"]["sha256"] == record["original"]["sha256"]
    assert config["seed"] == 11


@needs_ffmpeg
@pytest.mark.parametrize("align", ["fit", "none"])
def test_the_phone_job_is_the_job_the_tab_submits_for_that_form(env: Env, align: str) -> None:
    """The tab's own submit of the same prepared form builds the same NJR as the phone's Queue."""

    env.queue(**env.settings(align=align, seed=11))
    ((phone,),) = env.submitted
    engine = follow_engine(env.controller)
    prepared = prepare_follow(
        env.controller,
        engine,
        asset_id=env.asset,
        asset_sha256="",
        start_picture=env.image,
        seconds=None,
        align=align,
    )
    form = follow_form(
        engine, prepared, prompt="", preset_id="", seed=11, smooth=True, requested_seconds=None,
        pinned=frozenset({"seed"}),
    )  # fmt: skip
    env.app.sync_queue_state_after_direct_submission = lambda: None

    env.controller.submit_video_workflow_job(source_image_path=str(env.image), form_data=dict(form))

    tab = env.submitted[-1][0]
    assert tab is not phone
    for key in (
        "workflow_id",
        "workflow_version",
        "frame_count",
        "seed",
        "prompt",
        "pose_video_sha256",
    ):
        assert stage(phone)[key] == stage(tab)[key], key
    assert stage(phone)["operator_controls"] == stage(tab)["operator_controls"]
    assert stage(phone)["motion_source_preparation"] == stage(tab)["motion_source_preparation"]
    assert meta(phone)["motion_library_asset"] == meta(tab)["motion_library_asset"]


@needs_ffmpeg
def test_the_job_is_prepared_once_across_prepare_and_confirm(env: Env, monkeypatch) -> None:
    calls = []
    real = follow.prepare_follow
    monkeypatch.setattr(follow, "prepare_follow", lambda *a, **k: calls.append(1) or real(*a, **k))

    _summary, answer = env.queue(**env.settings(align="fit"))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    assert len(calls) == 1


@needs_ffmpeg
def test_a_changed_movement_between_prepare_and_confirm_refuses(env: Env) -> None:
    record, prepared = env.ask(**env.settings(align="none"))
    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    store = env.controller.motion_library()
    clip = store.asset_path(store.get(env.asset))
    clip.write_bytes(clip.read_bytes() + b"x")

    answer = env.confirm(record, prepared)

    assert answer.outcome == "refused", answer.receipt
    assert _result(answer)["code"] in {"movement_changed", "movement_missing"}
    assert env.submitted == []


@needs_ffmpeg
def test_a_changed_picture_between_prepare_and_confirm_refuses(env: Env) -> None:
    record, prepared = env.ask(**env.settings(align="none"))
    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    Image.new("RGB", (480, 832), "maroon").save(env.image)

    answer = env.confirm(record, prepared)

    assert answer.outcome == "refused", answer.receipt
    assert env.submitted == []


def _happened(njr: Any) -> str:
    return meta(njr)["motion_alignment"]["outcome"]


@needs_ffmpeg
def test_a_fit_that_cannot_be_done_warns_and_queues_unaligned(env: Env, monkeypatch) -> None:
    env.detect(monkeypatch, _nobody)

    record, prepared = env.ask(**env.settings())  # lining up is the default

    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    _wire(record, prepared)
    shown = json.dumps(prepared.receipt["action_summary"])
    assert "Not lined up, so the movement keeps its own framing" in shown
    assert "The movement was not lined up with your picture" in shown

    answer = env.confirm(record, prepared)

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    assert _happened(job) == "failed_fallback"
    assert "alignment" not in stage(job)["motion_source_preparation"]


@needs_ffmpeg
def test_lining_up_and_turning_it_off_are_recorded(env: Env) -> None:
    _summary, answer = env.queue(**env.settings())
    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    summary, answer = env.queue(**env.settings(align="none"))
    assert answer.outcome == "applied", (answer.reason, answer.receipt)

    (aligned,), (off,) = env.submitted
    assert _happened(aligned) == "aligned"
    assert _happened(off) == "off_by_user"
    assert "as you chose" in json.dumps(summary)
    assert "was not lined up" not in json.dumps(summary)


@needs_ffmpeg
def test_a_stale_aligned_preparation_warns_and_queues_unaligned(env: Env) -> None:
    record, prepared = env.ask(**env.settings())
    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    ((done),) = env.handler._done.values()
    derived = Path(done.prepared.record["derived"]["path"])
    derived.write_bytes(derived.read_bytes() + b"x")  # no longer what was lined up

    env.confirm(record, prepared)  # the summary it confirmed was of the aligned job

    assert env.submitted == [], "a different job is shown again before it is queued"
    record, again = env.ask(**env.settings())
    assert again.outcome == "applied", (again.reason, again.receipt)
    assert "no longer matched" in json.dumps(again.receipt["action_summary"])

    answer = env.confirm(record, again)

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    assert _happened(job) == "stale_fallback"


@needs_ffmpeg
def test_a_movement_that_is_not_in_the_library_is_refused(env: Env) -> None:
    _record, outcome = env.ask(settings={"motion_asset": "no-such-movement", "align": "none"})

    assert outcome.outcome == "refused"
    assert _result(outcome)["code"] in {"movement_missing", "prepare_failed"}


@needs_ffmpeg
def test_variants_of_the_line_up_are_admitted_once_as_one_group(env: Env) -> None:
    record, prepared = env.ask(
        **env.settings(seed=9), variants={"key": "align", "values": ["fit", "none"]}
    )
    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    assert prepared.receipt["action_summary"]["job_count"] == 2
    assert env.submitted == []

    answer = env.confirm(record, prepared)

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((first, second),) = env.submitted
    assert {"alignment" in stage(job)["motion_source_preparation"] for job in (first, second)} == {
        True,
        False,
    }
    assert stage(first)["seed"] == stage(second)["seed"] == 9
    assert len({job.job_id for job in (first, second)}) == 2


@needs_ffmpeg
def test_variants_of_the_movement_each_get_their_own_prepared_clip(env: Env) -> None:
    other = env.import_movement(
        _movie(env.tmp / "moves" / "turn.mp4", size="64x112", frames=48), "Turn"
    )

    record, prepared = env.ask(
        settings={"align": "none", "seed": 4},
        variants={"key": "motion_asset", "values": [env.asset, other]},
    )
    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    answer = env.confirm(record, prepared)

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((first, second),) = env.submitted
    assert {meta(job)["motion_library_asset"]["asset_id"] for job in (first, second)} == {
        env.asset,
        other,
    }


@needs_ffmpeg
def test_a_follow_made_while_the_pc_was_away_is_queued_on_arrival(
    experimental_drive, env: Env
) -> None:
    _record, outcome = env.ask("queue", **env.settings(align="none"))

    assert outcome.outcome == "applied", (outcome.reason, outcome.receipt)
    ((job,),) = env.submitted
    assert meta(job)["experimental_opt_in"] is True, "the one tap on the phone is the opt-in"


@needs_ffmpeg
def test_a_replayed_confirm_adds_no_job(env: Env) -> None:
    record, prepared = env.ask(**env.settings(align="none"))
    summary = prepared.receipt["action_summary"]
    confirm = env.record(
        {
            "step": "confirm",
            "prepared_record": record.record_id,
            "summary_revision": summary["revision"],
        }
    )

    first = env.answer(confirm)
    again = env.answer(confirm)

    assert (first.outcome, again.outcome) == ("applied", "duplicate")
    assert again.receipt["job_ids"] == first.receipt["job_ids"]
    assert len(env.submitted) == 1


@needs_ffmpeg
@pytest.mark.parametrize(
    "settings",
    [
        {"align": "sideways"},
        {"frame": "at"},  # an instant with no time
        {"frame": "last"},  # a picture has no frame to pick
        {"unknown_key": 1},
    ],
)
def test_what_the_pc_does_not_offer_is_refused(env: Env, settings: dict[str, Any]) -> None:
    _record, outcome = env.ask(**env.settings(**settings))

    assert outcome.outcome == "refused", outcome.receipt
    assert env.submitted == []


# -- a clip as the start ----------------------------------------------------------------------------------------------


@needs_ffmpeg
def test_a_length_the_engine_cannot_make_is_clamped_and_said(env: Env) -> None:
    _record, outcome = env.ask(**env.settings(align="none", duration_seconds=1000))

    assert outcome.outcome == "applied", outcome.receipt
    changes = {entry["key"]: entry for entry in outcome.receipt["action_summary"]["changes"]}
    assert changes["duration_seconds"]["note"] == "clamped"


@needs_ffmpeg
def test_a_clip_follows_a_movement_from_its_last_frame(env: Env) -> None:
    clip = _movie(env.root / RUN / "walk.mp4", size="96x160", frames=30)
    before = _digest(clip)
    summary, answer = env.queue(path=clip, **env.settings(align="none"))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    assert any("last frame" in line for line in summary["lines"])
    ((job,),) = env.submitted
    assert stage(job)["workflow_id"] == ANIMATE2
    assert _digest(clip) == before, "the published clip is never touched"
    still = Path(stage(job)["source_preparation"]["original_source_path"])
    assert still.suffix == ".png" and "follow" in still.parts and still.is_file()
    assert clip.parent not in still.parents or "continue_frames" in still.parts


@needs_ffmpeg
def test_a_clip_followed_from_a_frame_at_a_time(env: Env) -> None:
    clip = _movie(env.root / RUN / "walk.mp4", frames=48)
    summary, answer = env.queue(path=clip, **env.settings(align="none", frame="at", frame_s=0.5))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    assert any("0.50 s" in line for line in summary["lines"])


# -- Again with changes on a followed clip ----------------------------------------------------------------------------


@needs_ffmpeg
def test_again_on_an_aligned_follow_reuses_the_aligned_clip_for_seed_and_words(env: Env) -> None:
    env.queue(**env.settings(align="fit", seed=5))
    ((parent,),) = env.submitted
    env.submitted.clear()
    clip = env.finish(parent)
    env.action = "rerun_clip"

    _summary, answer = env.queue(path=clip, settings={"seed": 8, "prompt": "she turns"})

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    assert job.source.parent_job_id == parent.job_id
    assert (
        stage(job)["seed"] == 8
        and stage(job)["pose_video_sha256"] == stage(parent)["pose_video_sha256"]
    )
    assert stage(job)["motion_source_preparation"] == stage(parent)["motion_source_preparation"]


@needs_ffmpeg
def test_again_on_a_follow_refuses_a_new_length(env: Env) -> None:
    env.queue(**env.settings(align="fit", seed=5))
    ((parent,),) = env.submitted
    env.submitted.clear()
    clip = env.finish(parent)
    env.action = "rerun_clip"

    _record, outcome = env.ask(path=clip, settings={"duration_seconds": 1.5})

    assert outcome.outcome == "refused", outcome.receipt
    assert env.submitted == []
