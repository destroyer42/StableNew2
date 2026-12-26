"""COMFY-FACEPASS row 5: how ``ComfyImageBackend`` runs the face and hand pass of ``comfy_face_pass``.

ComfyUI is opened at the first mask (no mask, nothing sent) and gets one prompt per mask. Nothing is published before every
mask is done and the composite is proven; every error or cancel releases the ComfyUI that StableNew owns.
"""

from __future__ import annotations

import random
import shutil
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from src.image_backends.comfy_eye_enlarge import (
    Upscaler,
    build_graph,
    find_eyes,
    find_upscaler,
    graph_reference,
    listed_name,
)
from src.image_backends.comfy_face_pass import (
    COMPANION_VERSION,
    FacePassError,
    PassPlan,
    Redraw,
    model_choice,
    plan_passes,
    run_passes,
    stage_texts,
)
from src.image_backends.comfy_face_pass_sdxl import (
    FacePassEngine,
    SdxlFacePass,
    sdxl_warm_key,
)
from src.image_backends.comfy_image_graphs import canonical_sha256
from src.image_backends.comfy_sdxl_img2img import (
    ADETAILER,
    inspect_input_picture,
    upload_input_picture,
)
from src.pipeline import eye_repair
from src.pipeline.adetailer_localized import (
    EXECUTION_MODE_KEY,
    LOCALIZED_ONLY,
    LocalizedRefinementError,
    verify_and_composite,
    verify_published,
)

if TYPE_CHECKING:
    from src.pipeline.stages.adetailer_request import PassArguments, PassPrompts


