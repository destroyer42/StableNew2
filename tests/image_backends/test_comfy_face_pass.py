"""COMFY-FACEPASS row 5: the face and hand pass on ComfyUI (CPU only: no ComfyUI, socket, model, detector file or GPU)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from src.controller.runtime_state import CancellationError
from src.image_backends import ImageBackendRegistry, build_default_image_backend_registry
from src.image_backends.comfy_face_pass import (
    FacePassError,
    latent_mask,
    require_detector_files,
    turned_black,
    validate_face_pass,
)
from src.image_backends.comfy_image_graphs import SDXL_I2I, SDXL_I2I_MASKED, ComfyImageGraphError
from src.image_backends.comfy_sdxl_img2img import SdxlImg2ImgError, runs_sdxl_img2img
from src.image_backends.comfy_sdxl_profile import SdxlComfyError, validate_sdxl_comfy_njr
from src.image_backends.comfy_sdxl_prompts import PROMPT_STEPS_KEY, PROMPT_STEPS_VERSION
from src.pipeline import image_admission
from src.pipeline.executor import Pipeline
from src.pipeline.face_pass_detector import Detection, DetectorUnavailable, load_specs
from src.pipeline.global_prompt_policy import apply_global_prompt_policy
from src.pipeline.image_engine_choice import followup_engine
from src.pipeline.njr_core_v26 import StageConfig
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.reprocess_builder import ReprocessJobBuilder
from src.pipeline.stages.adetailer_request import resolve_prompts
from src.services.runtime_warm_hold import RuntimeWarmHold
from tests.helpers.comfy_image_fakes import Token
from tests.image_backends.test_comfy_sdxl_backend_381 import (
    CKPT,
    SDXL_LOOKUP,
    make_backend,
    request,
)
from tests.image_backends.test_comfy_sdxl_img2img import Client as Img2ImgClient
from tests.image_backends.test_comfy_sdxl_img2img import _slots

pytest.importorskip("cv2")
pytestmark = pytest.mark.usefixtures("isolated_cwd")

SIZE = (1024, 768)
COMFY = {"image": {"backend_id": "comfyui"}}
FACE, HAND = "face_yolov8n.pt", "hand_yolov8n.pt"
ONE = [Detection((400.0, 200.0, 560.0, 400.0), 0.9)]
THREE = [
    Detection((100.0, 100.0, 220.0, 240.0), 0.9),
    Detection((420.0, 120.0, 560.0, 280.0), 0.8),
    Detection((760.0, 110.0, 880.0, 250.0), 0.7),
]
HANDS = [Detection((300.0, 560.0, 400.0, 660.0), 0.6)]


class Client(Img2ImgClient):
    """Answers with a picture of the size of the crop it was given, in a new colour per prompt."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        nodes = ("LoadImageMask", "SetLatentNoiseMask")
        self.info.update({name: {"input": {"required": {}}} for name in nodes})
        self.pictures: dict[str, Image.Image] = {}
        self.fail_at: int | None = None
        self.black_at: int | None = None

    def upload_image(self, path: Any, *, expected_sha256: str | None = None) -> dict:
        with Image.open(path) as image:
            self.pictures[Path(path).name] = image.copy()
        return super().upload_image(path, expected_sha256=expected_sha256)

    def queue_prompt(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.fail_at == len(self.payloads):
            raise RuntimeError("boom")
        return super().queue_prompt(payload)

    def download_view(self, filename: str, destination: Any, **kw: Any) -> Path:
        crop = self.pictures[self.payloads[-1]["prompt"]["40"]["inputs"]["image"]]
        self.image_size = crop.size
        target = super().download_view(filename, destination, **kw)
        if self.black_at == len(self.payloads) - 1:
            Image.new("RGB", crop.size).save(target)
        return target


class Detectors:
    """``load_detector`` with scripted boxes per model; remembers what each one was shown."""

    def __init__(self, **boxes: list[Detection]) -> None:
        self.boxes = {FACE: boxes.get("face", []), HAND: boxes.get("hands", [])}
        self.seen: list[tuple[str, np.ndarray]] = []
        self.on_detect: Any = lambda: None

    def __call__(self, model: str) -> Any:
        def detect(rgb: np.ndarray, confidence: float) -> list[Detection]:
            assert confidence > 0
            self.seen.append((model, rgb.copy()))
            self.on_detect()
            return self.boxes[model]

        return SimpleNamespace(spec=load_specs()[model], detect=detect)


def _picture(tmp_path: Path, **save: Any) -> Path:
    path = tmp_path / "input.png"
    noise = np.random.default_rng(3).integers(0, 255, (SIZE[1], SIZE[0], 3), dtype=np.uint8)
    Image.fromarray(noise).save(path, **save)
    return path


def _settings(**changes: Any) -> dict[str, Any]:
    return {
        "adetailer_execution_mode": "localized_only",
        "enable_face_pass": True,
        "enable_hands_pass": False,
        "adetailer_model": FACE,
        "adetailer_hands_model": HAND,
        "adetailer_steps": 20,
        "adetailer_denoise": 0.4,
        "adetailer_cfg": 5.5,
        "adetailer_sampler": "Euler a",
        "adetailer_prompt": "a calm face",
        "adetailer_negative_prompt": "blurry",
        **changes,
    }


class Run:
    """One backend with a fake ComfyUI and scripted detectors."""

    def __init__(self, tmp_path: Path, *, client: Client | None = None, **kw: Any) -> None:
        boxes = {key: kw.pop(key) for key in ("face", "hands") if key in kw}
        self.tmp_path = tmp_path
        self.client = client or Client()
        self.backend, _, self.manager, self.transition = make_backend(
            tmp_path, client=self.client, **kw
        )
        self.detectors = Detectors(**boxes)
        self.backend._face_detector_loader = self.detectors
        self.picture = _picture(tmp_path)
        self.before = self.picture.read_bytes()

    def execute(self, settings: dict[str, Any] | None = None, **changes: Any) -> Any:
        changes.setdefault("stage_chain", ("adetailer",))
        changes.setdefault("prompt", "a castle on a hill")
        changes.setdefault("input_image_path", self.picture)
        return self.backend.execute(
            Pipeline(Mock(), Mock()),
            request(
                self.tmp_path,
                stage_name="adetailer",
                stage_config=settings or _settings(),
                output_dir=self.tmp_path / "run" / "adetailer",
                image_name="adetailer_p01",
                **changes,
            ),
        )

    def assert_nothing_published(self) -> None:
        assert self.picture.read_bytes() == self.before
        assert not [path for path in (self.tmp_path / "run").rglob("*") if path.is_file()]
        assert not list((self.tmp_path / "jobs").iterdir())


# -- the graph -----------------------------------------------------------------------------------------------------


def test_the_masked_graph_is_pinned_and_adds_only_the_mask() -> None:
    assert SDXL_I2I_MASKED.template_sha256 == PINNED
    plain, masked = SDXL_I2I.build(_slots()), SDXL_I2I_MASKED.build(_slots(mask_image="mask.png"))
    assert masked.pop("41")["class_type"] == "LoadImageMask"
    assert masked.pop("42")["inputs"]["samples"] == ["6", 0]
    masked["7"]["inputs"]["latent_image"] = ["6", 0]
    assert masked == plain
    for graph, slots in ((SDXL_I2I, _slots(mask_image="m.png")), (SDXL_I2I_MASKED, _slots())):
        with pytest.raises(ComfyImageGraphError, match="mask"):
            graph.build(slots)


PINNED = "bcf0cf0095d2cd98fa608f2811ec87d87e77a38a4a347a720125163c3bae1f08"


# -- runs ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("boxes", [ONE, THREE], ids=["one", "three"])
def test_every_mask_is_redrawn_and_nothing_else_changes(tmp_path: Path, boxes: list) -> None:
    run = Run(tmp_path, face=boxes)
    result = run.execute()

    prompts = [payload["prompt"] for payload in run.client.payloads]
    assert len(prompts) == len(boxes)
    assert [p["7"]["inputs"]["noise_seed"] for p in prompts] == [
        1234 + index for index in range(len(boxes))
    ]
    # Forge's start step for 20 steps at 0.4; the mask is black and white at latent size.
    assert {p["7"]["inputs"]["start_at_step"] for p in prompts} == {11}
    for prompt in prompts:
        crop = run.client.pictures[prompt["40"]["inputs"]["image"]]
        mask = run.client.pictures[prompt["41"]["inputs"]["image"]]
        assert mask.size == (crop.width // 8, crop.height // 8)
        assert set(np.unique(np.asarray(mask))) == {0, 255}
        assert prompt["4"]["inputs"]["text"] == "a calm face"

    published = Path(result.output_paths[0])
    with Image.open(published) as image, Image.open(run.picture) as original:
        changed = (np.asarray(image) != np.asarray(original)).any(axis=2)
    allowed = np.zeros_like(changed)
    record = result.raw_result["comfy_facepass"]
    for mask in record["passes"][0]["masks"]:
        left, top, right, bottom = mask["crop_box"]
        allowed[top:bottom, left:right] = True
    assert changed.any() and not (changed & ~allowed).any()
    for box in boxes:
        x, y = int(box.box[0] + box.box[2]) // 2, int(box.box[1] + box.box[3]) // 2
        assert changed[y - 5 : y + 5, x - 5 : x + 5].any()
    assert run.picture.read_bytes() == run.before
    assert run.manager.stops == 1 and not list((tmp_path / "jobs").iterdir())


@pytest.mark.parametrize("own", [True, False], ids=["own texts", "the job's texts"])
def test_the_face_gets_the_optimizer_but_no_global_words_marked_or_not(
    tmp_path: Path, own: bool
) -> None:
    text, negative = "soft light, calm face, masterpiece, soft light", "blurry, dust, blurry"
    settings = _settings(
        adetailer_prompt=text if own else "", adetailer_negative_prompt=negative if own else ""
    )
    config = apply_global_prompt_policy(
        {},
        positive_enabled=True,
        positive_text="sharp focus",
        negative_enabled=True,
        negative_text="lowres",
    )
    forge = resolve_prompts(Pipeline(Mock(), Mock()), {**settings, **config}, text, negative)
    assert (forge.positive, forge.negative) != (text, negative)
    assert "sharp focus" not in forge.positive and "lowres" not in forge.negative
    for folder, metadata in (("marked", {PROMPT_STEPS_KEY: PROMPT_STEPS_VERSION}), ("older", {})):
        (tmp_path / folder).mkdir()
        run = Run(tmp_path / folder, face=ONE)
        run.execute(
            dict(settings),
            prompt="a castle on a hill" if own else text,
            negative_prompt="lowres" if own else negative,
            execution_config=config,
            context_metadata={"provenance": metadata},
        )
        graph = run.client.payloads[0]["prompt"]
        sent = (graph["4"]["inputs"]["text"], graph["5"]["inputs"]["text"])
        assert sent == (forge.positive, forge.negative)


def test_the_record_names_the_boxes_the_detector_and_every_prompt(tmp_path: Path) -> None:
    run = Run(tmp_path, face=THREE)
    result = run.execute(_settings(ad_mask_k_largest=2))
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    record = manifest["comfy_facepass"]
    spec = load_specs()[FACE]
    assert record["companion_version"] == "comfy-facepass/1"
    assert record["detectors"][FACE]["source_sha256"] == spec.source_sha256
    assert record["detectors"][FACE]["converted_sha256"] == spec.converted_sha256
    (entry,) = record["passes"]
    assert [box["kept"] for box in entry["boxes"]].count(True) == len(run.client.payloads)
    for mask, payload in zip(entry["masks"], run.client.payloads, strict=True):
        text = json.dumps(payload["prompt"], sort_keys=True, separators=(",", ":"))
        assert mask["prompt_id"] == payload["prompt_id"]
        assert len(mask["submitted_graph_sha256"]) == 64 and text
        assert (mask["start_step"], mask["steps_run"]) == (11, 9)
    assert record["floors"] and record["lease"] and record["assets"]["checkpoint"]
    assert "a calm face" not in json.dumps(record)
    assert manifest["adetailer_localized"]["preservation"]["verified"] is True
    face = manifest["adetailer_effectiveness"]["detection"]["face"]
    assert (face["status"], face["count"]) == ("observed", 3)


@pytest.mark.parametrize("black_at", [0, 2])
def test_a_black_redraw_is_refused_and_nothing_is_published(tmp_path: Path, black_at: int) -> None:
    """A checkpoint with damaged weights gives NaN, which ComfyUI saves as black."""

    run = Run(tmp_path, face=THREE)
    run.client.black_at = black_at
    with pytest.raises(Exception, match=rf"black face redraw \(mask {black_at + 1}\)"):
        run.execute()
    assert len(run.client.payloads) == black_at + 1
    run.assert_nothing_published()


def test_a_face_that_was_dark_before_is_not_a_black_redraw() -> None:
    dark, mask = Image.new("RGB", (64, 64)), Image.new("L", (8, 8), 255)
    grey = Image.new("RGB", (64, 64), (90, 90, 90))
    assert turned_black(grey, dark, mask)
    assert not turned_black(dark, dark, mask)
    assert not turned_black(grey, dark, Image.new("L", (8, 8)))


def test_no_mask_sends_nothing_and_keeps_the_input_picture(tmp_path: Path) -> None:
    run = Run(tmp_path)
    result = run.execute()
    assert result.raw_result["skipped"] is True
    assert result.raw_result["skip_reason"] == "no eligible face or hand mask"
    assert Path(result.primary_path) == run.picture
    assert run.client.payloads == [] and run.transition.targets == [] and run.manager.starts == 0
    assert result.raw_result["comfy_facepass"]["passes"][0]["boxes"] == []
    run.assert_nothing_published()


def test_both_passes_run_in_order_and_the_hands_see_the_new_face(tmp_path: Path) -> None:
    run = Run(tmp_path, face=ONE, hands=HANDS)
    result = run.execute(_settings(enable_hands_pass=True))
    assert [name for name, _ in run.detectors.seen] == [FACE, HAND]
    first, second = (picture for _, picture in run.detectors.seen)
    assert (first != second).any()
    # Both passes start again at the job's seed.
    assert [p["prompt"]["7"]["inputs"]["noise_seed"] for p in run.client.payloads] == [1234, 1234]
    passes = result.raw_result["comfy_facepass"]["passes"]
    assert [entry["label"] for entry in passes] == ["face", "hands"]
    assert run.manager.starts == 1 and run.manager.stops == 1


def test_both_passes_off_is_a_skip(tmp_path: Path) -> None:
    run = Run(tmp_path, face=ONE)
    result = run.execute(_settings(enable_face_pass=False))
    assert result.raw_result["skipped"] is True and run.detectors.seen == []
    run.assert_nothing_published()


# -- cancel, failure, release --------------------------------------------------------------------------------------


@pytest.mark.parametrize("when", ["before detection", "before a mask", "between masks", "running"])
def test_a_cancel_publishes_nothing_and_releases_comfyui(tmp_path: Path, when: str) -> None:
    token = Token(cancelled=when == "before detection")
    run = Run(tmp_path, face=THREE)
    if when == "before a mask":
        run.detectors.on_detect = lambda: setattr(token, "cancelled", True)
    if when == "between masks":
        download = run.client.download_view

        def cancel_after(*args: Any, **kw: Any) -> Path:
            token.cancelled = True
            return download(*args, **kw)

        run.client.download_view = cancel_after  # type: ignore[method-assign]
    if when == "running":
        run.client.history = [lambda _id: (setattr(token, "cancelled", True), {})[1]]
    with pytest.raises(CancellationError):
        run.execute(cancel_token=token)
    queued = {"before detection": 0, "before a mask": 0, "between masks": 1, "running": 1}[when]
    assert len(run.client.payloads) == queued
    assert len(run.detectors.seen) == (0 if when == "before detection" else 1)
    assert run.manager.stops == (1 if queued else 0) and not run.manager.running
    run.assert_nothing_published()


def test_a_failure_midway_publishes_nothing_and_releases_comfyui(tmp_path: Path) -> None:
    run = Run(tmp_path, face=THREE)
    run.client.fail_at = 1
    with pytest.raises(RuntimeError, match="boom"):
        run.execute()
    assert len(run.client.payloads) == 1 and run.manager.stops == 1
    run.assert_nothing_published()


def test_a_published_file_that_is_not_the_proven_one_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.pipeline.adetailer_localized import LocalizedRefinementError

    def refuse(**_: Any) -> None:
        raise LocalizedRefinementError("changed on disk")

    monkeypatch.setattr("src.image_backends.comfy_face_pass_leg.verify_published", refuse)
    run = Run(tmp_path, face=ONE)
    with pytest.raises(FacePassError, match="changed on disk"):
        run.execute()
    assert run.manager.stops == 1
    run.assert_nothing_published()


def _slot() -> RuntimeWarmHold:
    return RuntimeWarmHold(
        clock=lambda: 0.0,
        spawn=lambda **_: None,
        shutdown_requested=lambda: False,
        add_shutdown_listener=lambda listener: None,
        interpreter_running=lambda: True,
    )


CHAIN = ("txt2img", "adetailer")


def _first_stage(run: Run) -> None:
    plain = Img2ImgClient()
    run.backend._client_factory = lambda url: plain
    run.backend.execute(Pipeline(Mock(), Mock()), request(run.tmp_path, stage_chain=CHAIN))
    run.backend._client_factory = lambda url: run.client


def test_comfyui_stays_up_between_the_stages_of_a_job_even_without_keep_warm(
    tmp_path: Path,
) -> None:
    run = Run(tmp_path, face=ONE, warm_hold=_slot())
    _first_stage(run)
    assert run.manager.running and run.manager.stops == 0
    result = run.execute(stage_chain=CHAIN)
    assert run.manager.starts == 1 and run.manager.stops == 1
    assert result.backend_metadata["runtime_reuse"]["status"] == "warm"


@pytest.mark.parametrize("keep_warm", [0, 60])
@pytest.mark.parametrize("how", ["cancel", "detector missing", "no mask", "job ends"])
def test_a_comfyui_held_for_the_face_pass_is_released(
    tmp_path: Path, how: str, keep_warm: int
) -> None:
    run = Run(tmp_path, warm_hold=_slot(), keep_warm_seconds=keep_warm)
    _first_stage(run)
    if how == "cancel":
        with pytest.raises(CancellationError):
            run.execute(stage_chain=CHAIN, cancel_token=Token(cancelled=True))
    elif how == "detector missing":

        def missing(_model: str) -> Any:
            raise DetectorUnavailable("missing", "the detector file is missing")

        run.backend._face_detector_loader = missing
        with pytest.raises(FacePassError, match="detector file is missing"):
            run.execute(stage_chain=CHAIN)
    elif how == "no mask":
        run.execute(stage_chain=CHAIN)
    else:
        run.backend.end_job()
    # After a success the operator's own keep-warm setting still counts; after an error or cancel it does not.
    stays = keep_warm > 0 and how in ("no mask", "job ends")
    assert run.manager.running is stays


def test_the_registry_passes_the_end_of_a_job_on() -> None:
    registry = build_default_image_backend_registry()
    ended: list[str] = []
    registry.get("comfyui").end_job = lambda: ended.append("comfyui")  # type: ignore[attr-defined]
    for name in ("comfyui", "forge_webui", "", "unknown"):
        registry.end_job(name)
    assert ended == ["comfyui"]


# -- the character LoRA rule -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("keep", [True, False])
def test_the_character_lora_rule_decides_which_loras_the_face_loads(
    tmp_path: Path, keep: bool
) -> None:
    from src.pipeline.adetailer_character_lora import PROVENANCE_KEY

    run = Run(tmp_path, face=ONE)
    result = run.execute(
        _settings(**{PROVENANCE_KEY: keep}),
        prompt="a castle on a hill <lora:detail:0.8>",
    )
    graph = run.client.payloads[0]["prompt"]
    loaders = [node for node in graph.values() if node["class_type"] == "LoraLoader"]
    record = result.raw_result["comfy_facepass"]
    assert len(loaders) == len(record["passes"][0]["loras"]) == int(keep)
    assert record["character_lora_rule"] is keep


# -- admission ------------------------------------------------------------------------------------------------------


def _check(**changes: Any) -> None:
    prompt = changes.pop("job_prompt", "a castle")
    validate_face_pass(_settings(**changes), prompt=prompt, negative_prompt="", model=CKPT)


def test_ordinary_settings_are_admitted() -> None:
    _check()
    _check(enable_hands_pass=True)
    _check(adetailer_prompt="", job_prompt="a castle")


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"adetailer_model": "mediapipe_face_full"}, "mediapipe_face_full.* needs Forge"),
        ({"enable_hands_pass": True, "adetailer_hands_model": "hand_yolov8s.pt"}, "hand pass"),
        ({"adetailer_execution_mode": "legacy_whole_image"}, "masks-only mode"),
        ({"subseed_strength": 0.3}, "variation seed cannot be combined with a mask"),
        ({"seed_resize_from_h": 512, "seed_resize_from_w": 512}, "variation seed"),
        ({"adetailer_sampler": "Restart"}, "Restart"),
        ({"adetailer_steps": 0}, "steps"),
        ({"adetailer_denoise": 1.5}, "denoise"),
        ({"adetailer_prompt": "one [SEP] two"}, "SEP"),
        ({"adetailer_negative_prompt": "bad <lora:x:1>"}, "negative prompt carries a LoRA tag"),
    ],
)
def test_what_only_forge_can_do_is_refused_with_its_reason(changes: dict, reason: str) -> None:
    with pytest.raises(FacePassError, match=reason) as caught:
        _check(**changes)
    assert "Choose Forge" in str(caught.value)


