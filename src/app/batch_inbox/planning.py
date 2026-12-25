"""Plan a received batch into compiled job records, one planner per intent kind (IDLE-GPU-100 slice IG-3).

Each planner hands the intent to the builder its surface already uses, and every record comes out of ``compile_njr``:

* ``video_workflow``: ``VideoWorkflowNjrBuilder`` (the Video Workflow tab and the phone), one clip per source;
* ``eval_suite_run``: ``VideoEvalRunService.plan`` (the Video Eval panel), every case and arm the filter keeps;
* ``image_recipe``: the operator's Custom profile through ``build_cli_njr`` (txt2img) or ``ReprocessJobBuilder``
  (img2img from ``source``); its ``mask``, ``outpaint`` and ``controlnet`` blocks are planned in ``image_edits``.

Then each record is re-identified once by ``derive_njr``: a deterministic job id minted from the batch id, its digest
and the intent's position, and the ``stablenew.batch.v1`` descriptor of ``BatchKind.INBOX`` carrying the frozen
header. Planning builds and queues nothing else: no runner, no backend, no download. A missing model, node or weights
file refuses the batch as ``model_missing``.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from src.app.batch_inbox.exact_recipe import resolve_exact_recipe
from src.app.batch_inbox.image_edits import (
    ControlNetFolder,
    default_controlnet_folder,
    freeze_unit,
    plan_edit,
    require_controlnet_model,
    with_conditioning,
)
from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.app.batch_inbox.recipe_carried import (
    FACE_PASS_SECTION,
    asks_face_pass,
    check_carried,
)
from src.app.batch_inbox.schema import (
    CONTINUE_FIELD,
    OWNER_PLAN,
    BatchFile,
    EvalSuiteRunIntent,
    ImageRecipeIntent,
    VideoWorkflowIntent,
)
from src.conditioning.controlnet import SLOT_FIELD
from src.generation_profiles.contract import IDENTITY_EXACT, RECIPE_FLOW_SHIFT
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.njr_compiler import NjrDerivation, derive_njr
from src.pipeline.policy_warnings import (
    ACCEPTED_WARNINGS_KEY,
    SURFACE_BATCH_INBOX,
    accepted_warning_records,
    pending_warnings,
    with_accepted_warnings,
    with_provenance_metadata,
)
from src.queue.batch_membership import VERSIONED_DESCRIPTOR_KEY, build_inbox_descriptor
from src.services.model_file_health import LOADER_FOLDERS
from src.video.clip_finishing import FINISHING_KEY, UPSCALE_SEEDVR2
from src.video.video_interpolation import RIFE_METHOD
from src.video.wan_helper_loras import HELPER_LORAS_KEY
from src.video.workflow_asset_integrity import UNPINNED_FOLDER_KINDS

logger = logging.getLogger(__name__)

JOB_ID_SCHEME = "batch-inbox-job-v1"


class IntentPlanner(Protocol):
    """``plan`` returns the compiled records of one intent, in a stable order, or raises.

    ``BatchRejected(MODEL_MISSING)`` refuses the batch for a missing model; any ``ValueError``, ``RuntimeError``,
    ``OSError`` or ``KeyError`` refuses it as ``planning_failed``.
    """

    def plan(self, batch: BatchFile, index: int, intent: Any) -> Sequence[NormalizedJobRecord]: ...


@dataclass(frozen=True)
class PlannedJob:
    job_id: str
    intent_index: int
    record: NormalizedJobRecord = field(repr=False, compare=False)
    #: A continuation: ``record`` is its preview, and this builds and admits the real job through the submit it gets.
    commit: Callable[[Callable[[list[NormalizedJobRecord]], Any]], None] | None = field(
        default=None, repr=False, compare=False
    )


@dataclass(frozen=True)
class BatchPlan:
    batch_id: str
    digest: str
    jobs: tuple[PlannedJob, ...]
    #: Warning codes the plan raised that neither the file (under ``owner_plan``) nor the owner accepted (OD-5).
    needs_ok: tuple[str, ...] = ()
    #: Every warning code the plan raised.
    warnings: tuple[str, ...] = ()

    @property
    def job_ids(self) -> tuple[str, ...]:
        return tuple(job.job_id for job in self.jobs)


def inbox_job_id(batch_id: str, digest: str, intent_index: int, sub_index: int) -> str:
    """The job id of the ``sub_index``-th record of intent ``intent_index``. The same file always mints the same ids."""

    text = f"{JOB_ID_SCHEME}:{batch_id}:{digest}:{intent_index}:{sub_index}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def batch_header(batch: BatchFile) -> dict[str, Any]:
    """The header frozen into every job's descriptor, so a job explains itself in History."""

    return {
        "label": batch.label,
        "reason": batch.reason,
        "review": batch.review.kind,
        "authorization": batch.authorization.reference,
        "digest": batch.digest,
    }


