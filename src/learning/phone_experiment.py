"""PHONE-CONTROL P6 (CTL-LEARN): a Learning test from the phone, through Learning's own Preview and admission.

No Tk. The desktop's Build Preview and Run, split in two:

* ``prepare_picture_test`` (Test a setting on a picture) and ``prepare_proposal_test`` (a proposed next test from
  ``EvidenceProposalPlanner``) freeze the experiment and compile its jobs with Learning's own compiler, the one the
  Model Evidence catalog's Queue Selected uses (``compile_qualification_state``: an isolated ``LearningController``
  running ``build_plan`` and ``_build_variant_njr``, which validates against ``ModelPolicy`` and freezes the
  baseline, the prompt and the seed policy). Build Preview runs once: its frozen draft is saved in the Experiment
  Library (as Queue Selected saves its drafts), and every later compile, the confirm's included, compiles that frozen
  draft without freezing again, so the two agree on exactly what would run. Nothing is queued.
* ``admit_test`` takes the compiled jobs (with the phone's own job identities) and admits them with
  ``QualificationBatchService.admit_entry``: the exact ids written ahead into the saved session,
  then ``LearningExecutionController.submit_experiment_jobs`` (``JobService.submit_njrs``), then confirmed against
  the repository. The Learning tab, its completion tracking, restart reconciliation and ratings see it like any other
  batch experiment. There is no second experiment store, compiler, runner or rating authority here.

A picture test is a controlled-variable txt2img experiment whose baseline is the picture's own recorded recipe: its
checkpoint, sampler, scheduler, steps, CFG, size and seed, and its recorded prompts. One variable changes; every value
uses the same seeds. Its id is derived from the picture and the design, so asking for the same test again finds the
one already made instead of making it twice.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import PureWindowsPath
from typing import Any

from src.gui.learning_state import LearningExperiment, LearningState
from src.learning import baseline_authoring as authoring
from src.learning import lora_composition as lc
from src.learning import lora_variant
from src.learning.design_estimate import range_values
from src.learning.evidence_autopilot import (
    VARIABLES as PROPOSAL_VARIABLES,
)
from src.learning.evidence_autopilot import (
    EvidenceProposalPlanner,
    ProposalPlan,
    ProposalPlanningContext,
)
from src.learning.evidence_proposals import ExperimentProposal
from src.learning.experiment_execution import freeze_snapshot
from src.learning.phone_source import Trace
from src.learning.probe_verdict import probe_sha256
from src.learning.qualification_batch import PreparedExperiment, QualificationBatchService
from src.learning.variable_metadata import get_variable_by_internal_name
from src.pipeline.job_models_v2 import NormalizedJobRecord, WorkloadKind

STAGE = "txt2img"
#: Experiment ids of tests made from the phone; the rest of the id is a digest of the picture and the design.
PHONE_PREFIX = "phone-"
#: Written on the experiment so the PC can find its phone tests (and the rating sitting it registers when they end).
PHONE_KEY = "phone_test"
#: The variables a phone test may vary: Learning's qualification four (internal name -> baseline field).
VARIABLES: Mapping[str, str] = dict(PROPOSAL_VARIABLES)
#: A test on a picture may also compare models or VAEs: the PC's Controlled Variable study over its resource lists
#: (proposals never do, so ``VARIABLES`` is not widened).
RESOURCE_VARIABLES = ("model", "vae")
PICTURE_VARIABLES: Mapping[str, str] = {**VARIABLES, **{key: key for key in RESOURCE_VARIABLES}}
#: Input bounds (design 7), not quotas: 8 values x 4 pictures is at most 32 images.
MIN_VALUES, MAX_VALUES = 2, 8
MIN_IMAGES, MAX_IMAGES = 1, 4
MAX_PROMPT = 16000
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class TestRefused(ValueError):
    """A test that cannot be made; ``code`` is one of the phone protocol's closed detail codes and ``why`` the
    plain words the phone shows ("" for the code's own wording)."""

    __test__ = False  # not a pytest class

    def __init__(self, code: str, message: str = "", *, why: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.why = why


@dataclass(frozen=True)
class PictureRecipe:
    """What a picture was made with, as a Learning txt2img baseline. ``extra_stages`` are left out of the test."""

    baseline: Mapping[str, Any]
    prompt: str
    negative: str
    model: str
    seed: int
    extra_stages: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreparedTest:
    """A frozen, compiled test and the revision of its saved Library draft (admission checks it is unchanged)."""

    state: LearningState
    records: tuple[NormalizedJobRecord, ...]
    summary: Any  # PreviewSummary
    saved_revision: str

    @property
    def experiment(self) -> LearningExperiment:
        experiment = self.state.current_experiment
        if experiment is None:
            raise TestRefused("compile_failed")
        return experiment

    @property
    def fingerprint(self) -> str:
        """The compiled jobs without their ids: two compiles that would queue the same thing agree."""

        bodies = [{**record.to_dict(), "job_id": ""} for record in self.records]
        canonical = json.dumps(bodies, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode()).hexdigest()


Freeze = Callable[
    [LearningState, ProposalPlanningContext, bool], tuple[tuple[NormalizedJobRecord, ...], Any]
]


# -- what can vary -------------------------------------------------------------------------------------------------


def variable_label(variable: str) -> str:
    meta = get_variable_by_internal_name(variable)
    return meta.display_name if meta is not None else variable


def test_variables(resources: Mapping[str, Sequence[Any]]) -> list[dict[str, Any]]:
    """What a phone test may vary, each with its Learning bounds or the PC's current choices (design 5.1)."""

    found: list[dict[str, Any]] = []
    for variable in PICTURE_VARIABLES:
        meta = get_variable_by_internal_name(variable)
        if meta is None:
            continue
        entry: dict[str, Any] = {"key": variable, "label": meta.display_name, "stage": STAGE}
        if meta.value_type == "numeric":
            integer = bool(meta.constraints.get("integer"))
            entry.update(
                kind="integer" if integer else "number",
                min=meta.constraints["min"],
                max=meta.constraints["max"],
                step=meta.constraints.get("step", 1),
            )
        elif variable in RESOURCE_VARIABLES:
            names = authoring.resource_names(resources, str(meta.resource_key))[:200]
            choices = [{"id": _choice_id(name), "label": file_name(name)[:80]} for name in names]
            entry.update(kind="choice", choices=choices)
        else:
            names = authoring.resource_names(resources, str(meta.resource_key))
            # A name that looks like a path is left out: the phone is never sent one.
            plain = [name for name in names if "/" not in name and "\\" not in name][:200]
            entry.update(kind="choice", choices=[{"id": name, "label": name} for name in plain])
        found.append(entry)
    # LOOP-5b: LoRA strength, for a picture that has exactly one LoRA (refused with why for any other). Its bounds are
    # LoRA Composition's own (0 to 2); the step is the Learning variable's default.
    lora = get_variable_by_internal_name(lora_variant.PHONE_VARIABLE)
    if lora is not None:
        low, high = lora_variant.strength_bounds()
        found.append(
            {
                "key": lora_variant.PHONE_VARIABLE,
                "label": lora.display_name,
                "stage": STAGE,
                "kind": "number",
                "min": low,
                "max": high,
                "step": lora.constraints.get("default_step", 0.1),
            }
        )
    return found


def _choice_id(name: str) -> str:
    """Checkpoints and VAEs go to the phone by an opaque id, as their names may be paths."""

    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def file_name(value: Any) -> str:
    """The name shown for a checkpoint or VAE: never its folder."""

    return PureWindowsPath(str(value)).name or str(value)


def _number(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise TestRefused("setting_invalid")
    try:
        number = Decimal(str(value))
    except InvalidOperation as error:
        raise TestRefused("setting_invalid") from error
    if not number.is_finite():
        raise TestRefused("setting_invalid")
    return number


def checked_values(
    variable: str, values: Sequence[Any], resources: Mapping[str, Sequence[Any]]
) -> tuple[list[Any], list[str]]:
    """The values in the order a Learning sweep makes them, and the notes on what was changed (clamped, sorted).

    Numbers must be an even range (Learning makes a numeric sweep from start, end and step); one outside Learning's
    bounds is moved to the bound and noted (warn, don't block). A choice must be in the PC's current list.
    """

    meta = get_variable_by_internal_name(variable)
    if variable not in PICTURE_VARIABLES or meta is None:
        raise TestRefused("setting_unknown")
    if not MIN_VALUES <= len(values) <= MAX_VALUES:
        raise TestRefused("setting_invalid")
    notes: list[str] = []
    if meta.value_type != "numeric":
        names = authoring.resource_names(resources, str(meta.resource_key))
        chosen = [str(value) for value in values]
        if variable in RESOURCE_VARIABLES:
            listed = {_choice_id(name): name for name in names}
            chosen = [listed.get(value, "") for value in chosen]
        if len(set(chosen)) != len(chosen) or any(
            not authoring.is_available(name, names) for name in chosen
        ):
            raise TestRefused("choice_unavailable")
        return chosen, notes
    low, high = _number(meta.constraints["min"]), _number(meta.constraints["max"])
    numbers = []
    for value in values:
        number = _number(value)
        if not low <= number <= high:
            notes.append(f"{value} → {min(max(number, low), high)} (Learning's bounds)")
            number = min(max(number, low), high)
        numbers.append(number)
    ordered = sorted(set(numbers))
    if ordered != numbers:
        notes.append("Values are tested from lowest to highest.")
    if len(ordered) < MIN_VALUES:
        raise TestRefused("no_change")
    integer = bool(meta.constraints.get("integer"))
    if integer and any(number != number.to_integral_value() for number in ordered):
        raise TestRefused("setting_invalid")
    step = ordered[1] - ordered[0]
    shown = [float(number) for number in ordered]
    # Learning sweeps a numeric setting as start, end and step (two decimals); other values cannot be represented.
    if range_values(shown[0], shown[-1], float(step)) != shown:
        raise TestRefused("setting_invalid", "uneven values")
    return [int(number) if integer else float(number) for number in ordered], notes


# -- a picture's recipe --------------------------------------------------------------------------------------------


def picture_recipe(
    record: NormalizedJobRecord, *, seed: int | None = None, run: Trace | None = None
) -> PictureRecipe:
    """The txt2img baseline of the job that made a picture.

    ``run`` is the job's recorded result followed back from the picture (``phone_source.trace``): the seed, variation
    seed and settings its txt2img picture was really made with come first. ``seed`` is the seed in that picture's own
    metadata, then the queued job's (a multi-picture job's is that of its first picture). Raises ``TestRefused`` for a
    picture that was not made by txt2img."""

    if record.workload_kind is not WorkloadKind.IMAGE or not record.stages:
        raise TestRefused("recipe_not_variable", why="That is not a still picture's job.")
    first = record.stages[0]
    if first.stage_type != STAGE:
        raise TestRefused(
            "recipe_not_variable",
            why="That picture was not made by txt2img, so there is no txt2img recipe to test. Pick another.",
        )
    flat = record.config
    made = run.txt2img if run is not None else None
    recorded = made.seed if made is not None else None
    picked = recorded if recorded is not None else seed if seed is not None else record.seed
    if isinstance(picked, bool) or not isinstance(picked, int) or not 0 <= picked < 2**32:
        raise TestRefused(
            "recipe_not_variable",
            "the seed was not recorded",
            why="The PC did not record the seed this picture was made with, so a test cannot start from it. "
            "Pick another picture.",
        )

    def pick(stage_value: Any, key: str) -> Any:
        return stage_value if stage_value not in (None, "") else flat.get(key)

    txt2img = {
        "model": pick(first.model, "model") or record.base_model,
        "vae": pick(first.vae, "vae") or "",
        "sampler_name": pick(first.sampler_name, "sampler_name"),
        "scheduler": pick(first.scheduler, "scheduler"),
        "steps": pick(first.steps, "steps"),
        "cfg_scale": pick(first.cfg_scale, "cfg_scale"),
        "width": record.width or flat.get("width"),
        "height": record.height or flat.get("height"),
        "seed": picked,
        "subseed_strength": 0.0,
    }
    if isinstance(flat.get("clip_skip"), int) and not isinstance(flat.get("clip_skip"), bool):
        txt2img["clip_skip"] = flat["clip_skip"]
    if made is not None:
        txt2img.update(made.settings)
        # A variation seed is part of what the picture is: kept when the one used is recorded.
        strength: Any = (
            made.subseed_strength
            if made.subseed_strength is not None
            else flat.get("subseed_strength")
        )
        if made.subseed is not None and isinstance(strength, int | float) and strength > 0:
            txt2img.update(subseed=made.subseed, subseed_strength=float(strength))
    config: dict[str, Any] = {
        "txt2img": {key: value for key, value in txt2img.items() if value not in (None, "")},
        "backend_options": copy.deepcopy(dict(record.backend_options or {})),
        "pipeline": {},
    }
    authoring.finalize_for_stage(config, STAGE)
    prompt = str(record.positive_prompt or "")
    negative = str(record.negative_prompt or "")
    if not prompt.strip():
        raise TestRefused("prompt_required", why="That picture's job has no prompt to test with.")
    if len(prompt) > MAX_PROMPT or len(negative) > MAX_PROMPT:
        raise TestRefused(
            "recipe_not_variable", why="That picture's prompt is too long for a Learning test."
        )
    ran = (run.stages if run is not None else ()) or tuple(
        stage.stage_type for stage in record.stages if stage.enabled
    )
    return PictureRecipe(
        config,
        prompt,
        negative,
        str(txt2img["model"] or ""),
        picked,
        (*(made.extras if made else ()), *(stage for stage in ran if stage != STAGE)),
    )


def experiment_id_for(sha256: str, variable: str, values: Sequence[Any], images: int) -> str:
    design = json.dumps(
        {"sha256": sha256, "variable": variable, "values": list(values), "images": images},
        sort_keys=True,
    )
    return PHONE_PREFIX + hashlib.sha256(design.encode()).hexdigest()[:32]


def picture_payload(
    recipe: PictureRecipe,
    sha256: str,
    variable: str,
    values: Sequence[Any],
    images: int,
) -> dict[str, Any]:
    """The Learning draft of a picture test, in the shape the Experiment Library saves (nothing is frozen yet)."""

    if not MIN_IMAGES <= images <= MAX_IMAGES:
        raise TestRefused("setting_invalid")
    meta = get_variable_by_internal_name(variable)
    if meta is None:
        raise TestRefused("setting_unknown")
    identity = experiment_id_for(sha256, variable, values, images)
    shown = " vs ".join(
        file_name(value) if variable in RESOURCE_VARIABLES else str(value) for value in values
    )
    metadata: dict[str, Any] = {
        "study_type": "controlled_variable",
        "prompt_source": "custom",
        "selected_prompt_negative_text": recipe.negative,
        PHONE_KEY: {"source_sha256": sha256, "surface": "phone"},
    }
    if meta.value_type == "numeric":
        step = values[1] - values[0]
        metadata.update(start_value=values[0], end_value=values[-1], step_value=step)
    else:
        metadata["selected_items"] = list(values)
    authored = authoring.new_authoring(authoring.ORIGIN_LEARNING, source="phone_picture")
    state = LearningState()
    state.baseline_draft = {"config": copy.deepcopy(dict(recipe.baseline)), "authoring": authored}
    state.current_experiment = LearningExperiment(
        name=f"Phone test: {meta.display_name} {shown} on {recipe.model or 'the recorded model'}",
        experiment_id=identity,
        description=(
            f"Does changing {meta.display_name} on this picture's recipe make a better picture? "
            "Started from the phone; the baseline is the picture's own recorded recipe."
        ),
        baseline_config=copy.deepcopy(dict(recipe.baseline)),
        baseline_authoring=copy.deepcopy(authored),
        prompt_text=recipe.prompt,
        stage=STAGE,
        variable_under_test=meta.display_name,
        values=list(values),
        images_per_value=images,
        metadata=metadata,
    )
    payload = state.to_dict()
    payload.update(workflow_state="designing", learning_enabled=True, resume_schema_version=1)
    return payload


# -- prepare and admit ---------------------------------------------------------------------------------------------


def _compiled(
    freeze: Freeze, payload: Mapping[str, Any], context: ProposalPlanningContext, build: bool
) -> tuple[LearningState, tuple[NormalizedJobRecord, ...], Any]:
    state = LearningState.from_dict(copy.deepcopy(dict(payload)))
    try:
        records, summary = freeze(state, context, build)
    except (ValueError, RuntimeError, KeyError, TypeError) as error:
        raise TestRefused("compile_failed", str(error)) from error
    if not records or len(records) != len(state.plan):
        raise TestRefused("compile_failed")
    return state, tuple(records), summary


def _queued(saved: Mapping[str, Any]) -> bool:
    return any(str(item.get("job_id") or "") for item in saved.get("plan") or [])


def _is_frozen(saved: Mapping[str, Any]) -> bool:
    experiment = saved.get("current_experiment") or {}
    return bool(experiment.get("execution_snapshot_json")) and bool(saved.get("plan"))


def _frozen(
    service: QualificationBatchService,
    context: ProposalPlanningContext,
    identity: str,
    draft: Callable[[], Mapping[str, Any]],
) -> PreparedTest:
    """The test as its saved, frozen draft compiles it now (``build=False``, as ``admit`` re-checks a batch).

    Build Preview freezes a new snapshot (with its own time) each time, so it runs once: the first prepare freezes
    the draft and saves it in the Experiment Library; every later prepare and the confirm compile that frozen draft,
    so they agree on exactly what would run. A draft that already has jobs is ``no_change``.
    """

    store = service.store
    with store.lock:
        saved = store.load_session(identity)
        if saved is not None and _queued(saved):
            raise TestRefused("no_change", "this exact test was already queued")
        if saved is None or not _is_frozen(saved):
            payload = saved if saved is not None else draft()
            state, _records, _summary = _compiled(service.freeze, payload, context, True)
            experiment = state.current_experiment
            if experiment is None or experiment.experiment_id != identity:
                raise TestRefused("compile_failed")
            frozen = {**copy.deepcopy(dict(payload)), **state.to_dict()}
            store.save_session(
                display_name=experiment.name,
                payload=frozen,
                experiment_id=identity,
                create_only=saved is None,
            )
            saved = store.load_session(identity)
            if saved is None:
                raise TestRefused("compile_failed")
    state, records, summary = _compiled(service.freeze, saved, context, False)
    return PreparedTest(state, records, summary, freeze_snapshot(saved))


def prepare_picture_test(
    service: QualificationBatchService,
    context: ProposalPlanningContext,
    payload: Mapping[str, Any],
) -> PreparedTest:
    """Build Preview for a picture test: its frozen draft is saved in the Library and every job compiled; nothing
    is queued. A test already admitted is refused ``no_change`` (asking again never makes it twice)."""

    experiment = payload.get("current_experiment") or {}
    identity = str(experiment.get("experiment_id") or "")
    if not identity.startswith(PHONE_PREFIX) or not _ID.fullmatch(identity):
        raise TestRefused("compile_failed")
    saved = service.store.load_session(identity)
    if saved is not None and (saved.get("current_experiment") or {}).get(
        "values"
    ) != experiment.get("values"):
        raise TestRefused("compile_failed", "a different draft is saved under this id")
    try:
        return _frozen(service, context, identity, lambda: payload)
    except TestRefused as refused:
        compared = str(experiment.get("variable_under_test") or "")
        if refused.code != "compile_failed" or compared not in ("Model", "VAE"):
            raise
        # Learning's limit on what can be compared (say two model families): the phone is told which.
        raise TestRefused(
            refused.code, str(refused), why=f"The PC cannot compare these: {refused}"
        ) from refused


# -- LOOP-5b: LoRA strength on a picture's own LoRA ------------------------------------------------------------------


@dataclass(frozen=True)
class LoraDesign:
    """A checked phone LoRA test: the picture's one LoRA, the strengths in test order and the experiment's spec."""

    name: str
    picture_strength: float
    weights: tuple[float, ...]
    notes: tuple[str, ...]
    spec: Mapping[str, Any]

    @property
    def arms(self) -> dict[str, str]:
        return lora_variant.arm_texts(self.name, list(self.weights))


def lora_design(recipe: PictureRecipe, values: Sequence[Any], images: int) -> LoraDesign:
    """The LoRA test a picture and the asked strengths make, or ``TestRefused`` saying why not.

    Refuses a picture with no LoRA (or more than one: the phone cannot name which), a strength outside 0 to 2, fewer
    than two or more than eight strengths, and a design LoRA Composition would refuse (images per strength 1 to 3).
    """

    try:
        weights, notes = lora_variant.checked_weights(list(values))
        if isinstance(images, bool) or not MIN_IMAGES <= images <= MAX_IMAGES:
            raise lora_variant.LoraVariantRefused("setting_invalid", "Choose 1 to 4 pictures.")
        name, own = lora_variant.picture_lora(recipe.prompt)
        spec = lora_variant.composition_spec(name, weights, recipe.negative, images)
    except lora_variant.LoraVariantRefused as refused:
        raise TestRefused(refused.code, refused.why, why=refused.why) from refused
    if own not in weights:
        notes.append(f"The picture was made at {own:g}, which is not one of the strengths tested.")
    return LoraDesign(name, own, tuple(weights), tuple(notes), spec)


def require_sdxl_target(context: ProposalPlanningContext, recipe: PictureRecipe) -> None:
    """N1b (LEARNING.md 3.19), the verdict LoRA Composition's Preview would give, asked before anything is saved: a
    checkpoint that is positively another family is ``model_family_refused`` with the reason."""

    try:
        lc.require_target(context.target.policy, recipe.baseline)
    except ValueError as error:
        raise TestRefused("model_family_refused", str(error), why=str(error)) from error


def lora_payload(
    recipe: PictureRecipe, sha256: str, design: LoraDesign, images: int
) -> dict[str, Any]:
    """The Learning draft of a phone LoRA test: a LoRA Composition Add / Remove experiment, in the shape the
    Experiment Library saves (nothing is frozen yet). Its id is a digest of the picture, the LoRA, the strengths and
    the pictures per strength, so asking again finds it."""

    identity = experiment_id_for(
        sha256,
        f"{lora_variant.PHONE_VARIABLE}:{design.name.casefold()}",
        list(design.weights),
        images,
    )
    shown = " vs ".join(f"{weight:g}" for weight in design.weights)
    metadata: dict[str, Any] = {
        "study_type": lc.STUDY_TYPE,
        lc.STUDY_TYPE: copy.deepcopy(dict(design.spec)),
        "prompt_source": "custom",
        "selected_prompt_negative_text": recipe.negative,
        PHONE_KEY: {
            "source_sha256": sha256,
            "surface": "phone",
            "lora": {
                "name": design.name,
                "picture_strength": design.picture_strength,
                "arms": design.arms,
            },
        },
    }
    authored = authoring.new_authoring(authoring.ORIGIN_LEARNING, source="phone_picture")
    state = LearningState()
    state.baseline_draft = {"config": copy.deepcopy(dict(recipe.baseline)), "authoring": authored}
    state.current_experiment = LearningExperiment(
        name=f"Phone test: LoRA strength {shown} on {recipe.model or 'the recorded model'}",
        experiment_id=identity,
        description=(
            f"Does a different strength of {design.name} make a better picture? Started from the phone; the "
            "baseline is the picture's own recorded recipe and only this LoRA's strength changes."
        ),
        baseline_config=copy.deepcopy(dict(recipe.baseline)),
        baseline_authoring=copy.deepcopy(authored),
        prompt_text=recipe.prompt,
        stage=STAGE,
        variable_under_test=lc.VARIABLE,
        values=[],  # LoRA Composition's Preview labels the candidates (A, B, ...)
        images_per_value=images,
        metadata=metadata,
    )
    payload = state.to_dict()
    payload.update(workflow_state="designing", learning_enabled=True, resume_schema_version=1)
    return payload


def prepare_lora_strength_test(
    service: QualificationBatchService,
    context: ProposalPlanningContext,
    payload: Mapping[str, Any],
) -> PreparedTest:
    """Build Preview for a phone LoRA test through LoRA Composition's own freeze (``_frozen``, as a picture test): the
    LoRA's registry SHA-256 is frozen into the snapshot, the N1b target rule applies, and every compile after the
    first re-checks the frozen identity, so a LoRA that went missing or changed since is refused with why and nothing
    is queued. A test already admitted is ``no_change``."""

    experiment = payload.get("current_experiment") or {}
    identity = str(experiment.get("experiment_id") or "")
    if not identity.startswith(PHONE_PREFIX) or not _ID.fullmatch(identity):
        raise TestRefused("compile_failed")
    spec = (experiment.get("metadata") or {}).get(lc.STUDY_TYPE)
    saved = service.store.load_session(identity)
    if saved is not None:
        saved_spec = ((saved.get("current_experiment") or {}).get("metadata") or {}).get(
            lc.STUDY_TYPE
        )
        if saved_spec != spec:
            raise TestRefused("compile_failed", "a different draft is saved under this id")
    try:
        return _frozen(service, context, identity, lambda: payload)
    except TestRefused as refused:
        text = str(refused)
        if refused.code == "compile_failed" and text and text != refused.code and not refused.why:
            raise TestRefused(refused.code, text, why=text) from refused
        raise


def prepare_fix_strength_study(
    service: QualificationBatchService,
    context: ProposalPlanningContext,
    payload: Mapping[str, Any],
) -> PreparedTest:
    """Build Preview for a ``fix_strength`` study (ADETAILER-STUDY ADS-2): the same freeze and compile as a picture
    test, through the same ``_frozen`` pattern, so there is one Preview and one admission and no second runner.

    ``payload`` is ``fix_strength.fix_strength_payload``. Preview refuses a design that varies more than one setting,
    a non-fixed seed, a source whose picture changed, or a non-SDXL checkpoint (``compile_failed`` with the reason);
    it freezes once, saves the draft in the Library and compiles every cell. A study already admitted is refused
    ``no_change``, so asking again (or restarting) never queues it twice.
    """

    from src.learning import fix_strength

    experiment = payload.get("current_experiment") or {}
    identity = str(experiment.get("experiment_id") or "")
    if not identity.startswith(fix_strength.ID_PREFIX) or not _ID.fullmatch(identity):
        raise TestRefused("compile_failed")
    spec = (experiment.get("metadata") or {}).get(fix_strength.STUDY_TYPE)
    try:
        fix_strength.parse_design(spec)
    except fix_strength.FixStrengthRefused as error:
        raise TestRefused("compile_failed", str(error)) from error
    saved = service.store.load_session(identity)
    if saved is not None:
        saved_spec = ((saved.get("current_experiment") or {}).get("metadata") or {}).get(
            fix_strength.STUDY_TYPE
        )
        if saved_spec != spec:
            raise TestRefused("compile_failed", "a different study is saved under this id")
    return _frozen(service, context, identity, lambda: payload)


def admit_fix_strength_study(
    service: QualificationBatchService,
    prepared: PreparedTest,
    records: Sequence[NormalizedJobRecord] | None = None,
) -> list[str]:
    """Admit every cell of a prepared fix-strength study at once (``QualificationBatchService.admit_entry``): one
    confirmed admission or none. ``records`` default to the prepared jobs."""

    return admit_test(service, prepared, prepared.records if records is None else records)


def planning_context(
    model_name: str,
    baseline: Mapping[str, Any],
    resources: Mapping[str, Sequence[Any]],
    *,
    catalog: Any = None,
    resolver: Any = None,
) -> ProposalPlanningContext:
    """The context the Model Evidence catalog plans and compiles in, for one checkpoint (its ``_context``)."""

    from src.generation_profiles.evidence_catalog import load_operator_catalog
    from src.generation_profiles.identity import ModelIdentityResolver
    from src.image_backends.image_backend_types import normalize_image_backend_options

    name = PureWindowsPath(str(model_name or "")).name
    if not name:
        raise TestRefused("model_unavailable")
    target = (resolver or ModelIdentityResolver()).resolve(name)
    fixed = copy.deepcopy(dict(baseline))
    fixed["backend_options"] = normalize_image_backend_options(
        fixed.get("backend_options"), model_name=target.identity.display_name
    )
    return ProposalPlanningContext(
        target,
        catalog if catalog is not None else load_operator_catalog(),
        fixed,
        {key: list(value) for key, value in resources.items()},
    )


def runnable_proposals(
    context: ProposalPlanningContext,
) -> tuple[ProposalPlan, list[ExperimentProposal]]:
    """The planner's current proposals for the Learning baseline's checkpoint, the ones that can run first."""

    plan = EvidenceProposalPlanner().plan(context)
    proposals = list(plan.proposals)
    return plan, [proposal for proposal in proposals if proposal.runnable]


def prepare_proposal_test(
    service: QualificationBatchService,
    context: ProposalPlanningContext,
    proposal_id: str,
    prompt: tuple[str, str, dict[str, Any]],
) -> PreparedTest:
    """Queue Selected's preflight for one proposal (``QualificationBatchService.prepare``): its draft is saved in the
    Library, as the desktop does, and frozen; nothing is queued. One not in a fresh plan is ``choice_unavailable``."""

    plan, runnable = runnable_proposals(context)
    if proposal_id not in {proposal.proposal_id for proposal in runnable} or not _ID.fullmatch(
        proposal_id
    ):
        raise TestRefused("choice_unavailable")
    saved = service.store.load_session(proposal_id)
    if saved is None or not _is_frozen(saved):
        try:
            batch = service.prepare(plan, (proposal_id,), context, prompt)
        except (ValueError, RuntimeError, KeyError, TypeError) as error:
            raise TestRefused("compile_failed", str(error)) from error
        [entry] = batch.experiments
        if not entry.records:
            raise TestRefused("no_change", "this proposal already has jobs")
    return _frozen(service, context, proposal_id, lambda: {})


def admit_test(
    service: QualificationBatchService,
    prepared: PreparedTest,
    records: Sequence[NormalizedJobRecord],
    *,
    mark: Mapping[str, Any] | None = None,
) -> list[str]:
    """Admit ``records``, the prepared jobs with the phone's job identities, through Learning's admission. Returns
    the admitted ids; raises when none were. A Library draft changed since the prepare refuses it.

    ``mark`` is written as the experiment's ``phone_test`` block when it has none (a proposal queued from the phone),
    so the PC registers its rating sitting when it ends.
    """

    if len(records) != len(prepared.records):
        raise TestRefused("compile_failed")
    state = copy.deepcopy(prepared.state)
    experiment = state.current_experiment
    if experiment is None:
        raise TestRefused("compile_failed")
    if mark is not None:
        experiment.metadata.setdefault(PHONE_KEY, dict(mark))
    confirmed, stopped = service.admit_entry(
        PreparedExperiment(state, tuple(records), prepared.saved_revision)
    )
    if not confirmed:
        raise TestRefused("compile_failed", stopped or "not admitted")
    return [record.job_id for record in records]


# -- LOOP-5a: a blind sitting for every finished experiment, and the bulk close of the stale ones ---------------------
#
# Pure rules (no Tk, no network, no GPU). Design: ``docs/work_packages/LEARN-LOOP_closing_the_loop_design.md``
# sections 7 and 9 (owner answer OD-3, B + D + A, 2026-11-30). Neither touches the repository, a job, a picture or
# the rating log: a sitting is only registered (``src/app/phone_control/learning.py``), and a close writes only the
# session's own ``closure`` block through ``LearningExperimentStore.set_closure`` (the Close button's own write).

#: Pictures in one sitting of an experiment the phone did not start (OD-3: small, about 16 or fewer). A phone test
#: keeps the 60 it always had: the owner sized it, and it is at most 8 values x 4 pictures.
SITTING_PICTURES = 16
PHONE_SITTING_PICTURES = 60


def sitting_studies() -> frozenset[str]:
    """The studies whose pictures the ``learning_rating`` sitting scores: ordinary, controlled and Model Comparison.

    The 1-5 Overall score is exactly what the desktop Save Rating writes for them: ``learning_experiment_rating``, or
    for a Model Comparison its own ``learning_model_comparison_rating`` (both built by ``record_rating``). The other
    envelope and exploratory studies, and Fix Strength, keep their own review: a score there would be a different claim.
    """

    from src.learning import study_catalog

    return frozenset(
        descriptor.slug
        for descriptor in study_catalog.STUDIES
        if descriptor.slug == "model_comparison"
        or (
            descriptor.rating_record_kind == study_catalog.RATING_KIND_EXPERIMENT
            and descriptor.evidence_class
            in (study_catalog.CLASS_CONTROLLED, study_catalog.CLASS_LOCAL)
        )
    )


def study_of(payload: Mapping[str, Any]) -> str:
    """The catalog slug of a saved session's study ("" when the session cannot be read)."""

    from src.learning import study_catalog
    from src.learning.intelligence_sources import project_experiment

    try:
        identity = str((payload.get("current_experiment") or {}).get("experiment_id") or "")
        view = project_experiment(identity, dict(payload))
    except (ValueError, TypeError, KeyError, AttributeError):
        return ""
    descriptor = study_catalog.lookup(view.study_type)
    return descriptor.slug if descriptor else view.study_type


def is_phone_test(payload: Mapping[str, Any]) -> bool:
    metadata = (payload.get("current_experiment") or {}).get("metadata") or {}
    return PHONE_KEY in metadata


def finished_blocker(payload: Mapping[str, Any]) -> str:
    """Why this experiment is not a finished, open one ("" when it is): not admitted, still generating, or closed."""

    from src.learning.experiment_outcome import closure_blocker, closure_of

    if closure_of(payload) is not None:
        return "closed"
    metadata = (payload.get("current_experiment") or {}).get("metadata") or {}
    batch = metadata.get("qualification_batch")
    if isinstance(batch, Mapping) and batch.get("admission") != "confirmed":
        return "admission not confirmed"
    return closure_blocker(payload)


def sitting_blocker(payload: Mapping[str, Any]) -> str:
    """Why no blind sitting is registered for this experiment ("" when one may be)."""

    if study_of(payload) not in sitting_studies():
        return "study scored by its own review"
    return finished_blocker(payload)


def row_blocker(payload: Mapping[str, Any]) -> str:
    """Why the Learning tests list cannot send this experiment to To rate ("" when it can): a blind sitting, or for a
    compatibility probe its review (``probe_rating``)."""

    if study_of(payload) == "compatibility_probe":
        if not probe_sha256(payload):
            return "a probe without a recorded checkpoint identity"
        return finished_blocker(payload)
    return sitting_blocker(payload)


def sitting_pictures(
    payload: Mapping[str, Any],
    rated: Mapping[str, Any],
    limit: int,
    usable: Callable[[str], bool] = lambda _ref: True,
    *,
    completed_only: bool = True,
) -> list[tuple[str, Mapping[str, Any]]]:
    """``(picture, plan item)`` for the unrated pictures of the variants, at most ``limit``.

    Only completed variants unless ``completed_only`` is off (a phone test always offered every picture it made).
    Pictures already rated (at the desk or by an earlier sitting) or not ``usable`` (a missing file) are left out, so
    a sitting never asks again and never shows a gap. Over ``limit`` the pictures are taken one variant at a time in
    turn, so every value stays represented; under it the plan's own order is kept. Deterministic.
    """

    groups: list[list[tuple[str, Mapping[str, Any]]]] = []
    for item in payload.get("plan") or []:
        if not isinstance(item, Mapping):
            continue
        if completed_only and str(item.get("status") or "").lower() != "completed":
            continue
        refs = [
            str(ref)
            for ref in item.get("image_refs") or []
            if str(ref) not in rated and usable(str(ref))
        ]
        if refs:
            groups.append([(ref, item) for ref in refs])
    total = sum(len(group) for group in groups)
    if total <= limit:
        return [found for group in groups for found in group]
    picked: list[tuple[str, Mapping[str, Any]]] = []
    for position in range(max(len(group) for group in groups)):
        for group in groups:
            if position < len(group) and len(picked) < limit:
                picked.append(group[position])
    return picked


#: Experiments newer than this many days are not offered for the bulk close: they may simply not be rated yet.
STALE_DAYS = 7
CLOSE_NOTE = "Closed in bulk (LEARN-LOOP LOOP-5a): finished and never rated."


class BulkCloseRefused(ValueError):
    """The bulk close was not applied; nothing was written."""


@dataclass(frozen=True)
class CloseEntry:
    """One saved experiment as the bulk close sees it. ``close`` is whether the plan would close it, ``reason`` why not."""

    experiment_id: str
    name: str
    study: str
    outcome: str
    unrated: int
    updated_at: str
    fingerprint: str
    close: bool
    reason: str = ""


@dataclass(frozen=True)
class CloseResult:
    closed: tuple[str, ...]
    skipped: tuple[tuple[str, str], ...]


def age_days(updated_at: str, now: datetime) -> float | None:
    try:
        moment = datetime.fromisoformat(str(updated_at))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return (now - moment).total_seconds() / 86400.0


def plan_close_entry(
    experiment_id: str,
    payload: Mapping[str, Any],
    outcome: Any,
    updated_at: str,
    *,
    older_than_days: float,
    now: datetime,
) -> CloseEntry:
    """Whether the bulk close would close one experiment, and if not why. Pure."""

    from src.learning import study_catalog
    from src.learning.experiment_outcome import OUTCOME_AWAITING_RATINGS

    experiment = payload.get("current_experiment") or {}
    study = getattr(outcome, "study", "") or study_of(payload)
    code = str(getattr(outcome, "code", ""))

    def entry(close: bool, reason: str = "") -> CloseEntry:
        return CloseEntry(
            experiment_id,
            str(experiment.get("name") or experiment_id),
            study,
            code,
            int(getattr(outcome, "unrated", 0) or 0),
            updated_at,
            str(getattr(outcome, "fingerprint", "")),
            close,
            reason,
        )

    blocker = finished_blocker(payload)
    if blocker:
        return entry(False, blocker)
    descriptor = study_catalog.lookup(study)
    if (
        study == "fix_strength"
        or descriptor is None
        or descriptor.evidence_class == study_catalog.CLASS_ENVELOPE
    ):
        return entry(False, "study judged by its own review")
    if code != OUTCOME_AWAITING_RATINGS:
        return entry(False, f"outcome is {code.replace('_', ' ')}")
    age = age_days(updated_at, now)
    if age is None:
        return entry(False, "no saved date")
    if age < older_than_days:
        return entry(False, f"saved {age:.0f} days ago; newer than {older_than_days:g}")
    return entry(True)


def bulk_close_plan(
    store: Any,
    records_path: Any,
    *,
    older_than_days: float = STALE_DAYS,
    now: datetime | None = None,
) -> tuple[CloseEntry, ...]:
    """Every saved experiment with what a bulk close would do to it. **Reads only.**

    An experiment is closed (as "insufficient evidence, closed by operator", OD-1) when its generation finished, it is
    not closed, its study is an ordinary or local one, it still awaits ratings and it was last saved more than
    ``older_than_days`` days ago. Everything else is listed with its reason. Sessions are read, never written.
    """

    from src.learning.library_status import library_outcomes

    moment = now or datetime.now(UTC)
    payloads: dict[str, dict[str, Any]] = {}
    updated: dict[str, str] = {}
    for handle in store.list_handles():
        payload = store.load_session(handle.experiment_id)
        if isinstance(payload, dict) and payload.get("current_experiment"):
            payloads[handle.experiment_id] = payload
            updated[handle.experiment_id] = handle.updated_at
    outcomes = library_outcomes(payloads, records_path)
    return tuple(
        plan_close_entry(
            identity,
            payload,
            outcomes[identity],
            updated[identity],
            older_than_days=older_than_days,
            now=moment,
        )
        for identity, payload in sorted(payloads.items())
    )


def plan_id(entries: Sequence[CloseEntry]) -> str:
    """A short digest of what the plan would close (ids and the evidence each rests on).

    The owner reads the dry run, then names this id to apply it: a plan that changed since (an experiment rated, one
    added or closed) has another id and is refused.
    """

    closing = sorted((entry.experiment_id, entry.fingerprint) for entry in entries if entry.close)
    return hashlib.sha256(json.dumps(closing).encode()).hexdigest()[:16]


def apply_bulk_close(
    store: Any,
    records_path: Any,
    entries: Sequence[CloseEntry],
    expected_plan: str,
    *,
    now: datetime | None = None,
) -> CloseResult:
    """Close what ``entries`` plans to close, but only if ``expected_plan`` is still its ``plan_id``.

    Each experiment is re-derived just before its close: one rated (or changed) since the plan is skipped. The only
    write is ``set_closure`` (through ``close_experiment``) on each session: no job, picture, rating, draft, index or
    repository is touched, and Reopen undoes any of them.
    """

    from src.learning.experiment_outcome import (
        OUTCOME_AWAITING_RATINGS,
        ClosureRefused,
        close_experiment,
        derive_outcome,
    )
    from src.learning.library_status import ratings_by_experiment

    if expected_plan != plan_id(entries):
        raise BulkCloseRefused(
            "The plan changed since it was shown (an experiment was rated, closed or added). "
            "Nothing was closed; run the dry run again."
        )
    ratings = ratings_by_experiment(records_path)
    closed: list[str] = []
    skipped: list[tuple[str, str]] = []
    for entry in entries:
        if not entry.close:
            continue
        payload = store.load_session(entry.experiment_id)
        if not isinstance(payload, dict):
            skipped.append((entry.experiment_id, "its saved session is gone"))
            continue
        saved = ratings.get(entry.experiment_id, {})
        outcome = derive_outcome(payload, saved)
        if (
            outcome.closed
            or outcome.code != OUTCOME_AWAITING_RATINGS
            or outcome.fingerprint != entry.fingerprint
        ):
            skipped.append((entry.experiment_id, "changed since the plan"))
            continue
        try:
            close_experiment(store, entry.experiment_id, payload, saved, note=CLOSE_NOTE, now=now)
        except (ClosureRefused, OSError) as error:
            skipped.append((entry.experiment_id, str(error) or type(error).__name__))
            continue
        closed.append(entry.experiment_id)
    return CloseResult(tuple(closed), tuple(skipped))


__all__ = [
    "CLOSE_NOTE",
    "MAX_IMAGES",
    "MAX_VALUES",
    "MIN_IMAGES",
    "MIN_VALUES",
    "PHONE_KEY",
    "PHONE_PREFIX",
    "PHONE_SITTING_PICTURES",
    "SITTING_PICTURES",
    "STALE_DAYS",
    "BulkCloseRefused",
    "CloseEntry",
    "CloseResult",
    "PictureRecipe",
    "LoraDesign",
    "PreparedTest",
    "TestRefused",
    "VARIABLES",
    "admit_fix_strength_study",
    "admit_test",
    "age_days",
    "apply_bulk_close",
    "bulk_close_plan",
    "finished_blocker",
    "is_phone_test",
    "lora_design",
    "lora_payload",
    "plan_close_entry",
    "plan_id",
    "require_sdxl_target",
    "planning_context",
    "checked_values",
    "experiment_id_for",
    "picture_payload",
    "picture_recipe",
    "prepare_fix_strength_study",
    "prepare_lora_strength_test",
    "prepare_picture_test",
    "prepare_proposal_test",
    "runnable_proposals",
    "sitting_blocker",
    "sitting_pictures",
    "sitting_studies",
    "study_of",
    "test_variables",
    "variable_label",
]
