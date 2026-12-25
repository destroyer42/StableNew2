"""PHONE-CONTROL P4 (CTL-CLIPS) on the PC: clip settings, variants, the LTX-2.5 tick, Continue and Re-run.

The composed path: the real handler registry, builders and catalog, ``admit_phone_records`` into a real ``JobService``
and repository, with a runner that must never be called. No Comfy, GPU, FFmpeg or network.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from src.app.phone_control import clips
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import settings_section
from src.app.phone_control.sections_engines import engines_section, shown_engines
from src.app.review_gateway_protocol import parse_record
from src.app.review_gateway_publish import job_batch_reader
from src.app.review_gateway_store import SyncLedger
from src.app.runtime_stack import _gateway_actions
from src.controller.app_controller_services.pack_model_batch_service import batch_identity
from src.controller.job_service import JobService
from src.pipeline.phone_settings_provenance import PHONE_CONTROL_KEY
from src.queue.batch_membership import MembershipState, resolve_batch_membership
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.video.licence_attestation import (
    ATTESTATION_KEY,
    LTX25_ATTESTATION_TEXT,
    LTX25_ATTESTATION_VERSION,
)
from src.video.motion_intent import length_policy
from src.video.motion_rerun import (
    Tweaks,
    apply_tweaks,
    intent_snapshot,
    rerun_submission_form,
)
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.workflow_frame_count import frame_count_policy
from tests.helpers.job_database_hygiene import closed_after_test
from tests.helpers.make_video_313 import RECOMMENDED_ID, make_app, make_image
from tests.helpers.review_gateway_fakes import validate_def

LTX_ID = "ltx25_distilled_i2v_v1"
STANDARD_ID = "wan22_i2v_a14b_4step_full_picture_standard_v1"
# What an older phone page still sends with an LTX-2.5 clip; accepted and ignored.
TICK = {"licence_attestation": True, "attestation_version": LTX25_ATTESTATION_VERSION}
RUN = "20261128_101500_portraits"


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.root = (tmp_path / "output").resolve()
        self.image = Path(make_image(self.root / RUN / "portrait.png", size=(832, 1216)))
        self.digest = hashlib.sha256(self.image.read_bytes()).hexdigest()
        self.repository = closed_after_test(JobRepository(tmp_path / "jobs.sqlite3"))
        runner = Mock(is_running=lambda: True)
        runner.run_njr.side_effect = AssertionError("a phone job reached the runner directly")
        self.jobs = JobService(JobQueue(repository=self.repository), runner=runner)
        self.submitted: list[tuple[Any, ...]] = []
        real_submit = self.jobs.submit_njrs

        def spy(records, policy=None, experiment_snapshots=None):
            self.submitted.append(tuple(records))
            return real_submit(records, policy, experiment_snapshots)

        self.jobs.submit_njrs = spy  # type: ignore[method-assign]
        self.app = SimpleNamespace(
            job_service=self.jobs,
            extract_reprocess_baseline=lambda _path: {"prompt": "a lighthouse"},
        )
        self.ledger = SyncLedger(tmp_path / "state" / "ledger.sqlite3")
        self.actions = _gateway_actions(
            self.app, self.ledger, self.root, tmp_path / "learning.jsonl"
        )

    def record(self, action: str, params: dict[str, Any], path: Path) -> Any:
        return parse_record(
            {
                "record_id": str(uuid.uuid4()),
                "idempotency_key": uuid.uuid4().hex,
                "device_id": "phone-device-01",
                "created_at": "2026-11-28T12:00:00Z",
                "target": {
                    "library_id": "a" * 32,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                },
                "kind": "action_request",
                "action_request": {"action": action, "params": params},
            }
        )

    def ask(self, action: str, *, path: Path | None = None, step: str = "prepare", **params):
        path = path or self.image
        record = self.record(action, {"step": step, **params}, path)
        return record, self.actions.handle(record, path)

    def confirm(self, action: str, prepared: Any, outcome: Any, *, path: Path | None = None):
        summary = outcome.receipt["action_summary"]
        _record, answer = self.ask(
            action,
            path=path,
            step="confirm",
            prepared_record=prepared.record_id,
            summary_revision=summary["revision"],
        )
        return answer

    def queue(self, action: str, *, path: Path | None = None, **params) -> tuple[Any, Any]:
        """Prepare, then confirm: ``(the summary, the confirm's outcome)``."""

        record, prepared = self.ask(action, path=path, **params)
        assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
        answer = self.confirm(action, record, prepared, path=path)
        return prepared.receipt["action_summary"], answer

    def complete(self, njr: Any, clip: Path) -> None:
        output = {"video_workflow_artifact": {"output_paths": [str(clip)]}}
        for status, result in (
            (JobStatus.RUNNING, None),
            (JobStatus.COMPLETED, {"metadata": output}),
        ):
            self.repository.record_status_change(
                njr.job_id, status, datetime.now(UTC), result=result
            )

    def finish(self, njr: Any, *, name: str = "clip.mp4") -> Path:
        """The job completed: its clip and the run manifest that names the job."""

        run = self.root / "Reprocess" / f"{RUN}_{njr.job_id[:8]}"
        (run / "manifests").mkdir(parents=True, exist_ok=True)
        clip = run / name
        clip.write_bytes(b"clip " + njr.job_id.encode())
        (run / "manifests" / f"{clip.stem}.json").write_text(
            f'{{"job_id": "{njr.job_id}", "video_path": "{clip.name}"}}', encoding="utf-8"
        )
        return clip

    def close(self) -> None:
        self.ledger.close()


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.close()


def stage(njr: Any) -> Mapping[str, Any]:
    return njr.config["video_workflow"]


def metadata(njr: Any) -> Mapping[str, Any]:
    return njr.extra_metadata


# -- what the phone is offered --------------------------------------------------------------------------------------


def test_the_engines_section_is_the_shared_make_mode_table() -> None:
    section = engines_section()
    validate_def(dict(section.body), "section_body_engines")
    engines = {entry["id"]: entry for entry in section.body["engines"]}

    recommended = [entry for entry in section.body["engines"] if entry["recommended"]]
    assert [entry["id"] for entry in recommended] == [RECOMMENDED_ID]
    assert section.body["engines"][0]["id"] == RECOMMENDED_ID, "the default comes first"
    ltx = engines[LTX_ID]
    assert ltx["attest"] is None  # the licence limit was accepted once, for every clip
    assert ltx["experimental"] and not ltx["recommended"]
    # LTX-2.5 silent is a standard picker choice (owner, 2026-11-28); the audio arm still needs "Show experimental".
    assert not ltx["needs_show_experimental"]
    assert engines["ltx25_distilled_i2v_audio_v1"]["needs_show_experimental"]
    assert engines[RECOMMENDED_ID]["attest"] is None
    assert engines[RECOMMENDED_ID]["length"]["fps"] == 16
    assert engines[RECOMMENDED_ID]["length"]["presets_frames"][-1] == 241
    assert "prompt" in engines[RECOMMENDED_ID]["supports"]
    assert [preset["id"] for preset in engines[RECOMMENDED_ID]["motion_presets"]] == [
        "subtle",
        "gesture",
        "walk",
        "dance",
    ]
    # Retired engines and engines that need a driver or an end image are not offered.
    assert not any("hunyuan" in key or "animate2" in key or "flf" in key for key in engines)


def test_the_published_clip_settings_ask_for_no_tick_and_offer_ltx() -> None:
    section = settings_section(ControlContext(), lambda: ())
    validate_def(dict(section.body), "section_body_settings")
    sets = {found["target"]: found for found in section.body["sets"]}

    for target in ("make_video", "rerun_clip", "continue_clip"):
        validate_def(sets[target], "setting_set")
        assert not [item for item in sets[target]["settings"] if item["kind"] == "attest"]
    engine = next(item for item in sets["make_video"]["settings"] if item["key"] == "workflow_id")
    offered = [choice["id"] for choice in engine["choices"]]
    assert RECOMMENDED_ID in offered and LTX_ID in offered


# -- Make Video -------------------------------------------------------------------------------------------------------


def test_make_video_with_settings_is_one_job_with_those_values(env) -> None:
    summary, answer = env.queue(
        "make_video",
        settings={
            "workflow_id": STANDARD_ID,
            "duration_seconds": 3.0,
            "motion": "she waves",
            "seed": 42,
        },
    )

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    assert stage(job)["workflow_id"] == STANDARD_ID
    assert (stage(job)["frame_count"], stage(job)["seed"]) == (49, 42)
    assert stage(job)["prompt"] == "a lighthouse, she waves", "no words: the image's own prompt"
    assert stage(job)["interpolation"]["enabled"] is True, "smoothing is on unless turned off"
    assert summary["job_count"] == 1
    changed = {entry["key"]: entry for entry in summary["changes"]}
    assert changed["duration_seconds"]["to"] == "3.1 s"
    assert changed["workflow_id"]["from"] and changed["workflow_id"]["to"]
    assert "Length" in metadata(job)["phone_settings_changes"][1]
    block = job.provenance.metadata[PHONE_CONTROL_KEY]
    assert block["settings"]["duration_seconds"] == 3.0 and "variants" not in block


def test_an_explicit_smooth_off_wins_over_the_default(env) -> None:
    _summary, answer = env.queue("make_video", settings={"smooth": False})

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    assert "interpolation" not in stage(job)


def test_a_length_outside_the_engine_is_clamped_and_said(env) -> None:
    record, outcome = env.ask("make_video", settings={"duration_seconds": 60})

    assert outcome.outcome == "applied", outcome.receipt
    [change] = outcome.receipt["action_summary"]["changes"]
    assert (change["to"], change["note"]) == ("15.1 s", "clamped")


@pytest.mark.parametrize(
    ("settings", "detail"),
    [
        ({"workflow_id": "wan_animate2_prompt_i2v_v1"}, "setting_invalid"),  # retired
        ({"workflow_id": "wan_animate2_drive_i2v_v1"}, "setting_invalid"),  # needs a driver
        ({"preset": "backflip"}, "setting_invalid"),
        ({"frame_count": 17}, "setting_unknown"),
        ({"motion": "<lora:..\\x:1>"}, "setting_invalid"),
    ],
)
def test_what_the_pc_does_not_offer_is_refused(env, settings, detail) -> None:
    _record, outcome = env.ask("make_video", settings=settings)

    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", detail)
    assert env.submitted == []


def test_a_clip_made_while_the_pc_was_away_is_queued_on_arrival(env) -> None:
    _record, outcome = env.ask("make_video", step="queue", settings={"preset": "subtle"})

    assert outcome.outcome == "applied", outcome.receipt
    ((job,),) = env.submitted
    assert job.provenance.metadata[PHONE_CONTROL_KEY]["deferred"] is True


# -- variants ---------------------------------------------------------------------------------------------------------


def test_variants_are_admitted_once_as_one_group_differing_in_one_thing(env) -> None:
    record, prepared = env.ask(
        "make_video",
        settings={"motion": "she turns"},
        variants={"key": "duration_seconds", "values": [2, 3, 5]},
    )
    assert prepared.outcome == "applied", prepared.receipt
    summary = prepared.receipt["action_summary"]
    assert summary["job_count"] == 3
    assert any(line.startswith("Varies: Length 2.1 s · 3.1 s · 5.1 s") for line in summary["lines"])
    assert env.submitted == []

    first = env.confirm("make_video", record, prepared)
    again = env.confirm("make_video", record, prepared)

    assert (first.outcome, again.outcome) == ("applied", "duplicate")
    (jobs,) = env.submitted  # one admission
    assert [stage(job)["frame_count"] for job in jobs] == [33, 49, 81]
    assert len({stage(job)["seed"] for job in jobs}) == 1, "they differ in the one thing only"
    assert len({stage(job)["prompt"] for job in jobs}) == 1
    batches = [metadata(job)["batch"] for job in jobs]
    assert len({batch["batch_id"] for batch in batches}) == 1
    assert [batch["source_index"] for batch in batches] == [0, 1, 2]
    assert batches[0]["name"] == "Clip variants: Length"
    uuid.UUID(batches[0]["batch_id"])
    assert all(
        resolve_batch_membership(metadata(job)).state is MembershipState.MEMBER for job in jobs
    )
    # What each clip shows is its own value first.
    assert [metadata(job)["phone_settings_changes"][0] for job in jobs] == [
        "Length 2.1 s",
        "Length 3.1 s",
        "Length 5.1 s",
    ]
    assert [job.provenance.metadata[PHONE_CONTROL_KEY]["variants"]["index"] for job in jobs] == [
        1,
        2,
        3,
    ]


def test_variants_of_the_engine_each_use_their_own_legal_length(env) -> None:
    _summary, answer = env.queue(
        "make_video",
        settings={"duration_seconds": 3.0},
        variants={"key": "workflow_id", "values": [RECOMMENDED_ID, "wan22_ti2v_5b_i2v_v1"]},
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    assert [(stage(job)["workflow_id"], stage(job)["fps"]) for job in jobs] == [
        (RECOMMENDED_ID, 16),
        ("wan22_ti2v_5b_i2v_v1", 24),
    ]


@pytest.mark.parametrize(
    ("variants", "detail"),
    [
        ({"key": "licence_attestation", "values": [True, False]}, "setting_unknown"),
        ({"key": "nonsense", "values": [1, 2]}, "setting_unknown"),
        ({"key": "preset", "values": ["subtle", "subtle"]}, "no_change"),
        ({"key": "duration_seconds", "values": [2.0, 2.05]}, "no_change"),
        ({"key": "preset", "values": ["subtle", "backflip"]}, "setting_invalid"),
    ],
)
def test_variants_that_would_not_differ_in_one_thing_are_refused(env, variants, detail) -> None:
    _record, outcome = env.ask("make_video", variants=variants)

    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", detail)
    assert env.submitted == []


# -- the LTX-2.5 confirmation -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "given",
    [
        {},
        {"licence_attestation": True},
        {"licence_attestation": True, "attestation_version": "an-older-sentence"},
        TICK,
    ],
)
def test_an_ltx_clip_needs_no_tick_and_an_older_pages_tick_is_ignored(env, given) -> None:
    summary, answer = env.queue("make_video", settings={"workflow_id": LTX_ID, **given})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert metadata(job)[ATTESTATION_KEY]["basis"] == "standing"
    assert metadata(job)[ATTESTATION_KEY]["text_version"] == LTX25_ATTESTATION_VERSION
    assert stage(job)["video_execution"]["experimental_opt_in"] is True
    assert LTX25_ATTESTATION_TEXT not in summary["lines"]


def test_one_ltx_arm_among_variants_needs_no_tick(env) -> None:
    variants = {"key": "workflow_id", "values": [RECOMMENDED_ID, LTX_ID]}

    _summary, answer = env.queue("make_video", variants=variants)

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    assert ATTESTATION_KEY not in metadata(jobs[0]) and ATTESTATION_KEY in metadata(jobs[1])


# -- Again with changes ------------------------------------------------------------------------------------------------


def _finished_clip(env: Env, settings: dict[str, Any] | None = None) -> tuple[Any, Path]:
    env.queue("make_video", settings={"seed": 5, "motion": "she waves", **(settings or {})})
    ((parent,),) = env.submitted
    env.submitted.clear()
    clip = env.finish(parent)
    env.complete(parent, clip)
    return parent, clip


def test_again_with_changes_is_the_v1_re_run(env, tmp_path) -> None:
    parent, clip = _finished_clip(env)
    summary, answer = env.queue(
        "rerun_clip",
        path=clip,
        settings={"duration_seconds": 3.0, "preset": "gesture", "seed": "keep"},
    )

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    snapshot = intent_snapshot(parent)
    _app, controller, _service = make_app(tmp_path / "desk")
    spec = controller._workflow_registry.get(snapshot.workflow_id, snapshot.workflow_version)
    policy = length_policy(frame_count_policy(spec))
    tweaked, _notes = apply_tweaks(
        snapshot, Tweaks(duration_seconds=3.0, preset="gesture", seed=5), policy
    )
    form = rerun_submission_form(snapshot, tweaked, policy)
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=controller._workflow_registry, output_dir_provider=lambda: str(env.root)
    )
    built = builder.build_job(form, builder.freeze_inputs(snapshot.source_image_path, form))
    assert stage(job) == stage(built.njr)
    assert job.source.parent_job_id == parent.job_id
    assert (stage(job)["seed"], stage(job)["frame_count"]) == (5, 49)
    assert summary["job_count"] == 1


