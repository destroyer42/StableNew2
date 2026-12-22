"""PHONE-BATCH PB-2 on the PC: the ``clip_batch`` control (Make clips).

The composed path, as in ``test_phone_control_clips``: the real handler registry, the real clip builders and catalog,
``admit_phone_records`` into a real ``JobService`` and repository, with a runner that must never be called. No Comfy,
GPU, FFmpeg or network; the pictures are plain colour fields.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clip_estimate, clips, registry
from src.app.phone_control.clip_batch import ClipBatchHandler
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections_engines import engines_section
from src.app.review_gateway_protocol import ControlRecord, ProtocolError, parse_record
from src.app.review_gateway_publish import job_batch_reader
from src.controller.app_controller_services.pack_model_batch_service import batch_identity
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.identity import ModelIdentityResolver
from src.pipeline.phone_settings_provenance import PHONE_CONTROL_KEY
from src.pipeline.policy_warnings import accepted_warning_keys
from src.queue.batch_membership import MembershipState, resolve_batch_membership
from src.queue.job_model import JobStatus
from src.video.licence_attestation import LTX25_ATTESTATION_VERSION
from tests.app.test_phone_control_clips import (
    LTX_ID,
    RUN,
    TICK,
    Env,
    metadata,
    stage,
)
from tests.helpers.make_video_313 import RECOMMENDED_ID, make_image
from tests.helpers.review_gateway_fakes import SchemaViolation, validate_def

STAMP = "2026-12-04T10:00:00Z"
CLIP_PROMPT = "a lighthouse"


class BatchEnv(Env):
    """The clip rig with pictures published to the PC's ledger, and a control to name them."""

    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        self.prompts: dict[str, str] = {}
        self.app.extract_reprocess_baseline = lambda path: {
            "prompt": self.prompts.get(Path(path).name, CLIP_PROMPT)
        }
        self.items: list[dict[str, str]] = []

    def picture(
        self, name: str, *, size: tuple[int, int] = (832, 1216), publish: bool = True
    ) -> dict[str, str]:
        path = Path(
            make_image(self.root / RUN / name, size=size, color=(len(self.items) * 7, 90, 30))
        )
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        library_id = f"{len(self.items) + 1:032x}"
        if publish:
            self.ledger.mark_published(
                library_id, "1", f"{RUN}/{name}", digest, "image", "published", STAMP
            )
        item = {"library_id": library_id, "sha256": digest}
        self.items.append(item)
        return item

    def pictures(self, count: int, **kwargs: Any) -> list[dict[str, str]]:
        start = len(self.items)
        return [self.picture(f"p{start + number}.png", **kwargs) for number in range(count)]

    def request(self, items: list[dict[str, str]], **params: Any) -> ControlRecord:
        raw = {
            "record_id": str(uuid.uuid4()),
            "idempotency_key": uuid.uuid4().hex,
            "device_id": "phone-device-01",
            "created_at": STAMP,
            "kind": "control_request",
            "control_request": {
                "control": "clip_batch",
                "target": {"items": items},
                "params": {"step": "prepare", **params},
            },
        }
        validate_def(raw, "outbox_record")
        record = parse_record(raw)
        assert isinstance(record, ControlRecord)
        return record

    def prepare(self, items: list[dict[str, str]], **params: Any):
        record = self.request(items, **params)
        return record, self.actions.handle_control(record, None)

    def confirm_batch(self, items: list[dict[str, str]], record: ControlRecord, outcome: Any):
        revision = outcome.receipt["action_summary"]["revision"]
        confirm = self.request(
            items, step="confirm", prepared_record=record.record_id, summary_revision=revision
        )
        return self.actions.handle_control(confirm, None)

    def make(self, items: list[dict[str, str]], **params: Any):
        """Prepare, then confirm: ``(the summary, the confirm's outcome)``."""

        record, prepared = self.prepare(items, **params)
        assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
        return prepared.receipt["action_summary"], self.confirm_batch(items, record, prepared)

    def queued(self) -> list[Any]:
        return [job for batch in self.submitted for job in batch]


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