def test_a_variation_seed_is_refused_before_anything_starts(tmp_path: Path) -> None:
    run = Run(tmp_path, face=ONE)
    with pytest.raises(FacePassError, match="variation seed"):
        run.execute(_settings(subseed_strength=0.3))
    assert run.detectors.seen == [] and run.manager.starts == 0
    run.assert_nothing_published()


def _njr(stages: tuple[str, ...], face: dict | None = None, **changes: Any) -> SimpleNamespace:
    chain = [
        StageConfig(
            stage_type=name, enabled=True, steps=20, cfg_scale=6.0, sampler_name="Euler a", scheduler="Karras",
            denoising_strength=0.4 if name == "img2img" else None,
            extra=_settings(**(face or {})) if name == "adetailer" else {},
        )
        for name in stages
    ]  # fmt: skip
    values: dict[str, Any] = {
        "backend_options": COMFY, "base_model": CKPT, "stage_chain": chain, "width": 1024, "height": 768,
        "config": {"adetailer": {"enabled": True}, "txt2img": {"adetailer_enabled": True}},
        "positive_prompt": "a castle", "negative_prompt": "", "sampler_name": "Euler a", "scheduler": "Karras",
        "input_image_paths": (), "images_per_prompt": 1, "extra_metadata": {}, "intent_config": {},
    }  # fmt: skip
    return SimpleNamespace(**{**values, **changes})


