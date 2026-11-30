"""Test it on a picture of a later stage (ADetailer, a later rework), and the words of what is refused.

The pictures are proven for real: a completed job in a temp History with the result the runner records, and image files
carrying that job's embedded id and fingerprint. The job is shaped like a pack job: queued with a random seed (-1), a
scheduler left "automatic", a variation seed, and disabled stages listed beside the ones that ran. Hermetic: no backend,
GPU or display.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.app import site_phone_followup
from src.app.phone_control import learning_source
from src.app.phone_control.learning_source import CHANGED, NO_TXT2IMG, UNPROVEN
from src.app.phone_control.plan import ActionRefused
from src.queue.job_model import Job, JobStatus
from src.review.archive import mirror_target
from src.utils.image_metadata import build_contract_kv, write_image_metadata
from src.utils.njr_identity import snapshot_fingerprint
from tests.app.test_phone_control_learning import LearningEnv
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config

_REAL_PROOF = site_phone_followup.verified_history_source
BASE_SEED, PASS_SEED, VARIATION = 3909089672, 3595676498, 2311134662


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = LearningEnv(tmp_path, monkeypatch)
    monkeypatch.setattr(site_phone_followup, "verified_history_source", _REAL_PROOF)
    environment.context.host.gateway_recorded = _recorded
    environment.pair()
    yield environment
    environment.close()


def _recorded(path: Path) -> dict[str, Any]:
    from src.utils.image_metadata import extract_embedded_metadata

    return dict(extract_embedded_metadata(path).payload or {})


def pack_record(job_id: str, *stages: Any, **changes: Any):
    chain = stages or (
        make_stage_config(
            "txt2img",
            model="test.safetensors",
            steps=35,
            cfg_scale=7.5,
            sampler_name="DPM++ 2M",
            scheduler="automatic",
        ),
        make_stage_config("img2img", model="test.safetensors", enabled=False),
        make_stage_config("adetailer", model="test.safetensors"),
        make_stage_config("upscale", model="test.safetensors", enabled=False),
    )
    options: dict[str, Any] = {
        "job_id": job_id,
        "positive_prompt": "a lighthouse at dusk",
        "negative_prompt": "blurry",
        "seed": -1,
        "config": {
            "model": "test.safetensors",
            "width": 768,
            "height": 1024,
            "seed": -1,
            "subseed": VARIATION,
            "subseed_strength": 0.5,
        },
        "backend_options": {"image": {"backend_id": "forge_webui"}},
        "stage_chain": chain,
    }
    return make_pipeline_njr(**{**options, **changes})


def txt2img_variant(*paths: Path, seeds: tuple[int, ...] = (BASE_SEED,), **changes: Any) -> dict:
    sent = {"cfg_scale": 7.5, "steps": 35, "sampler_name": "DPM++ 2M", "scheduler": "Karras"}
    sent.update(width=768, height=1024)
    return {
        "stage": "txt2img",
        "path": str(paths[0]),
        "all_paths": [str(path) for path in paths],
        "all_seeds": list(seeds),
        "all_subseeds": [VARIATION + index for index in range(len(seeds))],
        "actual_seed": seeds[0],
        "actual_subseed": VARIATION,
        "config": {**sent, "seed": -1, "subseed_strength": 0.5},
        "dispatched_settings": sent,
        **changes,
    }


def later_variant(stage: str, path: Path, source: Path) -> dict:
    return {
        "stage": stage,
        "path": str(path),
        "all_paths": [str(path)],
        "input_image": str(source),
        "actual_seed": PASS_SEED,
    }


def made(env, record, pictures: list[Path], variants: list[dict], colour: str = "#224466") -> None:
    """The job completed in History, and its picture files carrying its identity."""

    job = Job(job_id=record.job_id, snapshot={"normalized_job": record.to_dict()})
    env.repository.record_job_submission(job)
    job = env.repository.transition_job(job, JobStatus.RUNNING)
    env.repository.transition_job(
        job,
        JobStatus.COMPLETED,
        result={
            "variants": variants,
            "artifact": {
                "primary_path": str(pictures[-1]),
                "output_paths": [str(path) for path in pictures],
            },
        },
    )
    fingerprint = snapshot_fingerprint(env.repository.get_job(record.job_id).snapshot)
    for number, path in enumerate(pictures):
        stage = next(item["stage"] for item in variants if str(path) in item["all_paths"])
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (32 + number, 32), colour).save(path)
        # As the runner writes it: a txt2img picture's metadata has no seed; a later stage's has its own pass's.
        seeds = {} if stage == "txt2img" else {"final_seed": PASS_SEED}
        payload = {"generation": {}, "stage_manifest": {"stage": stage, "seeds": seeds}}
        assert write_image_metadata(
            path,
            build_contract_kv(
                payload,
                job_id=record.job_id,
                run_id="run",
                stage=stage,
                njr_sha256=fingerprint,
            ),
        )


def publish(env, path: Path) -> dict:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    library_id = hashlib.sha256(str(path).encode()).hexdigest()[:32]
    relative = path.relative_to(env.root).as_posix()
    env.ledger.mark_published(
        library_id, "v1", relative, digest, "image", "published", "2026-11-30T00:00:00Z"
    )
    return {"item": {"library_id": library_id, "sha256": digest}}


def two_stage_job(env, job_id: str = "pack-job") -> tuple[Path, Path]:
    folder = env.root / "Pipeline" / job_id
    base, fixed = folder / "txt2img_a.png", folder / "txt2img+adetailer_a.png"
    variants = [txt2img_variant(base), later_variant("adetailer", fixed, base)]
    made(env, pack_record(job_id), [base, fixed], variants)
    return base, fixed


def ask(env, item: dict, **params: Any) -> tuple[dict, dict]:
    values = {"variable": "cfg_scale", "values": [5, 6.5], "images_per_value": 1, **params}
    record = env.control("learning_experiment", item, **values)
    return record, env.answer(record)


def lines(ack: dict) -> list[str]:
    assert ack["outcome"] == "applied", ack
    return ack["receipt"]["action_summary"]["lines"]


def refusal(ack: dict) -> tuple[str, str]:
    assert ack["outcome"] == "refused", ack
    receipt = ack["receipt"]
    return receipt["detail"], receipt["result"]["learning_experiment"]["why"]


def queued(env, prepared: dict, ack: dict) -> list:
    done = env.confirm(prepared, ack)
    assert done["outcome"] == "applied", done
    [(records, _policy)] = env.submitted
    return list(records)


def test_an_adetailer_picture_tests_the_txt2img_stage_its_job_really_ran(env):
    _base, fixed = two_stage_job(env)

    prepared, ack = ask(env, publish(env, fixed))

    shown = lines(ack)
    assert (
        "You picked the ADetailer result. The test varies the txt2img stage under it; "
        "ADetailer not repeated." in shown
    )
    assert f"seed {BASE_SEED}, variation seed {VARIATION} at 0.5." in shown[1]
    assert "Scheduler Karras" in shown[1]
    records = queued(env, prepared, ack)
    for record in records:
        section = record.config["txt2img"]
        assert (section["seed"], section["subseed"], section["subseed_strength"]) == (
            BASE_SEED,  # the picture's own, never the ADetailer pass's
            VARIATION,
            0.5,
        )
        assert (section["scheduler"], section["steps"]) == ("Karras", 35)
        assert [stage.stage_type for stage in record.stages if stage.enabled] == ["txt2img"]


def test_the_base_picture_of_a_random_seed_job_is_not_refused(env):
    base, _fixed = two_stage_job(env)

    _record, ack = ask(env, publish(env, base))

    shown = lines(ack)
    assert f"seed {BASE_SEED}" in shown[1]
    assert "Only txt2img is repeated; ADetailer not repeated." in shown


def test_a_later_picture_of_a_batch_uses_its_own_seed(env):
    folder = env.root / "Pipeline" / "batch-job"
    first, second = folder / "txt2img_1.png", folder / "txt2img_2.png"
    fixed = folder / "adetailer_2.png"
    variants = [
        txt2img_variant(first, second, seeds=(11, 12)),
        later_variant("adetailer", fixed, second),
    ]
    made(env, pack_record("batch-job"), [first, second, fixed], variants)

    _record, ack = ask(env, publish(env, fixed))

    assert f"seed 12, variation seed {VARIATION + 1}" in lines(ack)[1]


def reworked(env) -> tuple[Path, Path]:
    """A txt2img job, then a later ADetailer-only job made from its picture."""

    folder = env.root / "Pipeline" / "first-job"
    base = folder / "txt2img_a.png"
    stages = (
        make_stage_config(
            "txt2img", model="test.safetensors", steps=35, cfg_scale=7.5, sampler_name="DPM++ 2M"
        ),
    )
    made(env, pack_record("first-job", *stages), [base], [txt2img_variant(base)])
    result = env.root / "Reprocess" / "later-job" / "txt2img+adetailer_a.png"
    later = pack_record(
        "later-job",
        make_stage_config("adetailer", model="test.safetensors"),
        input_image_paths=(str(base),),
        start_stage="adetailer",
    )
    made(env, later, [result], [later_variant("adetailer", result, base)], colour="#664422")
    return base, result


@pytest.mark.parametrize("discarded", [False, True])
def test_a_picture_reworked_later_is_followed_back_to_its_txt2img_job(env, discarded):
    base, result = reworked(env)
    if discarded:  # the owner kept the rework and deleted what it was made from
        archived = mirror_target(base, env.root)
        archived.parent.mkdir(parents=True)
        base.replace(archived)

    prepared, ack = ask(env, publish(env, result))

    assert (
        "This picture was made from an earlier one. The test varies that one's txt2img stage; "
        "ADetailer not repeated." in lines(ack)
    )
    [first, _second] = queued(env, prepared, ack)
    assert first.config["txt2img"]["seed"] == BASE_SEED


def test_the_job_is_looked_up_by_id_however_old_it_is(env, monkeypatch):
    _base, fixed = two_stage_job(env, "old-job")
    for number in range(40):
        record = pack_record(f"newer-{number}")
        env.repository.record_job_submission(
            Job(job_id=record.job_id, snapshot={"normalized_job": record.to_dict()})
        )

    def no_windows(*_args, **_kwargs):
        raise AssertionError("a recent-job window was searched")

    for name in ("list_jobs", "list_recent_jobs", "query_history", "list_job_models"):
        monkeypatch.setattr(env.repository, name, no_windows)

    _record, ack = ask(env, publish(env, fixed))

    assert f"seed {BASE_SEED}" in lines(ack)[1]


def test_a_picture_with_no_txt2img_job_behind_it_says_so(env):
    base, result = reworked(env)
    base.unlink()  # not in the output folder and not in its archive

    _record, ack = ask(env, publish(env, result))

    assert refusal(ack) == ("recipe_not_variable", NO_TXT2IMG)
    assert env.submitted == []


def test_a_picture_the_pc_cannot_prove_or_that_changed_says_why(env):
    stray = env.root / "Pipeline" / "stray.png"
    stray.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), "#000000").save(stray)

    assert refusal(ask(env, publish(env, stray))[1]) == ("provenance_unverified", UNPROVEN)

    _base, fixed = two_stage_job(env)
    with pytest.raises(
        ActionRefused
    ) as changed:  # changed between the apply step's hash and the compile
        learning_source.test_source(env.context, fixed, "0" * 64)
    assert (changed.value.detail, changed.value.result["why"]) == ("source_changed", CHANGED)


def test_a_picture_without_a_recorded_seed_says_so(env):
    path = env.root / "Pipeline" / "no-seed" / "txt2img_a.png"
    variant = txt2img_variant(path, all_seeds=[], actual_seed=None)
    made(env, pack_record("no-seed"), [path], [variant])

    detail, why = refusal(ask(env, publish(env, path))[1])

    assert detail == "recipe_not_variable"
    assert why.startswith("The PC did not record the seed this picture was made with")