def declared_warnings(batch: BatchFile) -> frozenset[str]:
    """OD-5: the file's ``accepted_warnings`` count as the opt-in only under an owner-approved plan."""

    if batch.authorization.kind != OWNER_PLAN:
        return frozenset()
    return frozenset(batch.accepted_warnings)


def _warning_codes(record: NormalizedJobRecord) -> list[str]:
    codes = [
        str(item.get("code") or "") for item in accepted_warning_records(record.extra_metadata)
    ]
    codes += [warning.code for warning in pending_warnings(record)]
    return [code for code in codes if code]


def _on_batch_surface(record: NormalizedJobRecord) -> NormalizedJobRecord:
    """Freeze every warning the build raised as accepted on ``batch_inbox``: the batch is where it was accepted.

    A builder that froze its warnings for the desktop (the eval panel's default form) is re-stamped, and Preview's
    pending warnings (N1b) are accepted, so the record never claims a surface it did not come from.
    """

    metadata = dict(record.extra_metadata or {})
    accepted = accepted_warning_records(metadata)
    if accepted:
        metadata[ACCEPTED_WARNINGS_KEY] = [
            {**item, "surface": SURFACE_BATCH_INBOX} for item in accepted
        ]
        record = with_provenance_metadata(record, metadata)
    accepted_record: NormalizedJobRecord = with_accepted_warnings(
        record, pending_warnings(record), surface=SURFACE_BATCH_INBOX
    )
    return accepted_record


def stamp_records(
    batch: BatchFile, index: int, records: Sequence[NormalizedJobRecord]
) -> tuple[PlannedJob, ...]:
    """Re-identify one intent's records: deterministic id, the ``inbox`` descriptor and the batch surface."""

    header = batch_header(batch)
    descriptor = build_inbox_descriptor(
        batch.batch_id,
        source_index=index,
        source_count=len(batch.intents),
        header=header,
    )
    planned: list[PlannedJob] = []
    for sub_index, record in enumerate(records):
        record = _on_batch_surface(record)
        metadata = {
            key: value
            for key, value in dict(record.provenance.metadata or {}).items()
            if key not in ("review_batch", "batch_id")  # one identity: the inbox batch's
        }
        metadata[VERSIONED_DESCRIPTOR_KEY] = dict(descriptor)
        job_id = inbox_job_id(batch.batch_id, batch.digest, index, sub_index)
        derived = derive_njr(
            record,
            NjrDerivation(job_id=job_id, provenance=replace(record.provenance, metadata=metadata)),
        )
        planned.append(PlannedJob(job_id=job_id, intent_index=index, record=derived))
    return tuple(planned)


def plan_batch(
    batch: BatchFile,
    planners: Mapping[str, IntentPlanner],
    *,
    approved: Collection[str] = (),
) -> BatchPlan:
    """Plan every intent, all or none. ``approved`` are the codes the owner accepted for this batch (OD-5 tap)."""

    jobs: list[PlannedJob] = []
    for index, intent in enumerate(batch.intents):
        planner = planners.get(intent.kind)
        if planner is None:
            raise BatchRejected(
                RejectReason.INTENT_KIND_UNKNOWN,
                f"no planner for {intent.kind}",
                intent_index=index,
            )
        try:
            records = tuple(planner.plan(batch, index, intent))
        except BatchRejected as rejection:
            if rejection.intent_index is None:
                raise BatchRejected(
                    rejection.reason, rejection.detail, intent_index=index
                ) from rejection
            raise
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            raise BatchRejected(
                RejectReason.PLANNING_FAILED, str(exc) or type(exc).__name__, intent_index=index
            ) from exc
        if not records:
            raise BatchRejected(
                RejectReason.PLANNING_FAILED, "the intent planned no job", intent_index=index
            )
        stamped = stamp_records(batch, index, records)
        commit_for = getattr(planner, "commit_for", None)
        commit = None if commit_for is None else commit_for(batch, index, intent, stamped)
        if commit is not None:
            stamped = tuple(replace(job, commit=commit) for job in stamped)
        jobs.extend(stamped)
    raised = sorted({code for job in jobs for code in _warning_codes(job.record)})
    allowed = declared_warnings(batch) | frozenset(approved)
    return BatchPlan(
        batch_id=batch.batch_id,
        digest=batch.digest,
        jobs=tuple(jobs),
        needs_ok=tuple(code for code in raised if code not in allowed),
        warnings=tuple(raised),
    )