def test_again_with_variants_of_the_motion_preset(env) -> None:
    parent, clip = _finished_clip(env)
    _summary, answer = env.queue(
        "rerun_clip", path=clip, variants={"key": "preset", "values": ["subtle", "dance"]}
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    assert len({stage(job)["seed"] for job in jobs}) == 1
    assert [job.source.parent_job_id for job in jobs] == [parent.job_id] * 2
    assert [metadata(job)["phone_settings_changes"][0] for job in jobs] == [
        "Motion preset Subtle",
        "Motion preset Dance",
    ]


def test_again_on_an_ltx_clip_needs_no_tick(env) -> None:
    parent, clip = _finished_clip(env, {"workflow_id": LTX_ID})

    _summary, answer = env.queue("rerun_clip", path=clip, settings={"seed": "keep"})

    assert answer.outcome == "applied", answer.receipt


def test_an_older_clip_is_still_made_again(env, monkeypatch) -> None:
    """BUG-CONTINUE-CLIP (#551): the job is found by the id its folder is named after, not by recency."""

    _parent, clip = _finished_clip(env)
    monkeypatch.setattr(env.repository, "list_recent_jobs", lambda **_kwargs: [])

    _record, outcome = env.ask("rerun_clip", path=clip)

    assert outcome.outcome == "applied", (outcome.reason, outcome.receipt)


def test_again_needs_a_clip_a_job_recorded(env) -> None:
    stray = env.root / RUN / "stray.mp4"
    stray.write_bytes(b"not recorded")

    _record, outcome = env.ask("rerun_clip", path=stray)

    assert outcome.receipt["detail"] == "clip_not_generated"  # the codes Continue clip uses (#551)
    _record, outcome = env.ask("rerun_clip", path=env.image)
    assert outcome.receipt["detail"] == "operation_unsupported"


# -- grouping on the phone ---------------------------------------------------------------------------------------------


def test_a_published_variant_clip_carries_its_group(env) -> None:
    _summary, answer = env.queue(
        "make_video", variants={"key": "duration_seconds", "values": [2, 3]}
    )
    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    clip = env.finish(jobs[1])
    read = job_batch_reader(env.repository, batch_identity)

    batch = read(clip)

    assert batch is not None
    assert batch["batch_id"] == metadata(jobs[0])["batch"]["batch_id"]
    assert batch["name"] == "Clip variants: Length"
    assert all(value is not None for value in batch["cell"].values())
    validate_def(batch, "item_batch")


def test_an_image_made_into_one_clip_has_no_group(env) -> None:
    env.queue("make_video", settings={"duration_seconds": 3})
    ((job,),) = env.submitted

    assert job_batch_reader(env.repository, batch_identity)(env.finish(job)) is None
    Image.new("RGB", (8, 8)).save(env.root / RUN / "plain.png")
    assert job_batch_reader(env.repository, batch_identity)(env.root / RUN / "plain.png") is None


def test_each_engine_variant_records_the_length_it_really_runs(env) -> None:
    ti2v = "wan22_ti2v_5b_i2v_v1"
    summary, answer = env.queue(
        "make_video",
        settings={"duration_seconds": 2.0},
        variants={"key": "workflow_id", "values": [RECOMMENDED_ID, ti2v]},
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    lengths = [metadata(job)["phone_settings_changes"][1] for job in jobs]
    assert lengths == ["Length 5.1 s → 2.1 s", "Length 2.0 s → 2.0 s"]
    [change] = summary["changes"]
    assert change["to"] == "2.1 s · 2.0 s"


def test_a_variant_with_no_words_is_the_clip_without_them(env) -> None:
    _summary, answer = env.queue(
        "make_video", variants={"key": "motion", "values": ["", "she waves"]}
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    assert [metadata(job)["phone_settings_changes"][0] for job in jobs] == [
        "Motion words as before",
        "Motion words she waves",
    ]


def test_engines_that_sample_at_cfg_one_say_their_negative_box_does_nothing() -> None:
    engines = {entry["id"]: entry for entry in engines_section().body["engines"]}
    assert "no_negative" in engines[RECOMMENDED_ID]["supports"]  # Wan A14B 4-step: cfg 1
    assert "no_negative" in engines[LTX_ID]["supports"]  # LTX 2.5: cfg 1


def test_the_picture_prompt_becomes_plain_scene_words_for_a_clip() -> None:
    from pathlib import Path
    from types import SimpleNamespace

    from src.app.phone_control.clips import _image_prompt

    baseline = {
        "prompt": "masterpiece, (a woman:1.2) in a red dress, <lora:detail_xl:0.8>, smiling",
        "config": {"global_positive_prompt": "masterpiece"},
    }
    host = SimpleNamespace(image_baseline=lambda path: baseline)
    context = SimpleNamespace(host=host)
    assert _image_prompt(context, Path("a.png")) == "a woman in a red dress, smiling"


def test_the_engines_are_listed_by_name_inside_their_groups_and_the_first_stays() -> None:
    def engine(label: str, *, recommended=False, approved=True, hidden=False) -> Any:
        entry = {
            "label": label,
            "recommended": recommended,
            "approved": approved,
            "needs_show_experimental": hidden,
        }
        return SimpleNamespace(label=label, entry=entry)

    def shown(*engines: Any) -> list[str]:
        return [item.label for item in shown_engines(engines)]

    tried = engine("Aa", approved=False, hidden=True)
    assert shown(engine("Wan", recommended=True), engine("wan v10"), engine("Wan v2"), tried) == [
        "Wan",
        "Wan v2",
        "wan v10",
        "Aa",
    ]
    # None recommended: the first is what a form starts on.
    assert shown(engine("Zeta"), engine("beta"), engine("Alpha")) == ["Zeta", "Alpha", "beta"]
