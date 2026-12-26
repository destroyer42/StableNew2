"""FORGE-SILENT-SETTINGS: what every golden picture job sends to the WebUI engines, frozen request by request.

``webui_requests.json`` was written by the code from before variation, the global negative switch and the adaptive
patch were passed on.  A job that uses none of them must keep sending exactly these requests.  Every image stage runs
through its real handler, backend and stage code; only the engine, its checks and the files are stand-ins.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from src.api.webui_runtime_identity import UNKNOWN_RUNTIME_IDENTITY
from src.image_backends.a1111_webui_backend import A1111WebUIImageBackend
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.image_backends.image_backend_registry import ImageBackendRegistry
from src.image_backends.image_backend_types import resolve_image_backend_id
from src.pipeline.njr_core_v26 import read_njr
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.run_plan import build_run_plan_from_njr
from src.pipeline.run_stage_handlers import StageRunContext, resolve_stage_handler
from src.pipeline.runtime_admission import PipelineStageError
from tests.golden.conftest import ASSETS
from tests.golden.test_njr_golden_p4_2 import GOLDEN_DIR, UPDATE

FROZEN = Path(__file__).resolve().parent / "webui_requests.json"
PICTURE = (ASSETS / "still_blue_40x30.png").read_bytes()
IMAGE_STAGES = ("txt2img", "img2img", "adetailer", "upscale")
WEBUI = ("a1111_webui", "forge_webui")


def _pictures_by_content(value: Any) -> Any:
    """``value`` with every PNG named by its pixels: the compressed bytes differ from one machine to the next."""

    if isinstance(value, dict):
        return {key: _pictures_by_content(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_pictures_by_content(item) for item in value]
    if not (isinstance(value, str) and value.startswith("iVBOR")):
        return value
    with Image.open(io.BytesIO(base64.b64decode(value))) as picture:
        pixels = hashlib.sha256(picture.tobytes()).hexdigest()
        return f"{picture.mode} {picture.width}x{picture.height} {pixels}"


def golden_picture_jobs() -> Iterator[tuple[str, dict[str, Any]]]:
    """Every stored golden job with an image stage for a WebUI engine, named by its file and place in it."""

    for path in sorted(GOLDEN_DIR.glob("*.json")):
        if path.stem.startswith("refusals"):
            continue
        stored = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(stored, list):
            jobs = {str(index): job for index, job in enumerate(stored)}
        else:
            jobs = {"0": stored} if "stages" in stored else stored
        for place, job in jobs.items():
            if any(s["stage_type"] in IMAGE_STAGES and s["enabled"] for s in job["stages"]):
                yield f"{path.stem}/{place}", job


def requests_of(
    job: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    loads: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """The requests of one job's enabled image stages, in order.

    ``loads`` collects what the engine is told to load beside them: model, VAE, modules and hypernetwork.
    """

    njr = read_njr(copy.deepcopy(job))
    client = Mock()
    client.probe_runtime_identity.return_value = UNKNOWN_RUNTIME_IDENTITY
    client.get_current_model.return_value = "current.safetensors"
    client.get_current_vae.return_value = "Automatic"
    words = Mock()  # no words of this machine's own settings
    words.get_global_positive_prompt.return_value = ""
    words.get_global_negative_prompt.return_value = ""
    words.load_settings.return_value = {}
    monkeypatch.setattr("src.pipeline.executor.ConfigManager", lambda: words)
    monkeypatch.setattr(
        "src.image_backends.webui_family_backend.verify_backend_runtime_identity", Mock()
    )
    ready = Mock()
    ready.prepare_for.return_value = Mock(ready=True)
    registry = ImageBackendRegistry()
    for kind in (A1111WebUIImageBackend, ForgeWebUIImageBackend):
        backend = kind(transition=ready)
        monkeypatch.setattr(backend, "_before_dispatch", Mock())
        backend.sdxl_family_lookup = lambda *_args: None
        registry.register(backend)
    runner = PipelineRunner(
        client,
        Mock(),
        config_manager=words,
        runs_base_dir=str(tmp_path / "output"),
        image_backend_registry=registry,
        video_backend_registry=Mock(),
    )
    pipeline = runner._pipeline
    for name in (
        "_apply_webui_defaults_once",
        "_ensure_model_and_vae",
        "_ensure_hypernetwork",
        "_check_model_drift",
        "_mitigate_stage_pressure",
        "_maybe_apply_workload_launch_policy",
        "_ensure_runtime_admissible",
    ):
        monkeypatch.setattr(pipeline, name, Mock(return_value={"status": "healthy"}))
    if loads is not None:
        for name in ("_ensure_model_and_vae", "_ensure_hypernetwork"):
            getattr(pipeline, name).side_effect = lambda *args, **_k: loads.append(list(args))
    monkeypatch.setattr(pipeline, "_assess_stage_pressure", Mock(return_value={}))
    monkeypatch.setattr(
        pipeline, "_load_image_base64", lambda *_a, **_k: base64.b64encode(PICTURE).decode("ascii")
    )
    # The engine's own state and the frozen edit's files are checked before a request; neither is under test here.
    monkeypatch.setattr(
        "src.image_backends.forge_zimage_profile.verify_zimage_dispatch_state",
        Mock(return_value={}),
    )
    monkeypatch.setattr(
        "src.pipeline.image_edit_inputs.verified_inputs", lambda *_a, **_k: (PICTURE, PICTURE)
    )
    sent: list[dict[str, Any]] = []

    def engine(stage: str, payload: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        sent.append({"stage": stage, "payload": copy.deepcopy(payload)})
        return {"images": [], "info": "{}"}

    def upscaler(*, image_base64: str, timeout: float, raise_on_error: bool, **request: Any) -> Any:
        return engine("upscale", {**request, **tile})

    @contextmanager
    def tiled(size: int) -> Iterator[None]:
        tile["upscaler_tile"] = size
        yield None

    tile: dict[str, int] = {}
    client.upscale_image = upscaler
    client.scoped_upscaler_tile = tiled
    monkeypatch.setattr(pipeline, "_generate_images", engine)
    monkeypatch.setattr(pipeline, "_generate_images_with_progress", engine)
    source = tmp_path / "source.png"
    source.write_bytes(PICTURE)
    plan = SimpleNamespace(
        jobs=[j for j in build_run_plan_from_njr(njr).jobs if j.stage_name in IMAGE_STAGES]
    )
    context = StageRunContext(
        runner=runner,
        njr=njr,
        plan=plan,
        run_dir=tmp_path,
        image_backend_id=resolve_image_backend_id(njr.backend_options),
        cancel_token=None,
        survivor_telemetry=None,
        prompt=njr.positive_prompt or "",
        negative_prompt=njr.negative_prompt or "",
        adaptive_refinement_intent={},
        learning_context=None,
        client=client,
    )
    context.adaptive_refinement_intent = runner._begin_adaptive_refinement(
        njr=njr,
        plan=plan,
        prompt=context.prompt,
        negative_prompt=context.negative_prompt,
        metadata=context.metadata,
    )
    for stage in plan.jobs:
        handler = resolve_stage_handler(stage.stage_name, lambda _name: False)
        assert handler is not None
        with suppress(PipelineStageError):  # ADetailer refuses an engine that returns no picture
            handler.run(context, stage, [str(source)])  # each stage gets a picture of its own
    assert len(sent) == len(plan.jobs)
    return _pictures_by_content(json.loads(json.dumps(sent, default=str)))


def test_a_golden_job_sends_the_same_requests_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = {
        name: requests_of(job, tmp_path, monkeypatch)
        for name, job in golden_picture_jobs()
        if resolve_image_backend_id(job.get("workload", {}).get("backend_options")) in WEBUI
    }
    text = json.dumps(sent, indent=1, sort_keys=True) + "\n"
    if UPDATE:
        FROZEN.write_text(text, encoding="utf-8", newline="\n")
        return
    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))
    assert {r["stage"] for requests in frozen.values() for r in requests} >= {"txt2img", "img2img"}
    assert sent == frozen