# -- video_workflow -------------------------------------------------------------------------------------------------

#: Batch field -> Video Workflow form key. Anything not here is passed under its own name.
_VIDEO_FORM_KEYS = {"frames": "frame_count"}


def _interpolation_form(value: Any) -> dict[str, Any]:
    """``smooth`` as the form's ``interpolation`` block: a bool as before, or an object naming method and factor."""

    if not isinstance(value, Mapping):
        return {"enabled": bool(value)}
    block: dict[str, Any] = {"enabled": True, "method": value.get("method", RIFE_METHOD)}
    if "factor" in value:
        block["multiplier"] = value["factor"]
    return block


def video_form(intent: VideoWorkflowIntent) -> dict[str, Any]:
    """The Video Workflow form an operator would fill for ``intent``.

    The experimental opt-in is set for an experimental workflow: the build then raises its warning, which the batch
    must have accepted (OD-5) or the batch waits as "needs your OK". Nothing here sets priority, an output route or a
    licence confirmation.
    """

    form: dict[str, Any] = {
        "workflow_id": intent.workflow,
        "workflow_version": intent.version,
        "experimental_opt_in": True,
        "warning_surface": SURFACE_BATCH_INBOX,
    }
    for key, value in dict(intent.fields).items():
        if key == "smooth":
            form["interpolation"] = _interpolation_form(value)
        elif key == "loras":
            form[HELPER_LORAS_KEY] = [dict(slot) for slot in value]
        elif key == "seedvr2":
            if value["enabled"]:
                form[FINISHING_KEY] = {"upscale": True, "upscale_method": UPSCALE_SEEDVR2}
        elif key == "mid_anchor_paths":
            form[key] = list(value or ())
        else:
            form[_VIDEO_FORM_KEYS.get(key, key)] = value
    return form


def _pinned_files(spec: Any) -> dict[str, str]:
    """``file name -> ComfyUI folder kind`` of the weights ``spec`` pins with their folder."""

    policy = (getattr(spec, "backend_defaults", None) or {}).get("asset_integrity") or {}
    return {
        str(filename): str(asset.get("folder") or "")
        for source in (policy, *(policy.get("additional_sources") or ()))
        for filename, asset in dict(source.get("files") or {}).items()
    }


def _unpinned_files(spec: Any) -> dict[str, str]:
    """``file name -> ComfyUI folder kind`` of the required model files ``spec`` declares without pinning a folder.

    The folder is the one the loader node named by the dependency reads; ``""`` when that loader is not known.
    """

    pinned = _pinned_files(spec)
    return {
        dependency.locator: LOADER_FOLDERS.get(
            str(getattr(dependency, "version_hint", "")).partition(".")[0], ""
        )
        for dependency in getattr(spec, "dependency_specs", None) or ()
        if dependency.dependency_kind == "model_file"
        and dependency.required
        and dependency.locator not in pinned
    }


def declares_model_files(spec: Any) -> bool:
    return bool(_pinned_files(spec) or _unpinned_files(spec))


def workflow_asset_kinds(spec: Any) -> tuple[str, ...]:
    """The model folder kinds the files of ``spec`` may live in."""

    kinds = {folder for folder in _pinned_files(spec).values() if folder}
    if _unpinned_files(spec):
        kinds.update(UNPINNED_FOLDER_KINDS)
    return tuple(sorted(kinds))


