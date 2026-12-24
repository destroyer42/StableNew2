"""PHONE-LORA-PICKER on the PC: the list of LoRAs per checkpoint, and the check of a LoRA a phone added to a prompt."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.app.phone_control import picture_loras
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections import SectionPublisher, section_sources
from src.assets.compatibility import (
    CompatibilityProfile,
    CompatibilityStatus,
    EvidenceConfidence,
    FamilyEvidence,
    ModelFamily,
)
from src.assets.registry import AssetKind, AssetLocation, AssetRecord, AssetRegistrySnapshot
from src.gui_v2.lora_browser import menu_loras, target_profile
from src.image_backends.model_policy import resolve_model_policy
from src.utils.lora_scanner import LoRAResource
from tests.app.test_phone_control_packs import (  # noqa: F401 - native and site are fixtures
    compiled,
    native,
    request,
    run_pack,
    same_job,
    site,
)
from tests.helpers.review_gateway_fakes import validate_def

SDXL = "sdxl-fixture.safetensors"
FLUX = "flux-fixture.safetensors"
FAMILIES = {SDXL: ModelFamily.SDXL, FLUX: ModelFamily.FLUX}


def profile(family: ModelFamily) -> CompatibilityProfile:
    evidence = FamilyEvidence(
        family, "embedded_metadata:ss_base_model_version", "x", EvidenceConfidence.METADATA
    )
    return CompatibilityProfile(CompatibilityStatus.RESOLVED, family, (evidence,))


def resolve(name: str):
    return resolve_model_policy(
        name, family_lookup=lambda found: profile(FAMILIES[found]) if found in FAMILIES else None
    )


@pytest.fixture
def loras(tmp_path, monkeypatch):
    """The PC's LoRAs: three for SDXL (one adult, one whose name cannot be a phone tag) and one for Flux."""

    checkpoints = tuple(
        AssetRecord(
            f"{number:064x}",
            (AssetLocation(AssetKind.CHECKPOINT, tmp_path / name, tmp_path, name, 1),),
            {},
            None,
            compatibility=profile(family),
        )
        for number, (name, family) in enumerate(FAMILIES.items())
    )
    folder = tmp_path / "loras"
    folder.mkdir()
    found = {}

    def add(name: str, family=ModelFamily.SDXL, *, nsfw=False) -> None:
        path = folder / f"{len(found)}.safetensors"
        path.write_bytes(b"x")
        record = AssetRecord("ab" * 32, (), {}, None, compatibility=profile(family))
        found[name] = LoRAResource(
            name, path, 1, [], "none", record=record, visibility={"nsfw": nsfw}
        )

    add("Snow Style")
    add("adult_style", nsfw=True)
    add("odd  name")
    add("flux_grain", ModelFamily.FLUX)
    monkeypatch.setattr(
        picture_loras,
        "_scan",
        lambda: picture_loras.Inventory(dict(found), AssetRegistrySnapshot(checkpoints)),
    )
    monkeypatch.setattr(picture_loras, "_resolve", resolve)
    monkeypatch.setattr(picture_loras, "_LAST", [])
    return SimpleNamespace(found=found, add=add)


def body(models=None, **options):
    listed, truncated = picture_loras.loras_body(
        models or {"a" * 16: SDXL, "b" * 16: FLUX}, picture_loras.inventory(), **options
    )
    validate_def(listed, "section_body_picture_loras")
    return listed, truncated


def fitting(listed, choice: str) -> list[str]:
    group = next(entry["group"] for entry in listed["checkpoints"] if entry["id"] == choice)
    return [listed["loras"][place] for place in listed["groups"][group]["fits"]]


# -- the list ------------------------------------------------------------------------------------------------------


def test_each_checkpoint_lists_what_the_pc_menu_lists_for_it(loras):
    listed, truncated = body()

    assert fitting(listed, "a" * 16) == ["adult_style", "Snow Style"]
    assert fitting(listed, "b" * 16) == ["flux_grain"]
    assert listed["not_listed"] == 1 and not truncated
    snapshot = picture_loras.inventory().snapshot
    sendable = [item for name, item in loras.found.items() if name != "odd  name"]
    for choice, model in (("a" * 16, SDXL), ("b" * 16, FLUX)):
        names, _note = menu_loras(sendable, resolve(model), target_profile(snapshot, model))
        assert fitting(listed, choice) == sorted(names, key=str.casefold)


def test_none_that_fit_says_why_without_naming_a_button_only_the_pc_has(loras):
    del loras.found["flux_grain"]
    listed, _ = body()

    [group] = [group for group in listed["groups"] if not group["fits"]]
    assert group["note"] and "Browse" not in group["note"]


def test_a_pc_that_hides_adult_loras_does_not_send_them(loras):
    assert "adult_style" not in body(mode="sfw")[0]["loras"]


def test_no_path_leaves_the_pc_and_a_long_list_is_cut_and_marked(loras):
    for number in range(400):
        loras.add(f"style number {number:03}")
    listed, truncated = body(limit=4000)

    assert truncated and len(json.dumps(listed).encode()) <= 4400
    assert listed["not_listed"] == len(loras.found) - len(listed["loras"])
    assert all(
        place < len(listed["loras"]) for group in listed["groups"] for place in group["fits"]
    )
    assert "safetensors" not in json.dumps(listed["loras"])


