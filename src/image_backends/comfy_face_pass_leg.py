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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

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
from src.image_backends.comfy_image_graphs import (
    SDXL_I2I_MASKED,
    SDXL_T2I,
    SdxlGraphSlots,
    canonical_sha256,
)
from src.image_backends.comfy_sdxl_img2img import (
    ADETAILER,
    inspect_input_picture,
    upload_input_picture,
)
from src.pipeline.adetailer_localized import (
    EXECUTION_MODE_KEY,
    LOCALIZED_ONLY,
    LocalizedRefinementError,
    verify_and_composite,
    verify_published,
)

if TYPE_CHECKING:
    from src.pipeline.stages.adetailer_request import PassArguments, PassPrompts


@dataclass(slots=True)
class _Files:
    checkpoint: Any
    vae: Any
    #: Per LoRA name.
    loras: dict[str, Any]


class _RedrawSession:
    """ComfyUI for one face pass: opened at the first mask, then one prompt per mask."""

    def __init__(
        self,
        backend: Any,
        pipeline: Any,
        request: Any,
        plans: Sequence[PassPlan],
        files: _Files,
        clip_skip: int,
        folder: Path,
    ) -> None:
        self._backend = backend
        self._pipeline = pipeline
        self._request = request
        self._plans = plans
        self._files = files
        self._clip_skip = clip_skip
        self._folder = folder
        self._client: Any = None
        self._slots: dict[str, dict[str, Any]] = {}
        self.claim: Any = None
        self.evidence: dict[str, Any] = {}

    @property
    def opened(self) -> bool:
        return self.claim is not None

    def _open(self) -> None:
        from src.image_backends import comfy_warm_reuse
        from src.image_backends.comfy_image_backend import ComfyImageUnavailable
        from src.image_backends.comfy_image_readiness import (
            evaluate_floors,
            listed_option,
            probe_sdxl_graph,
        )
        from src.image_backends.comfy_sdxl_profile import SDXL_RUN_PROFILE as profile
        from src.video.comfy_healthcheck import read_system_stats
        from src.video.comfy_workflow_backend import _actual_runtime_identity

        backend, files = self._backend, self._files
        self.claim, transition = backend._claim_and_prepare(sdxl_warm_key(backend.backend_id))
        self.evidence["lease"] = transition.to_dict()
        warm = self.claim.warm
        self._client = backend._client(
            backend._ensure_owned_runtime(profile.display_name, warm=warm)
        )
        used = [files.checkpoint, *files.loras.values(), files.vae]
        info, self.evidence["object_info_reused"] = comfy_warm_reuse.object_info(
            self._client,
            warm=warm,
            pid=backend._owned_running_pid(),
            paths=[file.path for file in used if file is not None],
        )
        problems: list[str] = []

        def listed(node_class: str, input_name: str, file: Any) -> str:
            name = str(file.comfy_name)
            found = (
                listed_option(info, node_class, input_name, name)
                if isinstance(info, Mapping)
                else None
            )
            if found is None:
                problems.append(f"ComfyUI does not list '{name}' for {node_class}.{input_name}")
            return found or name

        shared = {
            "checkpoint": listed("CheckpointLoaderSimple", "ckpt_name", files.checkpoint),
            "vae": listed("VAELoader", "vae_name", files.vae) if files.vae is not None else "",
        }
        for plan in self._plans:
            self._slots[plan.label] = {
                **shared,
                "loras": tuple(
                    (listed("LoraLoader", "lora_name", files.loras[item.name]), item.weight)
                    for item in plan.loras
                ),
            }
            probe = SDXL_I2I_MASKED.build(self._graph_slots(plan, 0, (1024, 1024), "image", "mask"))
            problems.extend(probe_sdxl_graph(probe, SDXL_I2I_MASKED.required_node_classes, info))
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

    def _graph_slots(
        self, plan: PassPlan, seed: int, size: tuple[int, int], image: str, mask: str
    ) -> SdxlGraphSlots:
        from src.image_backends.comfy_image_backend import _safe_component

        job = _safe_component(self._request.job_id, "job")
        name = _safe_component(self._request.image_name, ADETAILER)
        return SdxlGraphSlots(
            **self._slots[plan.label],
            positive=plan.positive,
            negative=plan.negative,
            seed=seed,
            steps=plan.steps,
            cfg=plan.cfg,
            sampler=plan.sampling.sampler,
            scheduler=plan.sampling.scheduler,
            width=size[0],
            height=size[1],
            clip_skip=self._clip_skip,
            filename_prefix=f"stablenew/{job}/{name}",
            input_image=image,
            start_step=plan.start_step,
            mask_image=mask,
        )

    def _upload(self, picture: Image.Image, name: str) -> str:
        path = self._folder / name
        picture.save(path, format="PNG")
        return upload_input_picture(
            self._client, inspect_input_picture(path, picture.size), self._backend._temp_root
        )

    def redraw(self, job: Redraw) -> tuple[Image.Image, dict[str, Any]]:
        from src.image_backends.comfy_image_backend import (
            ComfyImageExecutionError,
            _cancelled,
            _raise_cancelled,
            _safe_component,
        )
        from src.image_backends.comfy_sdxl_profile import SDXL_RUN_PROFILE as profile

        if not self.opened:
            self._open()
        stem = f"{job.plan.label}_{job.index}"
        graph = SDXL_I2I_MASKED.build(
            self._graph_slots(
                job.plan,
                job.seed,
                job.image.size,
                self._upload(job.image, f"{stem}_crop.png"),
                self._upload(job.mask.convert("RGB"), f"{stem}_mask.png"),
            )
        )
        prompt_id = str(uuid.uuid4())
        if _cancelled(self._request.cancel_token):
            _raise_cancelled(f"Cancelled before {job.plan.label} mask {job.index + 1} was queued")
        # Not retried: a DispatchOutcomeUnknown here means ComfyUI may already be running this prompt.
        response = self._client.queue_prompt(
            {
                "prompt": graph,
                "prompt_id": prompt_id,
                "client_id": f"stablenew-{_safe_component(self._request.job_id, 'job')}",
                "extra_data": {
                    "backend_id": self._backend.backend_id,
                    **SDXL_I2I_MASKED.reference(),
                },
            }
        )
        returned = str((response or {}).get("prompt_id") or "").strip()
        if not returned:
            raise ComfyImageExecutionError(
                "no_prompt_id", "ComfyUI accepted the graph but returned no prompt id"
            )
        entry = self._backend._wait_for_history(
            self._pipeline, self._request, self._client, returned, profile
        )
        output = self._backend._fetch_output(self._client, entry, self._folder)
        try:
            with Image.open(output) as image:
                redrawn = image.convert("RGB")
        except (OSError, ValueError) as exc:
            raise ComfyImageExecutionError(
                "unreadable_output", f"ComfyUI's redraw is unreadable: {exc}"
            ) from exc
        if redrawn.size != job.image.size:
            raise ComfyImageExecutionError(
                "wrong_output_size",
                f"ComfyUI returned a {redrawn.width}x{redrawn.height} redraw; "
                f"{job.image.width}x{job.image.height} was requested",
            )
        return redrawn, {"prompt_id": returned, "submitted_graph_sha256": canonical_sha256(graph)}