def missing_workflow_models(spec: Any, folders: Mapping[str, Sequence[Path]]) -> tuple[str, ...]:
    """The declared weights files of ``spec`` that are not there. Presence only: nothing is hashed or fetched.

    A file must lie in its folder kind (pinned, or the one its loader reads); only a file of an unknown loader may lie
    in any searched model folder.
    """

    everywhere = [root for values in folders.values() for root in values]
    missing: list[str] = []
    for filename, folder in (*_pinned_files(spec).items(), *_unpinned_files(spec).items()):
        roots = folders.get(folder, ()) if folder else everywhere
        if any((Path(root) / filename).is_file() for root in roots):
            continue
        note = f"{filename} (models/{folder})" if folder else filename
        if any((Path(root) / filename).is_file() for root in everywhere):
            note += " - it lies in another model folder"
        missing.append(note)
    return tuple(missing)


class VideoWorkflowPlanner:
    """One clip per source through ``VideoWorkflowNjrBuilder``: freeze the inputs, then build, as the phone does."""

    def __init__(
        self,
        builder: Any,
        *,
        model_folders: Callable[[Any], Mapping[str, Sequence[Path]] | None] | None = None,
        continuer: Any = None,
    ) -> None:
        self._builder = builder
        self._model_folders = model_folders
        self._continuer = continuer

    def plan(
        self, batch: BatchFile, index: int, intent: VideoWorkflowIntent
    ) -> list[NormalizedJobRecord]:
        continued = CONTINUE_FIELD in intent.fields
        if not intent.sources and not continued:
            raise ValueError("a video_workflow intent names at least one source")
        if continued and self._continuer is None:
            raise ValueError("continuing a clip is not available here")
        form = video_form(intent)
        form.pop(CONTINUE_FIELD, None)
        spec = self._builder.spec_for(form)
        self._require_models(spec, index)
        if continued:
            return [self._continuer.preview(self._builder, intent, form)]
        records: list[NormalizedJobRecord] = []
        for source in intent.sources:
            frozen = self._builder.freeze_inputs(Path(source), form)
            built = self._builder.build_job(form, frozen)
            records.append(built.njr)
        return records

    def commit_for(
        self,
        batch: BatchFile,
        index: int,
        intent: VideoWorkflowIntent,
        previewed: Sequence[PlannedJob],
    ) -> Callable[[Callable[[list[NormalizedJobRecord]], Any]], None] | None:
        """A continuation is built at admission, under the previewed job id and with no warning the plan lacked."""

        if CONTINUE_FIELD not in intent.fields:
            return None
        accepted = {code for job in previewed for code in _warning_codes(job.record)}

        def commit(submit: Callable[[list[NormalizedJobRecord]], Any]) -> None:
            def admit(records: list[NormalizedJobRecord]) -> list[str]:
                stamped = stamp_records(batch, index, records)
                unseen = {c for job in stamped for c in _warning_codes(job.record)} - accepted
                if unseen:
                    raise BatchRejected(
                        RejectReason.PLANNING_FAILED,
                        f"the continuation raises {', '.join(sorted(unseen))}, which was not planned",
                        intent_index=index,
                    )
                submit([job.record for job in stamped])
                return [job.job_id for job in stamped]

            self._continuer.queue(intent, admit)

        return commit

    def _require_models(self, spec: Any, index: int) -> None:
        if self._model_folders is None:
            return
        name = f"{getattr(spec, 'workflow_id', '?')}@{getattr(spec, 'workflow_version', '?')}"
        if not declares_model_files(spec):
            logger.warning("Inbox: %s declares no model files; its models were not checked", name)
            return
        try:
            folders = self._model_folders(spec)
        except (OSError, ValueError) as exc:
            logger.warning("Inbox: model folders unreadable; %s was not checked: %s", name, exc)
            return
        if folders is None:
            logger.warning(
                "Inbox: no local ComfyUI is set up; the models of %s were not checked", name
            )
            return
        missing = missing_workflow_models(spec, folders)
        if missing:
            raise BatchRejected(
                RejectReason.MODEL_MISSING,
                f"{name} needs {', '.join(missing)}; nothing is downloaded",
                intent_index=index,
            )


# -- eval_suite_run -------------------------------------------------------------------------------------------------


def _bare_digest(value: str) -> str:
    return value.split(":", 1)[1] if value.startswith("sha256:") else value


