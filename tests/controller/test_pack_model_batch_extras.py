"""A packs x models batch sends a pack's LoRAs and embeddings only to the models that can use them."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.assets.compatibility import (
    CompatibilityProfile,
    CompatibilityStatus,
    ModelFamily,
)
from src.controller.app_controller_services import pack_model_batch_service as batch
from src.controller.app_controller_services.pack_model_batch_recipes import ModelRecipe
from src.controller.app_controller_services.pack_model_batch_settings import ModelFacts
from src.image_backends.forge_klein_lora import KLEIN_4B_RULE, classify_lora_fit
from src.pipeline import batch_extras_fit as fit
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
from tests.controller.test_pack_model_batch_n5 import Harness
from tests.pipeline.test_prompt_pack_job_builder import SequentialIdGenerator, _write_native_pack

SDXL = "juggernautXL_v9.safetensors"
PONY = "ponyDiffusion_v6.safetensors"
SD15 = "dreamshaper_8.safetensors"
JUGGERNAUT_Z = "juggernautZ_fp8.safetensors"
KLEIN = "flux-2-klein-4b-fp8.safetensors"
MYSTERY = "mystery.safetensors"
FAMILIES = {SDXL: "sdxl", PONY: "sdxl", SD15: "sd1"}

#: LoRA name -> the base model its metadata names ("" says nothing).
LORAS = {
    "xl_style": "SDXL 1.0",
    "pony_style": "Pony",
    "silent": "",
    "old_style": "SD 1.5",
    "z_style": "ZImageTurbo",
    "z_base_style": "ZImageBase",
    "klein_style": "flux2_klein_4b",
}
EMBEDDINGS = {"xl_neg": "sdxl", "old_neg": "sd1", "silent_neg": ""}
SETTINGS = {"sampler_name": "Euler", "scheduler": "Simple", "steps": 9, "cfg_scale": 1.0}
ALL = dict.fromkeys(LORAS, 0.5)


def _profile(family: ModelFamily | None) -> CompatibilityProfile:
    status = CompatibilityStatus.RESOLVED if family else CompatibilityStatus.UNKNOWN
    return CompatibilityProfile(status, family, ())


class Loras:
    """The registry's answers, from each LoRA's own base-model label."""

    def __init__(self, rule: Any = KLEIN_4B_RULE) -> None:
        self.rule = rule

    def for_rule(self, rule: Any) -> Loras:
        return Loras(rule)

    def __call__(self, name: str) -> Any:
        label = LORAS[name]
        record = SimpleNamespace(
            sha256="a" * 64,
            compatibility=_profile(None),
            embedded_metadata={},
            locations=(SimpleNamespace(sidecar_metadata={"baseModel": label}),),
        )
        return classify_lora_fit(self.rule, name, record)


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    made = Harness(tmp_path)

    def policy_family(name: str) -> CompatibilityProfile | None:
        family = FAMILIES.get(name)
        return _profile(ModelFamily(family)) if family else None

    made.builder = PromptPackNormalizedJobBuilder(
        config_manager=made.config_manager,
        job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=SequentialIdGenerator()),
        packs_dir=made.config_manager.packs_dir,
        model_family_lookup=policy_family,
        lora_resolver=Loras(),
        lora_selection_policy=True,
    )
    monkeypatch.setattr(
        batch,
        "model_facts",
        lambda _context, model, recipe: ModelFacts(
            model,
            "flux2_klein" if model == KLEIN else FAMILIES.get(model, "unknown"),
            recipe_values=recipe.values or ({} if FAMILIES.get(model) == "sdxl" else SETTINGS),
        ),
    )
    monkeypatch.setattr(batch, "EmbeddingFamilies", lambda: EMBEDDINGS.__getitem__)
    return made


def _write(
    harness: Harness,
    *,
    loras: dict[str, float],
    text: str = "a castle on a hill",
    embeddings: tuple[str, ...] = tuple(EMBEDDINGS),
) -> None:
    path = harness.packs["castles"].path
    _write_native_pack(path, text=text, loras=[list(item) for item in loras.items()])
    document = json.loads(path.read_text("utf-8"))
    slot = document["pack_data"]["slots"][0]
    slot["negative"] = "blurry"
    slot["negative_embeddings"] = [[name, 1.0] for name in embeddings]
    path.write_text(json.dumps(document), "utf-8")


def _plan(harness: Harness, *models: str, recipes: Any = None) -> batch.BatchPlan:
    request = batch.BatchRequest(name="fit", pack_ids=("castles",), models=models)
    cells = batch.compile_cells(
        request, harness.base, harness.sources("castles"), harness.builder.build_jobs, recipes
    )
    assert not [(c.model, c.problem, c.refused) for c in cells if c.problem or c.refused]
    return batch.build_plan(request, cells)


def _carried(plan: batch.BatchPlan, model: str) -> tuple[set[str], str, str]:
    record = next(cell for cell in plan.cells if cell.model == model).records[0]
    names = {tag.name for tag in record.lora_tags}
    return names, record.positive_prompt, record.negative_prompt


def _in_text(prompt: str) -> set[str]:
    return {name for name in LORAS if f"<lora:{name}:" in prompt}


def test_each_model_gets_only_what_it_can_use(harness: Harness):
    _write(harness, loras=ALL)
    recipes = {JUGGERNAUT_Z: ModelRecipe(JUGGERNAUT_Z, values=SETTINGS, family="z_image")}
    plan = _plan(harness, SDXL, PONY, SD15, JUGGERNAUT_Z, recipes=recipes)

    for model in (SDXL, PONY):
        names, prompt, negative = _carried(plan, model)
        assert names == _in_text(prompt) == {"xl_style", "pony_style", "silent"}
        assert "a castle on a hill" in prompt
        assert "xl_neg" in negative and "silent_neg" in negative and "old_neg" not in negative
    names, prompt, negative = _carried(plan, SD15)
    assert names == _in_text(prompt) == {"old_style"}
    assert "old_neg" in negative and "xl_neg" not in negative and "silent_neg" not in negative
    names, prompt, negative = _carried(plan, JUGGERNAUT_Z)
    assert names == _in_text(prompt) == {"z_style", "z_base_style"}
    assert "_neg" not in negative and "blurry" in negative


def test_a_klein_lora_stays_for_klein_and_the_cell_runs(harness: Harness):
    _write(harness, loras=ALL)
    plan = _plan(harness, SDXL, KLEIN)
    names, prompt, _negative = _carried(plan, KLEIN)
    assert names == _in_text(prompt) == {"klein_style"}
    left_out = next(cell for cell in plan.cells if cell.model == KLEIN).left_out
    assert {name for kind, name in left_out if kind == fit.LORA} == set(LORAS) - {"klein_style"}
    assert {name for kind, name in left_out if kind == fit.EMBEDDING} == set(EMBEDDINGS)


def test_a_model_of_unknown_family_keeps_everything(harness: Harness):
    _write(harness, loras=ALL)
    plan = _plan(harness, SD15, MYSTERY)
    assert _carried(plan, MYSTERY)[0] == set(LORAS)


def test_tags_typed_into_the_text_leave_no_commas_behind(harness: Harness):
    text = "a castle, <lora:xl_style:0.8>, (<embedding:xl_neg>:1.1), at dusk"
    _write(harness, loras={}, text=text)
    plan = _plan(harness, SDXL, SD15)
    assert text in _carried(plan, SDXL)[1]
    assert "a castle, at dusk" in _carried(plan, SD15)[1]


def test_the_plan_and_the_batch_metadata_say_what_was_left_out(harness: Harness):
    _write(harness, loras={"xl_style": 0.5, "pony_style": 0.5, "silent": 0.5})
    plan = _plan(harness, SDXL, SD15)
    lines = [line for line in plan.summary_lines() if line.startswith(f"  {SD15}: LoRA")]
    assert len(lines) == 1
    assert f"xl_style ({fit.OTHER_FAMILY})" in lines[0]
    assert f"LoRAs pony_style, silent ({fit.NOT_KNOWN})" in lines[0]
    stamped = {r.extra_metadata["batch"]["cell"]["model"]: r for r in batch.stamp_batch(plan)}
    noted = stamped[SD15].extra_metadata["batch"]["cell"]["extras_left_out"]
    assert {"kind": "LoRA", "name": "silent", "reason": fit.NOT_KNOWN} in [dict(n) for n in noted]


def test_an_sdxl_only_batch_leaves_out_what_is_made_for_another_family(harness: Harness):
    _write(harness, loras=ALL)
    plan = _plan(harness, SDXL, PONY)
    for model in (SDXL, PONY):
        loras, positive, _negative = _carried(plan, model)
        assert loras == _in_text(positive) == {"xl_style", "pony_style", "silent"}
    assert "old_style" in "\n".join(plan.summary_lines())


def test_an_sdxl_pack_that_fits_is_unchanged_and_says_nothing(harness: Harness):
    _write(harness, loras={"xl_style": 0.5, "silent": 0.9}, embeddings=("xl_neg", "silent_neg"))
    plan = _plan(harness, SDXL)
    assert plan.cells[0].left_out == {}
    assert "left out" not in "\n".join(plan.summary_lines())
    for record in batch.stamp_batch(plan):
        assert "extras_left_out" not in record.extra_metadata["batch"]["cell"]


@pytest.mark.parametrize("refuses", [False, True])
def test_a_lora_that_is_not_on_the_pc_is_named_on_forge_and_left_to_comfyui_to_refuse(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, refuses: bool
):
    monkeypatch.setattr(batch, "MissingLoras", lambda: {"xl_style"}.__contains__)
    monkeypatch.setattr(batch, "engine_refuses_missing", lambda _model: refuses)
    _write(harness, loras={"xl_style": 0.5, "silent": 0.9}, embeddings=())
    for model in (SDXL, MYSTERY):
        plan = _plan(harness, model)
        carried = _carried(plan, model)[0]
        assert carried == ({"xl_style", "silent"} if refuses else {"silent"})
        found = plan.cells[0].left_out
        assert found == ({} if refuses else {(fit.LORA, "xl_style"): fit.NOT_ON_PC})


def test_an_sdxl_pack_compiles_the_same_for_sdxl_beside_another_family(harness: Harness):
    _write(harness, loras={"xl_style": 0.5, "pony_style": 0.7, "silent": 0.9})
    alone, beside = _plan(harness, SDXL), _plan(harness, SDXL, SD15)
    assert _carried(alone, SDXL)[:2] == _carried(beside, SDXL)[:2]


def test_flux_labels_are_told_apart_for_klein_9b():
    rule = fit._family_rule("flux", "flux2_klein_9b")
    assert rule is not None and rule.establishes("Flux.2 Klein 9B")
    assert rule.names_other("Flux.1 D") and not rule.establishes("flux")
    assert fit._family_rule("flux", "") is None


def test_an_embeddings_family_is_read_from_its_header(tmp_path: Path):
    path = tmp_path / "xl_neg.safetensors"
    table = {
        "clip_l": {"dtype": "F32", "shape": [1, 768], "data_offsets": [0, 3072]},
        "clip_g": {"dtype": "F32", "shape": [1, 1280], "data_offsets": [3072, 8192]},
    }
    header = json.dumps(table).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header + bytes(8192))
    location = SimpleNamespace(path=path, display_name="xl_neg")
    snapshot = SimpleNamespace(records_for=lambda _kind: [SimpleNamespace(locations=(location,))])
    registry = SimpleNamespace(webui_root=tmp_path, cached_snapshot=lambda: snapshot)
    families = fit.EmbeddingFamilies(registry)
    assert (families("XL_neg"), families("absent")) == ("sdxl", "")