@pytest.fixture
def env(tmp_path):
    environment = BatchEnv(tmp_path)
    yield environment
    environment.close()


def result_of(receipt: dict[str, Any]) -> dict[str, Any]:
    return receipt["result"]["clip_batch"]


# -- the jobs ---------------------------------------------------------------------------------------------------------


def _essence(njr: Any) -> dict[str, Any]:
    """A job without its identity: the ids, the batch, who asked and when."""

    found = json.loads(json.dumps(njr.to_dict(), default=str))
    found.pop("job_id", None)
    found["output_plan"] = {}
    found["workload"]["metadata"].pop("batch", None)  # a group of one still says it is a group
    metadata_ = found["provenance"]["metadata"]
    for key in ("batch", "phone_submission", PHONE_CONTROL_KEY, "phone_settings_changes"):
        metadata_.pop(key, None)
    return found


def test_a_batch_of_one_is_the_job_make_a_clip_makes(env) -> None:
    item = {"library_id": "a" * 32, "sha256": env.digest}
    env.ledger.mark_published(
        item["library_id"], "1", f"{RUN}/portrait.png", env.digest, "image", "published", STAMP
    )
    settings = {"duration_seconds": 3, "preset": "gesture", "seed": 7}
    _summary, single = env.queue("make_video", settings=settings)
    assert single.outcome == "applied", single.receipt
    ((alone,),) = env.submitted

    _summary, batch = env.make([item], settings=settings, settings_version=1)

    assert batch.outcome == "applied", batch.receipt
    (_one, (many,)) = env.submitted
    assert _essence(many) == _essence(alone)
    assert many.job_id != alone.job_id


def test_n_pictures_are_n_jobs_in_one_admission_and_one_group(env) -> None:
    items = env.pictures(3)

    summary, answer = env.make(items, settings={"duration_seconds": 3, "preset": "gesture"})

    assert answer.outcome == "applied", answer.receipt
    assert len(env.submitted) == 1, "one admission"
    jobs = env.queued()
    assert len(jobs) == 3 and len(answer.receipt["job_ids"]) == 3
    assert summary["title"] == "Make 3 clips" and summary["job_count"] == 3
    assert summary["queue_position"] == "last"
    assert result_of(answer.receipt)["queued_count"] == 3
    batches = [metadata(job)["batch"] for job in jobs]
    assert len({batch["batch_id"] for batch in batches}) == 1
    uuid.UUID(batches[0]["batch_id"])
    # PB-5: the receipt names the batch, so the phone can cancel its waiting jobs.
    assert result_of(answer.receipt)["batch_id"] == batches[0]["batch_id"]
    assert [batch["source_index"] for batch in batches] == [0, 1, 2]
    assert {batch["source_count"] for batch in batches} == {3}
    assert {batch["batch_kind"] for batch in batches} == {"video_workflow"}
    name = batches[0]["name"]
    assert name.startswith("Clips: ") and name.endswith(" · 3 pictures")
    assert not name.startswith("Clip variants"), "that opens the variant compare view"
    assert all(
        resolve_batch_membership(metadata(job)).state is MembershipState.MEMBER for job in jobs
    )
    assert {tuple(stage(job)["workflow_id"] for job in [job]) for job in jobs} == {
        (RECOMMENDED_ID,)
    }
    # What each clip records about how it was asked for.
    assert {job.provenance.metadata[PHONE_CONTROL_KEY]["name"] for job in jobs} == {"clip_batch"}


def test_the_inbox_groups_the_clips_by_the_batch_name(env) -> None:
    items = env.pictures(2)
    _summary, answer = env.make(items)
    assert answer.outcome == "applied", answer.receipt
    clip = env.finish(env.queued()[1])

    batch = job_batch_reader(env.repository, batch_identity)(clip)

    assert batch is not None
    assert batch["batch_id"] == metadata(env.queued()[0])["batch"]["batch_id"]
    assert batch["name"].startswith("Clips: ") and batch["name"].endswith(" · 2 pictures")
    validate_def(batch, "item_batch")


