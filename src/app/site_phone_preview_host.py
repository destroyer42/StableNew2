"""Capture native inputs on the GUI thread and run the existing Preview compilers off it."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from src.app.review_gateway_settings import ReworkAdjustment
from src.app.site_media_files import SiteOutputError
from src.app.site_native_review import NativeImageReview
from src.app.site_output_catalog import SiteOutputCatalog
from src.app.site_pack_catalog import PreparePack, SitePackCatalog, pack_digest
from src.app.site_phone_admission import PhonePreviewInput
from src.assets.hidden_checkpoints import visible_checkpoints
from src.contracts import PreviewRequest
from src.controller.app_controller_services.pack_draft_service import (
    build_pack_config,
    build_pack_entries,
    edited_row,
    with_run_units,
)
from src.controller.app_controller_services.pack_run_settings import (
    capture_run_context,
    decide_run_settings,
    run_extras_fit,
)
from src.controller.app_controller_services.switched_model_extras import switched_model_texts
from src.controller.eye_repair_job import prepare_eye_repair
from src.controller.klein_edit_job import prepare_klein_edit
from src.controller.masked_edit_service import MaskEditSettings, prepare_mask_edit
from src.controller.outpaint_edit_service import OutpaintSettings, prepare_outpaint_edit
from src.controller.qwen_edit_job import prepare_qwen_edit
from src.controller.review_batch_service import (
    AdetailerPasses,
    ReviewBatchPreview,
    prepare_review_batch,
    review_output_dir,
)
from src.controller.scene_clip_service import prepare_scene_still
from src.pipeline import adetailer_character_lora, eye_repair, klein_face_pass
from src.pipeline.card_settings import apply_card_choices
from src.pipeline.drawn_strokes import draw_mask
from src.pipeline.face_pass_detector import installed_detectors
from src.pipeline.global_prompt_policy import apply_global_prompt_policy
from src.pipeline.image_edit_inputs import read_source, upright_source
from src.pipeline.job_models_v2 import SourceKind
from src.pipeline.outpaint_canvas import extents_for_aspect, plan_geometry
from src.pipeline.policy_warnings import with_pending_warnings
from src.pipeline.reprocess_builder import ReprocessJobBuilder
from src.pipeline.reprocess_config import inherit_recorded_img2img
from src.pipeline.setting_sources import TYPED, SourceCollector, SourceTrail
from src.promptpacks.model_sections import apply_row_section
from src.promptpacks.storage import load_prompt_pack_document, prompt_pack_rows
from src.queue.job_model import JobStatus
from src.queue.job_repository import JobRepository
from src.review.correction_advice import (
    ReviewResources,
    detectors_for,
    resolve_target,
    target_verdict,
)
from src.review.findings import Action
from src.review.review_lineage import LineageSource, find_review_children
from src.review.workflow_adapter import ReviewWorkflowAdapter
from src.utils.file_io import read_prompt_pack
from src.utils.image_metadata import extract_embedded_metadata


def _own_backend_models(listed: list[Any]) -> list[Any]:
    """MODEL-AUDIT: the models that run on their own backend (Ideogram 4, Qwen-Image), as the desktop picker adds them.

    The desktop's Base Generation list appends them to the WebUI checkpoints (``offered_backend_models``); the phone's
    Create form read only the WebUI list, so those models were missing from the phone. They are txt2img-only, so
    ``gateway_models`` (the another-model rework choices) deliberately does not list them.
    """

    from src.api.webui_resources import WebUIResource, WebUIResourceType
    from src.image_backends.model_backend_routing import offered_backend_models

    present = {str(getattr(entry, "name", entry) or "") for entry in listed}
    return [
        WebUIResource(WebUIResourceType.MODEL, internal, display)
        for display, internal in offered_backend_models()
        if internal not in present
    ]


def _saved_checkpoints() -> list[Any]:
    """PHONE-MODEL-LIST-NO-FORGE: the checkpoints the asset registry last saw on disk, for when the live WebUI list is
    empty. Reads the saved registry only (no scan, no hashing, no backend); an unreadable one gives no models."""

    from src.api.webui_resources import WebUIResource, WebUIResourceType
    from src.assets.registry import AssetKind, AssetRegistry

    try:
        records = AssetRegistry().cached_snapshot().records_for(AssetKind.CHECKPOINT)
    except (
        OSError,
        ValueError,
        TypeError,
    ):  # no readable saved inventory simply means no fallback list
        return []
    names: dict[str, Any] = {}
    for record in records:
        for location in record.locations:
            name = location.path.name
            if name and name not in names:
                names[name] = WebUIResource(WebUIResourceType.MODEL, name, name)
    return list(names.values())


def _note_typed(
    trail: SourceTrail, command: PreparePack, config: dict[str, Any], words: Mapping[str, Any]
) -> None:
    """UXM-05: tell ``trail`` which stages and global words the phone set for this run; ``config`` is not changed."""

    if command.stages:
        chosen = {f"{stage}_enabled": on for stage, on in command.stages}
        trail.step(config, TYPED, stated={"pipeline": chosen})
    typed = {key: value for key, value in command.global_policy if key in words}
    if not typed:
        return
    after = apply_global_prompt_policy(config, **{**words, **typed})
    stated: dict[str, Any] = {"pipeline": {}}
    for part in ("positive", "negative"):
        if f"{part}_enabled" in typed or f"{part}_text" in typed:
            switch = f"apply_global_{part}_txt2img"
            stated["pipeline"][switch] = after["pipeline"][switch]
            stated[f"global_{part}_prompt"] = after[f"global_{part}_prompt"]
    trail.step(after, TYPED, stated=stated)


#: How long a read on the UI thread may take, and how often the wait looks whether the app is closing.
CAPTURE_TIMEOUT_SECONDS = 8.0
CAPTURE_POLL_SECONDS = 0.1


class PhonePreviewHost:
    def __init__(self, app: Any, repository: JobRepository, review_records: Path) -> None:
        self._app = app
        self._repository = repository
        self._review_records = review_records

    def _capture[T](self, read: Callable[[], T]) -> T:
        future: Future[T] = Future()

        def capture() -> None:
            if not future.set_running_or_notify_cancel():
                return
            try:
                if self._app._is_shutting_down:
                    raise SiteOutputError("app_shutting_down")
                future.set_result(read())
            except Exception as exc:  # noqa: BLE001 - transfer native callback failures to the request thread
                future.set_exception(exc)

        # The app drops a dispatched callback once it is closing, so nothing would ever answer: say so at once, and
        # stop waiting when the close begins during the wait (the sync thread must end before the shutdown deadline).
        if self._app._is_shutting_down:
            raise SiteOutputError("app_shutting_down")
        self._app._ui_dispatch(capture)
        deadline = time.monotonic() + CAPTURE_TIMEOUT_SECONDS
        while True:
            try:
                return future.result(timeout=CAPTURE_POLL_SECONDS)
            except TimeoutError as exc:
                if self._app._is_shutting_down and not future.done():
                    future.cancel()
                    # No cause: a caller reads an error with a cause as a compiler's reason, not as "closing".
                    raise SiteOutputError("app_shutting_down") from None
                if time.monotonic() >= deadline:
                    future.cancel()
                    raise SiteOutputError("preview_unavailable") from exc

    def packs(self) -> SitePackCatalog:
        app = self._app
        root, packs = self._capture(lambda: (app._packs_dir, list(app.packs)))
        return SitePackCatalog(root, packs)

    def compile_pack(self, command: PreparePack) -> PhonePreviewInput:
        app = self._app
        pack = command.pack

        def capture() -> tuple[Any, ...]:
            revision, _preview = app.app_state.snapshot_accepted_preview()
            return (
                revision,
                app._capture_pack_draft_config(),
                app._build_stage_flags(),
                deepcopy(app._build_randomizer_metadata()),
                app.pipeline_controller,
                capture_run_context(app),
            )

        revision, draft_config, stages, randomizer, compiler, run_context = self._capture(capture)
        saved_config = deepcopy(app._config_manager.load_pack_config(pack.name) or {})

        def require_current() -> None:
            if (
                app._is_shutting_down
                or app.app_state.snapshot_accepted_preview()[0] != revision
                or not any(
                    item.name == pack.name and item.path.resolve() == pack.path
                    for item in app.packs
                )
                or pack_digest(pack.path) != command.digest
                or (app._config_manager.load_pack_config(pack.name) or {}) != saved_config
            ):
                raise SiteOutputError("preview_changed")

        prompts = read_prompt_pack(pack.path)
        if not stages.get("txt2img", True) or max(command.slots) >= len(prompts):
            raise SiteOutputError("image_preview_required")
        stages = {**stages, **dict(command.stages)}
        choices = dict(command.card_choices)
        eyes_alone = bool(choices.get(eye_repair.KEY)) and not stages.get("adetailer")
        if (
            eyes_alone
        ):  # EYE-REPAIR-PASS: it is a pass of that stage, and does not ask for the others
            stages["adetailer"] = True
        run_settings = decide_run_settings(
            run_context, pack.path, saved_config, draft_config, command.overrides
        )
        trail = SourceTrail() if command.explain else None
        config_snapshot = build_pack_config(
            draft_config,
            deepcopy(saved_config),
            stages,
            randomizer,
            overrides=command.overrides,
            run_settings=run_settings,
            trail=trail,
        )
        if trail is not None:
            _note_typed(trail, command, config_snapshot, draft_config.global_prompt_policy)
        apply_card_choices(config_snapshot, choices)
        if eyes_alone:
            config_snapshot["adetailer"].update(eye_repair.ALONE)
        for key, chosen_value in (
            (adetailer_character_lora.KEY, command.keep_face_lora),
            (klein_face_pass.KEY, command.klein_face_pass),
        ):
            if chosen_value is not None:
                face = config_snapshot.setdefault("adetailer", {})
                if chosen_value:
                    face[key] = True
                else:
                    face.pop(key, None)
        rows = (
            prompt_pack_rows(load_prompt_pack_document(pack.path))
            if command.row_edits or command.row_units
            else []
        )
        if any(slot >= len(rows) for slot, _positive, _negative in command.row_edits) or any(
            slot >= len(rows) for slot, _units in command.row_units
        ):
            raise SiteOutputError("promptpack_changed")
        if command.section_family:  # PMF-5
            rows = [apply_row_section(row, command.section_family)[0] for row in rows]
        row_overrides = {
            slot: edited_row(rows[slot], positive, negative)
            for slot, positive, negative in command.row_edits
        }
        for slot, units in command.row_units:
            row_overrides[slot] = with_run_units(row_overrides.get(slot, rows[slot]), units)
        entries = build_pack_entries(
            pack.name,
            pack,
            prompts,
            config_snapshot,
            stages,
            randomizer,
            slots=command.slots,
            row_overrides=row_overrides,
            matrix_overrides=dict(command.row_matrices),
            trail=trail,
        )
        require_current()
        chosen = config_snapshot.get("txt2img") or {}
        extras_fit = run_extras_fit(
            run_context,
            str(
                chosen.get("model")
                or chosen.get("model_name")
                or config_snapshot.get("model")
                or ""
            ),
        )
        policy = (*command.global_policy, ("extras_fit", extras_fit))
        collector = SourceCollector()
        if command.explain:
            policy = (*policy, ("setting_sources", collector))
        jobs = tuple(
            compiler.get_preview_jobs_for_request(
                PreviewRequest(
                    tuple(entries),
                    use_state_fallback=False,
                    global_policy=policy,
                )
            )
        )
        if {job.prompt_pack_row_index for job in jobs} != set(command.slots) or any(
            job.source.kind is not SourceKind.PROMPT_PACK
            or job.input_image_paths
            or "txt2img" not in job.stage_chain_labels
            or job.prompt_pack_id != pack.name
            for job in jobs
        ):
            raise SiteOutputError("image_preview_required")
        return PhonePreviewInput(
            pack.name,
            jobs,
            require_current,
            settings_note=run_settings.note,
            left_out=dict(extras_fit.left_out) if extras_fit is not None else {},
            sources=tuple(collector.jobs.get(job.job_id) for job in jobs)
            if command.explain
            else (),
        )

    def compile_rework(
        self, catalog: SiteOutputCatalog, key: str, digest: str, stage: str
    ) -> PhonePreviewInput:
        app = self._app
        review = NativeImageReview(catalog.library, self._review_records)
        path, mark, decided = review.rework_mark(key, digest)
        fallback, revision = self._capture(
            lambda: (
                deepcopy(app.build_reprocess_config([stage])),
                app.app_state.snapshot_accepted_preview()[0],
            )
        )
        preview = prepare_review_batch(
            app, image_paths=[str(path)], stages=[stage], fallback_config=fallback
        )
        if preview.blocked or len(preview.jobs) != 1:
            blocked = preview.blocked[0].assessment if preview.blocked else None
            if blocked is not None:
                raise SiteOutputError("rework_operation_unavailable")
            raise SiteOutputError("rework_preview_failed")
        if preview.jobs[0].source.parent_artifact_id != f"sha256:{digest}":
            raise SiteOutputError("media_changed")

        def require_current() -> None:
            current_path, current_mark, _stamp = review.rework_mark(key, digest)
            if (current_path, current_mark) != (
                path,
                mark,
            ) or app.app_state.snapshot_accepted_preview()[0] != revision:
                raise SiteOutputError("preview_changed")
            lineage = find_review_children(
                self._repository, (LineageSource(digest, digest),), limit=12
            )
            if any(
                child.active or (child.created_at > decided and child.status is JobStatus.COMPLETED)
                for child in lineage.children_of(digest)
            ):
                raise SiteOutputError("rework_already_in_progress_or_returned")
            preview.require_queueable()

        return PhonePreviewInput(path.name, preview.jobs, require_current)

    def compile_gateway_fix(
        self,
        path: Path,
        digest: str,
        *,
        face: bool,
        hands: bool,
        adjust: ReworkAdjustment | None = None,
        batch: tuple[str, int] | None = None,
    ) -> PhonePreviewInput:
        """RG-140: the executor's ADetailer face and/or hand pass on exactly the image at ``path``.

        ``batch`` (PHONE-BATCH PB-3a) is ``(batch id, how many pictures)`` of a phone batch: its jobs share one Review
        batch, so History shows one.

        The current ADetailer settings and the backend's detector list are read on the Tk thread; the job is the
        existing Review re-work compile, so it writes under ``<output>/Reprocess`` and records its parent artifact.
        ``adjust`` carries the settings the phone changed (PHONE-REWORK-KNOBS). Refusals are closed codes
        (``SiteOutputError``), never compiler text.
        """

        app = self._app
        fallback, detectors = self._capture(
            lambda: (
                deepcopy(app.build_reprocess_config(["adetailer"])),
                tuple(getattr(app.app_state, "adetailer_detectors", None) or ()),
            )
        )
        baseline = app.extract_reprocess_baseline(path)
        target = resolve_target(baseline, fallback, "adetailer")
        if target.engine_refusal:  # the PC's Review gives the reason in words
            raise SiteOutputError("operation_unsupported")
        action = Action.FACE if face else Action.HANDS
        verdict = target_verdict(action, target)
        if not verdict.allowed:  # N1b: only a positively identified other family is a real block
            raise SiteOutputError("model_family_refused")
        usable = [name for name in detectors if isinstance(name, str) and name.strip()]
        resources = ReviewResources(frozenset(), tuple(usable), target.backend, True)
        faces = detectors_for(Action.FACE, resources) if face else ()
        hand_models = detectors_for(Action.HANDS, resources) if hands else ()
        if (face and not faces) or (hands and not hand_models):
            # Only a pass that ComfyUI has no detector for needs Forge's list.
            raise SiteOutputError("detector_unavailable" if usable else "adetailer_unavailable")
        preview = prepare_review_batch(
            app,
            image_paths=[str(path)],
            stages=["adetailer"],
            fallback_config=fallback,
            adetailer_passes=AdetailerPasses(faces, hand_models),
            config_overrides=adjust.overrides if adjust else None,
            extra_metadata=adjust.metadata if adjust else None,
            batch=batch,
        )
        if preview.blocked or len(preview.jobs) != 1:
            blocked = preview.blocked[0] if preview.blocked else None
            if blocked is not None and blocked.assessment is not None:
                raise SiteOutputError("operation_unsupported")
            raise SiteOutputError("compile_failed")
        job = preview.jobs[0]
        if job.source.parent_artifact_id != f"sha256:{digest}":
            raise SiteOutputError("source_changed")
        job = with_pending_warnings(job, verdict.warnings)
        return PhonePreviewInput(path.name, (job,), preview.require_queueable)

    # -- RG-140 slice 2 ------------------------------------------------------------------------------------------------

    def gateway_models(self) -> tuple[str, ...]:
        """The checkpoints the connected image backend lists, as the model picker has them (read on the Tk thread)."""

        app = self._app

        def read() -> tuple[str, ...]:
            resources = getattr(app.app_state, "resources", None)
            entries = resources.get("models") if isinstance(resources, Mapping) else None
            offered = visible_checkpoints(entries or ())
            names = (str(getattr(entry, "name", entry) or "").strip() for entry in offered)
            return tuple(dict.fromkeys(name for name in names if name))

        return self._capture(read)

    def gateway_samplers(self) -> tuple[str, ...]:
        """The samplers the connected image backend lists, as the sampler picker has them (read on the Tk thread)."""

        app = self._app

        def read() -> tuple[str, ...]:
            resources = getattr(app.app_state, "resources", None)
            entries = resources.get("samplers") if isinstance(resources, Mapping) else None
            names = (str(getattr(entry, "name", entry) or "").strip() for entry in entries or ())
            return tuple(dict.fromkeys(name for name in names if name))

        return self._capture(read)

    def current_checkpoint(self) -> str:
        """The checkpoint the PC's stage cards name now ("" when they name none)."""

        app = self._app

        def read() -> str:
            cards = app._capture_pack_draft_config().stage_overrides
            return str(getattr(getattr(cards, "txt2img", None), "model", None) or "")

        return self._capture(read)

    def gateway_resources(self) -> dict[str, list[Any]]:
        """PHONE-CONTROL P3: the backend's model, VAE, sampler, scheduler and upscaler lists, as the Operator Site's
        Create settings read them (``site_create_settings.option_names``), copied on the Tk thread. Reading the model folder
        for the fallback happens here on the request thread."""

        app = self._app

        def read() -> dict[str, list[Any]]:
            resources = getattr(app.app_state, "resources", None)
            found = resources if isinstance(resources, Mapping) else {}
            lists = {
                name: list(found.get(name) or ())
                for name in ("models", "vaes", "samplers", "schedulers", "upscalers")
            }
            return lists

        lists = self._capture(read)
        if not lists["models"]:
            # WebUI is often released seconds after launch (a ComfyUI job takes the GPU), so its list can stay
            # empty for the whole session: offer its last list (files still there), else the checkpoints
            # already known on disk.
            offline = getattr(getattr(app, "resource_service", None), "offline_models", None)
            lists["models"] = list(offline() if callable(offline) else ()) or _saved_checkpoints()
        # With no model known at all the form waits (``RunPackHandler.ready``).
        lists["models"] += _own_backend_models(lists["models"])
        return lists

    def global_prompt_policy(self) -> dict[str, Any]:
        """PHONE-HELPER-GLOBALS: the desktop's global prompt policy as a new pack compile would freeze it now
        (``positive_text``, ``positive_enabled``, ``negative_text``, ``negative_enabled``), read on the Tk thread."""

        app = self._app
        return self._capture(lambda: dict(app.get_current_global_prompt_policy()))

    def gateway_detectors(self) -> tuple[str, ...]:
        """The detectors a repair can use now: what the connected WebUI lists (read on the Tk thread), else ComfyUI's."""

        app = self._app
        listed = self._capture(
            lambda: tuple(getattr(app.app_state, "adetailer_detectors", None) or ())
        )
        return listed or installed_detectors()

    def image_baseline(self, path: Path) -> dict[str, Any]:
        """The recipe recorded in the image itself (model, prompt, settings), as Review reads it."""

        return dict(self._app.extract_reprocess_baseline(path) or {})

    def gateway_recorded(self, path: Path) -> dict[str, Any]:
        """The metadata embedded in the image, for what it was made with (``{}`` when it has none)."""

        found = extract_embedded_metadata(path)
        return dict(found.payload) if found.status == "ok" and found.payload else {}

    def compile_gateway_img2img(
        self,
        path: Path,
        digest: str,
        *,
        model: str | None = None,
        prompt_add: str = "",
        prompt: str | None = None,
        negative: str | None = None,
        adjust: ReworkAdjustment | None = None,
        batch: tuple[str, int] | None = None,
    ) -> PhonePreviewInput:
        """RG-140 slice 2: the Review img2img re-work of exactly the image at ``path``.

        ``batch`` (PHONE-BATCH PB-3b) is ``(batch id, how many pictures)`` of a phone batch: its jobs share one Review
        batch, so History shows one.

        ``model`` swaps the checkpoint ("another model"); ``prompt_add`` is appended to the recorded prompt ("prompt
        tweak"). PHONE-CONTROL P2: ``prompt`` and ``negative`` replace the recorded ones (an empty ``negative`` leaves
        none). It starts from the picture's own settings and size, and ``adjust`` lays what the phone changed over
        them. The desktop's current img2img settings (read on the Tk thread) give the denoise and fill only what the
        picture never recorded. The job writes under ``<output>/Reprocess`` with its parent artifact recorded.
        """

        app = self._app
        fallback = self._capture(lambda: deepcopy(app.build_reprocess_config(["img2img"])))
        added = prompt_add or (adjust.prompt_extra if adjust else "")
        context = self._capture(lambda: capture_run_context(app)) if model is not None else None
        preview = prepare_review_batch(
            app,
            image_paths=[str(path)],
            stages=["img2img"],
            fallback_config=fallback,
            prompt_delta=prompt if prompt is not None else added,
            prompt_mode="replace" if prompt is not None else "append",
            negative_prompt_delta=negative or "",
            negative_prompt_mode="replace" if negative else "append",
            clear_negative_prompt=negative == "",
            model_override=model,
            run_context=context,
            config_overrides=adjust.overrides if adjust else None,
            extra_metadata=adjust.metadata if adjust else None,
            batch=batch,
        )
        if preview.blocked or len(preview.jobs) != 1:
            blocked = preview.blocked[0] if preview.blocked else None
            if blocked is not None and blocked.assessment is not None:
                raise SiteOutputError("operation_unsupported")
            raise SiteOutputError("compile_failed")
        job = preview.jobs[0]
        if job.source.parent_artifact_id != f"sha256:{digest}":
            raise SiteOutputError("source_changed")
        return PhonePreviewInput(
            path.name, (job,), preview.require_queueable, left_out=preview.left_out
        )

    def compile_gateway_ideogram46_edit(
        self, path: Path, digest: str, *, instruction: str, metadata: Mapping[str, Any]
    ) -> PhonePreviewInput:
        """IMG-IDEOGRAM46-EDIT: Review's Ideogram 4.6 edit of exactly the image at ``path``, by ``instruction``."""

        preview = prepare_review_batch(
            self._app,
            image_paths=[str(path)],
            stages=["img2img"],
            fallback_config={},  # the edit freezes its whole configuration itself
            prompt_delta=instruction,
            prompt_mode="replace",
            source_metadata_by_image=ReviewWorkflowAdapter.with_ideogram46_edit_request(
                None, [path]
            ),
            extra_metadata=dict(metadata),
        )
        return self._one_edit(preview, path, digest)

    def compile_gateway_qwen_edit(
        self, path: Path, digest: str, *, instruction: str, metadata: Mapping[str, Any]
    ) -> PhonePreviewInput:
        """QWEN-EDIT-APP: Review's Qwen edit of exactly the image at ``path``, by ``instruction``."""

        preview = prepare_qwen_edit(self._app, path, instruction, metadata=metadata)
        return self._one_edit(preview, path, digest)

    def compile_gateway_scene_still(
        self, path: Path, digest: str, setting: Path, request: Mapping[str, Any]
    ) -> PhonePreviewInput:
        """COMPOSE-SCENE-FORM: the still of the person at ``path`` in ``setting``, carrying its clip's ``request``."""

        preview = prepare_scene_still(self._app, path, setting, request)
        return self._one_edit(preview, path, digest)

    def compile_gateway_eyes(self, path: Path, digest: str, **asked: Any) -> PhonePreviewInput:
        """EYE-REPAIR-PASS: Review's eye repair of exactly the image at ``path``; ``EyeRepairRefused`` says why not."""

        app = self._app
        fallback = self._capture(lambda: deepcopy(app.build_reprocess_config(["adetailer"])))
        return self._one_edit(prepare_eye_repair(app, path, fallback, **asked), path, digest)

    def compile_gateway_klein_edit(
        self,
        path: Path,
        digest: str,
        *,
        instruction: str,
        metadata: Mapping[str, Any],
        engine: str = "",
        second: Path | None = None,
    ) -> PhonePreviewInput:
        """PHONE-KLEIN-EDIT: Review's Klein edit of exactly the image at ``path``, by ``instruction``."""

        preview = prepare_klein_edit(
            self._app, path, instruction, metadata=metadata, engine=engine, second=second
        )
        return self._one_edit(preview, path, digest)

    @staticmethod
    def _one_edit(preview: ReviewBatchPreview, path: Path, digest: str) -> PhonePreviewInput:
        if preview.blocked or len(preview.jobs) != 1:
            raise SiteOutputError("compile_failed")
        job = preview.jobs[0]
        if job.source.parent_artifact_id != f"sha256:{digest}":
            raise SiteOutputError("source_changed")
        return PhonePreviewInput(path.name, (job,), preview.require_queueable)

    def compile_gateway_outpaint(
        self,
        path: Path,
        digest: str,
        *,
        ratio: tuple[int, int],
        adjust: ReworkAdjustment | None = None,
    ) -> PhonePreviewInput:
        """RG-140 slice 2: Review's canvas extension to ``ratio``: every original pixel kept, the new space generated.

        The new space is described by the image's own recorded prompt. Refusals are closed codes: ``no_change`` (the
        image already has the ratio), ``size_unsupported`` (beyond the outpaint size limit), ``prompt_required``.
        """

        app = self._app
        fallback = self._capture(lambda: deepcopy(app.build_reprocess_config(["img2img"])))
        baseline = self.image_baseline(path)
        prompt = str(baseline.get("prompt") or "").strip()
        if not prompt:
            raise SiteOutputError("prompt_required")
        with Image.open(path) as image:
            size = ImageOps.exif_transpose(image).size
        extents = extents_for_aspect(size, ratio)
        if extents is None:
            raise SiteOutputError("no_change")
        try:
            plan_geometry(size, extents)
        except ValueError as exc:
            raise SiteOutputError("size_unsupported") from exc
        settings = OutpaintSettings(prompt, extents)
        if adjust is not None:
            words = ReviewWorkflowAdapter.apply_prompt_delta(prompt, adjust.prompt_extra, "append")
            settings = replace(settings, prompt=words)
            if adjust.denoise is not None:
                settings = replace(settings, denoise=adjust.denoise)
            recorded = ReprocessJobBuilder._merge_nested_dicts(
                inherit_recorded_img2img(baseline.get("config"), baseline)[0],
                dict(adjust.overrides),
            )
            # Already inherited, under the phone's changes: not to be laid over them again.
            baseline = {**baseline, "config": recorded, "generation": {}}
        try:
            preview = prepare_outpaint_edit(
                source_path=str(path),
                source_sha256=digest,
                settings=settings,
                fallback_config=fallback,
                baseline=baseline,
                output_dir=review_output_dir(app),
                extra_metadata=adjust.metadata if adjust else None,
            )
        except ValueError as exc:  # the target cannot outpaint (N1b real block) or the source moved
            raise SiteOutputError("operation_unsupported") from exc
        if preview.job.source.parent_artifact_id != f"sha256:{digest}":
            raise SiteOutputError("source_changed")
        return PhonePreviewInput(path.name, (preview.job,), preview.require_queueable)

    def compile_gateway_masked_edit(
        self,
        path: Path,
        digest: str,
        *,
        drawing: Mapping[str, Any],
        settings: MaskEditSettings,
        model: str | None = None,
        keep_painted: bool = False,
    ) -> PhonePreviewInput:
        """PHONE-PICTURE-TOOLS: Review's masked edit of what ``drawing`` covers, drawn at the picture's own size.

        ``model`` is another checkpoint than the picture's own; its recorded settings are then left out, as for another
        model. A photo stored turned is edited as an upright copy, because that is what was painted on.
        ``keep_painted`` keeps what was painted and changes the rest, as the mask editor's own tick does.
        """

        app = self._app
        fallback = self._capture(lambda: deepcopy(app.build_reprocess_config(["img2img"])))
        baseline = self.image_baseline(path)
        left_out: dict[tuple[str, str], str] = {}
        if model is not None:
            recorded = str(baseline.get("model") or "")
            (negative, painted), left_out = switched_model_texts(
                recorded,
                model,
                [str(baseline.get("negative_prompt") or ""), settings.prompt],
                context=self._capture(lambda: capture_run_context(app)),
            )
            settings = replace(settings, prompt=painted)
            baseline = {**baseline, "model": model, "config": {}, "generation": {}, "vae": None}
            baseline["negative_prompt"] = negative
        try:
            upright = upright_source(path, digest)
            source = read_source(upright["path"] if upright else path)
            preview = prepare_mask_edit(
                source_path=upright["path"] if upright else str(path),
                source_sha256=source.sha256,
                mask_data=draw_mask(
                    drawing, (source.width, source.height), keep_painted=keep_painted
                ),
                settings=settings,
                fallback_config=fallback,
                baseline=baseline,
                output_dir=review_output_dir(app),
                lineage_sha256=digest,
            )
        except ValueError as exc:  # nothing painted, the target cannot, or the picture is too large
            raise SiteOutputError("operation_unsupported") from exc

        def require_current() -> None:
            if read_source(path).sha256 != digest:
                raise SiteOutputError("source_changed")
            preview.require_queueable()

        require_current()
        left_out = {**left_out, **preview.left_out}
        return PhonePreviewInput(path.name, (preview.job,), require_current, left_out=left_out)
