"""IMG155: real NJR/JobService/SQLite/runner/Forge/executor/HTTP path with fake transport."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests
from PIL import Image, ImageDraw

from src.image_backends.forge_klein_readiness import HostMemorySnapshot
from src.image_backends.forge_zimage_profile import (
    SAMPLING_OPTIONS,
    ZIMAGE_BF16_PROFILE_V1,
    ZIMAGE_PROFILE_V2,
    ZIMAGE_PROFILE_V3,
)
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1 as P
from src.pipeline.adetailer_localized import encode_png
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.executor import Pipeline
from src.queue.job_model import JobStatus
from tests.helpers.fake_webui_transport import (
    GENERATION_PATHS,
    FakeResponse,
    FakeWebUITransport,
)
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.helpers.njr_queue_harness import run_njr_via_queue
from tests.integration.test_pr_img_116_klein_canonical_path import _client
from tests.tools.test_img_forge_100_acceptance_driver import canonical_context  # noqa: F401

EXACT_PROMPT = "A ceramic teapot,burnished copper, beside a café window."


@pytest.fixture(autouse=True)
def _no_physical_assets(monkeypatch):
    monkeypatch.setattr("src.image_backends.forge_webui_backend.read_host_memory", lambda: HostMemorySnapshot(34_000_000_000, 1, 0))
    monkeypatch.setattr("src.image_backends.forge_webui_backend.verify_zimage_assets", lambda profile, **kw: {
        "forge": {"revision": P.forge_revision},
        **{a.role: {"name": a.filename, "sha256": a.sha256, "verified": "sha256"} for a in profile.assets},
    })


def njr(**changes):
    data = {
        "model": P.transformer.filename, "sampler_name": "Euler", "scheduler": "Beta", "steps": 9,
        "cfg_scale": 1.0, "width": 1024, "height": 1024, "clip_skip": 1,
        "prompt_optimizer": {"enabled": False}, "distilled_cfg_scale": 9,
        "pipeline": {"apply_global_negative_txt2img": False, "apply_global_positive_txt2img": False},
        "global_positive_prompt": "", "global_negative_prompt": "", "global_prompt_policy_source": "frozen_njr",
        **changes.pop("config", {}),
    }
    return make_pipeline_njr(
        positive_prompt=changes.pop("positive_prompt", "A ceramic teapot on a wooden table."),
        base_model=P.transformer.filename,
        sampler_name="Euler", steps=9, cfg_scale=1, width=1024, height=1024, seed=424254,
        stage_chain=(make_stage_config("txt2img", model=P.transformer.filename, steps=9, cfg_scale=1,
                                       sampler_name="Euler", scheduler="Beta"),),
        config=data, backend_options={"image": {"backend_id": "forge_webui", "model_profile": P.reference()}},
        **changes,
    )


def transport(**kwargs):
    t = FakeWebUITransport(flavor="forge", checkpoint=P.transformer.filename, seed=424254,
                          modules=[{"model_name": a.filename, "filename": "/data/" + a.filename} for a in P.modules], **kwargs)
    t.options.update(SAMPLING_OPTIONS)
    return t


@pytest.mark.usefixtures("canonical_context")
def test_actual_post_and_history_use_the_exact_profile(tmp_path):
    t = transport()
    record = njr(positive_prompt=EXACT_PROMPT, config={"adaptive_refinement": {}})
    entry = run_njr_via_queue(record, _client(t), artifact_root=tmp_path)
    assert entry.status is JobStatus.COMPLETED, entry.error_message
    assert len(t.generation_calls) == 1
    payload = t.generation_calls[0][2]
    assert payload == {
        "prompt": EXACT_PROMPT, "negative_prompt": "", "seed": 424254,
        "steps": 9, "sampler_name": "Euler", "scheduler": "Beta", "cfg_scale": 1,
        "distilled_cfg_scale": 9.0, "width": 1024, "height": 1024, "batch_size": 1, "n_iter": 1,
        "send_images": True, "save_images": False,
    }
    assert t.generation_module_state == [sorted(a.filename for a in P.modules)]
    snapshot = entry.snapshot["normalized_job"]
    assert snapshot["workload"] == record.to_dict()["workload"]
    assert snapshot["workload"]["backend_options"]["image"]["model_profile"] == P.reference()
    variant = entry.result["variants"][0]
    evidence = variant["image_backend_metadata"]["zimage_profile"]
    assert evidence["model_profile"] == P.reference() and evidence["family"] == "z_image"
    assert evidence["asset_identity"]["forge"]["revision"] == P.forge_revision
    assert evidence["requested_parameters"]["distilled_cfg_scale"] == 9
    assert evidence["qualification_status"].endswith("INSTRUMENTATION_GAP")
    image_path = Path(variant["artifact"]["primary_path"])
    manifest_path = Path(variant["artifact"]["manifest_path"])
    assert manifest_path == image_path.parent / "manifests" / f"{image_path.stem}.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["zimage_effective_request"] == payload
    assert manifest["zimage_profile"]["model_profile"] == P.reference()
    assert manifest["zimage_profile"]["asset_identity"]["vae"]["sha256"] == P.vae.sha256
    assert manifest["zimage_selection"]["verified_before_dispatch"] is True


@pytest.mark.usefixtures("canonical_context")
def test_runtime_prompt_drift_refuses_before_generation(monkeypatch, caplog):
    monkeypatch.setattr(
        Pipeline, "_extract_prompt_patch_payload",
        staticmethod(lambda _: {"add_positive": ["gold trim"]}),
    )
    t = transport()
    entry = run_njr_via_queue(njr(positive_prompt=EXACT_PROMPT), _client(t))
    assert entry.status is JobStatus.FAILED
    assert t.generation_calls == []
    assert "prompt changed after admission" in caplog.text


@pytest.mark.usefixtures("canonical_context")
def test_adapted_promptpack_jobs_use_one_post_each_and_canonical_history(tmp_path, monkeypatch):
    from copy import deepcopy
    from dataclasses import replace

    from src.controller.submission_policy_v26 import SubmissionPolicy
    from tests.pipeline.test_zimage_compile_policy import _pack
    from tools.acceptance.img_forge_100_acceptance import _await_terminal, build_stack

    builder, template, path, original = _pack(
        tmp_path, monkeypatch, text="A (ceramic teapot:1.2) on a wooden table.",
        loras=[["adapter", 0.7]], positive_embeddings=[["token", 1]],
        negative_embeddings=[["negative-token", 1]], negative="blurry",
    )
    entries = []
    for seed in range(100, 104):
        entry = deepcopy(template)
        entry.config_snapshot = {"txt2img": {**builder._config_manager._config["txt2img"], "seed": seed}}
        entries.append(entry)
    records = builder.build_jobs(entries)
    records = [replace(record, output_plan=replace(record.output_plan, base_output_dir=str(tmp_path / "output")))
               for record in records]
    assert len(records) == 4 and len({record.job_id for record in records}) == 4
    assert all(record.images_per_prompt == 1 for record in records)
    t = transport()
    stack = build_stack(tmp_path / "state", tmp_path / "output", P.backend_id,
                        "http://127.0.0.1:7860", client=_client(t))
    try:
        accepted = stack.service.submit_njrs(records, SubmissionPolicy(start_when_idle=True))
        assert accepted == [record.job_id for record in records]
        for record in records:
            result = _await_terminal(stack.repository, record.job_id, 10)
            assert result.status is JobStatus.COMPLETED, result.error_message
            assert result.snapshot["normalized_job"] == record.to_dict()
            assert stack.repository.get_artifact_references(record.job_id)
        assert stack.repository.identities() == set(accepted)
        assert len(t.generation_calls) == 4
        for seed, (_, _, payload) in zip(range(100, 104), t.generation_calls, strict=True):
            assert payload["prompt"] == "A ceramic teapot on a wooden table."
            assert payload["negative_prompt"] == "" and payload["seed"] == seed
            assert payload["batch_size"] == payload["n_iter"] == 1
            assert payload["steps"] == 9 and payload["cfg_scale"] == 1
            assert payload["sampler_name"] == "Euler" and payload["scheduler"] == "Beta"
            assert payload["distilled_cfg_scale"] == 9
        assert path.read_bytes() == original
    finally:
        quiesced = stack.service.stop(timeout=5)
        if quiesced:
            stack.repository.close()
        assert quiesced


@pytest.mark.parametrize("change", [
    {"config": {"shift": 3}}, {"config": {"prompt_optimizer": {"enabled": True}}},
    {"config": {"global_positive_prompt": "extra"}}, {"config": {"enable_hr": True}},
    {"negative_prompt": "blurry"}, {"images_per_prompt": 2}, {"config": {"vae": "other"}},
])
def test_unsupported_immutable_work_fails_before_any_generation(change):
    t = transport()
    entry = run_njr_via_queue(njr(**change), _client(t))
    assert entry.status is JobStatus.FAILED
    assert not t.generation_calls


@pytest.mark.parametrize("change", [{"beta_dist_alpha": 0.9}, {"use_dynamic_shifting": True}])
def test_sampling_option_drift_is_refused_not_repaired(change):
    t = transport()
    t.options.update(change)
    entry = run_njr_via_queue(njr(), _client(t))
    assert entry.status is JobStatus.FAILED and not t.generation_calls
    for key, value in change.items():
        assert t.options[key] == value


def test_unconfirmed_modules_and_ambiguous_post_are_never_replayed():
    missing = transport(ignore_module_writes=True)
    entry = run_njr_via_queue(njr(), _client(missing))
    assert entry.status is JobStatus.FAILED and not missing.generation_calls
    ambiguous = transport(generation_error=requests.ReadTimeout("ambiguous response"))
    entry = run_njr_via_queue(njr(), _client(ambiguous))
    assert entry.status is JobStatus.FAILED
    assert len(ambiguous.generation_calls) == 1


def test_zimage_klein_and_sdxl_each_establish_their_own_module_baseline(monkeypatch):
    from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
    from tests.integration.test_pr_img_116_klein_canonical_path import _t2i_njr

    monkeypatch.setattr("src.image_backends.forge_webui_backend.verify_klein_assets", lambda *a, **kw: {})
    t = transport()
    t.modules.extend({"model_name": a.filename, "filename": "/data/" + a.filename} for a in KLEIN_PROFILE_V1.modules)
    t.checkpoint_files.update({name: "/data/" + name for name in
                               (P.transformer.filename, KLEIN_PROFILE_V1.transformer.filename, "sdxl.safetensors")})
    for i, record in enumerate((njr(), _t2i_njr(), njr(), make_pipeline_njr(
            job_id="sdxl-baseline", base_model="sdxl.safetensors",
            backend_options={"image": {"backend_id": "forge_webui"}}), njr())):
        entry = run_njr_via_queue(record, _client(t))
        assert entry.status is JobStatus.COMPLETED, (i, entry.error_message)
    assert t.generation_module_state == [
        sorted(a.filename for a in P.modules), sorted(a.filename for a in KLEIN_PROFILE_V1.modules),
        sorted(a.filename for a in P.modules), [], sorted(a.filename for a in P.modules),
    ]


def test_wrong_asset_or_pin_refuses_before_module_write_or_generation(monkeypatch):
    from src.image_backends.forge_zimage_profile import ZImageProfileError

    def refuse(*args, **kwargs):
        raise ZImageProfileError("served hash or source pin mismatched")

    monkeypatch.setattr("src.image_backends.forge_webui_backend.verify_zimage_assets", refuse)
    t = transport()
    entry = run_njr_via_queue(njr(), _client(t))
    assert entry.status is JobStatus.FAILED and not t.generation_calls
    assert not [b for m, p, b in t.calls if m == "POST" and p == "/sdapi/v1/options"]


# --- profile v2: txt2img then ADetailer in one job -------------------------------------------------------------------

LOCALIZED_PATH = "/stablenew/v1/adetailer/localized"


class _FaceTransport(FakeWebUITransport):
    """The Forge fake plus a txt2img picture big enough to refine and the companion's localized ADetailer endpoint."""

    @property
    def generation_calls(self):
        return [c for c in self.calls if c[0] == "POST" and c[1] in (*GENERATION_PATHS, LOCALIZED_PATH)]

    def _post(self, path, body):
        if path == "/sdapi/v1/txt2img":
            super()._post(path, body)  # record the request and the module state
            picture = encode_png(Image.new("RGB", (96, 72), "#445566"))
            return FakeResponse({"images": [picture], "info": json.dumps({"seed": self.seed, "all_seeds": [self.seed]})})
        if path != LOCALIZED_PATH:
            return super()._post(path, body)
        self.payloads[path].append(dict(body))
        face = Image.new("L", (96, 72), 0)
        ImageDraw.Draw(face).rectangle((30, 20, 60, 50), fill=255)
        return FakeResponse({
            "schema": body["schema"], "companion_version": "1.0.0", "adetailer_version": "26.2.0",
            "source": body["source"], "sampled": True, "image": encode_png(Image.new("RGB", (96, 72), "#998877")),
            "passes": [{"label": p["label"], "model": p["args"]["ad_model"], "mask_count": 1,
                        "masks": [encode_png(face)]} for p in body["passes"]],
        })