def test_each_picture_gets_its_own_seed_and_a_typed_seed_applies_to_all(env) -> None:
    items = env.pictures(3)

    env.make(items)
    drawn = [
        stage(job)["seed"] if "seed" in stage(job) else metadata(job)["video_workflow"].get("seed")
        for job in env.queued()
    ]
    assert len({str(seed) for seed in drawn}) == 3, drawn

    env.make(items, settings={"seed": 4242})
    typed = [metadata(job)["video_workflow"].get("seed") for job in env.submitted[-1]]
    assert typed == [4242, 4242, 4242]


def test_an_empty_prompt_uses_each_pictures_own_and_a_typed_one_is_for_all(env) -> None:
    first, second = env.picture("one.png"), env.picture("two.png")
    env.prompts = {"one.png": "a red door", "two.png": "a blue boat"}

    summary, _answer = env.make([first, second], settings={"smooth": False})
    own = [stage(job)["prompt"] for job in env.queued()]
    assert [("red door" in text, "blue boat" in text) for text in own] == [
        (True, False),
        (False, True),
    ]
    assert "Each picture's own prompt" in " ".join(summary["lines"])

    summary, _answer = env.make([first, second], settings={"prompt": "the same words"})
    typed = [stage(job)["prompt"] for job in env.submitted[-1]]
    assert all(text.startswith("the same words") for text in typed)
    assert "The same prompt for all 2 pictures" in " ".join(summary["lines"])


# -- per item and whole request --------------------------------------------------------------------------------------


def test_an_item_that_cannot_be_made_is_skipped_and_the_others_queue(env) -> None:
    good = env.picture("good.png")
    bare = env.picture("bare.png")
    env.prompts["bare.png"] = ""
    gone = env.picture("gone.png", publish=False)
    changed = env.picture("changed.png")
    (env.root / RUN / "changed.png").write_bytes(b"not what was published")
    video = env.picture("clip.png")
    env.ledger.mark_published(
        video["library_id"], "1", f"{RUN}/clip.png", video["sha256"], "video", "published", STAMP
    )
    (env.root / RUN / "clip.mp4").write_bytes(b"clip")
    mp4 = hashlib.sha256(b"clip").hexdigest()
    env.ledger.mark_published(
        video["library_id"], "1", f"{RUN}/clip.mp4", mp4, "video", "published", STAMP
    )
    video["sha256"] = mp4
    items = [good, bare, gone, changed, video]

    summary, answer = env.make(items)

    assert answer.outcome == "applied", answer.receipt
    assert len(env.queued()) == 1 and summary["job_count"] == 1
    found = result_of(answer.receipt)
    assert (found["item_count"], found["queued_count"]) == (5, 1)
    skipped = {entry["library_id"]: entry["detail"] for entry in found["skipped"]}
    assert skipped == {
        bare["library_id"]: "prompt_required",
        gone["library_id"]: "choice_unavailable",
        changed["library_id"]: "source_changed",
        video["library_id"]: "not_an_image",
    }
    assert any(line.startswith("Skipped: 4") or "Skipped:" in line for line in summary["lines"])
    [batch] = {json.dumps(metadata(job)["batch"], sort_keys=True) for job in env.queued()}
    assert json.loads(batch)["source_index"] == 0 and json.loads(batch)["source_count"] == 5


def test_a_picture_in_the_batch_twice_under_two_library_ids_is_one_clip(env) -> None:
    [first] = env.pictures(1)
    again = {**first, "library_id": "f" * 32}
    env.ledger.mark_published(
        again["library_id"], "1", f"{RUN}/p0.png", first["sha256"], "image", "published", STAMP
    )

    _summary, answer = env.make([first, again])

    assert len(env.queued()) == 1
    assert [entry["detail"] for entry in result_of(answer.receipt)["skipped"]] == ["no_change"]


def test_every_item_skipped_queues_nothing_and_says_which(env) -> None:
    items = [env.picture("a.png", publish=False), env.picture("b.png", publish=False)]

    record, answer = env.prepare(items)

    assert answer.outcome == "refused", answer.receipt
    assert answer.receipt["detail"] == "choice_unavailable"
    found = result_of(answer.receipt)
    assert (found["item_count"], found["queued_count"]) == (2, 0)
    assert [entry["library_id"] for entry in found["skipped"]] == [
        item["library_id"] for item in items
    ]
    assert env.submitted == []