@pytest.mark.parametrize(
    "stages",
    [
        ("adetailer",),
        ("txt2img", "adetailer"),
        ("img2img", "adetailer"),
        ("txt2img", "img2img", "adetailer"),
    ],
)
def test_the_face_pass_chains_are_admitted(stages: tuple[str, ...]) -> None:
    record = _njr(stages)
    validate_sdxl_comfy_njr(record, family_lookup=SDXL_LOOKUP)
    assert runs_sdxl_img2img(COMFY, CKPT, stages)
    record = _njr(stages, face={"adetailer_model": "mediapipe_face_full"})
    with pytest.raises(SdxlImg2ImgError, match="needs Forge"):
        validate_sdxl_comfy_njr(record, family_lookup=SDXL_LOOKUP)


def test_a_face_pass_switched_on_without_its_stage_is_still_refused() -> None:
    with pytest.raises(SdxlComfyError, match="adetailer"):
        validate_sdxl_comfy_njr(_njr(("txt2img",)), family_lookup=SDXL_LOOKUP)


def test_the_queue_checks_the_detector_files_and_the_existing_picture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "src.image_backends.comfy_sdxl_profile.require_sdxl_checkpoint", lambda *a, **k: None
    )
    record = _njr(("adetailer",), input_image_paths=(str(_picture(tmp_path)),))

    def check() -> None:
        image_admission._require_sdxl_img2img(record, ["adetailer"], lambda njr, name: _settings())

    def missing(*_: Any, **__: Any) -> None:
        raise DetectorUnavailable("missing", "the detector file is missing")

    monkeypatch.setattr("src.pipeline.face_pass_detector.read_verified_model", missing)
    with pytest.raises(FacePassError, match="detector file is missing"):
        check()
    read: list[str] = []
    monkeypatch.setattr(
        "src.pipeline.face_pass_detector.read_verified_model", lambda spec: read.append(spec.model)
    )
    check()  # any size: the pass works at the picture's own size
    require_detector_files(_settings(enable_hands_pass=True))
    assert read == [FACE, FACE, HAND]
    record.input_image_paths = (str(tmp_path / "gone.png"),)
    with pytest.raises(SdxlImg2ImgError, match="cannot be read"):
        check()