def face_transport(model=P.transformer.filename):
    t = _FaceTransport(flavor="forge", checkpoint=model, seed=424254,
                       modules=[{"model_name": a.filename, "filename": "/data/" + a.filename} for a in P.modules])
    t.options.update(SAMPLING_OPTIONS)
    return t


#: The owner's own ADetailer choices on top of arm C: a hands pass, weighted wording and a recipe the lock replaces.
OWNERS = {
    "enable_face_pass": True, "enable_hands_pass": True, "adetailer_prompt": "(detailed eyes:1.2)",
    "adetailer_steps": 28, "adetailer_cfg": 7.0, "adetailer_sampler": "DPM++ 2M Karras", "adetailer_denoise": 0.27,
}


def face_njr(profile=ZIMAGE_PROFILE_V2, **adetailer):
    """The GPU harness's arm C (``zimage_run_c.py``), through the real NJR builder."""

    record = build_cli_njr(
        prompt=EXACT_PROMPT, batch_size=1, run_name="zimage-face",
        config={
            "txt2img": {"model": profile.transformer.filename, "seed": 424254},
            "backend_options": {"image": {"backend_id": P.backend_id, "model_profile": profile.reference()}},
            "pipeline": {"adetailer_enabled": True},
            "adetailer": {"enabled": True, "adetailer_model": "face_yolov8n.pt", **adetailer},
        },
    )
    return record