@pytest.mark.parametrize("asked", [True, False])
def test_only_a_gateway_that_takes_the_list_is_sent_it(loras, asked):
    app = SimpleNamespace(app_state=None)
    host = SimpleNamespace(gateway_resources=lambda: {"models": [SDXL]})
    sent = []
    client = SimpleNamespace(
        features=frozenset({"catalog_sections", *(["picture_loras"] if asked else [])}),
        send_catalog_section=lambda name, _payload: sent.append(name) or True,
    )

    SectionPublisher(section_sources(ControlContext(app=app, host=host), tuple)).step(client, 0.0)

    assert ("picture_loras" in sent) is asked


# -- the check -----------------------------------------------------------------------------------------------------


def edit(words: str) -> dict:
    return {"1": {"positive": words}}


def on_sdxl(site) -> dict:  # noqa: F811
    named = run_pack._named(site.app.app_state.resources, "model")
    return {"model": next(choice for choice, name in named.items() if name == SDXL)}


def hint(site, **asked) -> str:  # noqa: F811
    with pytest.raises(ActionRefused) as found:
        run_pack.HANDLER.compile(
            site.context, request(site, settings=on_sdxl(site), **asked), None, lambda: 7
        )
    assert found.value.detail == "setting_invalid"
    return found.value.settings["hint"]


def test_a_picked_lora_reaches_the_frozen_job_as_a_typed_tag_does(site, loras):  # noqa: F811
    words = "misty path <lora:Snow Style:0.65>"
    picked = compiled(site, settings=on_sdxl(site), row_edits=edit(words)).records[0]
    # The compile without this package's check is what a typed tag got before it.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(picture_loras, "check_run", lambda *_args: None)
        typed = compiled(site, settings=on_sdxl(site), row_edits=edit(words)).records[0]

    same_job(picked, typed)
    assert "<lora:Snow Style:0.65>" in picked.positive_prompt and picked.base_model == SDXL


def test_several_loras_and_a_changed_weight_pass(site, loras):  # noqa: F811
    words = "misty path <lora:Snow Style:0.4> <lora:adult_style:1.1>"
    job = compiled(site, settings=on_sdxl(site), row_edits=edit(words)).records[0]
    assert "<lora:Snow Style:0.4>" in job.positive_prompt
    assert "<lora:adult_style:1.1>" in job.positive_prompt


def test_a_lora_that_does_not_fit_is_refused_with_its_reason(site, loras):  # noqa: F811
    said = hint(site, row_edits=edit("misty path <lora:flux_grain:0.8>"))
    assert said.startswith("The LoRA flux_grain does not fit ")


def test_a_lora_that_has_gone_is_refused_even_right_after_a_look(site, loras):  # noqa: F811
    asked = {"row_edits": edit("misty path <lora:Snow Style:0.8>")}
    compiled(site, settings=on_sdxl(site), **asked)
    loras.found["Snow Style"].path.unlink()

    assert hint(site, **asked) == (
        "The LoRA Snow Style is not on this PC now. Remove it or pick another."
    )


def test_a_weight_the_backend_refuses_is_refused_here(site, loras):  # noqa: F811
    assert hint(site, row_edits=edit("misty path <lora:Snow Style:9>"))


def test_a_lora_added_a_moment_ago_is_found(site, loras):  # noqa: F811
    picture_loras.inventory()
    loras.add("brand_new")
    assert compiled(
        site, settings=on_sdxl(site), row_edits=edit("misty path <lora:brand_new:0.8>")
    ).records


def test_an_unreadable_folder_refuses_nothing(site, loras, monkeypatch):  # noqa: F811
    def broken():
        raise OSError("no folder")

    monkeypatch.setattr(picture_loras, "_scan", broken)
    assert compiled(
        site, settings=on_sdxl(site), row_edits=edit("misty path <lora:anything:0.8>")
    ).records


def test_tags_that_were_there_before_are_not_checked():
    old = "a <lora:gone:0.8>, b"
    assert picture_loras.added_tags([(old + " more", old)]) == ()
    [changed] = picture_loras.added_tags([("a <lora:gone:0.5>", old)])
    assert (changed.name, changed.weight) == ("gone", 0.5)
    assert picture_loras.added_tags([(None, old), ("", None)]) == ()


@pytest.mark.parametrize("mode", ["regenerate", "rework"])
def test_the_picture_editor_refuses_and_takes_the_same_loras(tmp_path, loras, monkeypatch, mode):
    from tests.app import test_phone_control_prompt_edit as editor

    image = tmp_path / "picture.png"
    editor.Image.new("RGB", (64, 64)).save(image)
    editor._source(monkeypatch)
    monkeypatch.setattr(picture_loras, "_resolve", lambda _name: resolve(SDXL))
    monkeypatch.setattr(
        "src.gui_v2.lora_browser.target_profile", lambda *_args: profile(ModelFamily.SDXL)
    )  # the recipe's checkpoint is no file here

    def ask(words):
        return editor._compile(tmp_path, image, mode=mode, positive=words)

    with pytest.raises(ActionRefused) as refused:
        ask("a lighthouse <lora:flux_grain:0.8>")
    assert "flux_grain does not fit" in refused.value.settings["hint"]
    [job] = ask("a lighthouse <lora:Snow Style:0.8>").records
    assert "<lora:Snow Style:0.8>" in json.dumps(job.to_dict(), default=str)