@pytest.mark.parametrize(
    "settings, detail",
    [
        ({"workflow_id": "no_such_engine"}, "setting_invalid"),
        ({"colour": "red"}, "setting_unknown"),
        ({"duration_seconds": "long"}, "setting_invalid"),
    ],
)
def test_a_setting_wrong_for_the_whole_request_refuses_it_all(env, settings, detail) -> None:
    items = env.pictures(2)

    _record, answer = env.prepare(items, settings=settings, settings_version=1)

    assert answer.outcome == "refused", answer.receipt
    assert answer.receipt["detail"] == detail
    assert env.submitted == []


def test_variants_are_refused_by_the_codec(env) -> None:
    items = env.pictures(2)

    with pytest.raises(SchemaViolation):
        env.request(items, variants={"key": "seed", "values": [1, 2]})


def test_fifty_one_pictures_are_refused_by_the_codec(env) -> None:
    items = env.pictures(2)
    many = [{"library_id": f"{n:032x}", "sha256": items[0]["sha256"]} for n in range(51)]

    with pytest.raises(ProtocolError):
        parse_record(
            {
                "record_id": str(uuid.uuid4()),
                "idempotency_key": "k" * 8,
                "device_id": "phone-device-01",
                "created_at": STAMP,
                "kind": "control_request",
                "control_request": {
                    "control": "clip_batch",
                    "target": {"items": many},
                    "params": {"step": "prepare"},
                },
            }
        )


# -- confirm and the queue step ---------------------------------------------------------------------------------------


def test_a_confirm_after_a_file_changed_answers_summary_changed(env) -> None:
    items = env.pictures(2)
    record, prepared = env.prepare(items)
    assert prepared.outcome == "applied"
    assert result_of(prepared.receipt)["skipped"] == []
    (env.root / RUN / "p1.png").write_bytes(b"changed since the summary")

    answer = env.confirm_batch(items, record, prepared)

    assert answer.outcome == "refused" and answer.reason == "summary_changed", answer.receipt
    assert env.submitted == [], "nothing was queued"
    shown = answer.receipt["action_summary"]
    assert shown["job_count"] == 1
    assert any("Skipped: 1" in line for line in shown["lines"])
    assert [entry["detail"] for entry in result_of(answer.receipt)["skipped"]] == ["source_changed"]


def test_a_resent_confirm_admits_once(env) -> None:
    items = env.pictures(2)
    record, prepared = env.prepare(items)
    first = env.confirm_batch(items, record, prepared)
    second = env.confirm_batch(items, record, prepared)

    assert first.outcome == "applied"
    assert second.outcome == "duplicate"
    assert len(env.submitted) == 1 and len(env.queued()) == 2


def test_a_queue_step_made_while_the_pc_was_away_admits_on_arrival(env) -> None:
    items = env.pictures(2)
    record = env.request(items, step="queue", settings={"duration_seconds": 3}, settings_version=1)

    answer = env.actions.handle_control(record, None)
    again = env.actions.handle_control(record, None)

    assert answer.outcome == "applied", answer.receipt
    assert len(answer.receipt["job_ids"]) == 2
    assert all(job.provenance.metadata[PHONE_CONTROL_KEY]["deferred"] for job in env.queued())
    assert len(env.submitted) == 1, "the record id is the receipt id: never admitted twice"
    assert again.receipt["job_ids"] == answer.receipt["job_ids"]


def test_the_phone_control_provenance_names_the_batch_not_the_pictures(env) -> None:
    items = env.pictures(2)
    env.make(items, settings={"smooth": False}, settings_version=1)

    blocks = [job.provenance.metadata[PHONE_CONTROL_KEY] for job in env.queued()]
    assert {block["kind"] for block in blocks} == {"control_request"}
    assert {block["name"] for block in blocks} == {"clip_batch"}
    assert all(block["settings"] == {"smooth": False} for block in blocks)


# -- a recipe (BATCH-RECIPES) -----------------------------------------------------------------------------------------