class _RedrawSession:
    """ComfyUI for one face pass: opened at the first mask, then one prompt per mask."""

    def __init__(
        self,
        backend: Any,
        pipeline: Any,
        request: Any,
        plans: Sequence[PassPlan],
        engine: FacePassEngine,
        folder: Path,
    ) -> None:
        self._backend = backend
        self._pipeline = pipeline
        self._request = request
        self._plans = plans
        self._engine = engine
        self._folder = folder
        self._client: Any = None
        self._upscaler: Upscaler | None = None
        self._upscaler_name = ""
        self._enlarged = 0
        self.claim: Any = None
        self.evidence: dict[str, Any] = {}

    @property
    def opened(self) -> bool:
        return self.claim is not None

    def resolve_files(self) -> None:
        """Find every file before ComfyUI is touched."""

        self._engine.resolve_files(self._plans)
        if any(plan.label == eye_repair.LABEL for plan in self._plans):
            self._upscaler = self._backend._find_eye_upscaler()

    def _open(self) -> None:
        from src.image_backends import comfy_warm_reuse
        from src.image_backends.comfy_image_backend import ComfyImageUnavailable
        from src.image_backends.comfy_image_readiness import evaluate_floors
        from src.video.comfy_healthcheck import read_system_stats
        from src.video.comfy_workflow_backend import _actual_runtime_identity

        backend, engine, profile = self._backend, self._engine, self._engine.profile
        self.claim, transition = backend._claim_and_prepare(engine.warm_key)
        self.evidence["lease"] = transition.to_dict()
        warm = self.claim.warm
        self._client = backend._client(
            backend._ensure_owned_runtime(profile.display_name, warm=warm)
        )
        info, self.evidence["object_info_reused"] = comfy_warm_reuse.object_info(
            self._client,
            warm=warm,
            pid=backend._owned_running_pid(),
            paths=[*engine.file_paths(), *([self._upscaler.path] if self._upscaler else [])],
        )
        problems = engine.bind(info, self._plans)
        if self._upscaler is not None:
            self._upscaler_name, missing = listed_name(info, self._upscaler)
            problems = [*problems, *missing]
            self.evidence["eye_enlarge"] = {
                "graph": graph_reference(),
                "upscaler": self._upscaler_name,
            }
        if problems:
            raise ComfyImageUnavailable(
                f"{profile.display_name} face pass cannot run on this ComfyUI: "
                + "; ".join(dict.fromkeys(problems))
            )
        stats = read_system_stats(
            self._client, backend._process_manager, cancel_token=self._request.cancel_token
        )
        self.evidence["floors"] = evaluate_floors(profile, stats, resident_model_ok=warm)
        backend._emit_memory_warning(
            self._pipeline, self._request, self.evidence["floors"]["warnings"]
        )
        self.evidence["actual_runtime"] = _actual_runtime_identity(stats)

    def _upload(self, picture: Image.Image, name: str) -> str:
        path = self._folder / name
        picture.save(path, format="PNG")
        return upload_input_picture(
            self._client, inspect_input_picture(path, picture.size), self._backend._temp_root
        )

    def _prefix(self) -> str:
        from src.image_backends.comfy_image_backend import _safe_component

        job_part = _safe_component(self._request.job_id, "job")
        return f"stablenew/{job_part}/{_safe_component(self._request.image_name, ADETAILER)}"

    def enlarge(self, square: Image.Image) -> Image.Image:
        """The square around a face at the redraw size, through the upscaler."""

        if not self.opened:
            self._open()
        self._enlarged += 1
        graph = build_graph(
            image=self._upload(square, f"{eye_repair.LABEL}_{self._enlarged}_square.png"),
            upscaler=self._upscaler_name,
            prefix=self._prefix(),
        )
        size = (eye_repair.REDRAW_SIDE, eye_repair.REDRAW_SIDE)
        what = f"the face of eye repair {self._enlarged}"
        return self._run(graph, graph_reference(), size, what)[0]

    def redraw(self, job: Redraw) -> tuple[Image.Image, dict[str, Any]]:
        if not self.opened:
            self._open()
        stem = f"{job.plan.label}_{job.index}"
        graph = self._engine.build(
            job.plan,
            seed=job.seed,
            size=job.image.size,
            prefix=self._prefix(),
            crop=self._upload(job.image, f"{stem}_crop.png"),
            mask=self._upload(job.mask.convert("RGB"), f"{stem}_mask.png"),
        )
        redrawn, returned = self._run(
            graph,
            self._engine.graph_for(job.plan).reference(),
            job.image.size,
            f"{job.plan.label} mask {job.index + 1}",
        )
        return redrawn, {"prompt_id": returned, "submitted_graph_sha256": canonical_sha256(graph)}

    def _run(
        self,
        graph: dict[str, dict[str, Any]],
        reference: Mapping[str, Any],
        size: tuple[int, int],
        what: str,
    ) -> tuple[Image.Image, str]:
        """One prompt: its picture and its id."""

        from src.image_backends.comfy_image_backend import (
            ComfyImageExecutionError,
            _cancelled,
            _raise_cancelled,
            _safe_component,
        )

        prompt_id = str(uuid.uuid4())
        if _cancelled(self._request.cancel_token):
            _raise_cancelled(f"Cancelled before {what} was queued")
        # Not retried: a DispatchOutcomeUnknown here means ComfyUI may already be running this prompt.
        returned, entry = self._backend._run_prompt(
            self._pipeline,
            self._request,
            self._client,
            {
                "prompt": graph,
                "prompt_id": prompt_id,
                "client_id": f"stablenew-{_safe_component(self._request.job_id, 'job')}",
                "extra_data": {"backend_id": self._backend.backend_id, **reference},
            },
            self._engine.profile,
        )
        output = self._backend._fetch_output(self._client, entry, self._folder)
        try:
            with Image.open(output) as image:
                redrawn = image.convert("RGB")
        except (OSError, ValueError) as exc:
            raise ComfyImageExecutionError(
                "unreadable_output", f"ComfyUI's redraw is unreadable: {exc}"
            ) from exc
        if redrawn.size != size:
            raise ComfyImageExecutionError(
                "wrong_output_size",
                f"ComfyUI returned a {redrawn.width}x{redrawn.height} redraw; "
                f"{size[0]}x{size[1]} was requested",
            )
        return redrawn, returned