def filter_suite(suite: Any, cases: Iterable[str], arms: Iterable[str]) -> Any:
    """The suite with only the named cases and arms (all of them when a filter is empty). An unknown id refuses."""

    wanted_cases, wanted_arms = tuple(cases), tuple(arms)
    case_ids = {case.case_id for case in suite.cases}
    arm_ids = {arm.arm_id for arm in suite.arms}
    unknown = [item for item in wanted_cases if item not in case_ids]
    unknown += [item for item in wanted_arms if item not in arm_ids]
    if unknown:
        raise ValueError(f"the suite has no case or arm {', '.join(sorted(unknown))}")
    kept_cases = tuple(c for c in suite.cases if not wanted_cases or c.case_id in wanted_cases)
    kept_arms = tuple(a for a in suite.arms if not wanted_arms or a.arm_id in wanted_arms)
    return replace(suite, cases=kept_cases, arms=kept_arms)


class EvalSuiteRunPlanner:
    """The Video Eval panel's planner over the named suite, checked against the digest the batch froze.

    ``plan_suite`` is the panel's own planning (``VideoEvalController.plan_eval_suite``). ``manifest_sink``, when
    given, receives each intent's plan under a deterministic run id, with the inbox job ids in plan order (the records
    are re-identified by ``stamp_records``), so the eval report finds the run as it finds one admitted from the panel.
    """

    def __init__(
        self,
        plan_suite: Callable[[Any], Any],
        *,
        load_suite: Callable[[Path], Any] | None = None,
        manifest_sink: Callable[[Any, tuple[str, ...]], None] | None = None,
    ) -> None:
        self._plan_suite = plan_suite
        self._load_suite = load_suite
        self._manifest_sink = manifest_sink

    def plan(
        self, batch: BatchFile, index: int, intent: EvalSuiteRunIntent
    ) -> list[NormalizedJobRecord]:
        suite = (self._load_suite or _load_eval_suite)(Path(intent.suite))
        if _bare_digest(str(suite.sha256)) != _bare_digest(intent.suite_digest):
            raise ValueError("the eval suite changed after the batch named its digest")
        plan = self._plan_suite(filter_suite(suite, intent.cases, intent.arms))
        if not plan.eligible:
            raise ValueError("; ".join(plan.errors) or "the eval suite is not queueable")
        if self._manifest_sink is not None:
            job_ids = tuple(
                inbox_job_id(batch.batch_id, batch.digest, index, sub)
                for sub in range(len(plan.jobs))
            )
            self._manifest_sink(replace(plan, run_id=eval_run_id(batch.batch_id, index)), job_ids)
        return [job.njr for job in plan.jobs]


def _load_eval_suite(path: Path) -> Any:
    from src.video.video_eval_suite import load_eval_suite

    return load_eval_suite(path)


def eval_run_id(batch_id: str, index: int) -> str:
    """The eval run id of intent ``index``: stable, so a restart writes the same manifest."""

    return f"inbox_{batch_id}_{index}"


# -- image_recipe ---------------------------------------------------------------------------------------------------

_PROFILE_SETTINGS = ("sampler_name", "scheduler", "steps", "cfg_scale", "width", "height", "vae")


