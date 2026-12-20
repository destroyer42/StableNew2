"""LIM-IDEO (limit I1): v2 admits four more sizes, v4 any size the model can take; older versions behave as before.

Offline and CPU only. The executor-path test runs the real parent/child file protocol with the fake child of the
PR-IMG-120 tests, and captures the request the runner would send.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.image_backends.diffusers_ideogram4_profile import (
    IDEOGRAM4_ASPECT_GEOMETRIES,
    IDEOGRAM4_PROFILE_LATEST,
    IDEOGRAM4_PROFILE_V1,
    IDEOGRAM4_PROFILE_V2,
    IDEOGRAM4_PROFILE_V3,
    Ideogram4ProfileError,
    apply_ideogram4_compile_policy,
    ideogram4_profile_for_reference,
    resolve_plan,
    validate_ideogram4_njr,
)
from src.image_backends.diffusers_ideogram4_worker import run_job
from src.image_backends.exact_model_profile import resolve_model_profile
from src.image_backends.model_policy import apply_model_compile_policy, resolve_model_policy
from src.pipeline.job_builder_v2 import JobBuilderV2
from tests.helpers.ideogram4_fakes import fake_loader
from tests.image_backends import test_diffusers_backend_120 as base

V1, V2, V3 = IDEOGRAM4_PROFILE_V1, IDEOGRAM4_PROFILE_V2, IDEOGRAM4_PROFILE_V3
LATEST = IDEOGRAM4_PROFILE_LATEST
NEW_SIZES = [(1216, 832), (832, 1216), (1344, 768), (768, 1344)]
#: What v1 admitted before this change (frozen here so an edit of v1 shows up).
V1_SIZES = ((1024, 1024), (768, 1024), (1024, 768), (768, 768), (512, 512))


def config(profile: Any | None = None, **changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "model": V1.model_name,
        "prompt": "A ceramic teapot on a wooden table.",
        "seed": 42,
        "steps": 20,
        "width": 1024,
        "height": 1024,
        "negative_prompt": "",
        "prompt_optimizer": {"enabled": False},
        **changes,
    }
    if profile is not None:
        data["backend_options"] = {
            "image": {"backend_id": "diffusers", "model_profile": profile.reference()}
        }
    return data


def test_versions_are_published_immutably_and_v1_is_untouched() -> None:
    assert V1.version == 1 and V1.geometries == V1_SIZES
    assert V2.version == 2 and V2.geometries == (*V1_SIZES, *NEW_SIZES)
    assert tuple(IDEOGRAM4_ASPECT_GEOMETRIES) == tuple(NEW_SIZES)
    assert IDEOGRAM4_PROFILE_LATEST.geometries == V2.geometries  # v3 changes only the caption
    # Nothing but the size list differs between the versions.
    for field in ("steps", "presets", "components", "residency", "revision", "modes", "max_images"):
        assert getattr(V1, field, None) == getattr(V2, field, None)
    assert ideogram4_profile_for_reference(V1.reference()) is V1
    assert ideogram4_profile_for_reference(V2.reference()) is V2
    for reference in (
        {"id": V1.profile_id, "version": 99},
        {"id": V1.profile_id, "version": True},
        {"id": "other", "version": 2},
        None,
    ):
        assert ideogram4_profile_for_reference(reference) is None
    # Every new size is a multiple of 16 and not larger than the measured 1024x1024 class.
    for width, height in NEW_SIZES:
        assert width % 16 == 0 and height % 16 == 0 and width * height <= 1024 * 1024
        assert width * height >= 0.75 * 1024 * 1024


@pytest.mark.parametrize(("width", "height"), NEW_SIZES)
def test_a_new_size_compiles_on_the_new_version(width: int, height: int) -> None:
    data = config(width=width, height=height)
    apply_model_compile_policy(data)
    assert data["backend_options"]["image"]["model_profile"] == LATEST.reference()
    assert (data["width"], data["height"]) == (width, height)
    # The stage value is the one dispatched; it follows the flat value.
    assert (data["txt2img"]["width"], data["txt2img"]["height"]) == (width, height)
    # Compiling the compiled result is a no-op.
    again = json.loads(json.dumps(data))
    assert apply_ideogram4_compile_policy(again) == data


@pytest.mark.parametrize(("width", "height"), NEW_SIZES)
def test_the_policy_and_plan_offer_each_new_size(width: int, height: int) -> None:
    policy = resolve_model_policy(V1.model_name)
    assert policy.profile_ref == LATEST.reference()
    assert (width, height) in policy.control("geometry").offered
    assert "1344x768" in policy.note
    plan = resolve_plan(steps=12, width=width, height=height, seed=1, images=1, profile=V2)
    assert (plan.width, plan.height) == (width, height) and plan.profile is V2


@pytest.mark.parametrize(("width", "height"), NEW_SIZES)
def test_the_old_version_still_refuses_each_new_size(width: int, height: int) -> None:
    # A configuration that already names v1 is judged by v1, exactly as before.
    data = config(V1, width=width, height=height)
    with pytest.raises(Ideogram4ProfileError, match="outside the tested sizes of profile v1"):
        apply_model_compile_policy(data)
    with pytest.raises(Ideogram4ProfileError, match="outside the tested sizes"):
        resolve_plan(steps=20, width=width, height=height, seed=1, images=1, profile=V1)
    assert resolve_model_profile({"image": {"model_profile": V1.reference()}}) is V1


@pytest.mark.parametrize(("width", "height"), V1_SIZES)
def test_the_old_sizes_still_compile_on_either_version(width: int, height: int) -> None:
    for profile in (V1, V2, None):
        data = config(profile, width=width, height=height)
        apply_model_compile_policy(data)
        expected = (profile or LATEST).reference()
        assert data["backend_options"]["image"]["model_profile"] == expected
        assert (data["width"], data["height"]) == (width, height)


@pytest.mark.parametrize(
    ("width", "height"),
    [(1536, 1536), (2048, 2048), (1280, 768), (1344, 1024), (1024, 1344), (1360, 768), (832, 832)],
)
def test_a_size_off_the_list_runs_on_v4_and_older_versions_still_refuse_it(
    width: int, height: int
) -> None:
    """LIMITS-IMAGE I1: new work may use it (with a Preview warning above 1344); stored versions keep their lists."""

    for profile in (V1, V2, V3):
        with pytest.raises(Ideogram4ProfileError, match="outside the tested sizes"):
            apply_model_compile_policy(config(profile, width=width, height=height))
        with pytest.raises(Ideogram4ProfileError, match="outside the tested sizes"):
            resolve_plan(steps=20, width=width, height=height, seed=1, images=1, profile=profile)
    data = config(width=width, height=height)
    apply_model_compile_policy(data)
    assert data["backend_options"]["image"]["model_profile"] == LATEST.reference()
    assert (data["txt2img"]["width"], data["txt2img"]["height"]) == (width, height)
    validate_ideogram4_njr(_njr(LATEST, width, height))
    plan = resolve_plan(steps=20, width=width, height=height, seed=1, images=1)
    assert (plan.width, plan.height) == (width, height)


@pytest.mark.parametrize(
    ("width", "height"), [(1000, 1000), (240, 1024), (2064, 1024), (2048, 256)]
)
def test_a_size_the_model_cannot_take_is_still_refused(width: int, height: int) -> None:
    with pytest.raises(Ideogram4ProfileError, match="is not supported"):
        apply_model_compile_policy(config(width=width, height=height))
    with pytest.raises(Ideogram4ProfileError, match="is not supported"):
        resolve_plan(steps=20, width=width, height=height, seed=1, images=1)


def _njr(profile: Any, width: int, height: int) -> SimpleNamespace:
    return SimpleNamespace(
        base_model=V1.model_name,
        positive_prompt="A teapot.",
        negative_prompt="",
        steps=20,
        width=width,
        height=height,
        seed=7,
        images_per_prompt=1,
        config={},
        backend_options={
            "image": {"backend_id": "diffusers", "model_profile": profile.reference()}
        },
        stage_chain=[SimpleNamespace(stage_type="txt2img", enabled=True)],
        input_image_paths=[],
        lora_tags=[],
        positive_embeddings=[],
        negative_embeddings=[],
    )


@pytest.mark.parametrize(("width", "height"), NEW_SIZES)
def test_stored_work_is_judged_by_its_own_version(width: int, height: int) -> None:
    validate_ideogram4_njr(_njr(V2, width, height))
    with pytest.raises(Ideogram4ProfileError, match="outside the tested sizes"):
        validate_ideogram4_njr(_njr(V1, width, height))
    validate_ideogram4_njr(_njr(V1, 1024, 1024))  # replay of a v1 job is unchanged
    with pytest.raises(Ideogram4ProfileError, match="frozen published profile"):
        bad = _njr(V2, width, height)
        bad.backend_options["image"]["model_profile"] = {"id": V2.profile_id, "version": 99}
        validate_ideogram4_njr(bad)


@pytest.mark.parametrize(("width", "height"), NEW_SIZES)
def test_the_canonical_builder_freezes_the_new_version_and_the_size(
    width: int, height: int
) -> None:
    source = config(width=width, height=height)
    record = JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "ideo-sz").build_jobs(
        base_config=source
    )[0]
    assert record.backend_options["image"]["model_profile"] == LATEST.reference()
    assert (record.width, record.height) == (width, height)
    validate_ideogram4_njr(record)


class _CapturingRunner(base.FakeRunner):
    """Records the request document the parent wrote, then runs the real child entry point with fakes."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[dict[str, Any]] = []

    def __call__(self, args: list[str], **kwargs: Any):
        self.requests.append(
            json.loads((Path(args[3]) / "request.json").read_text(encoding="utf-8"))
        )
        return super().__call__(args, **kwargs)