def _detector_calls(
    load: Callable[[str], Any],
    used: dict[str, dict[str, Any]],
    eyes: Callable[[Image.Image], Sequence[eye_repair.FaceEyes]],
) -> Callable[[PassPlan, Image.Image], Sequence[Any]]:
    """Detection for ``run_passes``; each detector is loaded once, and ``used`` gets its identity for the record."""

    import numpy as np

    from src.pipeline.face_pass_detector import INPUT_SIZE

    loaded: dict[str, Any] = {}

    def detect(plan: PassPlan, picture: Image.Image) -> Sequence[Any]:
        name = str(plan.args["ad_model"])
        if name == eye_repair.DETECTOR:
            used[name] = {"model": "YuNet"}
            return list(eyes(picture))
        if name not in loaded:
            loaded[name] = load(name)
            spec = loaded[name].spec
            used[name] = {
                "source_sha256": spec.source_sha256,
                "converted_sha256": spec.converted_sha256,
                "network_input_size": INPUT_SIZE,
            }
        found = loaded[name].detect(np.asarray(picture), float(plan.args["ad_confidence"]))
        return list(found)

    return detect


def _unchanged_reason(records: Sequence[Mapping[str, Any]]) -> str:
    """Why the picture was kept as it is, for the passes that ran."""

    reasons = [
        entry["note"] if entry["label"] == eye_repair.LABEL else "no eligible face or hand mask"
        for entry in records
    ]
    return "; ".join(dict.fromkeys(reasons))


def _onnxruntime_version() -> str | None:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("onnxruntime")
    except PackageNotFoundError:
        return None


def _effectiveness(
    passes: PassArguments,
    prompts: PassPrompts,
    records: Sequence[Mapping[str, Any]],
    *,
    before: Path,
    after: Path | None,
    dispatched: bool = True,
    skipped_reason: str | None = None,
) -> dict[str, Any]:
    """Forge's record, with the detections this pass knows filled in."""

    from src.pipeline.adetailer_effectiveness import build_effectiveness

    record = build_effectiveness(
        face_args=passes.face,
        hand_args=passes.hands,
        request_completed=dispatched,
        input_image=before,
        output_image=after,
        adaptive_refinement=prompts.adaptive_refinement or None,
        dispatched=dispatched,
        skipped_reason=skipped_reason,
    )
    for entry in records:
        if entry["label"] == eye_repair.LABEL:
            record["detection"][eye_repair.LABEL] = {
                "detector": eye_repair.DETECTOR,
                "requested": True,
                "source": "stablenew_yunet",
                "status": "observed",
                "count": len(entry["boxes"]),
                "reason": entry["note"] or None,
            }
            continue
        record["detection"][entry["label"]].update(
            source="stablenew_face_pass_yolo",
            status="observed",
            count=len(entry["boxes"]),
            reason=None,
        )
    return record