class ImageRecipePlanner:
    """The operator's Custom profile as a txt2img job (``build_cli_njr``), or img2img from ``source``.

    A recipe saved for an exact profile runs that profile version or is refused (``exact_recipe``).  Either way the
    built job holds every setting the recipe and the intent name, or it is refused (``recipe_carried``).

    ``find_profile(recipe, revision)`` returns the ``GenerationProfile`` or ``None``; ``offered_models()`` the models
    the backend offers (``None`` while unknown). A profile model that is not offered is ``model_missing``.
    """

    def __init__(
        self,
        find_profile: Callable[[str, int], Any],
        offered_models: Callable[[], Collection[str] | None],
        *,
        output_dir: Callable[[], str] | None = None,
        controlnet_folder: ControlNetFolder = default_controlnet_folder,
    ) -> None:
        self._controlnet_folder = controlnet_folder
        self._find_profile = find_profile
        self._offered_models = offered_models
        self._output_dir = output_dir

    def plan(
        self, batch: BatchFile, index: int, intent: ImageRecipeIntent
    ) -> list[NormalizedJobRecord]:
        profile = self._find_profile(intent.recipe, intent.revision)
        if profile is None:
            raise ValueError(f"no recipe {intent.recipe} at revision {intent.revision}")
        settings = {
            key: profile.settings[key] for key in _PROFILE_SETTINGS if key in profile.settings
        }
        if intent.width is not None:
            settings["width"] = intent.width
        if intent.height is not None:
            settings["height"] = intent.height
        if getattr(profile.model, "kind", "") != IDENTITY_EXACT:
            record = self._build(intent, profile, self._model_name(profile, index), settings)
        else:
            exact = resolve_exact_recipe(profile, intent, index, settings, self._offered_models)
            record = self._build(intent, profile, exact.model, exact.settings)
            exact.confirm(record)
        check_carried(profile, intent, record)
        return [record]

    def _build(
        self,
        intent: ImageRecipeIntent,
        profile: Any,
        model: str,
        settings: Mapping[str, Any],
    ) -> NormalizedJobRecord:
        seed = intent.seed if intent.seed is not None else -1
        if intent.mask is not None or intent.outpaint is not None:
            out = self._output_dir() if self._output_dir is not None else "output"
            return plan_edit(intent, model, settings, seed, out)
        if intent.source:
            return self._img2img(intent, profile, model, settings, seed)
        from src.pipeline.cli_njr_builder import build_cli_njr

        txt2img = {
            **settings,
            "model": model,
            "seed": seed,
            "negative_prompt": intent.negative_prompt,
        }
        if (shift := getattr(profile, "flow_shift", None)) is not None:
            txt2img[RECIPE_FLOW_SHIFT] = shift
        evidence: dict[str, Any] | None = None
        if intent.controlnet is not None:
            require_controlnet_model(intent.controlnet, self._controlnet_folder())
            txt2img[SLOT_FIELD], evidence = freeze_unit(intent.controlnet, model)
        face_pass = asks_face_pass(profile, intent)
        config: dict[str, object] = {
            "txt2img": txt2img,
            "pipeline": {
                "img2img_enabled": False,
                "adetailer_enabled": face_pass,
                "upscale_enabled": False,
            },
        }
        if face_pass:
            config["adetailer"] = dict(FACE_PASS_SECTION)
        record = build_cli_njr(prompt=intent.prompt, config=config, batch_size=1, run_name=None)
        return with_conditioning(record, evidence) if evidence is not None else record

    def _img2img(
        self,
        intent: ImageRecipeIntent,
        profile: Any,
        model: str,
        settings: Mapping[str, Any],
        seed: int,
    ) -> NormalizedJobRecord:
        from src.pipeline.reprocess_builder import ReprocessJobBuilder

        stage = {**settings, "seed": seed}
        denoise = dict(getattr(profile, "phone_values", None) or {}).get("denoise")
        if isinstance(denoise, (int, float)) and not isinstance(denoise, bool):
            stage["denoising_strength"] = float(denoise)
        config = {
            "model": model,
            "seed": seed,
            **({"vae": settings["vae"]} if "vae" in settings else {}),
            "img2img": stage,
        }
        return ReprocessJobBuilder().build_reprocess_job(  # type: ignore[no-untyped-call]
            [intent.source],
            ["img2img"],
            config=config,
            output_dir=self._output_dir() if self._output_dir is not None else "output",
            prompt=intent.prompt,
            negative_prompt=intent.negative_prompt,
            model=model,
            pack_name=f"Batch {intent.recipe}",
            source="batch_inbox",
        )

    def _model_name(self, profile: Any, index: int) -> str:
        identity = profile.model
        if getattr(identity, "kind", "") != "model":
            raise ValueError("a batch recipe must be bound to one checkpoint")
        name = str(getattr(identity, "display_name", "") or "")
        offered = self._offered_models()
        if offered is None:
            raise ValueError("the backend's model list is not known yet")
        from src.generation_profiles.startup import model_is_offered

        if not name or not model_is_offered(name, offered):
            raise BatchRejected(
                RejectReason.MODEL_MISSING,
                f"{name or identity.key} is not installed; nothing is downloaded",
                intent_index=index,
            )
        return name


__all__ = [
    "JOB_ID_SCHEME",
    "BatchPlan",
    "EvalSuiteRunPlanner",
    "ImageRecipePlanner",
    "IntentPlanner",
    "PlannedJob",
    "VideoWorkflowPlanner",
    "batch_header",
    "declared_warnings",
    "eval_run_id",
    "filter_suite",
    "inbox_job_id",
    "missing_workflow_models",
    "plan_batch",
    "stamp_records",
    "video_form",
    "workflow_asset_kinds",
]