def _request(tmp_path: Path, profile: Any, width: int, height: int):
    options = {"image": {"backend_id": "diffusers", "model_profile": profile.reference()}}
    return base.request(
        tmp_path,
        stage_config={"model": V1.model_name, "steps": 12, "width": width, "height": height},
        width=width,
        height=height,
        image_count=1,
        backend_options=options,
    )


@pytest.mark.parametrize(("width", "height"), NEW_SIZES)
def test_the_runner_sends_the_new_size_and_the_artifact_has_it(
    tmp_path: Path, width: int, height: int
) -> None:
    runner = _CapturingRunner()
    result = base.backend(tmp_path, runner).execute(
        base.Pipeline(), _request(tmp_path, V2, width, height)
    )
    ((sent),) = runner.requests
    assert (sent["width"], sent["height"]) == (width, height)
    assert sent["steps"] == 12 and sent["seeds"] == [100]
    assert sent["repo_id"] == V2.repo_id and sent["revision"] == V2.revision
    assert result.raw_result["model_profile"] == V2.reference()
    (path,) = result.output_paths
    with Image.open(path) as image:
        assert image.size == (width, height)
    manifest = json.loads(
        (Path(path).parent / "manifests" / f"{Path(path).stem}.json").read_text(encoding="utf-8")
    )
    assert manifest["model_profile"] == V2.reference()
    assert (manifest["ideogram4"]["width"], manifest["ideogram4"]["height"]) == (width, height)


