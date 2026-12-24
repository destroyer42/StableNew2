"""KLEIN9B-STALE-WARNING: the three measured FLUX.2 Klein base 9B files are known, and their request did not change.

``EXPECTED_WRITES`` and ``EXPECTED_REQUEST`` were captured from the code before this change (main at ca16ec57d), with the
same job on the same fake Forge. Every arm below must still send exactly that, whatever the file's hash says.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.api.webui_resource_service import WebUIResourceService
from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.generation_profiles.evidence_baseline import (
    KLEIN_BASE_9B_FP8_SHA256,
    KLEIN_BASE_9B_Q6_K_GGUF_SHA256,
    KLEIN_BASE_9B_Q8_0_GGUF_SHA256,
)
from src.gui_v2.model_policy_projection import project_model_selection
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.image_backends.image_backend_types import ImageExecutionRequest
from src.image_backends.model_policy import resolve_model_policy
from src.image_backends.model_policy_warnings import publish_shown_warnings, shown_warning_for
from src.image_backends.sdxl_target import OPERATIONS, TargetStatus, assess_sdxl_target
from src.queue.job_model import JobStatus
from tests.assets.flux_fixtures_130 import FTYPE_Q6_K, GGML_Q6_K, klein_table, write_gguf
from tests.helpers.fake_webui_transport import FakeWebUITransport
from tests.helpers.njr_queue_harness import run_njr_via_queue
from tests.integration.test_pr_img_models_150_readiness import (
    _client,
    _njr,
    flux_vae,
    qwen3_encoder,
    write_safetensors,
)

NINE_B = "flux-2-klein-base-9b-Q6_K.gguf"


@pytest.fixture(autouse=True)
def _no_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.pipeline.executor.collect_gpu_snapshot", lambda: None)


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    root = tmp_path / "models"
    for sub in ("Stable-diffusion", "text_encoder", "VAE"):
        (root / sub).mkdir(parents=True)
    return {
        "model": write_gguf(
            root / "Stable-diffusion" / NINE_B,
            klein_table("9b"),
            tensor_type=GGML_Q6_K,
            file_type=FTYPE_Q6_K,
        ),
        "encoder": write_safetensors(
            root / "text_encoder" / "qwen_3_8b.safetensors", qwen3_encoder(hidden=4096)
        ),
        "vae": write_safetensors(root / "VAE" / "flux2-vae.safetensors", flux_vae()),
    }


def _sent(files: dict[str, Path], *, selected: bool) -> tuple[list, list]:
    """The writes and the generation bodies of one 9B job, with local paths cut to file names."""

    transport = FakeWebUITransport(
        flavor="forge",
        checkpoint="other.safetensors",
        modules=[
            {"model_name": files[key].name, "filename": str(files[key])}
            for key in ("encoder", "vae")
        ],
        checkpoint_files={NINE_B: str(files["model"])},
    )
    transport.options["forge_additional_modules"] = (
        [str(files["encoder"]), str(files["vae"])] if selected else []
    )
    entry = run_njr_via_queue(_njr(NINE_B), _client(transport), timeout_seconds=60.0)
    assert entry.status is JobStatus.COMPLETED, entry.error_message
    root = json.dumps(str(files["model"].parent.parent))[1:-1]
    posts = [[path, body] for verb, path, body in transport.calls if verb == "POST"]
    clean = json.loads(json.dumps(posts, sort_keys=True, default=str).replace(root, "MODELS"))
    generated = [body for path, body in clean if path.endswith("txt2img")]
    return [item for item in clean if not item[0].endswith("txt2img")], generated


EXPECTED_WRITES = [
    [
        "/sdapi/v1/options",
        {"forge_additional_modules": ["qwen_3_8b.safetensors", "flux2-vae.safetensors"]},
    ]
]
EXPECTED_REQUEST = {
    "batch_size": 1,
    "cfg_scale": 4.0,
    "clip_skip": 2,
    "do_not_save_grid": True,
    "do_not_save_samples": True,
    "enable_hr": False,
    "height": 1024,
    "n_iter": 1,
    "negative_prompt": "malformed, bad quality, distorted, ugly, blurry, nsfw, nude, naked, explicit, "
    "sexual content, adult content, immodest",
    "prompt": "a lighthouse at dusk",
    "restore_faces": False,
    "sampler_name": "Euler",
    "scheduler": "Beta",
    "sd_model": NINE_B,
    "sd_vae": "Automatic",
    "seed": 424242,
    "seed_resize_from_h": -1,
    "seed_resize_from_w": -1,
    "steps": 20,
    "subseed": -1,
    "subseed_strength": 0.0,
    "tiling": False,
    "width": 1024,
}
FP8, Q6, Q8 = (
    KLEIN_BASE_9B_FP8_SHA256,
    KLEIN_BASE_9B_Q6_K_GGUF_SHA256,
    KLEIN_BASE_9B_Q8_0_GGUF_SHA256,
)
OLD_WORDS = ("NO-GO", "refuse", "2026-11", "PR-IMG-MODELS-151", "qualif")


def _hash_is(monkeypatch: pytest.MonkeyPatch, digest: str | None) -> None:
    monkeypatch.setattr(
        "src.assets.registry.AssetRegistry.verified_sha256", lambda self, path: digest
    )


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("digest", [None, "0" * 64, FP8, Q6, Q8])
def test_the_request_is_the_one_sent_before_this_change(files, monkeypatch, digest, selected):
    _hash_is(monkeypatch, digest)
    assert _sent(files, selected=selected) == (EXPECTED_WRITES, [EXPECTED_REQUEST])


@pytest.mark.parametrize("digest", [None, "0" * 64, FP8, Q6, Q8])
def test_only_an_untested_file_records_a_warning_on_the_result(files, monkeypatch, digest):
    _hash_is(monkeypatch, digest)
    transport = FakeWebUITransport(
        flavor="forge",
        checkpoint=NINE_B,
        modules=[
            {"model_name": files[k].name, "filename": str(files[k])} for k in ("encoder", "vae")
        ],
        checkpoint_files={NINE_B: str(files["model"])},
    )
    transport.options["forge_additional_modules"] = []
    backend = ForgeWebUIImageBackend()
    request = ImageExecutionRequest(
        backend_id="forge_webui",
        stage_name="txt2img",
        stage_config={},
        output_dir=Path("."),
        selected_model=NINE_B,
        job_id="nine",
        backend_options={"image": {"backend_id": "forge_webui"}},
    )
    backend._before_dispatch(SimpleNamespace(client=_client(transport)), request)

    known = digest in (FP8, Q6, Q8)
    assert ("nine" in backend._policy_warnings) is not known
    baseline = backend._module_baseline["nine"]
    assert (
        baseline["applied"] is False and baseline["module_choice"]["source"] == "structural_match"
    )
    assert baseline["reason"] == ("tested_model" if known else "unqualified_model_warning")


@pytest.mark.parametrize("digest", [None, "0" * 64, FP8, Q6, Q8])
def test_the_picker_and_the_phone_warn_only_for_an_untested_file(files, monkeypatch, digest):
    _hash_is(monkeypatch, digest)
    client = SimpleNamespace(
        get_models=lambda: [
            {"model_name": NINE_B, "title": NINE_B, "filename": str(files["model"])}
        ],
        get_vae_models=lambda: [],
    )
    root = files["model"].parent.parent.parent
    try:
        entries = WebUIResourceService(client=client, webui_root=str(root)).refresh_all()["models"]
        [picker] = [entry.picker for entry in entries]
        shown = shown_warning_for(NINE_B)  # the phone's catalogue and Queue read this same map
    finally:
        publish_shown_warnings({})

    if digest in (FP8, Q6, Q8):
        assert not picker.refusal and not picker.warning and shown is None
        assert picker.recognized  # so the picker adds no "(unverified)" either
    else:
        assert picker.warning and shown is not None and picker.refusal == shown.text()
        assert "has not been tested here" in shown.text() and "tried anyway" in shown.text()
        assert "StableNew picks the matching file" in shown.text()
        for old in ("NO-GO", "refuse", "2026-11", "PR-IMG-MODELS-151"):
            assert old not in shown.text()


class _Lookup:
    def __init__(self, digest: str | None) -> None:
        self._digest = digest

    def __call__(self, name: str) -> CompatibilityProfile:
        return CompatibilityProfile(
            CompatibilityStatus.RESOLVED, ModelFamily.FLUX, (), "flux2_klein_9b"
        )

    def verified_sha256(self, name: str) -> str | None:
        return self._digest


@pytest.mark.parametrize("digest", [FP8, Q6, Q8])
def test_the_details_of_a_tested_file_say_what_was_measured(digest):
    note = project_model_selection(NINE_B, "forge_webui", family_lookup=_Lookup(digest)).note
    assert "Forge" in note and "80 seconds" in note and "12 GB card" in note
    assert ("not compared" in note) is (digest != FP8)
    assert not any(old in note for old in OLD_WORDS)


def test_the_details_of_an_untested_file_are_calm():
    note = project_model_selection(NINE_B, "forge_webui", family_lookup=_Lookup(None)).note
    assert "has not been tested here" in note and "tried anyway" in note
    assert not any(old in note for old in OLD_WORDS[:4])


def test_a_tested_file_changes_only_words_in_its_policy():
    known = resolve_model_policy(NINE_B, family_lookup=_Lookup(FP8))
    unknown = resolve_model_policy(NINE_B, family_lookup=_Lookup(None))
    words = {"display_name": "", "note": "", "refusal": "", "tested_note": ""}
    assert replace(known, **words) == replace(unknown, **words)
    for operation in sorted(OPERATIONS):
        verdicts = {
            assess_sdxl_target(
                policy,
                model=NINE_B,
                operation=operation,
                backend_id="forge_webui",
                feature="ControlNet",
                observed=lambda *_args: 9,
            ).status
            for policy in (known, unknown)
        }
        assert verdicts == {TargetStatus.BLOCKED}  # completed runs never make it an SDXL checkpoint
