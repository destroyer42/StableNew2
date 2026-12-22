"""VIDEO-13A: RelayVSR upscale, FILM interpolation and Deflicker as opt-in finishing passes.

Fake ComfyUI, fake encodes, no weights, no GPU.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.video import comfy_finishing_passes as passes
from src.video.motion_rerun import intent_snapshot, rerun_form_state
from src.video.video_interpolation import normalize_interpolation_request
from src.video.workflow_admission import require_workflow_admission
from tests.video.test_pr_vid_wan_324_frames_out import (
    WAN_ID,
    _fake_export,
    _frames_backend,
    _frames_request,
    _FramesComfy,
)
from tests.video.test_vid_finish_njr import _queue, _recorded, _stage, _warnings

BACKEND = "src.video.comfy_workflow_backend"
STAGE = "src.video.comfy_finishing_stage"
BUILDER = "src.video.video_workflow_njr_builder"
RELAY = {"upscale": True, "upscale_method": "relayvsr"}
FILM = {"enabled": True, "method": "film", "multiplier": 2}


def _graphs() -> dict[str, dict[str, Any]]:
    return {
        passes.RELAYVSR_PASS.pass_id: passes.build_relayvsr_prompt(
            "v", seed=0, filename_prefix="p"
        ),
        passes.FILM_PASS.pass_id: passes.build_film_prompt("v", multiplier=2, filename_prefix="p"),
        passes.DEFLICKER_PASS.pass_id: passes.build_deflicker_prompt(
            "v", guide_name="g", filename_prefix="p"
        ),
    }


ALL_PASSES = (passes.RELAYVSR_PASS, passes.FILM_PASS, passes.DEFLICKER_PASS)


# ----------------------------------------------------------------------- graphs and pins


@pytest.mark.parametrize("finishing_pass", ALL_PASSES, ids=lambda p: p.pass_id)
def test_each_graph_uses_exactly_the_declared_core_nodes_and_is_pinned(finishing_pass) -> None:
    graph = _graphs()[finishing_pass.pass_id]

    assert {node["class_type"] for node in graph.values()} == set(finishing_pass.nodes)
    for node in graph.values():
        for value in node["inputs"].values():
            if isinstance(value, list):
                assert value[0] in graph
    blob = json.dumps(
        {"graph": graph, "files": [asdict(item) for item in finishing_pass.files]},
        sort_keys=True,
        separators=(",", ":"),
    )
    assert hashlib.sha256(blob.encode()).hexdigest() == finishing_pass.pinned_digest
    for item in finishing_pass.files:
        assert len(item.sha256) == 64 and int(item.sha256, 16) >= 0 and item.size > 0


def test_relayvsr_samples_one_step_and_decodes_against_the_source_frames() -> None:
    graph = _graphs()[passes.RELAYVSR_PASS.pass_id]
    sampler = graph["6"]["inputs"]

    assert (sampler["steps"], sampler["cfg"], sampler["denoise"]) == (1, 1.0, 1.0)
    assert sampler["positive"] == sampler["negative"] == ["4", 0]
    assert sampler["latent_image"] == ["4", 1]
    assert graph["7"]["inputs"]["images"] == ["2", 0]


def test_the_deflicker_guide_is_optional() -> None:
    graph = passes.build_deflicker_prompt("v", filename_prefix="p")

    assert "guide" not in graph["4"]["inputs"] and "6" not in graph


# ----------------------------------------------------------------------- install check


def _install(root: Path, finishing_pass) -> SimpleNamespace:
    for relative, node_ids in finishing_pass.core_nodes:
        source = root / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("\n".join(f'node_id="{name}",' for name in node_ids), encoding="utf-8")
    return SimpleNamespace(command=("python", "main.py"), working_dir=str(root))


def test_the_install_check_names_a_missing_node_file_and_wrong_size(tmp_path: Path) -> None:
    pinned = passes.DEFLICKER_PASS.files[0]
    small = passes.FinishingPass(
        **{
            **passes.DEFLICKER_PASS.__dict__,
            "files": (passes.PassFile(pinned.folder, pinned.name, 4, pinned.sha256, "r"),),
        }
    )
    config = _install(tmp_path, small)

    assert "model file missing" in passes.pass_install_issues(small, config)[0]
    model = tmp_path / "models" / "optical_flow" / pinned.name
    model.parent.mkdir(parents=True)
    model.write_bytes(b"12")
    assert "wrong size" in passes.pass_install_issues(small, config)[0]
    model.write_bytes(b"1234")
    assert passes.pass_install_issues(small, config) == ()
    (tmp_path / "comfy_extras" / "nodes_void.py").write_text("", encoding="utf-8")
    assert "OpticalFlowLoader" in passes.pass_install_issues(small, config)[0]


# ----------------------------------------------------------------------- Queue


@pytest.fixture
def installed(monkeypatch) -> None:
    monkeypatch.setattr(f"{BUILDER}.configured_pass_issues", lambda _pass: ())
    monkeypatch.setattr(f"{BUILDER}.configured_upscale_issues", lambda: ())
    monkeypatch.delenv("STABLENEW_RIFE_EXE", raising=False)
    monkeypatch.setenv("PATH", "")


def _record(njr: Any, stage: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(
        config={"video_workflow": stage},
        stage_chain_labels=["video_workflow"],
        stage_chain=(),
        input_image_paths=njr.input_image_paths,
    )


def test_each_option_is_frozen_with_its_pass_and_warned_about(tmp_path: Path, installed) -> None:
    njr = _queue(tmp_path, finishing={**RELAY, "deflicker": True}, interpolation=dict(FILM))
    stage = _stage(njr)

    assert stage["finishing"]["upscale"] == passes.frozen_pass(
        passes.RELAYVSR_PASS, scale=2, seed=7
    )
    assert stage["finishing"]["deflicker"] == passes.frozen_pass(passes.DEFLICKER_PASS)
    assert stage["interpolation"] == {
        "enabled": True,
        "method": "film",
        "multiplier": 2,
        **passes.frozen_pass(passes.FILM_PASS),
    }
    assert _recorded(njr)["finishing"] == stage["finishing"]
    codes = _warnings(njr)
    assert codes.count("video_finishing_experimental") == 2
    assert codes.count("video_upscale_experimental") == 1
    require_workflow_admission(_record(njr, stage))
    stage["finishing"]["deflicker"]["experimental_opt_in"] = False
    with pytest.raises(ValueError, match="opt-in"):
        require_workflow_admission(_record(njr, stage))


def test_the_defaults_stay_seedvr2_and_rife(tmp_path: Path, installed) -> None:
    njr = _queue(
        tmp_path, finishing={"upscale": True}, interpolation={"enabled": True, "multiplier": 2}
    )
    stage = _stage(njr)

    assert stage["finishing"]["upscale"]["pass_id"] == "seedvr2_3b_int8_upscale_2x"
    assert "deflicker" not in stage["finishing"]
    assert "method" not in stage["interpolation"]
    assert passes.requested_passes(stage) == []


@pytest.mark.parametrize(
    "overrides",
    [{"finishing": RELAY}, {"finishing": {"deflicker": True}}, {"interpolation": FILM}],
    ids=["relayvsr", "deflicker", "film"],
)
def test_a_missing_model_refuses_at_queue(
    tmp_path: Path, monkeypatch, installed, overrides
) -> None:
    monkeypatch.setattr(
        f"{BUILDER}.configured_pass_issues", lambda _pass: ("model file missing: x",)
    )

    with pytest.raises(ValueError, match="model file missing: x.*Nothing was queued"):
        _queue(tmp_path, **overrides)


def test_an_unknown_interpolation_method_is_refused() -> None:
    with pytest.raises(ValueError):
        normalize_interpolation_request({"enabled": True, "method": "other"})


def test_rerun_with_tweaks_keeps_the_chosen_methods(tmp_path: Path, installed) -> None:
    njr = _queue(tmp_path, finishing={**RELAY, "deflicker": True}, interpolation=dict(FILM))

    form = rerun_form_state(intent_snapshot(njr))

    assert form["finishing"]["upscale_method"] == "relayvsr"
    assert form["finishing"]["deflicker"] is True
    assert form["interpolation"]["method"] == "film"


# ----------------------------------------------------------------------- backend


class _PassComfy(_FramesComfy):
    """The workflow's prompt, then one prompt per finishing pass, each saving its own frames."""

    def __init__(self, tmp: Path, *, fail: str = "") -> None:
        super().__init__(tmp)
        self.fail = fail
        self.uploads: list[str] = []
        for finishing_pass in ALL_PASSES:
            for name in finishing_pass.nodes:
                self.info.setdefault(name, {"input": {"required": {}}})

    def upload_image(self, path, **_kw):
        self.uploads.append(Path(path).name)
        return {"name": Path(path).name, "subfolder": ""}

    def queue_prompt(self, payload, **_kw):
        self.queued.append(payload)
        return {"prompt_id": f"p-{len(self.queued)}"}

    def get_history(self, prompt_id=None, **_kw):
        if prompt_id == "p-1":
            return super().get_history(prompt_id)
        graph = self.queued[int(prompt_id.split("-")[1]) - 1]["prompt"]
        save = next(n for n in graph.values() if n["class_type"] == "SaveImage")
        kind = save["inputs"]["filename_prefix"].split("/")[-1].split("_")[0]
        if kind == self.fail:
            raise RuntimeError("out of memory")
        count = 5 if kind == "film" else 3
        images = [
            {"filename": f"{kind}_job_{n:05d}_.png", "subfolder": "stablenew", "type": "output"}
            for n in range(1, count + 1)
        ]
        return {
            prompt_id: {
                "outputs": {"9": {"images": images}},
                "status": {"status_str": "success", "completed": True},
            }
        }

    def download_view(self, filename, destination, **_kw):
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (16, 16)).save(destination)
        return Path(destination)