class FacePassLegMixin:
    """The adetailer stage of ``ComfyImageBackend``."""

    #: Tests replace this with a loader that needs no detector files.
    _face_detector_loader: Callable[[str], Any] | None = None
    _find_eyes: Callable[[Image.Image], Sequence[eye_repair.FaceEyes]] = staticmethod(find_eyes)
    _find_eye_upscaler: Callable[[], Upscaler] = staticmethod(find_upscaler)

    def _execute_face_pass(self: Any, pipeline: Any, request: Any) -> Any:
        """Validate, detect, redraw every mask, prove the composite, then publish; nothing is published before that."""

        from src.image_backends.comfy_image_backend import (
            _cancelled,
            _name_memory_warning,
            _raise_cancelled,
        )
        from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
        from src.pipeline.face_pass_detector import DetectorUnavailable, load_detector
        from src.pipeline.face_pass_regions import FacePassRegionError
        from src.pipeline.stages.adetailer_request import build_pass_arguments, resolve_prompts

        def check_cancelled(message: str) -> None:
            if _cancelled(request.cancel_token):
                _raise_cancelled(message)

        check_cancelled("Cancelled before the face pass started")
        if request.input_image_path is None:
            raise FacePassError("The face pass needs a picture from the stage before it")
        engine = self._face_pass_engine(request)
        source = Path(request.input_image_path)
        config = WebUIFamilyImageBackend._stage_executor_config(request)
        config["adetailer_enabled"] = True
        config.setdefault("pipeline", {})
        prompt, negative = stage_texts(config, request.prompt, request.negative_prompt)
        inspect_input_picture(source, None)
        with Image.open(source) as image:
            original = image.convert("RGB")
        size = original.size
        prompts = resolve_prompts(pipeline, config, prompt, negative)
        passes = build_pass_arguments(
            prompts, model_choice(request.selected_model, request.selected_vae), *size
        )
        if not passes.requested:
            reason = "face and hand passes are both off"
            return self._face_pass_unchanged(
                request, source, reason, {},
                _effectiveness(
                    passes, prompts, (), before=source, after=None,
                    dispatched=False, skipped_reason=reason,
                ),
            )  # fmt: skip
        plans = plan_passes(prompts, passes, rules=engine.rules)
        requested_seed = prompts.config.get("seed")
        seed = (
            requested_seed
            if type(requested_seed) is int and 0 <= requested_seed < 2**32
            else (self._rng or random.SystemRandom()).randrange(2**32)
        )
        folder = Path(tempfile.mkdtemp(prefix="stablenew-comfy-facepass-", dir=self._temp_root))
        session = _RedrawSession(self, pipeline, request, plans, engine, folder)
        detectors: dict[str, dict[str, Any]] = {}
        try:
            session.resolve_files()
            run = run_passes(
                original,
                plans,
                seed=seed,
                detect=_detector_calls(
                    self._face_detector_loader or load_detector, detectors, self._find_eyes
                ),
                cut_eyes=partial(
                    eye_repair.cut_eyes, enlarge=session.enlarge, find=self._find_eyes
                ),
                redraw=session.redraw,
                check_cancelled=check_cancelled,
                latent_factor=engine.latent_factor,
                black_advice=engine.black_advice,
            )
            check_cancelled("Cancelled before the face pass was saved")
            outcome = verify_and_composite(
                original=original, response=run.evidence, passes=passes.requested
            )
            for record, plan in zip(run.passes, plans, strict=True):
                record.update(engine.pass_record(plan))
            block = {
                "companion_version": COMPANION_VERSION,
                "graph": engine.graph_for().reference(),
                "detectors": detectors,
                "onnxruntime": _onnxruntime_version(),
                "character_lora_rule": _character_rule(prompts.config),
                **engine.record(),
                "passes": run.passes,
                **session.evidence,
            }
            if outcome.image is None:
                reason = _unchanged_reason(run.passes)
                return self._face_pass_unchanged(
                    request, source, reason,
                    {"comfy_facepass": block, "adetailer_localized": outcome.record},
                    _effectiveness(
                        passes, prompts, run.passes, before=source, after=source,
                        skipped_reason=reason,
                    ),
                )  # fmt: skip
            composite = folder / "composite.png"
            outcome.image.save(composite, format="PNG")
            result = self._publish_face_pass(
                request, source, composite, original, outcome, prompts, seed, engine,
                {
                    "comfy_facepass": block,
                    "adetailer_localized": outcome.record,
                    "adetailer_effectiveness": _effectiveness(
                        passes, prompts, run.passes, before=source, after=composite
                    ),
                },
            )  # fmt: skip
        except BaseException as exc:
            _name_memory_warning(exc, session.evidence, request)
            if session.opened:
                self._release_owned_runtime()
            if isinstance(
                exc, DetectorUnavailable | FacePassRegionError | LocalizedRefinementError
            ):
                raise FacePassError(
                    f"The face pass on ComfyUI failed, so nothing was published: {exc}"
                ) from exc
            raise
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        return self._hold_after_success(result, session.claim, engine.warm_key, request)

    def _face_pass_engine(self: Any, request: Any) -> FacePassEngine:
        from src.image_backends.comfy_klein_profile import is_klein_comfy_selection

        if is_klein_comfy_selection(request.backend_options, request.selected_model):
            from src.image_backends.comfy_klein_face_pass import KleinFacePass

            return KleinFacePass(self, request)
        from src.image_backends.comfy_zimage_profile import is_zimage_comfy_selection

        if is_zimage_comfy_selection(request.backend_options, request.selected_model):
            from src.image_backends.comfy_zimage_face_pass import ZImageFacePass

            return ZImageFacePass(self, request)
        return SdxlFacePass(self, request)

    def _face_pass_unchanged(
        self: Any,
        request: Any,
        source: Path,
        reason: str,
        records: Mapping[str, Any],
        effectiveness: dict[str, Any],
    ) -> Any:
        """No mask: nothing was sent to ComfyUI and the input picture is the result, as on Forge."""

        from src.image_backends.image_backend_types import ImageExecutionResult

        self.end_job()
        return ImageExecutionResult.from_stage_result(
            backend_id=self.backend_id,
            stage_name=request.stage_name,
            result={
                "name": source.stem,
                "stage": ADETAILER,
                "skipped": True,
                "skip_reason": reason,
                "input_image": str(source),
                "path": str(source),
                EXECUTION_MODE_KEY: LOCALIZED_ONLY,
                **records,
                "adetailer_effectiveness": effectiveness,
            },
            backend_metadata={"backend_id": self.backend_id, "executor": "comfy_image_backend"},
        )

    def _publish_face_pass(
        self: Any,
        request: Any,
        source: Path,
        composite: Path,
        original: Image.Image,
        outcome: Any,
        prompts: PassPrompts,
        seed: int,
        engine: FacePassEngine,
        records: Mapping[str, Any],
    ) -> Any:
        from src.pipeline.stage_artifact_writer import extract_stage_history

        target, manifest, run_dir, base_name = self._prepare_target(
            request, composite, original.size
        )
        config = prompts.config
        requested_seed = config.get("seed")
        metadata: dict[str, Any] = {
            "name": target.stem,
            "stage": ADETAILER,
            "source_image_path": str(source),
            "input_image": str(source),
            "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
            "job_id": request.job_id,
            "image_backend_id": self.backend_id,
            "model": request.selected_model,
            "vae": engine.vae_name,
            "original_prompt": request.prompt,
            "final_prompt": prompts.positive,
            "original_negative_prompt": prompts.base_negative,
            "final_negative_prompt": prompts.negative,
            "global_negative_applied": False,
            "path": str(target),
            "output_path": str(target),
            "seed": seed,
            "actual_seed": seed,
            "requested_seed": requested_seed if requested_seed is not None else -1,
            "all_seeds": [seed],
            "stage_history": extract_stage_history(source),
            EXECUTION_MODE_KEY: LOCALIZED_ONLY,
            **engine.metadata(),
            **records,
            "config": {
                "model": request.selected_model,
                "vae": engine.vae_name,
                "seed": seed,
                "width": original.width,
                "height": original.height,
                **engine.run_config(config),
            },
            "expected_images": 1,
            "returned_images": 1,
            "saved_images": 1,
            "partial_success": False,
        }
        try:
            result = self._finish_publish(
                request, composite, target, manifest, run_dir, base_name, metadata,
                {
                    "backend_id": self.backend_id,
                    "executor": "comfy_image_backend",
                    "model_profile": engine.profile.reference(),
                    "graph": engine.graph_for().reference(),
                },
            )  # fmt: skip
            with Image.open(target) as written:
                verify_published(original=original, published=written, outcome=outcome)
        except BaseException:
            # A file that was not proven is never left behind; the picture from the stage before stays.
            target.unlink(missing_ok=True)
            manifest.unlink(missing_ok=True)
            raise
        return result


def _character_rule(config: Mapping[str, Any]) -> bool:
    from src.pipeline.adetailer_character_lora import keep_character_lora

    return keep_character_lora(config)


__all__ = ["FacePassLegMixin", "sdxl_warm_key"]
