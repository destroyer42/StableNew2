"""IMG-BAKEOFF-H: the plan and its digest, the translations, the gate, the resumable state, the blind sittings and the metrics stub.

Hermetic and GPU-free. The prompt set is a tiny neutral fixture written here (the real one is private and never read), the machine
(admitted sizes, profile references, file hashes) is a fake ``Environment``, the freezer and the executor are fakes, and the port
probe is mocked. Nothing starts or contacts Forge, ComfyUI or the app.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from src.image_backends.ideogram4_caption import verify_caption, verify_caption_text
from tools.qualification.img_bakeoff import __main__ as cli
from tools.qualification.img_bakeoff import analyze, blind
from tools.qualification.img_bakeoff import plan as plan_mod
from tools.qualification.img_bakeoff import run as run_mod
from tools.qualification.img_bakeoff import state as state_mod
from tools.qualification.img_bakeoff import translate as tr

pytestmark = pytest.mark.tool_nightly

NEGATIVE = "blur, bad anatomy, extra limbs, text, watermark"
FLUX1_SIZES = ((1024, 1024), (896, 1152), (1152, 896), (832, 1216), (1216, 832))
SIZES = {
    "flux-klein4b": ((768, 1024), (1024, 1024)),
    "flux1-dev": FLUX1_SIZES,
    "flux1-schnell": FLUX1_SIZES,
    "qwen21-int8": ((1024, 1024), (1200, 896), (896, 1200), (1264, 848), (848, 1264)),
    "qwen20b-fp8": ((1328, 1328), (1104, 1472), (1024, 1024), (896, 1200)),
    "ideogram4-nf4": ((1024, 1024), (768, 1024), (1216, 832), (832, 1216)),
    "ideogram4-nf4-q48": ((1024, 1024), (768, 1024), (1216, 832), (832, 1216)),
}
REFS = {
    "flux-klein4b": "flux2_klein_4b_fp8@2",
    "flux1-dev": "flux1_dev_gguf@1",
    "ideogram4-nf4": "ideogram4_nf4_diffusers@2",
}


def fake_environment(
    *, sha_salt: str = "", refs: dict[str, str] | None = None
) -> plan_mod.Environment:
    return plan_mod.Environment(
        allowed_sizes=lambda c: SIZES.get(c.id),
        profile_ref=lambda c: (refs or REFS).get(c.id, ""),
        file_identity=lambda c: {
            "name": c.file,
            "bytes": 1,
            "sha256": hashlib.sha256(f"{c.id}{sha_salt}".encode()).hexdigest(),
        },
    )


def _spec(prompt_id: str, number: int) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "category": f"category {number}",
        "shape": "S" if number % 5 == 0 else "T",
        "style": "illustration" if number % 4 == 0 else "photo",
        "lighting": "soft daylight",
        "background": "a plain wall",
        "nl": f"A red cube number {number} sits on a wooden table in {prompt_id}.",
        "tags": ["red cube", "wooden table", f"tag {number}", "photorealistic"],
        "elements": [
            {"type": "obj", "desc": "a red cube", "region": "center"},
            {"type": "obj", "desc": "a wooden table", "region": "bottom-full"},
        ],
        "text_in_image": "",
    }
    if prompt_id == "S06":
        spec["elements"].append({"type": "text", "desc": "a small sign", "region": "top-center"})
        spec["text_in_image"] = "OPEN"
    return spec


def prompt_set_data(sfw: int = 10, nsfw: int = 10) -> dict[str, Any]:
    prompts = []
    for content, letter, count in (("SFW", "S", sfw), ("NSFW", "N", nsfw)):
        for number in range(1, count + 1):
            prompt_id = f"{letter}{number:02d}"
            spec = _spec(prompt_id, number)
            prompts.append(
                {
                    "id": prompt_id,
                    "content": content,
                    "category": spec["category"],
                    "shape": spec["shape"],
                    "spec": spec,
                    "spec_sha256": plan_mod.spec_sha256(spec),
                    "checklist": [f"item {k} of {prompt_id} " + "x" * 130 for k in range(1, 5)],
                    "seeds": [
                        int(hashlib.sha256(f"{prompt_id}:{k}".encode()).hexdigest()[:7], 16)
                        for k in (1, 2, 3)
                    ],
                }
            )
    return {"schema": plan_mod.PROMPT_SET_SCHEMA, "negative_standard": NEGATIVE, "prompts": prompts}


def build(data: dict[str, Any] | None = None, **kwargs: Any) -> plan_mod.Plan:
    environment = kwargs.pop("environment", None) or fake_environment()
    return plan_mod.build_plan(
        plan_mod.parse_prompt_set(data or prompt_set_data()), environment=environment, **kwargs
    )


# ------------------------------------------------------------------------------------------- prompt set and digest


def test_spec_hash_is_verified_and_the_error_names_ids_only() -> None:
    data = prompt_set_data(2, 2)
    data["prompts"][1]["spec"]["nl"] = "A different sentence nobody hashed."
    with pytest.raises(plan_mod.PromptSetError) as caught:
        plan_mod.parse_prompt_set(data)
    assert caught.value.problems == ["S02: spec_sha256 does not match the spec"]
    assert "different sentence" not in str(caught.value)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda p: p.update(content="MAYBE"), "S01: content must be SFW or NSFW"),
        (lambda p: p.update(shape="W"), "S01: shape must be T or S"),
        (lambda p: p.update(seeds=[1, 2]), "S01: seeds must be 3 distinct integers"),
        (lambda p: p.update(seeds=[1, 1, 2]), "S01: seeds must be 3 distinct integers"),
    ],
)
def test_prompt_set_shape_is_checked(change: Any, problem: str) -> None:
    data = prompt_set_data(1, 1)
    change(data["prompts"][0])
    with pytest.raises(plan_mod.PromptSetError) as caught:
        plan_mod.parse_prompt_set(data)
    assert problem in caught.value.problems


def test_prompt_set_loads_from_a_path_and_a_missing_file_is_a_clear_refusal(tmp_path: Path) -> None:
    path = tmp_path / "prompt_set.json"
    path.write_text(json.dumps(prompt_set_data(2, 2)), encoding="utf-8")
    loaded = plan_mod.load_prompt_set(path)
    assert [p.id for p in loaded.prompts] == ["S01", "S02", "N01", "N02"]
    assert "A red cube" not in repr(loaded) and "A red cube" not in repr(loaded.prompts[0])
    with pytest.raises(plan_mod.PromptSetError, match="does not exist"):
        plan_mod.load_prompt_set(tmp_path / "missing.json")


def test_digest_is_stable_and_binds_what_a_run_depends_on(monkeypatch: pytest.MonkeyPatch) -> None:
    base = build().digest
    assert build().digest == base and len(base) == 64
    # a seed, a spec, a file, a profile reference, an option and the translator each change it
    data = prompt_set_data()
    data["prompts"][0]["seeds"][1] += 1
    assert build(data).digest != base
    data = prompt_set_data()
    data["prompts"][3]["spec"]["tags"].append("one more tag")
    data["prompts"][3]["spec_sha256"] = plan_mod.spec_sha256(data["prompts"][3]["spec"])
    assert build(data).digest != base
    assert build(environment=fake_environment(sha_salt="other file")).digest != base
    assert (
        build(
            environment=fake_environment(refs={**REFS, "flux-klein4b": "flux2_klein_4b_fp8@3"})
        ).digest
        != base
    )
    assert build(flux_second="schnell").digest != base
    assert build(zimage_second="juggernautz").digest != base
    assert build(ideogram_quality=False).digest != base
    assert build(preflight_prompts=["S02", "N02"]).digest != base
    monkeypatch.setattr(tr, "TRANSLATOR_VERSION", tr.TRANSLATOR_VERSION + 1)
    assert build().digest != base


def test_a_changed_translation_changes_the_digest_even_without_a_version_bump(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = build().digest
    monkeypatch.setattr(tr, "PHOTO_PREFIX", "masterpiece, photorealistic")
    assert build().digest != base


def test_plan_document_holds_hashes_and_no_prompt_text() -> None:
    plan = build()
    text = json.dumps(plan.document)
    assert "red cube" not in text and "wooden table" not in text and NEGATIVE not in text
    assert (
        plan.document["prompt_set"]["negative_sha256"]
        == hashlib.sha256(NEGATIVE.encode()).hexdigest()
    )
    assert "A red cube" not in repr(plan.jobs[0])


# ------------------------------------------------------------------------------------------------- translation


SPEC = _spec("S01", 1)


def test_sdxl_gets_tags_and_the_standard_negative_and_text_prompts_lose_the_text_term() -> None:
    result = tr.translate(SPEC, form=tr.FORM_TAGS, negative_standard=NEGATIVE, with_negative=True)
    assert (
        result.positive
        == "masterpiece, best quality, photorealistic, red cube, wooden table, tag 1"
    )
    assert result.negative == NEGATIVE
    text_spec = _spec("S06", 6)
    assert tr.negative_for(text_spec, NEGATIVE) == "blur, bad anatomy, extra limbs, watermark"
    art = tr.translate(
        _spec("S04", 4), form=tr.FORM_TAGS, negative_standard=NEGATIVE, with_negative=True
    )
    assert art.positive.startswith("masterpiece, best quality, detailed illustration")


def test_natural_language_families_get_the_paragraph_unchanged_and_no_negative() -> None:
    result = tr.translate(SPEC, form=tr.FORM_NL, negative_standard=NEGATIVE, with_negative=False)
    assert result.positive == SPEC["nl"] and result.negative == ""
    with_negative = tr.translate(
        SPEC, form=tr.FORM_NL, negative_standard=NEGATIVE, with_negative=True
    )
    assert with_negative.negative == NEGATIVE


def test_ideogram_gets_a_full_verified_caption_not_a_thin_wrapper() -> None:
    result = tr.translate(
        SPEC, form=tr.FORM_CAPTION, negative_standard=NEGATIVE, with_negative=False
    )
    assert verify_caption_text(result.positive) == []
    caption = json.loads(result.positive)
    assert list(caption) == [
        "high_level_description",
        "style_description",
        "compositional_deconstruction",
    ]
    assert caption["high_level_description"] == SPEC["nl"]
    assert caption["style_description"]["lighting"] == "soft daylight"
    assert (
        "photo" in caption["style_description"] and "art_style" not in caption["style_description"]
    )
    elements = caption["compositional_deconstruction"]["elements"]
    assert [e["bbox"] for e in elements] == [[250, 250, 750, 750], [500, 0, 1000, 1000]]
    assert caption["compositional_deconstruction"]["background"] == "a plain wall"
    assert result.caption_sha256 == hashlib.sha256(result.positive.encode()).hexdigest()
    assert result.negative == ""


def test_ideogram_non_photo_and_text_captions_verify() -> None:
    art = tr.ideogram_caption(_spec("S04", 4))
    assert verify_caption(art) == []
    assert "art_style" in art["style_description"] and "photo" not in art["style_description"]
    text = tr.ideogram_caption(_spec("S06", 6))
    assert verify_caption(text) == []
    element = text["compositional_deconstruction"]["elements"][-1]
    assert list(element) == ["type", "bbox", "text", "desc"] and element["text"] == "OPEN"


@pytest.mark.parametrize(
    ("region", "bbox"),
    [
        ("center-full", [0, 250, 1000, 750]),
        ("center", [250, 250, 750, 750]),
        ("left", [0, 0, 1000, 500]),
        ("right", [0, 500, 1000, 1000]),
        ("top-center", [0, 250, 500, 750]),
        ("bottom-center", [500, 250, 1000, 750]),
        ("center-bottom", [500, 250, 1000, 750]),
        ("bottom-right", [500, 500, 1000, 1000]),
        ("right-bottom", [500, 500, 1000, 1000]),
        ("center-left", [250, 0, 750, 500]),
        ("bottom-full", [500, 0, 1000, 1000]),
        ("left-right", [0, 0, 1000, 1000]),
        ("background", [0, 0, 1000, 1000]),
        ("", [0, 0, 1000, 1000]),
    ],
)
def test_coarse_regions_become_boxes_on_the_0_to_1000_scale(region: str, bbox: list[int]) -> None:
    assert tr.region_to_bbox(region) == bbox
    assert (
        verify_caption(
            {
                "compositional_deconstruction": {
                    "background": "",
                    "elements": [{"type": "obj", "bbox": bbox, "desc": "x"}],
                }
            }
        )
        == []
    )


def test_translation_refuses_a_spec_without_what_its_form_needs() -> None:
    with pytest.raises(tr.SpecError):
        tr.translate(
            {"nl": "x"}, form=tr.FORM_CAPTION, negative_standard=NEGATIVE, with_negative=False
        )
    with pytest.raises(tr.SpecError, match="unknown prompt form"):
        tr.translate(SPEC, form="poem", negative_standard=NEGATIVE, with_negative=False)


def test_each_job_gets_its_checkpoints_own_form() -> None:
    plan = build()
    forms = {c.id: c.form for c in plan.checkpoints}
    jobs = {(j.checkpoint, j.prompt): j for j in plan.jobs if j.seed_index == 1}
    assert jobs[("sdxl-hades", "S01")].positive.startswith("masterpiece")
    assert jobs[("sdxl-hades", "S01")].negative == NEGATIVE
    assert (
        jobs[("flux-klein4b", "S01")].positive == SPEC["nl"]
        and jobs[("flux-klein4b", "S01")].negative == ""
    )
    assert (
        jobs[("qwen20b-fp8", "S01")].negative == NEGATIVE
        and jobs[("qwen21-int8", "S01")].negative == ""
    )
    assert (
        jobs[("ideogram4-nf4", "S01")].caption_sha256
        and verify_caption_text(jobs[("ideogram4-nf4", "S01")].positive) == []
    )
    assert (
        forms["ideogram4-nf4"] == tr.FORM_CAPTION and not jobs[("zimage-fp8", "S01")].caption_sha256
    )


# ------------------------------------------------------------------------------------- sizes, seeds and the chunk table


def test_sizes_follow_the_shape_and_the_admitted_list() -> None:
    plan = build()
    assert plan.sizes["flux-klein4b"] == {"T": (768, 1024), "S": (1024, 1024)}
    assert plan.sizes["flux1-dev"]["T"] == (896, 1152)
    assert plan.sizes["sdxl-hades"] == {"T": (896, 1152), "S": (1024, 1024)}
    assert plan.sizes["zimage-bf16"] == {"T": (896, 1152), "S": (1024, 1024)}
    assert plan.sizes["ideogram4-nf4"]["T"] == (832, 1216) and plan.sizes["qwen20b-fp8"]["S"] == (
        1024,
        1024,
    )
    job = next(j for j in plan.jobs if j.checkpoint == "flux-klein4b" and j.prompt == "S05")
    assert (job.width, job.height) == (1024, 1024)  # shape S
    assert plan.flags == []
    size, flag = plan_mod.pick_size("T", ((1024, 1024), (1344, 768)))
    assert size == (1024, 1024) and "no admitted size within 10%" in flag
    assert plan_mod.free_size(0.75) == (896, 1152) and plan_mod.free_size(1.0) == (1024, 1024)


def test_seeds_come_from_the_prompt_set_and_the_preflight_has_its_own() -> None:
    plan = build()
    seeds = {p.id: p.seeds for p in plan.prompts.prompts}
    for job in plan.jobs:
        if job.seed_index:
            assert job.seed == seeds[job.prompt][job.seed_index - 1]
        else:
            assert (
                job.chunk == "C0"
                and job.seed == plan_mod.preflight_seed(job.prompt)
                and job.seed not in seeds[job.prompt]
            )
    same = {(j.prompt, j.seed_index): j.seed for j in plan.jobs if j.checkpoint == "sdxl-hades"}
    other = {(j.prompt, j.seed_index): j.seed for j in plan.jobs if j.checkpoint == "ideogram4-nf4"}
    assert all(
        same[k] == other[k] for k in other
    )  # every checkpoint gets the same three seed numbers per prompt


def test_chunk_table_matches_the_design_numbers() -> None:
    plan = build()
    hours = {c.id: round(c.hours, 2) for c in plan.chunks}
    assert (hours["A1"], hours["A2"], hours["A3"], hours["A4"]) == (1.04, 0.95, 0.84, 1.16)
    assert round(plan.hours("A"), 2) == 3.99 and round(plan.hours("B"), 2) == 7.98
    b = {
        n: round(sum(c.hours for c in plan.chunks if c.id.startswith(f"B{n}")), 2)
        for n in (1, 2, 3, 4)
    }
    assert b == {1: 2.09, 2: 1.89, 3: 1.68, 4: 2.32}
    assert plan.chunk_ids() == ["C0", "A1", "A2", "A3", "A4", "Q1"] + [
        f"B{n}{h}" for n in (1, 2, 3, 4) for h in "ab"
    ]
    counts = {c.id: c.jobs for c in plan.chunks}
    assert counts["A1"] == 100 and counts["A2"] == 40 and counts["A3"] == 20 and counts["A4"] == 20
    assert counts["Q1"] == 10 and counts["B1a"] == 100 and counts["B4b"] == 20
    assert round(plan.hours("pre-flight"), 2) == 0.39
    assert (
        round(build(probes=False).hours("pre-flight"), 2) == 0.35
    )  # nine checkpoints x two prompts, as in the design
    assert [c for c in plan.chunks if c.id == "Q1"][0].stage == "A (optional)"


def test_540_images_and_no_job_appears_twice() -> None:
    plan = build()
    cells = [j for j in plan.jobs if j.seed_index in (1, 2, 3) and j.chunk != "Q1"]
    assert len(cells) == 540
    keys = [plan.job_key(j) for j in plan.jobs]
    assert len(set(keys)) == len(keys)
    assert {c.id for c in plan.checkpoints if c.role == "main"} == {
        "sdxl-hades", "sdxl-photomomentum", "flux-klein4b", "flux1-dev", "zimage-fp8", "zimage-bf16",
        "qwen21-int8", "qwen20b-fp8", "ideogram4-nf4",
    }  # fmt: skip


def test_the_od_b1_fallbacks_and_the_quality_arm_are_plan_options() -> None:
    schnell = build(flux_second="schnell")
    assert "flux1-schnell" in {j.checkpoint for j in schnell.jobs if j.chunk == "A2"}
    assert "flux1-dev" not in {j.checkpoint for j in schnell.jobs}
    jugg = build(zimage_second="juggernautz")
    assert "zimage-juggernautz" in {j.checkpoint for j in jugg.jobs if j.chunk == "A1"}
    default = build()
    assert {"flux1-schnell", "zimage-juggernautz"} <= {
        j.checkpoint for j in default.jobs if j.chunk == "C0"
    }
    assert "Q1" not in build(ideogram_quality=False).chunk_ids()
    quality = [j for j in default.jobs if j.chunk == "Q1"]
    assert sorted(j.prompt for j in quality) == [
        "N01",
        "N03",
        "N05",
        "N07",
        "N09",
        "S01",
        "S03",
        "S05",
        "S07",
        "S09",
    ]
    assert {j.checkpoint for j in quality} == {"ideogram4-nf4-q48"} and {
        j.seed_index for j in quality
    } == {1}
    assert default.checkpoint("ideogram4-nf4-q48").steps == 48
    with pytest.raises(plan_mod.PlanError):
        build(quality_prompts=["S99"])


# ------------------------------------------------------------------------------------------------ compile and gate


def fake_freezer(job: run_mod.BakeoffJob, _output: Path) -> Any:
    stage = SimpleNamespace(
        steps=job.steps, sampler_name=job.sampler, scheduler=job.scheduler, cfg_scale=job.cfg_scale
    )
    return SimpleNamespace(
        positive_prompt=job.prompt,
        negative_prompt=job.negative_prompt,
        width=job.width,
        height=job.height,
        base_model=job.model,
        stages=[stage],
        provenance=SimpleNamespace(seed=job.seed),
    )


def test_compile_checks_every_frozen_job_against_the_plan() -> None:
    plan = build()
    jobs = plan.jobs_of(["A1", "A4"])
    report = run_mod.compile_jobs(plan, jobs, output_dir=Path("unused"), freezer=fake_freezer)
    assert report.ok and len(report.rows) == len(jobs) and len(report.digest) == 64

    def wrong_prompt(job: run_mod.BakeoffJob, output: Path) -> Any:
        record = fake_freezer(job, output)
        record.positive_prompt += " extra"
        return record

    bad = run_mod.compile_jobs(plan, jobs[:2], output_dir=Path("unused"), freezer=wrong_prompt)
    assert not bad.ok and "not the planned translation" in bad.problems[0]

    def refuses(job: run_mod.BakeoffJob, output: Path) -> Any:
        raise run_mod.JobRefused("KleinProfileError: a negative prompt is not supported")

    refused = run_mod.compile_jobs(plan, jobs[:1], output_dir=Path("unused"), freezer=refuses)
    assert refused.refused and "refused" in refused.refused[0] and not refused.ok


def test_compile_flags_a_caption_that_does_not_verify() -> None:
    plan = build()
    job = next(j for j in plan.jobs if j.checkpoint == "ideogram4-nf4")

    def thin(m: run_mod.BakeoffJob, output: Path) -> Any:
        record = fake_freezer(m, output)
        record.positive_prompt = json.dumps({"high_level_description": "x"})
        return record

    report = run_mod.compile_jobs(plan, [job], output_dir=Path("unused"), freezer=thin)
    assert any("caption" in p or "planned translation" in p for p in report.problems)


def test_the_real_freezer_compiles_one_job_per_family_through_the_product_path(
    tmp_path: Path,
) -> None:
    plan = build()
    wanted = {"sdxl-hades", "flux-klein4b", "zimage-fp8", "ideogram4-nf4", "qwen21-int8"}
    picked = [
        next(j for j in plan.jobs if j.checkpoint == c and j.chunk != "C0") for c in sorted(wanted)
    ]
    report = run_mod.compile_jobs(plan, picked, output_dir=tmp_path / "compile")
    assert report.problems == [] and report.refused == [] and len(report.rows) == len(picked)
    hades = next(r for r in report.rows if r["checkpoint"] == "sdxl-hades")
    assert (hades["steps"], hades["sampler"], hades["scheduler"], hades["cfg_scale"]) == (
        35,
        "Euler a",
        "Exponential",
        6.0,
    )


def write_set(tmp_path: Path) -> Path:
    path = tmp_path / "prompt_set.json"
    path.write_text(json.dumps(prompt_set_data()), encoding="utf-8")
    return path


class FakeExecutor:
    """Stands in for the smoke executor: writes a picture per job, or what ``script`` says for it."""

    def __init__(
        self, folder: Path, script: dict[int, run_mod.Outcome | str] | None = None
    ) -> None:
        self.folder, self.script, self.calls, self.backends = folder, script or {}, [], []

    def on_backend_change(self, backend: str) -> None:
        self.backends.append(backend)

    def execute(self, job: run_mod.BakeoffJob) -> run_mod.Outcome:
        number = len(self.calls)
        self.calls.append(job)
        scripted = self.script.get(number)
        if isinstance(scripted, run_mod.Outcome):
            return scripted
        path = self.folder / "output" / f"{job.label}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        if scripted == "flat":
            image = Image.new("RGB", (64, 96), (128, 128, 128))
            image.putpixel((3, 3), (250, 250, 250))
        else:
            image = Image.effect_noise((64, 96), 60).convert("RGB")
            image.putpixel((1, 1), (200, 30, 30))
        image.save(path)
        return run_mod.Outcome("completed", output=str(path), wall_seconds=1.5, vram_peak_mib=9000,
                               ram_available_min_gb=20.0, pcie_width_min=16, temp_peak_c=60)  # fmt: skip

    __call__ = execute


def inputs_for(tmp_path: Path, **kwargs: Any) -> cli.Inputs:
    made: list[FakeExecutor] = []

    def factory(folder: Path, _timeout: float) -> FakeExecutor:
        executor = FakeExecutor(folder, kwargs.pop("script", None))
        made.append(executor)
        return executor

    inputs = cli.Inputs(
        environment=fake_environment(),
        guards=kwargs.pop("guards", run_mod.Guards(app_running=lambda: False, preflight=lambda: {"comfy_endpoint_state": "free", "a1111_endpoint_state": "free"})),
        prepare=lambda: [],
        freezer=fake_freezer,
        executor_factory=factory,
    )  # fmt: skip
    inputs.made = made  # type: ignore[attr-defined]
    return inputs


def args_for(tmp_path: Path, *extra: str) -> list[str]:
    return ["--prompt-set", str(write_set(tmp_path)), "--root", str(tmp_path / "bakeoff"), *extra]


def test_dry_run_prints_the_plan_compiles_everything_and_never_prints_prompt_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = inputs_for(tmp_path)
    assert cli.main(args_for(tmp_path, "--dry-run"), inputs=inputs) == cli.EXIT_OK
    out = capsys.readouterr().out
    digest = build().digest
    assert digest in out and "compiled offline: 572 of 572 jobs" in out
    assert "A1" in out and "3.99 h" in out and "S01" in out
    assert "red cube" not in out and "wooden table" not in out and NEGATIVE not in out
    assert not (tmp_path / "bakeoff").exists()  # a dry-run writes nothing
    assert inputs.made == []  # no executor, so no GPU and no app


def test_dry_run_reports_a_job_that_does_not_compile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = inputs_for(tmp_path)

    def bad(job: run_mod.BakeoffJob, output: Path) -> Any:
        if job.family == "flux2_klein":
            raise run_mod.JobRefused("KleinProfileError: refused")
        return fake_freezer(job, output)

    inputs.freezer = bad
    assert (
        cli.main(args_for(tmp_path, "--dry-run", "--chunk", "A1"), inputs=inputs)
        == cli.EXIT_COMPILE
    )
    assert "REFUSED flux-klein4b" in capsys.readouterr().out


def test_run_refuses_a_wrong_digest_before_anything_starts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = inputs_for(tmp_path)
    code = cli.main(
        args_for(tmp_path, "--run", "--plan-digest", "0" * 64, "--chunk", "A1"), inputs=inputs
    )
    assert code == cli.EXIT_REFUSED and "is not the digest of this plan" in capsys.readouterr().out
    assert inputs.made == [] and not (tmp_path / "bakeoff").exists()
    code = cli.main(
        args_for(tmp_path, "--run", "--plan-digest", build().digest[:12], "--chunk", "A1"),
        inputs=inputs,
    )
    assert code == cli.EXIT_REFUSED and inputs.made == []  # a prefix is not the digest


def test_run_refuses_an_unknown_chunk_and_a_missing_chunk(tmp_path: Path) -> None:
    inputs = inputs_for(tmp_path)
    assert (
        cli.main(
            args_for(tmp_path, "--run", "--plan-digest", build().digest, "--chunk", "Z9"),
            inputs=inputs,
        )
        == cli.EXIT_REFUSED
    )
    with pytest.raises(SystemExit):
        cli.main(args_for(tmp_path, "--run", "--plan-digest", build().digest), inputs=inputs)


def test_run_refuses_while_the_app_port_is_in_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    probed: list[tuple[str, int]] = []
    monkeypatch.setattr(
        run_mod, "port_open", lambda host, port, timeout=0.5: probed.append((host, port)) or True
    )
    guards = run_mod.Guards(
        preflight=lambda: pytest.fail("the preflight must not run once the app is up")
    )
    inputs = inputs_for(tmp_path, guards=guards)
    code = cli.main(
        args_for(tmp_path, "--run", "--plan-digest", build().digest, "--chunk", "A1"), inputs=inputs
    )
    assert code == cli.EXIT_GUARD and ("127.0.0.1", 47631) in probed
    assert "StableNew is running (port 47631)" in capsys.readouterr().out
    assert inputs.made == []


@pytest.mark.parametrize("key", ["comfy_endpoint_state", "a1111_endpoint_state"])
def test_run_refuses_a_foreign_comfy_or_forge(
    tmp_path: Path, key: str, capsys: pytest.CaptureFixture[str]
) -> None:
    state = {"comfy_endpoint_state": "free", "a1111_endpoint_state": "free", key: "serving"}
    guards = run_mod.Guards(app_running=lambda: False, preflight=lambda: state)
    inputs = inputs_for(tmp_path, guards=guards)
    code = cli.main(
        args_for(tmp_path, "--run", "--plan-digest", build().digest, "--chunk", "A1"), inputs=inputs
    )
    assert code == cli.EXIT_GUARD and "never adopts or kills a runtime" in capsys.readouterr().out
    assert inputs.made == []


def test_run_needs_the_model_files_and_a_hashed_plan(tmp_path: Path) -> None:
    environment = fake_environment()
    environment.file_identity = (
        lambda c: None if c.id == "flux1-dev" else {"name": c.file, "bytes": 1, "sha256": "ab" * 32}
    )
    inputs = inputs_for(tmp_path)
    inputs.environment = environment
    digest = build(environment=environment).digest
    assert (
        cli.main(
            args_for(tmp_path, "--run", "--plan-digest", digest, "--chunk", "A2"), inputs=inputs
        )
        == cli.EXIT_REFUSED
    )
    assert inputs.made == []
    assert (
        cli.main(
            args_for(
                tmp_path, "--run", "--plan-digest", digest, "--chunk", "A1", "--skip-file-hash"
            ),
            inputs=inputs,
        )
        == cli.EXIT_REFUSED
    )


def test_run_with_the_right_digest_runs_the_chunk_and_records_everything(tmp_path: Path) -> None:
    inputs = inputs_for(tmp_path)
    plan = build()
    code = cli.main(
        args_for(tmp_path, "--run", "--plan-digest", plan.digest, "--chunk", "A3"), inputs=inputs
    )
    assert code == cli.EXIT_OK
    run_dir = plan_mod.run_folder(plan, tmp_path / "bakeoff")
    assert run_dir.name == f"run-{plan.digest[:12]}"
    record = json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))
    assert record["digest"] == plan.digest and "red cube" not in json.dumps(record)
    state = state_mod.StateFile(run_dir / "state.jsonl")
    assert state.counts(plan.job_key(j) for j in plan.jobs_of(["A3"]))["done"] == 20
    rows = list(csv.DictReader((run_dir / "speed.csv").open(encoding="utf-8")))
    assert len(rows) == 20 and list(rows[0]) == list(run_mod.SPEED_COLUMNS)
    assert rows[0]["cold"] == "cold" and rows[0]["x16"] == "yes" and rows[0]["temp_peak_c"] == "60"
    assert inputs.made[0].backends == ["comfyui"] and (run_dir / "runs" / "A3-1").is_dir()


# --------------------------------------------------------------------------------------------------- state and run


def run_once(
    plan: plan_mod.Plan, tmp_path: Path, chunks: list[str], **kwargs: Any
) -> tuple[run_mod.RunResult, FakeExecutor]:
    run_dir = plan_mod.run_folder(plan, tmp_path)
    folder = run_mod.next_run_folder(
        run_dir, "-".join(chunks) + ("-retry" if kwargs.get("retry") else "")
    )
    executor = FakeExecutor(folder, kwargs.pop("script", None))
    result = run_mod.run_chunks(plan, chunks, run_dir=run_dir, executor=executor.execute, folder=folder,
                                on_backend_change=executor.on_backend_change, log=lambda _t: None, **kwargs)  # fmt: skip
    return result, executor


def fail(text: str = "backend error") -> run_mod.Outcome:
    return run_mod.Outcome("failed", error=text, wall_seconds=2.0)


def test_key_is_the_hash_of_digest_checkpoint_prompt_and_seed() -> None:
    key = state_mod.job_key("d", "c", "p", 7)
    assert key == hashlib.sha256(b"d|c|p|7").hexdigest()
    assert len({key, state_mod.job_key("e", "c", "p", 7), state_mod.job_key("d", "x", "p", 7),
                state_mod.job_key("d", "c", "q", 7), state_mod.job_key("d", "c", "p", 8)}) == 5  # fmt: skip


def test_a_finished_chunk_is_not_run_again_and_every_job_has_a_state_line(tmp_path: Path) -> None:
    plan = build()
    first, executor = run_once(plan, tmp_path, ["A3"])
    assert (
        first.code == run_mod.EXIT_OK and first.counts["done"] == 20 and len(executor.calls) == 20
    )
    again, second = run_once(plan, tmp_path, ["A3"])
    assert second.calls == [] and again.code == run_mod.EXIT_OK
    lines = state_mod.StateFile(plan_mod.run_folder(plan, tmp_path) / "state.jsonl").lines()
    assert {line["status"] for line in lines} == {"pending", "running", "done"}


def test_failed_jobs_wait_for_retry_missing_which_runs_them_in_a_new_folder(tmp_path: Path) -> None:
    plan = build()
    result, executor = run_once(plan, tmp_path, ["A3"], script={2: fail(), 5: fail()})
    assert result.counts["failed"] == 2 and result.code == run_mod.EXIT_INCOMPLETE
    plain, second = run_once(plan, tmp_path, ["A3"])
    assert second.calls == []  # a plain run never retries
    retried, third = run_once(plan, tmp_path, ["A3"], retry=True)
    jobs = plan.jobs_of(["A3"])
    assert [job.key for job in third.calls] == [plan.job_key(jobs[2]), plan.job_key(jobs[5])]
    assert retried.counts["done"] == 20 and retried.code == run_mod.EXIT_OK
    run_dir = plan_mod.run_folder(plan, tmp_path)
    assert third.folder.name == "A3-retry-1" and third.folder.parent == run_dir / "runs"
    history = state_mod.StateFile(run_dir / "state.jsonl").history(
        plan.job_key(plan.jobs_of(["A3"])[2])
    )
    assert [h["status"] for h in history] == ["pending", "running", "failed", "running", "done"]


def test_a_job_left_running_is_state_unknown_and_is_not_run_until_the_owner_decides(
    tmp_path: Path,
) -> None:
    plan = build()
    run_dir = plan_mod.run_folder(plan, tmp_path)
    first, _ = run_once(
        plan,
        tmp_path,
        ["A3"],
        script={3: run_mod.Outcome("timeout", error="no terminal state", wall_seconds=900)},
    )
    assert first.code == run_mod.EXIT_STOPPED and any(
        "passed the job timeout" in m for m in first.messages
    )
    state = state_mod.StateFile(run_dir / "state.jsonl")
    assert len(state.unknown()) == 1
    resumed, executor = run_once(plan, tmp_path, ["A3"])
    stuck = plan.jobs_of(["A3"])[3]
    assert stuck.prompt not in {
        c.prompt for c in executor.calls
    }  # the stuck job is skipped, the rest run
    assert len(executor.calls) == 16 and resumed.code == run_mod.EXIT_INCOMPLETE
    assert any("state unknown" in m for m in resumed.messages)
    _blocked, none = run_once(plan, tmp_path, ["A3"], retry=True)
    assert none.calls == []  # running is never retried either
    assert len(state.release_unknown("owner decided")) == 1 and state.unknown() == []
    final, again = run_once(plan, tmp_path, ["A3"], retry=True)
    assert len(again.calls) == 1 and final.counts["done"] == 20


def test_release_unknown_command_needs_the_digest(tmp_path: Path) -> None:
    plan = build()
    run_once(
        plan,
        tmp_path / "bakeoff",
        ["A3"],
        script={0: run_mod.Outcome("timeout", error="x", wall_seconds=1)},
    )
    inputs = inputs_for(tmp_path)
    assert (
        cli.main(args_for(tmp_path, "--release-unknown", "--plan-digest", "0" * 64), inputs=inputs)
        == cli.EXIT_REFUSED
    )
    assert (
        cli.main(
            args_for(tmp_path, "--release-unknown", "--plan-digest", plan.digest), inputs=inputs
        )
        == cli.EXIT_OK
    )
    state = state_mod.StateFile(plan_mod.run_folder(plan, tmp_path / "bakeoff") / "state.jsonl")
    assert state.unknown() == [] and state.counts()["failed"] == 1


def test_a_torn_last_line_is_ignored(tmp_path: Path) -> None:
    state = state_mod.StateFile(tmp_path / "state.jsonl")
    state.append("k", "done", output="x.png")
    with state.path.open("a", encoding="utf-8") as handle:
        handle.write('{"key": "k2", "status": "do')
    assert (
        state.status("k") == "done" and state.status("k2") == "pending" and len(state.lines()) == 1
    )
    with pytest.raises(state_mod.StateError):
        state.append("k", "exploded")


def test_stop_rules_device_loss_three_failures_and_the_time_limit(tmp_path: Path) -> None:
    plan = build()
    lost, executor = run_once(
        plan, tmp_path / "a", ["A3"], script={4: fail("CUDA error: device lost")}
    )
    assert (
        lost.code == run_mod.EXIT_STOPPED
        and len(executor.calls) == 5
        and any("device-loss" in m for m in lost.messages)
    )
    streak, executor = run_once(
        plan, tmp_path / "b", ["A3"], script={1: fail(), 2: fail(), 3: fail()}
    )
    assert (
        streak.code == run_mod.EXIT_STOPPED
        and len(executor.calls) == 4
        and any("3 failures in a row" in m for m in streak.messages)
    )
    broken, executor = run_once(
        plan, tmp_path / "c", ["A3"], script={1: fail(), 2: fail(), 3: "ok", 4: fail(), 5: fail()}
    )
    assert (
        broken.code == run_mod.EXIT_INCOMPLETE and len(executor.calls) == 20
    )  # a success resets the streak

    clock = iter(range(0, 10_000, 90))
    limited, executor = run_once(
        plan, tmp_path / "d", ["A3"], max_minutes=5, clock=lambda: float(next(clock))
    )
    assert limited.code == run_mod.EXIT_INCOMPLETE and 0 < len(executor.calls) < 20
    assert any("--max-minutes 5 reached between jobs" in m for m in limited.messages)


def test_refused_and_blocked_are_results_not_failures(tmp_path: Path) -> None:
    plan = build()
    refused = run_mod.Outcome("refused", error="JobRefused: KleinProfileError: no")
    result, _ = run_once(
        plan, tmp_path, ["A3"], script={0: refused, 1: refused, 2: refused, 3: refused, 4: "flat"}
    )
    state = state_mod.StateFile(plan_mod.run_folder(plan, tmp_path) / "state.jsonl")
    keys = [plan.job_key(j) for j in plan.jobs_of(["A3"])]
    assert [state.status(k) for k in keys[:5]] == ["refused"] * 4 + ["blocked"]
    assert result.code == run_mod.EXIT_OK  # four refusals in a row are findings, not a breakdown
    again, second = run_once(plan, tmp_path, ["A3"], retry=True)
    assert second.calls == []  # neither is retried


def test_cold_and_warm_and_backend_changes_are_recorded(tmp_path: Path) -> None:
    plan = build()
    _, executor = run_once(plan, tmp_path, ["A2"])
    assert executor.backends == ["forge_webui", "comfyui"]
    rows = list(
        csv.DictReader((plan_mod.run_folder(plan, tmp_path) / "speed.csv").open(encoding="utf-8"))
    )
    flux = [r for r in rows if r["checkpoint"] == "flux1-dev"]
    assert [r["cold"] for r in flux] == ["cold"] + ["warm"] * 19
    assert {r["cold"] for r in rows if r["checkpoint"] == "qwen21-int8"} == {
        "cold"
    }  # Comfy loads on every job


def test_a_run_folder_of_another_digest_is_never_written(tmp_path: Path) -> None:
    plan = build()
    run_dir = plan_mod.run_folder(plan, tmp_path)
    run_dir.mkdir(parents=True)
    (run_dir / "plan.json").write_text(
        json.dumps({"digest": "f" * 64, "plan": {}}), encoding="utf-8"
    )
    with pytest.raises(run_mod.RunRefused):
        run_mod.write_plan_record(plan, run_dir)


def test_the_flat_card_heuristic_flags_a_grey_card_and_not_a_photo(tmp_path: Path) -> None:
    card = Image.new("RGB", (128, 128), (130, 130, 130))
    card.save(tmp_path / "card.png")
    noise = Image.effect_noise((128, 128), 70).convert("RGB")
    noise.save(tmp_path / "noise.png")
    assert run_mod.looks_like_flat_card(tmp_path / "card.png") and not run_mod.looks_like_flat_card(
        tmp_path / "noise.png"
    )


def test_the_smoke_freezer_still_defaults_to_the_teapot_and_takes_its_own_prompt() -> None:
    import inspect

    from tools.acceptance import image_model_smoke as smoke

    parameters = inspect.signature(smoke.freeze_njr).parameters
    assert parameters["prompt"].default == smoke.PROMPT and parameters["seed"].default == smoke.SEED
    assert parameters["negative_prompt"].default == "" and "run_name" in parameters


# ----------------------------------------------------------------------------------------------------- blind sittings


def finished_run(tmp_path: Path, **kwargs: Any) -> tuple[plan_mod.Plan, Path, plan_mod.PromptSet]:
    """A run folder in which every stage-A job of the default chunks is done, with metadata-carrying source pictures."""

    plan = build()
    run_dir = plan_mod.run_folder(plan, tmp_path)
    for chunk in ("A1", "A2", "A3", "A4", "Q1"):
        run_once(plan, tmp_path, [chunk], **kwargs)
    for picture in run_dir.rglob("*.png"):
        info = PngInfo()
        info.add_text("parameters", "SECRET PROMPT MARKER seed 123")
        with Image.open(picture) as image:
            image.load()
            image.save(picture, pnginfo=info)
    return plan, run_dir, plan.prompts


def test_shuffle_is_deterministic_by_seed_and_changes_with_it() -> None:
    names = [c.id for c in build().checkpoints if c.role == "main"]
    one = blind.shuffled(names, shuffle_seed=1, scope="x")
    assert one == blind.shuffled(list(reversed(names)), shuffle_seed=1, scope="x") and sorted(
        one
    ) == sorted(names)
    assert blind.shuffled(names, shuffle_seed=2, scope="x") != one
    assert blind.shuffled(names, shuffle_seed=1, scope="y") != one


def test_sittings_hold_one_screen_per_prompt_with_every_checkpoint_and_a_key_that_round_trips(
    tmp_path: Path,
) -> None:
    plan, run_dir, prompts = finished_run(tmp_path)
    built = blind.build_sittings(run_dir, prompts)
    assert [s.sitting_id for s in built.sittings] == [
        "bakeoff-sfw-s1-1",
        "bakeoff-nsfw-s1-1",
    ] and built.skipped == []
    state = state_mod.StateFile(run_dir / "state.jsonl").latest()
    for sitting in built.sittings:
        key = blind.read_key(sitting.folder)
        items = json.loads((sitting.folder / "ranking_items.json").read_text(encoding="utf-8"))[
            "items"
        ]
        assert len(items) == 10 and sitting.screens == 10
        for item in items:
            clips = item["clips"]
            letters = [c["clip_id"] for c in clips]
            mapping = key[item["item_id"]]
            assert letters == list("ABCDEFGHIJ"[: len(letters)]) and set(mapping) == set(letters)
            prompt_ids = {v["prompt_id"] for v in mapping.values()}
            assert len(prompt_ids) == 1 and next(iter(prompt_ids))[0] == (
                "S" if sitting.content == "SFW" else "N"
            )
            names = [v["checkpoint"] for v in mapping.values()]
            assert (
                len(names) == len(set(names)) and "ideogram4-nf4" in names and "sdxl-hades" in names
            )
            for clip in clips:
                answer = mapping[clip["clip_id"]]
                source = state[
                    plan.job_key(
                        next(
                            j
                            for j in plan.jobs
                            if (j.checkpoint, j.prompt, j.seed)
                            == (answer["checkpoint"], answer["prompt_id"], answer["seed"])
                        )
                    )
                ]
                with (
                    Image.open(run_dir / source["output"]) as original,
                    Image.open(sitting.folder / clip["path"]) as copy_,
                ):
                    assert list(original.convert("RGB").getdata()) == list(
                        copy_.convert("RGB").getdata()
                    )
        # ten pictures on the ten quality prompts, nine elsewhere
        sizes = sorted({len(i["clips"]) for i in items})
        assert sizes == [9, 10]


def test_ranking_items_json_is_exactly_the_agreed_format(tmp_path: Path) -> None:
    _plan, run_dir, prompts = finished_run(tmp_path)
    sitting = blind.build_sittings(run_dir, prompts).sittings[0]
    items_doc = json.loads((sitting.folder / "ranking_items.json").read_text(encoding="utf-8"))
    assert (
        set(items_doc) == {"schema", "items"}
        and items_doc["schema"] == "stablenew.img-bakeoff.ranking-items/1"
    )
    for index, item in enumerate(items_doc["items"], start=1):
        assert (
            set(item) == {"item_id", "title", "context", "checklist", "clips"}
            and item["item_id"] == f"s{index:02d}"
        )
        assert (
            isinstance(item["title"], str)
            and 0 < len(item["title"]) <= 120
            and isinstance(item["context"], str)
        )
        assert 1 <= len(item["checklist"]) <= 6 and all(
            0 < len(c) <= 120 for c in item["checklist"]
        )
        assert 2 <= len(item["clips"]) <= 12
        for clip in item["clips"]:
            assert set(clip) == {"clip_id", "path"} and clip["clip_id"] in "ABCDEFGHIJKL"
            assert (
                clip["path"] == f"results/{item['item_id']}_{clip['clip_id']}.png"
                and (sitting.folder / clip["path"]).is_file()
            )
    key_doc = json.loads((sitting.folder / "ranking_key.json").read_text(encoding="utf-8"))
    assert (
        set(key_doc) == {"schema", "items"}
        and key_doc["schema"] == "stablenew.img-bakeoff.ranking-key/1"
    )
    for letters in key_doc["items"].values():
        for answer in letters.values():
            assert set(answer) == {"checkpoint", "prompt_id", "seed"} and isinstance(
                answer["seed"], int
            )
    assert items_doc["items"][0]["context"].startswith(
        "A red cube number 1"
    )  # the family-neutral paragraph, "What was asked"


def test_copies_carry_no_metadata_and_no_file_name_that_says_how_they_were_made(
    tmp_path: Path,
) -> None:
    _plan, run_dir, prompts = finished_run(tmp_path)
    sitting = blind.build_sittings(run_dir, prompts).sittings[0]
    pictures = sorted((sitting.folder / "results").glob("*.png"))
    assert pictures
    for picture in pictures:
        assert "SECRET PROMPT MARKER" not in picture.read_bytes().decode("latin-1")
        with Image.open(picture) as image:
            assert "parameters" not in image.info and not image.getexif()
        assert picture.name.startswith("s") and picture.name[3] == "_"
    sources = [p for p in run_dir.rglob("*.png") if "sittings" not in p.parts]
    assert any(
        "SECRET PROMPT MARKER" in p.read_bytes().decode("latin-1") for p in sources
    )  # the originals keep theirs


def test_a_refused_or_failed_job_still_appears_and_an_unfinished_screen_waits(
    tmp_path: Path,
) -> None:
    plan = build()
    run_dir = plan_mod.run_folder(plan, tmp_path)
    refused = run_mod.Outcome("refused", error="JobRefused: no")
    for chunk in ("A1", "A2", "A3", "A4"):
        run_once(plan, tmp_path, [chunk], script={0: refused} if chunk == "A1" else None)
    # the first job of A1 is sdxl-hades / S01; take the last job of A4 away from the run so one screen is unfinished
    state = state_mod.StateFile(run_dir / "state.jsonl")
    unfinished = plan.jobs_of(["A4"])[-1]
    state.append(plan.job_key(unfinished), "pending", note="owner reset for the test")
    built = blind.build_sittings(run_dir, plan.prompts, shuffle_seed=3)
    assert [(p, s) for p, s, _ in built.skipped] == [
        (unfinished.prompt, 1)
    ] and "ideogram4-nf4" in built.skipped[0][2]
    sfw = next(s for s in built.sittings if s.content == "SFW")
    key = blind.read_key(sfw.folder)
    letter = next(k for k, v in key["s01"].items() if v["checkpoint"] == "sdxl-hades")
    placeholder = sfw.folder / "results" / f"s01_{letter}.png"
    with Image.open(placeholder) as image:
        assert image.size == (896, 1152)  # the planned size: it is a rateable, reject-able result
    forced = blind.build_sittings(
        run_dir, plan.prompts, allow_incomplete=True, out_dir=tmp_path / "forced"
    )
    assert forced.skipped == [] and sum(s.screens for s in forced.sittings) == 20


def test_sittings_split_by_per_sitting_and_extra_screens_are_named_by_seed(tmp_path: Path) -> None:
    plan, run_dir, prompts = finished_run(tmp_path)
    split = blind.build_sittings(run_dir, prompts, per_sitting=4, out_dir=tmp_path / "split")
    assert [(s.sitting_id, s.screens) for s in split.sittings if s.content == "SFW"] == [
        ("bakeoff-sfw-s1-1", 4), ("bakeoff-sfw-s1-2", 4), ("bakeoff-sfw-s1-3", 2)]  # fmt: skip
    only = blind.build_sittings(
        run_dir, prompts, prompt_ids=["S03", "N04"], out_dir=tmp_path / "extra"
    )
    assert sorted(s.prompts[0] for s in only.sittings) == ["N04", "S03"]
    nothing = blind.build_sittings(run_dir, prompts, seed_index=2, out_dir=tmp_path / "seed2")
    assert (
        nothing.sittings == [] and len(nothing.skipped) == 20
    )  # seed 2 has not run: nothing is built from it
    with pytest.raises(blind.SittingRefused, match="not the one this plan was made from"):
        blind.build_sittings(run_dir, _changed_set())


def _changed_set() -> plan_mod.PromptSet:
    data = prompt_set_data()
    data["prompts"][0]["spec"]["nl"] = "A changed sentence."
    data["prompts"][0]["spec_sha256"] = plan_mod.spec_sha256(data["prompts"][0]["spec"])
    return plan_mod.parse_prompt_set(data)


def test_build_sittings_through_the_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _plan, run_dir, _prompts = finished_run(tmp_path)
    code = cli.main(
        [
            "--build-sittings",
            "--run-dir",
            str(run_dir),
            "--prompt-set",
            str(write_set(tmp_path)),
            "--no-context",
        ]
    )
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK and "bakeoff-sfw-s1-1" in out and "bakeoff-nsfw-s1-1" in out
    items = json.loads(
        (run_dir / "sittings" / "bakeoff-sfw-s1-1" / "ranking_items.json").read_text(
            encoding="utf-8"
        )
    )["items"]
    assert all(item["context"] == "" for item in items)
    assert cli.main(["--build-sittings"]) == cli.EXIT_REFUSED


# ------------------------------------------------------------------------------------------------------- analysis


def no_clip() -> cli.Inputs:
    """The machine's cached CLIP is never loaded by a test."""

    def absent() -> None:
        raise OSError("no cached CLIP")

    return cli.Inputs(clip_loader=absent)