def _clip_recipe(env: BatchEnv, tmp_path: Path) -> tuple[Any, Any]:
    """``(the recipe store, a saved Make a clip recipe)``, on the app as the PC has them."""

    service = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )
    env.app.generation_profiles = SimpleNamespace(service=service)
    saved = service.video_recipes.save("Walk", "make_video", {"prompt": "she walks", "seed": 7})
    return service.video_recipes, saved


@pytest.mark.parametrize("step", ["confirm", "queue"])
def test_a_recipe_is_named_in_the_answer_and_recorded_on_every_job(env, tmp_path, step) -> None:
    _store, saved = _clip_recipe(env, tmp_path)
    named = {"id": saved.recipe_id, "revision": saved.revision}
    sent = {"settings": {"prompt": "she walks", "seed": 7}, "settings_version": 1, "recipe": named}
    items = env.pictures(3)

    if step == "confirm":
        summary, answer = env.make(items, **sent)
    else:
        _record, answer = env.prepare(items, step="queue", **sent)
        summary = answer.receipt["action_summary"]

    assert answer.outcome == "applied", answer.receipt
    assert "From recipe “Walk”." in summary["lines"]
    blocks = [job.provenance.metadata[PHONE_CONTROL_KEY] for job in env.queued()]
    assert [block["recipe"] for block in blocks] == [named] * 3


@pytest.mark.parametrize(
    ("then", "line"),
    [
        ("changed", "From recipe “Walk”, as applied (it has been changed since)."),
        ("deleted", "The recipe used is no longer on the PC; the values sent are used."),
    ],
)
def test_a_stale_or_unknown_recipe_is_said_and_never_refused(env, tmp_path, then, line) -> None:
    store, saved = _clip_recipe(env, tmp_path)
    if then == "changed":
        store.save("Walk", "make_video", {"prompt": "she runs"}, recipe_id=saved.recipe_id)
    else:
        store.delete(saved.recipe_id)
    named = {"id": saved.recipe_id, "revision": saved.revision}

    summary, answer = env.make(
        env.pictures(2), settings={"prompt": "she walks"}, settings_version=1, recipe=named
    )

    assert answer.outcome == "applied", answer.receipt
    assert line in summary["lines"]
    assert [job.provenance.metadata[PHONE_CONTROL_KEY]["recipe"] for job in env.queued()] == [
        named
    ] * 2


# -- warnings --------------------------------------------------------------------------------------------------------


def test_an_experimental_engine_is_the_jobs_own_opt_in_and_every_accepted_warning_is_shown(
    env,
) -> None:
    items = env.pictures(2)

    summary, answer = env.make(items, settings={"workflow_id": LTX_ID, **TICK}, settings_version=1)

    assert answer.outcome == "applied", answer.receipt
    jobs = env.queued()
    assert all(stage(job)["video_execution"]["experimental_opt_in"] is True for job in jobs)
    shown = {warning["code"] for warning in summary["warnings"]}
    accepted = {
        code for job in jobs for code, _subject in accepted_warning_keys(job.extra_metadata)
    }
    assert accepted and accepted <= shown, (accepted, shown)


def test_every_ltx_job_carries_the_standing_acceptance_without_a_tick(env) -> None:
    from src.video.licence_attestation import ATTESTATION_KEY

    items = env.pictures(2)

    _summary, answer = env.make(items, settings={"workflow_id": LTX_ID}, settings_version=1)

    assert answer.outcome == "applied", answer.receipt
    for job in env.queued():
        record = job.extra_metadata[ATTESTATION_KEY]
        assert record["basis"] == "standing"
        assert record["text_version"] == LTX25_ATTESTATION_VERSION


def test_pictures_that_would_be_cropped_are_one_warning_that_says_how_many(env) -> None:
    items = [env.picture(f"wide{n}.png", size=(2400, 700)) for n in range(4)]

    summary, answer = env.make(items)

    assert answer.outcome == "applied", answer.receipt
    crops = [w for w in summary["warnings"] if w["code"] == "video_source_cropped"]
    assert len(crops) <= 1
    own = [
        key
        for job in env.queued()
        for key in accepted_warning_keys(job.extra_metadata)
        if key[0] == "video_source_cropped"
    ]
    if own:  # the engine cuts these pictures: one warning says so for all of them
        assert len(crops) == 1 and crops[0]["title"].startswith(
            f"{len(own)} pictures will be cropped"
        )