def test_a_named_or_recorded_comfyui_keeps_a_face_pass_on_an_existing_picture() -> None:
    assert followup_engine(COMFY, CKPT, ["adetailer"], named=True) is None
    moved = followup_engine(COMFY, CKPT, ["adetailer"], named=False)
    assert moved is not None and moved.engine != "comfyui"
    # The picture's own record names ComfyUI: the pass alone stays, img2img does not.
    assert followup_engine(COMFY, CKPT, ["adetailer"], named=False, recorded=True) is None
    for stages in (["img2img"], ["img2img", "adetailer"], ["upscale"]):
        moved = followup_engine(COMFY, CKPT, stages, named=False, recorded=True)
        assert moved is not None and moved.engine != "comfyui", stages


def test_the_latent_mask_is_black_and_white_at_an_eighth() -> None:
    mask = Image.new("L", (64, 64), 0)
    mask.paste(255, (16, 16, 48, 48))
    small = np.asarray(latent_mask(SimpleNamespace(mask=mask)))  # type: ignore[arg-type]
    assert small.shape == (8, 8) and set(np.unique(small)) == {0, 255}
    assert (small[2:6, 2:6] == 255).all() and small.sum() == 255 * 16


def test_the_picture_that_is_published_is_the_one_in_the_record(tmp_path: Path) -> None:
    run = Run(tmp_path, face=ONE)
    result = run.execute()
    prompt = run.client.payloads[0]["prompt"]
    text = json.dumps(prompt, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    mask = result.raw_result["comfy_facepass"]["passes"][0]["masks"][0]
    assert mask["submitted_graph_sha256"] == hashlib.sha256(text.encode()).hexdigest()


@pytest.mark.parametrize("fails", [False, True])
def test_an_existing_picture_runs_through_the_normal_reprocess_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    monkeypatch.setattr(
        "src.image_backends.model_policy.RegistryFamilyLookup", lambda *a, **k: SDXL_LOOKUP
    )
    run = Run(tmp_path, face=ONE)
    run.client.fail_at = 0 if fails else None
    record = ReprocessJobBuilder().build_reprocess_job(
        [run.picture],
        ["adetailer"],
        config={
            "backend_options": COMFY,
            "model": CKPT,
            "seed": 77,
            "adetailer": _settings(),
            "prompt_optimizer": {"enabled": False},
        },
        output_dir=str(tmp_path / "out"),
        prompt="a castle on a hill",
        negative_prompt="blurry",
        model=CKPT,
    )
    assert record.backend_options["image"]["backend_id"] == "comfyui"
    registry = ImageBackendRegistry()
    registry.register(run.backend)
    webui = Mock()
    runner = PipelineRunner(
        webui, Mock(), runs_base_dir=str(tmp_path / "runs"), image_backend_registry=registry
    )
    result = runner.run_njr(record)
    assert result.success is not fails, result.error
    assert run.picture.read_bytes() == run.before and run.manager.stops == int(run.manager.starts)
    assert webui.method_calls == []
    if fails:
        assert "boom" in str(result.error)
        return
    assert Path(result.output_paths[0]).is_file()
    assert Path(result.output_paths[0]).read_bytes() != run.before
    assert run.client.payloads[0]["prompt"]["7"]["inputs"]["noise_seed"] == 77