@pytest.fixture
def backend_fakes(monkeypatch) -> dict[str, list]:
    seen: dict[str, list] = {"encodes": [], "lossless": []}
    monkeypatch.delenv("STABLENEW_RIFE_EXE", raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr("src.video.frames_out.export_image_sequence_video", _fake_export)

    def _export(**kwargs):
        seen["encodes"].append(kwargs)
        return _fake_export(**kwargs)

    def _lossless(frames, work_dir, *, name, **_kw):
        seen["lossless"].append((name, [Path(f).name for f in frames]))
        target = Path(work_dir) / f"{name}.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"lossless")
        return target

    monkeypatch.setattr(f"{STAGE}.export_image_sequence_video", _export)
    monkeypatch.setattr(f"{STAGE}.encode_lossless_input", _lossless)
    monkeypatch.setattr(f"{STAGE}.pass_install_issues", lambda _pass, _config: ())
    monkeypatch.setattr(f"{BACKEND}.write_video_container_metadata", lambda *_a, **_k: True)
    # The fake clips are not real video.
    monkeypatch.setattr(f"{STAGE}.clip_is_usable", lambda path: Path(path).is_file())
    return seen


def _stage_config(*, relay: bool = False, deflicker: bool = False, film: bool = False) -> dict:
    config: dict[str, Any] = {}
    finishing: dict[str, Any] = {}
    if relay:
        finishing["upscale"] = passes.frozen_pass(passes.RELAYVSR_PASS, scale=2, seed=7)
    if deflicker:
        finishing["deflicker"] = passes.frozen_pass(passes.DEFLICKER_PASS)
    if finishing:
        config["finishing"] = finishing
    if film:
        config["interpolation"] = {**FILM, **passes.frozen_pass(passes.FILM_PASS)}
    return config


def _run(tmp_path: Path, client: _PassComfy, config: dict):
    result = _frames_backend(client).execute(None, _frames_request(tmp_path, **config))
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    return result, manifest


def test_the_three_passes_chain_and_only_the_last_clip_is_primary(
    tmp_path: Path, backend_fakes
) -> None:
    client = _PassComfy(tmp_path)

    result, manifest = _run(tmp_path, client, _stage_config(relay=True, deflicker=True, film=True))

    run = tmp_path / "run"
    stem = f"{WAN_ID}_job-1"
    final = run / f"{stem}_upscaled_deflickered_smooth.mp4"
    assert result.primary_path == str(final)
    assert manifest["artifact"]["retained_paths"] == [str(run / f"{stem}.mp4")]
    assert [name for name, _frames in backend_fakes["lossless"]] == [
        "stablenew_upscale_job-1",
        "stablenew_deflicker_job-1",
        "stablenew_deflicker_guide_job-1",
        "stablenew_film_job-1",
    ]
    # Deflicker reads the upscaled frames and is guided by the native ones; FILM reads the deflickered ones.
    by_name = dict(backend_fakes["lossless"])
    assert by_name["stablenew_deflicker_job-1"][0].startswith("upscale_")
    assert by_name["stablenew_deflicker_guide_job-1"][0].startswith("wan22_")
    assert by_name["stablenew_film_job-1"][0].startswith("deflicker_")
    # RIFE's frame count and rate: the last frame is held once.
    encode = backend_fakes["encodes"][-1]
    assert encode["fps"] == 48 and len(encode["image_paths"]) == 6
    assert encode["image_paths"][-1] == encode["image_paths"][-2]
    assert manifest["upscale"]["pass_id"] == passes.RELAYVSR_PASS.pass_id
    assert manifest["deflicker"]["guided_by_source_frames"] is True
    assert manifest["interpolation"]["method"] == "film"
    assert not (run / f"{stem}_upscale_work").exists()
    assert result.backend_metadata["runtime_release"]


def test_deflicker_alone_guides_itself(tmp_path: Path, backend_fakes) -> None:
    client = _PassComfy(tmp_path)

    result, manifest = _run(tmp_path, client, _stage_config(deflicker=True))

    assert result.primary_path.endswith(f"{WAN_ID}_job-1_deflickered.mp4")
    assert manifest["deflicker"]["guided_by_source_frames"] is False
    assert "guide" not in client.queued[1]["prompt"]["4"]["inputs"]


def test_a_failed_film_pass_keeps_the_clip_unsmoothed(tmp_path: Path, backend_fakes) -> None:
    client = _PassComfy(tmp_path, fail="film")

    result, manifest = _run(tmp_path, client, _stage_config(film=True))

    assert result.primary_path.endswith(f"{WAN_ID}_job-1.mp4")
    assert "out of memory" in manifest["interpolation_error"]
    assert not (tmp_path / "run" / f"{WAN_ID}_job-1_upscale_work").exists()


def test_a_failed_deflicker_keeps_the_clip(tmp_path: Path, backend_fakes) -> None:
    client = _PassComfy(tmp_path, fail="deflicker")

    result, manifest = _run(tmp_path, client, _stage_config(deflicker=True))

    assert result.primary_path.endswith(f"{WAN_ID}_job-1.mp4")
    assert "out of memory" in manifest["deflicker_error"]
    assert "deflicker" not in manifest


def test_a_comfy_without_the_node_fails_before_the_workflow_is_queued(
    tmp_path: Path, backend_fakes
) -> None:
    client = _PassComfy(tmp_path)
    del client.info["VideoDeflicker"]

    with pytest.raises(RuntimeError, match="VideoDeflicker"):
        _run(tmp_path, client, _stage_config(deflicker=True))
    assert client.queued == []


def test_frozen_knobs_reach_the_node_inputs_and_no_knob_changes_nothing(
    tmp_path: Path, backend_fakes
) -> None:
    # VIDEO-13-JOB-INPUTS: a frozen block with no knob queues the default graph (no key added).
    plain = _PassComfy(tmp_path)
    _run(tmp_path, plain, _stage_config(deflicker=True))
    assert plain.queued[1]["prompt"]["4"]["inputs"] == {
        "optical_flow": ["3", 0],
        "images": ["2", 0],
        "strength": 1.0,
        "direction": "bidirectional",
        "threshold": 0.1,
    }
    tuned_config = _stage_config(deflicker=True)
    tuned_config["finishing"]["deflicker"].update(strength=5.0, direction="forward", threshold=0.3)
    tuned = _PassComfy(tmp_path)
    _run(tmp_path, tuned, tuned_config)
    inputs = tuned.queued[1]["prompt"]["4"]["inputs"]
    assert (inputs["strength"], inputs["direction"], inputs["threshold"]) == (5.0, "forward", 0.3)
    relay_config = _stage_config(relay=True)
    relay_config["finishing"]["upscale"]["detail"] = 0.4
    relay = _PassComfy(tmp_path)
    _run(tmp_path, relay, relay_config)
    assert relay.queued[1]["prompt"]["7"]["inputs"]["detail"] == 0.4


def test_a_frozen_knob_outside_the_node_range_never_runs_the_pass(
    tmp_path: Path, backend_fakes
) -> None:
    config = _stage_config(deflicker=True)
    config["finishing"]["deflicker"]["threshold"] = 7
    client = _PassComfy(tmp_path)
    _result, manifest = _run(tmp_path, client, config)

    assert "threshold" in manifest["deflicker_error"] and "deflicker" not in manifest
    assert len(client.queued) == 1  # only the video itself


def test_job_input_knobs_are_frozen_into_their_pass_and_a_bad_one_queues_nothing(
    tmp_path: Path, installed
) -> None:
    njr = _queue(
        tmp_path,
        finishing={
            **RELAY,
            "upscale_detail": 0.5,
            "deflicker": True,
            "deflicker_strength": 2,
            "deflicker_direction": "forward",
        },
    )
    block = _stage(njr)["finishing"]
    assert block["upscale"] == passes.frozen_pass(passes.RELAYVSR_PASS, scale=2, seed=7, detail=0.5)
    assert block["deflicker"] == passes.frozen_pass(
        passes.DEFLICKER_PASS, strength=2.0, direction="forward"
    )
    with pytest.raises(ValueError, match="strength"):
        _queue(tmp_path, finishing={"deflicker": True, "deflicker_strength": 101})