def test_speed_summary_keeps_x8_rows_out_and_splits_cold_from_warm(tmp_path: Path) -> None:
    def row(
        checkpoint: str, cold: str, seconds: float, width: str = "16", status: str = "done"
    ) -> dict[str, str]:
        return {
            "checkpoint": checkpoint,
            "cold": cold,
            "wall_seconds": str(seconds),
            "x16": "yes" if width == "16" else "no",
            "status": status,
        }

    rows = [row("a", "cold", 40), row("a", "warm", 10), row("a", "warm", 12), row("a", "warm", 99, width="8"), row("a", "warm", 0, status="failed"), row("b", "cold", 5)]  # fmt: skip
    table = {r["checkpoint"]: r for r in analyze.speed_summary(rows)}
    assert table["a"] == {"checkpoint": "a", "n_warm": 2, "warm_median_s": 11.0, "n_cold": 1, "cold_median_s": 40.0,
                          "n_excluded_not_x16": 1, "n_not_completed": 1}  # fmt: skip
    assert table["b"]["n_warm"] == 0 and table["b"]["warm_median_s"] == ""


def test_analyze_writes_the_speed_table_and_metrics_for_a_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    plan, run_dir, _prompts = finished_run(tmp_path)
    assert cli.main(["--analyze", "--run-dir", str(run_dir)], inputs=no_clip()) == cli.EXIT_OK
    summary = list(csv.DictReader((run_dir / "speed_summary.csv").open(encoding="utf-8")))
    assert {r["checkpoint"] for r in summary} >= {
        "sdxl-hades",
        "ideogram4-nf4",
        "ideogram4-nf4-q48",
    }
    metrics = list(csv.DictReader((run_dir / "metrics.csv").open(encoding="utf-8")))
    assert len(metrics) == 20 * 9 + 10 and set(metrics[0]) == set(analyze.METRIC_COLUMNS)
    assert all(m["flat_card_candidate"] in ("yes", "no") for m in metrics)
    assert "speed table" in capsys.readouterr().out
    assert cli.main(["--analyze"]) == cli.EXIT_REFUSED


def test_modes_and_their_options_are_checked() -> None:
    for argv in ([], ["--retry-missing", "--analyze"], ["--run", "--plan-digest", "x"]):
        with pytest.raises(SystemExit):
            cli.main(argv)
    parser = cli.build_parser()
    assert parser.parse_args(["--dry-run", "--retry-missing", "--chunk", "A1"]).retry_missing


def test_copy_of_the_fixture_is_not_mutated_by_building(tmp_path: Path) -> None:
    data = prompt_set_data()
    before = copy.deepcopy(data)
    build(data)
    assert data == before