@pytest.mark.usefixtures("canonical_context")
@pytest.mark.parametrize("adetailer,labels", [({}, ["face"]), (OWNERS, ["face", "hands"])], ids=["arm-c", "owners"])
@pytest.mark.parametrize("profile", [ZIMAGE_PROFILE_V2, ZIMAGE_BF16_PROFILE_V1], ids=["fp8", "full"])
def test_a_job_runs_txt2img_then_adetailer_under_the_locked_recipe(tmp_path, profile, adetailer, labels):
    model = profile.transformer.filename
    t = face_transport(model)
    record = face_njr(profile, **adetailer)
    assert record.stage_chain_labels == ["txt2img", "adetailer"]
    entry = run_njr_via_queue(record, _client(t), artifact_root=tmp_path)
    assert entry.status is JobStatus.COMPLETED, entry.error_message
    assert [path for _, path, _ in t.generation_calls] == ["/sdapi/v1/txt2img", LOCALIZED_PATH]
    first, second = (body for _, _, body in t.generation_calls)
    for payload in (first, second):
        assert (payload["steps"], payload["cfg_scale"], payload["sampler_name"], payload["scheduler"]) == (
            9, 1.0, "Euler", "Beta")
        assert payload["negative_prompt"] == "" and payload["seed"] == 424254
    # txt2img carries the profile's shift; the localized companion does not take one yet (recorded #602 follow-up).
    assert first["distilled_cfg_scale"] == 9.0
    assert [p["label"] for p in second["passes"]] == labels
    assert second["passes"][0]["args"]["ad_model"] == "face_yolov8n.pt"
    for args in (p["args"] for p in second["passes"]):
        assert (args["ad_steps"], args["ad_cfg_scale"], args["ad_sampler"], args["ad_scheduler"]) == (
            9, 1.0, "Euler", "Beta")
        assert args["ad_negative_prompt"] == ""
    modules = sorted(a.filename for a in P.modules)
    assert sorted(str(x).rsplit("/", 1)[-1] for x in t.options["forge_additional_modules"]) == modules
    assert t.options["sd_model_checkpoint"].startswith(model.rsplit(".", 1)[0])
    assert [v["stage"] for v in entry.result["variants"]] == ["txt2img", "adetailer"]
    detailed = entry.result["variants"][1]
    evidence = detailed["image_backend_metadata"]["zimage_profile"]
    assert evidence["model_profile"] == profile.reference() and evidence["transformer"]["name"] == model
    assert evidence["qualification_status"] == profile.qualification_status
    manifest = json.loads(Path(detailed["artifact"]["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["stage"] == "adetailer"


@pytest.mark.usefixtures("canonical_context")
def test_a_v1_job_with_adetailer_is_refused_before_any_generation(tmp_path):
    t = face_transport()
    entry = run_njr_via_queue(face_njr(P), _client(t), artifact_root=tmp_path)
    assert entry.status is JobStatus.FAILED
    assert t.generation_calls == []


# --- profile v3: pinned LoRAs ----------------------------------------------------------------------------------------

LORA = ZIMAGE_PROFILE_V3.loras[1]
LORA_PROMPT = f"{EXACT_PROMPT} <lora:{LORA.logical_name}:0.6>"


def lora_njr(*, adetailer: bool = False, prompt: str = LORA_PROMPT):
    return build_cli_njr(
        prompt=prompt, batch_size=1, run_name="zimage-lora",
        config={
            "txt2img": {"model": ZIMAGE_PROFILE_V3.transformer.filename, "seed": 424254},
            "backend_options": {"image": {"backend_id": P.backend_id, "model_profile": ZIMAGE_PROFILE_V3.reference()}},
            "pipeline": {"adetailer_enabled": adetailer},
            **({"adetailer": {"enabled": True, "adetailer_model": "face_yolov8n.pt"}} if adetailer else {}),
        },
    )


def _served(monkeypatch):
    """The served-bytes check has its own test (real files); here the fake Forge has no file to hash."""

    monkeypatch.setattr(
        "src.image_backends.forge_webui_backend.verify_zimage_loras",
        lambda profile, names, **kw: {name: {"sha256": LORA.sha256, "verified": "sha256"} for name in names},
    )


@pytest.mark.usefixtures("canonical_context")
@pytest.mark.parametrize("adetailer", [False, True], ids=["txt2img", "adetailer"])
def test_a_pinned_lora_reaches_forge_in_the_prompt_and_is_recorded(tmp_path, monkeypatch, adetailer):
    _served(monkeypatch)
    t = face_transport()
    entry = run_njr_via_queue(lora_njr(adetailer=adetailer), _client(t), artifact_root=tmp_path)
    assert entry.status is JobStatus.COMPLETED, entry.error_message
    first = t.generation_calls[0][2]
    assert first["prompt"] == LORA_PROMPT
    assert (first["steps"], first["cfg_scale"], first["sampler_name"], first["scheduler"]) == (9, 1.0, "Euler", "Beta")
    assert first["distilled_cfg_scale"] == 9.0 and first["negative_prompt"] == ""
    assert "alwayson_scripts" not in first and "override_settings" not in first
    if adetailer:  # the face pass inherits the job's prompt, tag included
        assert f"<lora:{LORA.logical_name}:0.6>" in t.generation_calls[1][2]["passes"][0]["args"]["ad_prompt"]
    for variant in entry.result["variants"]:
        evidence = variant["image_backend_metadata"]["zimage_profile"]
        assert evidence["model_profile"] == ZIMAGE_PROFILE_V3.reference()
        [block] = evidence["loras"]
        assert (block["name"], block["requested_weight"]) == (LORA.logical_name, 0.6)
        assert block["sha256"] == LORA.sha256


BOTH = ZIMAGE_PROFILE_V3.loras
BOTH_PROMPT = f"{EXACT_PROMPT} <lora:{BOTH[0].logical_name}:0.8> <lora:{BOTH[1].logical_name}:0.6>"


@pytest.mark.usefixtures("canonical_context")
@pytest.mark.parametrize("rejected", [None, BOTH[1].logical_name], ids=["applied", "second-not-applied"])
def test_two_pinned_loras_are_both_sent_recorded_and_checked(tmp_path, monkeypatch, rejected):
    _served(monkeypatch)
    monkeypatch.setattr(
        "src.image_backends.forge_webui_backend.ForgeWebUIImageBackend._lora_log_observation",
        staticmethod(lambda tag: {"consumed": tag.name != rejected}),
    )
    t = face_transport()
    entry = run_njr_via_queue(lora_njr(prompt=BOTH_PROMPT), _client(t), artifact_root=tmp_path)
    if rejected:
        assert entry.status is JobStatus.FAILED
        assert f"did not apply the LoRA '{rejected}'" in entry.error_message
        return
    assert entry.status is JobStatus.COMPLETED, entry.error_message
    assert t.generation_calls[0][2]["prompt"] == BOTH_PROMPT
    blocks = entry.result["variants"][0]["image_backend_metadata"]["zimage_profile"]["loras"]
    assert [(b["name"], b["requested_weight"], b["sha256"]) for b in blocks] == [
        (BOTH[0].logical_name, 0.8, BOTH[0].sha256),
        (BOTH[1].logical_name, 0.6, BOTH[1].sha256),
    ]


@pytest.mark.usefixtures("canonical_context")
def test_a_forge_that_does_not_serve_the_lora_refuses_before_generation(tmp_path):
    t = face_transport()  # lists no LoRA: Forge would skip the tag and generate without it
    entry = run_njr_via_queue(lora_njr(), _client(t), artifact_root=tmp_path)
    assert entry.status is JobStatus.FAILED
    assert f"exactly one LoRA named '{LORA.logical_name}'" in entry.error_message
    assert t.generation_calls == []


@pytest.mark.usefixtures("canonical_context")
def test_a_lora_forge_reports_as_not_applied_fails_the_job(tmp_path, monkeypatch):
    _served(monkeypatch)
    monkeypatch.setattr(
        "src.image_backends.forge_webui_backend.ForgeWebUIImageBackend._lora_log_observation",
        staticmethod(lambda tag: {"consumed": False, "line": "[LORA] LoRA mismatch"}),
    )
    entry = run_njr_via_queue(lora_njr(), _client(face_transport()), artifact_root=tmp_path)
    assert entry.status is JobStatus.FAILED and "did not apply the LoRA" in entry.error_message
