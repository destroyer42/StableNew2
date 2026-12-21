"""IMG-LORA-FAMILIES: a pack's LoRAs from the pack file to Forge and back through replay, for FLUX.1 and Z-Image.

Pack -> builder -> NJR -> queue -> Pipeline -> Forge payload -> replay, with a fake Forge (no GPU, no network). Each pack
holds LoRAs that fit and one that does not: the fitting ones reach Forge unchanged, the other is left out with a note.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.gui_v2.adaptation_notice import compact_adaptation_notice
from src.image_backends.exact_model_profile import validate_profile_njr
from src.image_backends.forge_flux1_profile import FLUX1_DEV_PROFILE_V3, Flux1ProfileError
from src.image_backends.forge_klein_lora import (
    KLEIN_4B_RULE,
    classify_lora_fit,
    unavailable_decision,
)
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_BF16_PROFILE_V7,
    ZIMAGE_PROFILE_V8,
    ZImageProfileError,
)
from src.pipeline.job_models_v2 import LoRATag
from src.pipeline.njr_core_v26 import SourceKind
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.queue.job_model import JobStatus
from tests.helpers.njr_queue_harness import run_njr_via_queue
from tests.integration import test_pr_img_155_zimage_canonical_path as zimage_path
from tests.integration import test_pr_img_flux_130_canonical_path as flux_path
from tests.integration.test_pr_img_116_klein_canonical_path import _client
from tests.pipeline.test_zimage_compile_policy import _pack

canonical_context = zimage_path.canonical_context
files = flux_path.files

PIN = ZIMAGE_PROFILE_V8.loras[0]
BASE_MODELS = {
    "flux-one": "Flux.1 D",
    "flux-two": "Flux.1 S",
    "turbo-style": "Z-Image-Turbo",
    "xl-style": "SDXL 1.0",
}


class _Registry:
    """Stands in for ``RegistryLoraResolver``: the same rule over made-up files."""

    def __init__(self, *_args, rule=KLEIN_4B_RULE, **_kwargs):
        self.rule = rule

    def for_rule(self, rule):
        return _Registry(rule=rule)

    def __call__(self, name):
        if name not in BASE_MODELS:
            return unavailable_decision(name, "not found")
        location = SimpleNamespace(sidecar_metadata={"baseModel": BASE_MODELS[name]})
        xl = name == "xl-style"
        profile = SimpleNamespace(
            status=CompatibilityStatus.RESOLVED if xl else CompatibilityStatus.UNKNOWN,
            family=ModelFamily.SDXL if xl else None,
        )
        record = SimpleNamespace(
            sha256="b" * 64, embedded_metadata={}, locations=(location,), compatibility=profile
        )
        return classify_lora_fit(self.rule, name, record)

    def locations_for(self, name):
        return (f"/loras/{name}.safetensors",)


@pytest.fixture(autouse=True)
def _made_up_assets(monkeypatch):
    for module in (
        "src.image_backends.forge_klein_lora",
        "src.image_backends.exact_model_profile",
        "src.image_backends.forge_webui_backend",
        "src.pipeline.compile_evidence",
    ):
        monkeypatch.setattr(f"{module}.RegistryLoraResolver", _Registry, raising=False)


def _listed(*names):
    return [{"name": n, "alias": n, "path": f"/loras/{n}.safetensors"} for n in names]


def _build(builder, entry, profile, model, tmp_path, **txt2img):
    config = builder._config_manager._config
    config["txt2img"].update(model=model, **txt2img)
    config["backend_options"] = {
        "image": {"backend_id": "forge_webui", "model_profile": profile.reference()}
    }
    [record] = builder.build_jobs([entry])
    return replace(
        record, output_plan=replace(record.output_plan, base_output_dir=str(tmp_path / "out"))
    )


def _run_and_replay(record, transport, tmp_path):
    entry = run_njr_via_queue(record, _client(transport), artifact_root=tmp_path)
    assert entry.status is JobStatus.COMPLETED, entry.error_message
    replayed = compile_replay_intent(ReplayIntent(record), id_fn=lambda: "replay-1")
    again = run_njr_via_queue(replayed, _client(transport), artifact_root=tmp_path / "again")
    assert again.status is JobStatus.COMPLETED, again.error_message
    first, second = (call[2] for call in transport.generation_calls)
    assert second["prompt"] == first["prompt"] == record.positive_prompt
    return first


def _assert_one_left_out(record, kept):
    assert [(tag.name, tag.weight) for tag in record.lora_tags] == kept
    for name, weight in kept:
        assert f"<lora:{name}:{weight}>" in record.positive_prompt
    assert "xl-style" not in record.positive_prompt
    notice = compact_adaptation_notice(record.provenance.metadata["prompt_adaptation"])
    assert "LoRA left out: made for another model" in notice


def test_flux1_pack_loras_reach_forge_and_replay(tmp_path, monkeypatch, files):
    monkeypatch.setattr("src.pipeline.executor.collect_gpu_snapshot", lambda: None)
    monkeypatch.setattr(
        "src.image_backends.forge_webui_backend.read_host_memory",
        lambda: flux_path.HostMemorySnapshot(34_000_000_000, 1, 0),
    )
    monkeypatch.setattr(
        "src.image_backends.forge_webui_backend.verify_flux1_assets",
        lambda profile, **kw: {"transformer": {"name": kw["model_name"], "verified": "structure"}},
    )
    builder, entry, *_ = _pack(
        tmp_path, monkeypatch, loras=[["flux-one", 0.7], ["xl-style", 0.5], ["flux-two", 1.2]]
    )
    compat = CompatibilityProfile(
        CompatibilityStatus.RESOLVED, ModelFamily.FLUX, (), checkpoint_architecture="flux1_dev"
    )
    builder._model_family_lookup = lambda name: compat if name == flux_path.FLUX1 else None
    record = _build(
        builder,
        entry,
        FLUX1_DEV_PROFILE_V3,
        flux_path.FLUX1,
        tmp_path,
        steps=20,
        cfg_scale=1.0,
        sampler_name="Euler",
        scheduler="Simple",
        distilled_cfg_scale=3.5,
    )
    _assert_one_left_out(record, [("flux-one", 0.7), ("flux-two", 1.2)])
    transport = flux_path._transport(files)
    transport.loras = _listed("flux-one", "flux-two")
    payload = _run_and_replay(record, transport, tmp_path)
    assert "<lora:flux-one:0.7>" in payload["prompt"] and "<lora:flux-two:1.2>" in payload["prompt"]


@pytest.mark.usefixtures("canonical_context")
@pytest.mark.parametrize("profile", [ZIMAGE_PROFILE_V8, ZIMAGE_BF16_PROFILE_V7])
def test_zimage_pack_pinned_and_named_loras_reach_forge_and_replay(tmp_path, monkeypatch, profile):
    monkeypatch.setattr(
        "src.image_backends.forge_webui_backend.read_host_memory",
        lambda: flux_path.HostMemorySnapshot(34_000_000_000, 1, 0),
    )
    monkeypatch.setattr(
        "src.image_backends.forge_webui_backend.verify_zimage_assets",
        lambda chosen, **kw: {
            a.role: {"name": a.filename, "sha256": a.sha256, "verified": "sha256"}
            for a in chosen.assets
        },
    )
    checked = []

    def served(_profile, names, **_kw):
        checked.extend(names)
        return {name: {"sha256": PIN.sha256, "verified": "sha256"} for name in names}

    monkeypatch.setattr("src.image_backends.forge_webui_backend.verify_zimage_loras", served)
    builder, entry, *_ = _pack(
        tmp_path,
        monkeypatch,
        loras=[[PIN.logical_name, 0.8], ["xl-style", 0.5], ["turbo-style", 0.6]],
    )
    record = _build(builder, entry, profile, profile.transformer.filename, tmp_path)
    _assert_one_left_out(record, [(PIN.logical_name, 0.8), ("turbo-style", 0.6)])
    transport = zimage_path.face_transport(model=profile.transformer.filename)
    transport.loras = _listed(PIN.logical_name, "turbo-style")
    payload = _run_and_replay(record, transport, tmp_path)
    assert f"<lora:{PIN.logical_name}:0.8>" in payload["prompt"]
    assert "<lora:turbo-style:0.6>" in payload["prompt"]
    assert set(checked) == {PIN.logical_name}  # only the pinned file is held to a pinned hash


@pytest.mark.parametrize(
    ("profile", "error"),
    [(FLUX1_DEV_PROFILE_V3, Flux1ProfileError), (ZIMAGE_PROFILE_V8, ZImageProfileError)],
)
def test_a_lora_learning_declares_itself_is_judged_like_a_typed_one(profile, error):
    from src.image_backends.exact_model_profile import refuse_unproven_loras

    def job(kind, name):
        return SimpleNamespace(
            positive_prompt=f"a teapot <lora:{name}:0.8>",
            lora_tags=(LoRATag(name, 0.8),),
            source=SimpleNamespace(kind=kind),
            backend_options={
                "image": {"backend_id": "forge_webui", "model_profile": profile.reference()}
            },
        )

    with pytest.raises(error, match="xl-style"):
        refuse_unproven_loras(job(SourceKind.LEARNING, "xl-style"))
    fitting = "flux-one" if profile is FLUX1_DEV_PROFILE_V3 else "turbo-style"
    refuse_unproven_loras(job(SourceKind.LEARNING, fitting))
    # The pack step has already judged a pack's own list.
    refuse_unproven_loras(job(SourceKind.PROMPT_PACK, "xl-style"))


def test_both_learning_compilers_run_the_check():
    """Model Comparison and the grids through ``validate_profile_njr``; ordinary experiments call it directly."""

    import inspect

    from src.learning import learning_njr, ordinary_njr

    assert "CompileCheck.PROFILE_NJR" in inspect.getsource(learning_njr)
    assert "refuse_unproven_loras(record)" in inspect.getsource(ordinary_njr.materialize_njr)
    assert "refuse_unproven_loras(njr)" in inspect.getsource(validate_profile_njr)


def test_an_sdxl_pack_keeps_its_exact_text_whatever_its_loras_say(tmp_path, monkeypatch):
    """The FLUX.1 and Z-Image rule never reaches SDXL: no LoRA is judged, dropped or reworded."""

    compat = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
    builder, entry, *_ = _pack(
        tmp_path, monkeypatch, loras=[["xl-style", 0.5], ["flux-one", 0.7], ["nobody-knows", 0.9]]
    )
    builder._model_family_lookup = lambda _name: compat
    config = builder._config_manager._config
    config["txt2img"]["model"] = flux_path.SDXL
    config["backend_options"] = {"image": {"backend_id": "forge_webui"}}
    [record] = builder.build_jobs([entry])
    assert record.positive_prompt.encode() == (
        b"A ceramic teapot on a wooden table., "
        b"<lora:xl-style:0.5> <lora:flux-one:0.7> <lora:nobody-knows:0.9>"
    )


@pytest.mark.usefixtures("canonical_context")
def test_flux1_profile_judges_pack_loras_when_the_checkpoint_family_is_unreadable(
    tmp_path, monkeypatch
):
    """IMG-LORA-FAMILY-GAP: a hand-set FLUX.1 profile still judges the pack's LoRAs when the registry cannot name the family."""
    builder, entry, *_ = _pack(
        tmp_path, monkeypatch, loras=[["flux-one", 0.7], ["xl-style", 0.5], ["flux-two", 1.2]]
    )
    builder._model_family_lookup = lambda name: None  # the checkpoint's family cannot be read
    record = _build(
        builder,
        entry,
        FLUX1_DEV_PROFILE_V3,
        flux_path.FLUX1,
        tmp_path,
        steps=20,
        cfg_scale=1.0,
        sampler_name="Euler",
        scheduler="Simple",
        distilled_cfg_scale=3.5,
    )
    _assert_one_left_out(record, [("flux-one", 0.7), ("flux-two", 1.2)])
    assert record.provenance.metadata["prompt_adaptation"]["adaptable"] is True


@pytest.mark.usefixtures("canonical_context")
def test_unreadable_family_without_a_profile_is_left_as_before(tmp_path, monkeypatch):
    builder, entry, *_ = _pack(tmp_path, monkeypatch, loras=[["flux-one", 0.7], ["xl-style", 0.5]])
    builder._model_family_lookup = lambda name: None
    config = builder._config_manager._config
    config["txt2img"].update(model=flux_path.FLUX1)
    config.pop("backend_options", None)
    [record] = builder.build_jobs([entry])
    assert [tag.name for tag in record.lora_tags] == ["flux-one", "xl-style"]
    assert record.provenance.metadata["prompt_adaptation"]["adaptable"] is False