def test_a_summary_never_has_more_than_eight_warnings(env) -> None:
    items = [env.picture(f"w{n}.png", size=(2400 + n, 700)) for n in range(12)]

    summary, answer = env.make(items)

    assert answer.outcome == "applied", answer.receipt
    assert len(summary["warnings"]) <= 8


# -- the time estimate ------------------------------------------------------------------------------------------------


def _complete(env: BatchEnv, job: Any, seconds: float) -> None:
    start = datetime.now(UTC) - timedelta(minutes=10)
    for status, when in (
        (JobStatus.RUNNING, start),
        (JobStatus.COMPLETED, start + timedelta(seconds=seconds)),
    ):
        env.repository.record_status_change(job.job_id, status, when, result=None)


def test_the_estimate_is_absent_with_too_few_samples_and_a_median_with_enough(env) -> None:
    items = env.pictures(2)
    settings = {"duration_seconds": 3}

    summary, answer = env.make(items, settings=settings)
    assert "estimate_s" not in result_of(answer.receipt)

    finished = env.queued()
    # Two samples are too few; a third makes the median.
    more = env.pictures(1)
    env.make(more, settings=settings)
    finished = env.queued()
    for job, seconds in zip(finished, (100, 300, 200), strict=True):
        _complete(env, job, seconds)

    record, prepared = env.prepare(items, settings=settings)

    found = result_of(prepared.receipt)
    assert found["estimate_s"] == 400, "the median of 100, 300 and 200 s, for two clips"
    assert (
        prepared.receipt["action_summary"]["revision"]
        == env.prepare(items, settings=settings)[1].receipt["action_summary"]["revision"]
    )
    assert not any(
        "estimate" in line.lower() or "GPU" in line
        for line in prepared.receipt["action_summary"]["lines"]
    )


def test_the_estimate_reads_only_the_same_workflow_and_length(env) -> None:
    [item] = env.pictures(1)
    for _ in range(3):
        env.make([item], settings={"duration_seconds": 3})
    for job in env.queued():
        _complete(env, job, 50)

    other_length = env.prepare([item], settings={"duration_seconds": 5})[1]
    same = env.prepare([item], settings={"duration_seconds": 3})[1]

    assert "estimate_s" not in result_of(other_length.receipt)
    assert result_of(same.receipt)["estimate_s"] == 50


def test_clip_facts_reads_a_stored_phone_clip(env) -> None:
    [item] = env.pictures(1)
    env.make([item], settings={"duration_seconds": 3})
    [job] = env.queued()
    _complete(env, job, 10)

    [entry] = env.repository.list_recent_jobs(statuses={JobStatus.COMPLETED}, limit=5)

    workflow, frames = clip_estimate.clip_facts(entry.snapshot)
    assert workflow == RECOMMENDED_ID and frames == 49


def test_the_queue_length_is_in_the_result(env) -> None:
    env.make(env.pictures(2))
    more = env.pictures(1)

    _record, prepared = env.prepare(more)

    assert result_of(prepared.receipt)["queued_ahead"] == 2


# -- what the phone is offered ----------------------------------------------------------------------------------------


def test_the_engines_section_says_this_pc_makes_clips_of_many_pictures_only_when_asked() -> None:
    plain = engines_section(helpers=True)
    batch = engines_section(helpers=True, batch=True)

    assert "batch" not in plain.body
    assert batch.body["batch"] == {"max_items": 50}
    validate_def(dict(plain.body), "section_body_engines")
    validate_def(dict(batch.body), "section_body_engines")


def test_the_real_registry_handles_clip_batch() -> None:
    assert isinstance(registry.CONTROLS["clip_batch"], ClipBatchHandler)