def sdxl_warm_key(backend_id: str) -> tuple[str, ...]:
    """The warm hold's key for every SDXL graph: they share one loaded checkpoint."""

    return (backend_id, SDXL_T2I.graph_id, str(SDXL_T2I.version))


def _detector_calls(
    load: Callable[[str], Any], used: dict[str, dict[str, Any]]
) -> Callable[[PassPlan, Image.Image], Sequence[Any]]:
    """Detection for ``run_passes``; each detector is loaded once, and ``used`` gets its identity for the record."""

    import numpy as np

    from src.pipeline.face_pass_detector import INPUT_SIZE

    loaded: dict[str, Any] = {}

    def detect(plan: PassPlan, picture: Image.Image) -> Sequence[Any]:
        name = str(plan.args["ad_model"])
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

    def _execute_face_pass(self: Any, pipeline: Any, request: Any) -> Any:
        """Validate, detect, redraw every mask, prove the composite, then publish; nothing is published before that."""

        from src.image_backends.comfy_image_backend import (
            _cancelled,
            _name_memory_warning,
            _raise_cancelled,
        )
        from src.image_backends.comfy_sdxl_assets import SdxlAssetResolver
        from src.image_backends.comfy_sdxl_profile import require_sdxl_checkpoint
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
        require_sdxl_checkpoint(request.selected_model, self._family_lookup)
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
        found = (request.context_metadata or {}).get("provenance")
        names = found if isinstance(found, Mapping) else {}
        plans = plan_passes(
            prompts,
            passes,
            model=request.selected_model,
            lora_resolver=self._lora_resolver,
            embedding_names=names.get("positive_embeddings") or (),
            negative_embedding_names=names.get("negative_embeddings") or (),
        )
        base = _base_settings(request)
        vae_name = _vae_name(request, base)
        lora_names = list(dict.fromkeys(item.name for plan in plans for item in plan.loras))
        checkpoint, loras, vae = (self._sdxl_assets or SdxlAssetResolver()).resolve_all(
            str(request.selected_model).strip(), lora_names, vae_name
        )
        files = _Files(checkpoint, vae, dict(zip(lora_names, loras, strict=True)))
        requested_seed = prompts.config.get("seed")
        seed = (
            requested_seed
            if type(requested_seed) is int and 0 <= requested_seed < 2**32
            else (self._rng or random.SystemRandom()).randrange(2**32)
        )
        folder = Path(tempfile.mkdtemp(prefix="stablenew-comfy-facepass-", dir=self._temp_root))
        session = _RedrawSession(self, pipeline, request, plans, files, _clip_skip(base), folder)
        detectors: dict[str, dict[str, Any]] = {}
        try:
            run = run_passes(
                original,
                plans,
                seed=seed,
                detect=_detector_calls(self._face_detector_loader or load_detector, detectors),
                redraw=session.redraw,
                check_cancelled=check_cancelled,
            )
            check_cancelled("Cancelled before the face pass was saved")
            outcome = verify_and_composite(
                original=original, response=run.evidence, passes=passes.requested
            )
            for record, plan in zip(run.passes, plans, strict=True):
                record["loras"] = [
                    {**files.loras[item.name].evidence(), "weight": item.weight}
                    for item in plan.loras
                ]
            block = {
                "companion_version": COMPANION_VERSION,
                "graph": SDXL_I2I_MASKED.reference(),
                "detectors": detectors,
                "onnxruntime": _onnxruntime_version(),
                "character_lora_rule": _character_rule(prompts.config),
                "clip_skip": _clip_skip(base),
                "assets": {
                    "checkpoint": checkpoint.evidence(),
                    "vae": vae.evidence() if vae is not None else None,
                },
                "passes": run.passes,
                **session.evidence,
            }
            if outcome.image is None:
                reason = "no eligible face or hand mask"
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
                request, source, composite, original, outcome, prompts, seed, vae_name,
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
        return self._hold_after_success(
            result, session.claim, sdxl_warm_key(self.backend_id), request
        )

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
        vae_name: str,
        records: Mapping[str, Any],
    ) -> Any:
        from src.image_backends.comfy_sdxl_profile import SDXL_RUN_PROFILE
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
            "vae": vae_name,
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
            **records,
            "config": {
                "model": request.selected_model,
                "vae": vae_name,
                "seed": seed,
                "width": original.width,
                "height": original.height,
                "sampler_name": config.get("adetailer_sampler", "DPM++ 2M Karras"),
                "scheduler": config.get("scheduler"),
                "steps": config.get("adetailer_steps", 14),
                "cfg_scale": config.get("adetailer_cfg", 5.5),
                "denoising_strength": config.get("adetailer_denoise", 0.32),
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
                    "model_profile": SDXL_RUN_PROFILE.reference(),
                    "graph": SDXL_I2I_MASKED.reference(),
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


def _base_settings(request: Any) -> list[Mapping[str, Any]]:
    """Where the picture's CLIP skip and VAE are set: the job's txt2img stage first, then the job itself."""

    job = request.execution_config or {}
    stage = job.get("txt2img")
    return [part for part in (stage, job) if isinstance(part, Mapping)]


def _clip_skip(sources: Sequence[Mapping[str, Any]]) -> int:
    from src.image_backends.comfy_sdxl_profile import MAX_CLIP_SKIP

    value = next((part["clip_skip"] for part in sources if part.get("clip_skip") is not None), 1)
    if type(value) is not int or not 1 <= value <= MAX_CLIP_SKIP:
        raise FacePassError(f"CLIP skip {value!r} is outside 1..{MAX_CLIP_SKIP}")
    return value


def _vae_name(request: Any, sources: Sequence[Mapping[str, Any]]) -> str:
    from src.image_backends.comfy_sdxl_profile import _NO_VAE

    value = request.selected_vae or next((part["vae"] for part in sources if part.get("vae")), "")
    text = str(value or "").strip()
    return "" if text.lower() in _NO_VAE else text


__all__ = ["FacePassLegMixin", "sdxl_warm_key"]