def test_a_job_frozen_to_v1_is_refused_at_the_new_size_before_anything_is_launched(
    tmp_path: Path,
) -> None:
    transition, runner = base.FakeTransition(), _CapturingRunner()
    with pytest.raises(Ideogram4ProfileError, match="outside the tested sizes"):
        base.backend(tmp_path, runner, transition=transition).execute(
            base.Pipeline(), _request(tmp_path, V1, 1344, 768)
        )
    assert transition.targets == [] and runner.calls == [] and runner.requests == []


def test_a_v1_job_still_records_v1_in_its_artifacts(tmp_path: Path) -> None:
    runner = _CapturingRunner()
    result = base.backend(tmp_path, runner).execute(
        base.Pipeline(), _request(tmp_path, V1, 1024, 1024)
    )
    assert result.raw_result["model_profile"] == V1.reference()
    assert runner.requests[0]["width"] == 1024


def test_the_child_refuses_a_size_no_version_publishes(tmp_path: Path) -> None:
    runner = _CapturingRunner()
    runner.run_child = False
    with pytest.raises(
        base.Ideogram4ExecutionError
    ):  # the fake child never ran: only the request is wanted
        base.backend(tmp_path, runner).execute(base.Pipeline(), _request(tmp_path, V2, 1344, 768))
    job_dir = tmp_path / "child"
    job_dir.mkdir()
    document = dict(runner.requests[0], width=2064, height=2064)
    (job_dir / "request.json").write_text(json.dumps(document), encoding="utf-8")
    assert run_job(job_dir, loader=fake_loader(), missing_runtime=lambda _packages: []) != 0
    result = json.loads((job_dir / "result.json").read_text(encoding="utf-8"))
    assert result["ok"] is False and "is not supported" in result["message"]