def test_the_summary_and_result_fit_the_contract(env) -> None:
    items = env.pictures(2)
    record, prepared = env.prepare(items)

    validate_def(prepared.receipt["action_summary"], "action_summary")
    validate_def(result_of(prepared.receipt), "control_result_clip_batch")
    assert ControlContext  # the handler takes the same context as every control


# -- PHONE-BATCH-MOTION: a motion line for each picture ---------------------------------------------------------------

SHARED = "the camera drifts closer"
OWN = "the kite dips and climbs again"


def line(item: dict[str, str], motion: str) -> dict[str, str]:
    return {**item, "motion": motion}


def _phrases(env) -> list[str]:
    """The motion phrase each queued job was made with, from its own motion-intent record."""

    def found(value: Any) -> list[str]:
        if isinstance(value, dict):
            record = "motion_phrase" in value and "basis" in value
            here = [value["motion_phrase"]] if record else []
            return here + [one for item in value.values() for one in found(item)]
        if isinstance(value, list):
            return [one for item in value for one in found(item)]
        return []

    seen = [set(found(json.loads(json.dumps(job.to_dict(), default=str)))) for job in env.queued()]
    assert all(len(phrases) == 1 for phrases in seen), seen
    return [phrases.pop() for phrases in seen]


def _motion_lines(summary: dict[str, Any]) -> list[str]:
    return [one for one in summary["lines"] if one.startswith("Motion words")]


def _unchecked(env, items: list[dict[str, str]], item_motion: Any) -> ControlRecord:
    """A request the schema would not let through the gateway, as the PC's own reader sees it."""

    record = parse_record(
        {
            "record_id": str(uuid.uuid4()),
            "idempotency_key": uuid.uuid4().hex,
            "device_id": "phone-device-01",
            "created_at": STAMP,
            "kind": "control_request",
            "control_request": {
                "control": "clip_batch",
                "target": {"items": items},
                "params": {"step": "prepare", "item_motion": item_motion},
            },
        }
    )
    assert isinstance(record, ControlRecord)
    return record


def test_a_picture_with_its_own_line_uses_it_and_the_others_use_the_shared_words(env) -> None:
    items = env.pictures(3)
    settings = {"duration_seconds": 3, "motion": SHARED}

    summary, answer = env.make(items, settings=settings, item_motion=[line(items[1], OWN)])

    assert answer.outcome == "applied", answer.receipt
    assert _phrases(env) == [SHARED, OWN, SHARED]
    recorded = [metadata(job)["phone_settings_changes"] for job in env.queued()]
    assert [f"Motion words: + {OWN}" in lines for lines in recorded] == [False, True, False]
    asked = [metadata(job)[PHONE_CONTROL_KEY]["settings"] for job in env.queued()]
    assert [one["motion"] for one in asked] == [
        SHARED
    ] * 3  # one picture's words are not the request's
    assert _motion_lines(summary) == [
        f"Motion words: 1 of 3 pictures has its own; the others use “{SHARED}”."
    ]


@pytest.mark.parametrize(
    ("settings", "own", "said"),
    [
        ({}, 2, "Motion words: 2 of 3 pictures have their own; the others have none."),
        (
            {"preset": "gesture"},
            2,
            "Motion words: 2 of 3 pictures have their own; the others use the preset's.",
        ),
        ({}, 3, "Motion words: each picture has its own."),
    ],
)
def test_the_summary_says_what_the_other_pictures_use(env, settings, own, said) -> None:
    items = env.pictures(3)
    lines = [line(item, f"{OWN}, take {n}") for n, item in enumerate(items[:own])]

    _record, prepared = env.prepare(items, settings=settings, item_motion=lines)

    assert _motion_lines(prepared.receipt["action_summary"]) == [said]


def test_a_line_makes_the_job_make_a_clip_makes_with_those_words(env) -> None:
    item = {"library_id": "a" * 32, "sha256": env.digest}
    env.ledger.mark_published(
        item["library_id"], "1", f"{RUN}/portrait.png", env.digest, "image", "published", STAMP
    )
    _summary, single = env.queue(
        "make_video", settings={"duration_seconds": 3, "seed": 7, "motion": OWN}
    )
    assert single.outcome == "applied", single.receipt
    ((alone,),) = env.submitted

    _summary, batch = env.make(
        [item],
        settings={"duration_seconds": 3, "seed": 7, "motion": SHARED},
        item_motion=[line(item, OWN)],
    )

    assert batch.outcome == "applied", batch.receipt
    (_one, (many,)) = env.submitted
    assert _essence(many) == _essence(alone)


def test_an_empty_line_is_the_shared_words(env) -> None:
    items = env.pictures(2)
    record = _unchecked(env, items, [line(items[0], "  ")])

    answer = env.actions.handle_control(record, None)

    assert answer.outcome == "applied", answer.receipt
    assert _motion_lines(answer.receipt["action_summary"]) == []


def test_changed_lines_are_a_changed_summary(env) -> None:
    items = env.pictures(2)

    revisions = [
        env.prepare(items, item_motion=[line(items[0], words)])[1].receipt["action_summary"][
            "revision"
        ]
        for words in (OWN, f"{OWN} twice")
    ]

    assert revisions[0] != revisions[1]


def test_queue_when_the_pc_is_back_carries_the_lines(env) -> None:
    items = env.pictures(2)

    _record, queued = env.prepare(items, step="queue", item_motion=[line(items[0], OWN)])

    assert queued.outcome == "applied", queued.receipt
    assert _phrases(env) == [OWN, ""]


@pytest.mark.parametrize(
    "bad",
    [
        lambda items: [line({**items[0], "library_id": "f" * 32}, OWN)],
        lambda items: [line(items[0], OWN), line(items[0], "again")],
        lambda items: [line(items[0], "a" * 301)],
        lambda items: [line(items[0], "walks <lora:../other:1>")],
        lambda items: [{**line(items[0], OWN), "seed": 4}],
        lambda items: [{"library_id": items[0]["library_id"], "motion": OWN}],
        lambda items: {"library_id": items[0]["library_id"]},
        lambda items: [line(items[0], 7)],
    ],
    ids=["unknown", "twice", "too_long", "file_tag", "member", "no_sha", "not_a_list", "not_text"],
)
def test_one_bad_line_refuses_the_whole_request(env, bad) -> None:
    items = env.pictures(2)

    answer = env.actions.handle_control(_unchecked(env, items, bad(items)), None)

    assert answer.outcome == "refused", answer.receipt
    assert answer.receipt["detail"] == "setting_invalid"
    assert env.submitted == []


def test_the_contract_takes_fifty_lines_and_refuses_a_long_one(env) -> None:
    pictures = [{"library_id": f"{n:032x}", "sha256": "b" * 64} for n in range(50)]

    record = env.request(pictures, item_motion=[line(one, "a" * 300) for one in pictures])

    assert len(record.request.params["item_motion"]) == 50
    for wrong in ("a" * 301, ""):
        with pytest.raises(SchemaViolation):
            env.request(pictures, item_motion=[line(pictures[0], wrong)])
    with pytest.raises(SchemaViolation):
        env.request(
            pictures,
            step="confirm",
            prepared_record=record.record_id,
            summary_revision="c" * 64,
            item_motion=[],
        )


def test_the_engines_section_offers_a_line_per_picture_only_when_asked() -> None:
    lines = engines_section(helpers=True, batch=True, item_motion=True)

    assert lines.body["batch"] == {"max_items": 50, "item_motion": True}
    validate_def(dict(lines.body), "section_body_engines")


@pytest.mark.parametrize(
    ("features", "batch"),
    [
        ({"clip_helpers"}, None),
        ({"clip_helpers", "clip_batch"}, {"max_items": 50}),
        ({"clip_helpers", "clip_batch", "clip_motion"}, {"max_items": 50, "item_motion": True}),
    ],
    ids=["no_batch", "older_gateway", "this_gateway"],
)
def test_each_gateway_gets_one_engines_section_it_knows(features, batch) -> None:
    [source] = [
        one
        for one in clips.ClipHandler().section_sources(ControlContext())
        if (not one.feature or one.feature in features) and one.without not in features
    ]

    [section] = source.build()

    assert section.body.get("batch") == batch
