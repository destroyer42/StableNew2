"""PHONE-CONTROL P6 (CTL-LEARN): Learning tests from the phone (design section 7, W7).

* ``learning_experiment`` (target ``{item}``): **Test a setting** on a picture. One of Learning's four qualification
  variables (CFG, steps, sampler, scheduler), 2 to 8 values, 1 to 4 pictures per value, on the picture's own
  recorded txt2img recipe with the same seeds for every value. LOOP-3: with ``card`` it is a Learned card's
  **Test it** (``phone_control/learned.py``): the card must still stand, the picture must be of its model and the test
  at most 16 pictures, and the queued test is recorded as the card's decision.
* ``learning_proposal`` (target ``{proposal}``): one of the proposed next tests ``EvidenceProposalPlanner`` makes for
  the Learning baseline's checkpoint (the desktop catalog's Proposed Experiments), queued as Queue Selected does.

Both compile through ``src/learning/phone_experiment.py`` (Learning's own Preview compiler) and are admitted through
Learning's admission (``QualificationBatchService.admit_entry``, ``submit_experiment_jobs``), reached through the
Learning tab's own service, with the phone's job identities from ``admit_phone_records``. A prepare compiles and shows
what would run; the confirm admits it. A ``queue`` step (made while the PC was away, RG-160) is compiled and admitted
when it arrives, against what the PC has then.

The ``learning`` section tells the phone what it can vary, the proposed tests, the recent experiments with their
derived outcome, and Learning's objectives. Building it also registers, once, an RG-170 ``scores`` sitting for each
finished experiment (``learning_rating``, ``src/learning/learning_rating.py``): the pictures shuffled, the value each
was made with revealed only after submit. LOOP-5a (owner answer OD-3): a phone test always gets one; any other open,
ordinary or controlled experiment gets one of at most 16 unrated pictures while it is recent, and the stale ones are
closed in bulk instead (``phone_experiment.bulk_close_plan``, run by ``tools/learning_close_finished.py``).

LEARN-PHONE-RATE: a gateway that lists ``learning_rate_rows`` is also told what each row can do: ``rate`` names only a
sitting still to be rated, ``send`` is the revision the ``learned`` control's ``rate`` act takes for a row that has
none, ``pc`` marks a row rated only at the desk, and a closed experiment is ``closed``, never ``review``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import random
import re
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any

from src.app.phone_control.learning_source import TestSource, test_source
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.review_gateway_protocol import ControlRequest
from src.learning import learning_rating, lora_variant, probe_rating
from src.learning import lora_composition as lc
from src.learning import phone_experiment as phone
from src.learning.experiment_execution import thaw_snapshot
from src.learning.probe_verdict import VerdictStore
from src.utils import review_gateway_flags as gateway_flags
from src.video.video_eval_rating_task import SCHEMA, RatingSpecError, register_rating_task

log = logging.getLogger(__name__)

EXPERIMENT = "learning_experiment"
PROPOSAL = "learning_proposal"
#: How often the section is built (and finished tests looked for); the publisher sends it only when it changed.
BUILD_EVERY = 120.0
UI_TIMEOUT_SECONDS = 8.0
MAX_PROPOSALS = 20
MAX_EXPERIMENTS = 20
#: Where sittings are registered: beside the sync ledger, where ``RatingTaskSync`` reads them.
RATING_FOLDER = "rating_tasks"
#: The item indexes and keys; ``RatingTaskSync`` reads only the folder's own ``*.json``.
INDEX_FOLDER = "learning_rating"
TASK_PREFIX = "learn-"
#: The gateway feature for the rows' ``send``/``pc`` members, the ``closed`` state and the body's ``finish``.
ROWS_FEATURE = gateway_flags.LEARNING_RATE_ROWS
PROBE_STUDY = "compatibility_probe"
#: Where a row the phone cannot send is rated instead.
NEVER_FINISHED = "Never finished and no job is left. Close it as abandoned on the Learned screen."
PC_ONLY = "Rated only on the PC, in the Learning tab."
PC_ONLY_PROBE = "Reviewed only on the PC: Model Evidence Catalog, Review Probe Result."
_SLASHES = re.compile(r"[\\/]+")
_EXPERIMENT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_INSTRUCTIONS = (
    "Score each picture from 1 (poor) to 5 (great). They are shuffled and you are not told which value made which; "
    "after you submit, each value's mean is shown. The scores are saved as Learning ratings."
)
_STAGE_NAMES = {"adetailer": "ADetailer", "animatediff": "AnimateDiff"}
_STATES = {
    "Draft/Legacy Draft": "draft",
    "Requires Attention": "attention",
    "Running": "running",
    "Queued": "queued",
    "Failed": "failed",
    "Complete": "complete",
    "Review Needed": "review",
}


def plain(text: Any, limit: int) -> str:
    """Text for the phone: one line, no slashes (the schema refuses them; they would read as paths)."""

    words = " ".join(_SLASHES.sub("-", str(text or "")).split())
    return words if len(words) <= limit else words[: limit - 1].rstrip() + "…"


def _value_text(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return plain(value, 40)


# -- the application ----------------------------------------------------------------------------------------------


def _tab(context: ControlContext) -> Any:
    tab = getattr(getattr(context.app, "main_window", None), "learning_tab", None)
    if (
        getattr(tab, "qualification_batch", None) is None
        or getattr(tab, "learning_controller", None) is None
    ):
        raise ActionRefused("control_unavailable")
    return tab


def _records_path(context: ControlContext, tab: Any) -> Path | None:
    found = getattr(getattr(tab, "learning_record_writer", None), "records_path", None)
    return Path(found) if found else context.records_path


def on_ui(app: Any, call: Callable[[], Any]) -> Any:
    """Read the Learning tab's state on the GUI thread, where the desktop reads it; a busy window is ``app_busy``."""

    dispatch = getattr(app, "_ui_dispatch", None)
    if not callable(dispatch):
        return call()
    future: Future[Any] = Future()

    def run() -> None:
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(call())
        except Exception as error:  # noqa: BLE001 - handed to the waiting sync thread
            future.set_exception(error)

    dispatch(run)
    try:
        return future.result(timeout=UI_TIMEOUT_SECONDS)
    except FutureTimeout as error:
        if future.cancel():
            raise ActionRefused("app_busy") from error
        return future.result()


def _resources(tab: Any) -> dict[str, list[str]]:
    from src.gui.controllers.model_evidence_proposals import capture_resources

    return capture_resources(tab.learning_controller)


def _baseline(tab: Any) -> dict[str, Any]:
    from src.gui.controllers.model_evidence_proposals import capture_baseline

    return capture_baseline(tab.learning_controller)


def _prompt(tab: Any, proposal_id: str) -> tuple[str, str, dict[str, Any]] | None:
    """The prompt a proposal is run with: its saved draft's, else the open experiment's (as Queue Selected)."""

    saved = tab.qualification_batch.saved_prompt_context((proposal_id,))
    if saved is not None:
        return str(saved[0]), str(saved[1]), dict(saved[2])
    experiment = tab.learning_controller.learning_state.current_experiment
    prompt = str(getattr(experiment, "prompt_text", "") or "")
    if not prompt.strip() or len(prompt) > phone.MAX_PROMPT:
        return None
    metadata = getattr(experiment, "metadata", {}) or {}
    negative = str(metadata.get("selected_prompt_negative_text") or "")
    source = {
        key: copy.deepcopy(value)
        for key, value in metadata.items()
        if key == "prompt_source" or key.startswith("selected_prompt_")
    }
    return (
        prompt,
        negative,
        source if source.get("prompt_source") == "pack" else {"prompt_source": "custom"},
    )


def _stage_line(source: TestSource, left_out: tuple[str, ...]) -> str:
    """Which stage the test varies, said when the picked picture went through more than txt2img."""

    def named(stage: str) -> str:
        return _STAGE_NAMES.get(stage, stage.replace("_", " "))

    names = ", ".join(named(stage) for stage in left_out)
    dropped = f"; {names} not repeated" if names else ""
    if source.earlier:
        line = f"This picture was made from an earlier one. The test varies that one's txt2img stage{dropped}."
    elif source.picked and source.picked != phone.STAGE:
        line = f"You picked the {named(source.picked)} result. The test varies the txt2img stage under it{dropped}."
    else:
        line = f"Only txt2img is repeated{dropped}." if names else ""
    return plain(line, 200) if line else ""


def _recipe_lines(recipe: phone.PictureRecipe, source: TestSource, varied: str) -> tuple[str, ...]:
    """What a test keeps as the picture had it (every setting but ``varied``, the seeds) and the stage line."""

    section = recipe.baseline["txt2img"]
    kept = [
        f"{name} {_value_text(section[key])}"
        for name, key in (
            ("CFG", "cfg_scale"),
            ("Steps", "steps"),
            ("Sampler", "sampler_name"),
            ("Scheduler", "scheduler"),
        )
        if key in section and key != varied
    ]
    seeds_kept = f"seed {recipe.seed}"
    if section.get("subseed_strength"):
        strength = _value_text(section["subseed_strength"])
        seeds_kept += f", variation seed {section['subseed']} at {strength}"
    left_out = tuple(dict.fromkeys((*recipe.extra_stages, *source.later)))
    stage_line = _stage_line(source, left_out)
    name = [] if varied == "model" else [PureWindowsPath(recipe.model).name]
    return (
        plain(f"Kept as the picture had them: {', '.join([*name, *kept, seeds_kept])}.", 200),
        *((stage_line,) if stage_line else ()),
    )


# -- the controls -------------------------------------------------------------------------------------------------


def _summary_lines(prepared: phone.PreparedTest, *lines: str) -> tuple[str, ...]:
    experiment = prepared.experiment
    images = sum(int(variant.planned_images or 0) for variant in prepared.state.plan)
    return (
        *lines,
        f"{images} pictures: {experiment.images_per_value} per value, the same seeds for every value.",
        "Rate them blind in Rate once they are done; the scores are saved as Learning ratings.",
        "It is in the Learning tab's Experiment Library like any other test.",
    )


def _compiled(
    tab: Any,
    prepared: phone.PreparedTest,
    title: str,
    lines: tuple[str, ...],
    identity: tuple[str, ...],
    mark: Mapping[str, Any] | None,
) -> CompiledAction:
    service = tab.qualification_batch

    def submit(records: Sequence[Any]) -> list[str]:
        try:
            return phone.admit_test(service, prepared, records, mark=mark)
        except phone.TestRefused as refused:
            raise ActionRefused(refused.code) from refused

    warnings = tuple(
        dict.fromkeys(str(item) for item in getattr(prepared.summary, "warnings", ()) or ())
    )
    shown = tuple(plain(item, 300) for item in warnings[:2])
    return CompiledAction(
        prepared.records,
        _summary_lines(prepared, *lines, *shown),
        (),
        (*identity, prepared.experiment.experiment_id, prepared.fingerprint),
        reprocess=False,
        kind="followup",
        title=title,
        queue_position="last",
        submit=submit,
        result={"experiment": prepared.experiment.experiment_id},
    )


def _log_picture_refusal(path: Path, refused: Exception, card_id: str) -> None:
    """LEARNED-2: which picture a Test it asked for was refused, and why (one of ``learning_start.REASONS``)."""

    from src.app.phone_control import learning_start

    code = str(getattr(refused, "detail", "") or getattr(refused, "code", ""))
    if isinstance(refused, phone.TestRefused):
        reason = learning_start.NO_SEED
    elif code == "operation_unsupported":
        reason = learning_start.OTHER_MODEL
    elif code in {"source_changed", "provenance_unverified", "recipe_not_variable"}:
        reason = learning_start.reason_of(code)
    else:
        return
    learning_start.log_refused(reason, path, card=card_id)


class LearningHandler(ControlHandler):
    def ready(self, context: ControlContext, request: Any) -> bool:
        return True

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if request.settings or request.recipe is not None or request.suggestion:
            raise ActionRefused("setting_unknown")
        try:
            if request.control == EXPERIMENT:
                return self._experiment(context, request, item)
            if request.control == PROPOSAL:
                return self._proposal(context, request)
        except phone.TestRefused as refused:
            # Only learning_experiment's answer may carry words (the wire schema).
            why = refused.why if request.control == EXPERIMENT else ""
            raise ActionRefused(
                refused.code, result={"why": plain(why, 300)} if why else None
            ) from refused
        raise ActionRefused("control_unavailable")

    def _experiment(
        self, context: ControlContext, request: ControlRequest, item: tuple[Path, str] | None
    ) -> CompiledAction:
        if item is None:
            raise ActionRefused("operation_unsupported")
        path, digest = item
        variable = str(request.params.get("variable") or "")
        values = request.params.get("values")
        images = request.params.get("images_per_value")
        if not isinstance(values, list) or isinstance(images, bool) or not isinstance(images, int):
            raise ActionRefused("setting_invalid")
        tab = _tab(context)
        card = request.params.get("card")
        if variable == lora_variant.PHONE_VARIABLE:
            return self._lora_experiment(context, tab, (path, digest), values, images, card)
        learned_card = None
        if card is not None:
            from src.app.phone_control import learned  # it uses this module's helpers

            learned_card = learned.test_card(context, card)
        card_id = learned_card[1].proposal_id if learned_card is not None else ""
        try:
            source = test_source(context, path, digest)
            recipe = phone.picture_recipe(source.record, seed=source.seed, run=source.run)
            if learned_card is not None:
                learned.check_test(learned_card[1], recipe.model, len(values) * images)
        except (ActionRefused, phone.TestRefused) as refused:
            _log_picture_refusal(path, refused, card_id)
            raise
        resources = on_ui(context.app, lambda: _resources(tab))
        chosen, notes = phone.checked_values(variable, values, resources)
        payload = phone.picture_payload(recipe, digest, variable, chosen, images)
        planning = phone.planning_context(recipe.model, recipe.baseline, resources)
        prepared = phone.prepare_picture_test(tab.qualification_batch, planning, payload)
        label = phone.variable_label(variable)
        named = [phone.file_name(v) if variable in phone.RESOURCE_VARIABLES else v for v in chosen]
        lines = [
            plain(
                f"Tests {label} on this picture's recipe: {', '.join(map(_value_text, named))}.",
                200,
            ),
            *_recipe_lines(recipe, source, phone.PICTURE_VARIABLES[variable]),
            *(plain(note, 200) for note in notes),
        ]
        compiled = _compiled(
            tab,
            prepared,
            f"Test {label} on this picture",
            tuple(lines),
            (EXPERIMENT, digest, variable, *map(str, chosen), str(images)),
            None,
        )
        return compiled if learned_card is None else learned.noted_test(*learned_card, compiled)

    def _lora_experiment(
        self,
        context: ControlContext,
        tab: Any,
        item: tuple[Path, str],
        values: list[Any],
        images: int,
        card: Any,
    ) -> CompiledAction:
        """LOOP-5b: **Test a LoRA's strength** on a picture that has one LoRA: a LoRA Composition Add / Remove test
        through the same Preview, frozen asset identity and admission as every phone test. The only new refusals are
        the ones the picture and the strengths decide (``phone.lora_design``, ``phone.require_sdxl_target``)."""

        if (
            card is not None
        ):  # no Learned card proposes a LoRA test (LOOP-3 maps CFG, steps and sampler only)
            raise ActionRefused("operation_unsupported")
        path, digest = item
        source = test_source(context, path, digest)
        recipe = phone.picture_recipe(source.record, seed=source.seed, run=source.run)
        design = phone.lora_design(recipe, values, images)
        resources = on_ui(context.app, lambda: _resources(tab))
        planning = phone.planning_context(recipe.model, recipe.baseline, resources)
        phone.require_sdxl_target(planning, recipe)
        payload = phone.lora_payload(recipe, digest, design, images)
        prepared = phone.prepare_lora_strength_test(tab.qualification_batch, planning, payload)
        label = phone.variable_label(lora_variant.PHONE_VARIABLE)
        shown = ", ".join(_value_text(weight) for weight in design.weights)
        frozen = lc.frozen_section(thaw_snapshot(prepared.experiment.execution_snapshot_json))
        asset = (frozen.get("assets") or {}).get(design.name) or {}
        identity = str(asset.get("sha256") or "")
        lines = [
            plain(f"Tests the strength of {design.name} on this picture's recipe: {shown}.", 200),
            *_recipe_lines(recipe, source, ""),
            plain(
                f"Only that LoRA's strength changes (the picture was made at "
                f"{_value_text(design.picture_strength)}); the rest of the prompt is the same in every picture.",
                200,
            ),
            plain(
                f"The LoRA file is identified by SHA-256 {identity[:12]} and checked again before it runs.",
                200,
            )
            if identity
            else "",
            *(plain(note, 200) for note in (*design.notes, *frozen.get("compatibility_notes", ()))),
        ]
        return _compiled(
            tab,
            prepared,
            f"Test {label} on this picture",
            tuple(line for line in lines if line),
            (
                EXPERIMENT,
                digest,
                lora_variant.PHONE_VARIABLE,
                *map(str, design.weights),
                str(images),
            ),
            None,
        )

    def _proposal(self, context: ControlContext, request: ControlRequest) -> CompiledAction:
        proposal_id = str(request.target.get("proposal") or "")
        if request.params.keys() - {"step", "prepared_record", "summary_revision"}:
            raise ActionRefused("setting_unknown")
        tab = _tab(context)
        baseline, resources, prompt = on_ui(
            context.app, lambda: (_baseline(tab), _resources(tab), _prompt(tab, proposal_id))
        )
        if prompt is None:
            raise ActionRefused("prompt_required")
        model = str((baseline.get("txt2img") or {}).get("model") or "")
        planning = phone.planning_context(model, baseline, resources)
        prepared = phone.prepare_proposal_test(
            tab.qualification_batch, planning, proposal_id, prompt
        )
        proposal = (prepared.experiment.metadata or {}).get("evidence_proposal") or {}
        label = phone.variable_label(str(proposal.get("variable") or ""))
        values = ", ".join(_value_text(value) for value in proposal.get("values") or ())
        lines = (
            f"A proposed test for {plain(PureWindowsPath(model).name, 80)}: {label}, {values}.",
            plain(proposal.get("priority_reason") or proposal.get("objective") or "", 300),
            "Prompt: " + plain(prompt[0], 200),
        )
        return _compiled(
            tab,
            prepared,
            f"Proposed test: {label}",
            lines,
            (PROPOSAL, proposal_id),
            {"surface": "phone", "proposal_id": proposal_id},
        )

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        if context.app is None:
            return ()
        rows = LearningSectionSource(context, rows=True)
        probes = LearningSectionSource(context, rows=True, probes=True)
        return (
            SectionSource(LearningSectionSource(context), BUILD_EVERY, without=ROWS_FEATURE),
            SectionSource(
                rows,
                BUILD_EVERY,
                due=rows.sittings_changed,
                feature=ROWS_FEATURE,
                without=probe_rating.FEATURE,
            ),
            SectionSource(
                probes, BUILD_EVERY, due=probes.sittings_changed, feature=probe_rating.FEATURE
            ),
        )


# -- the section and the sittings ---------------------------------------------------------------------------------


def _proposal_entry(proposal: Any) -> dict[str, Any]:
    document = proposal.document
    variable = str(document.get("variable") or "")
    values = [_value_text(value) for value in document.get("values") or ()][: phone.MAX_VALUES]
    images = int(document.get("expected_images") or 0)
    return {
        "id": proposal.proposal_id,
        "title": plain(f"{phone.variable_label(variable)}: {', '.join(values)}", 120),
        "why": plain(document.get("priority_reason") or document.get("objective") or "", 300),
        "variable": variable if re.fullmatch(r"[a-z0-9_]{1,40}", variable) else "",
        "values": values,
        "job_count": len(document.get("values") or ()),
        "images": images,
    }


def _experiment_entry(
    identity: str, payload: Mapping[str, Any], outcome: Any, task: str
) -> dict[str, Any]:
    from src.learning.experiment_lifecycle import classify_experiment_lifecycle
    from src.learning.experiment_outcome import LABELS as OUTCOME_LABELS

    experiment = payload.get("current_experiment") or {}
    plan = [item for item in payload.get("plan") or [] if isinstance(item, Mapping)]
    images = sum(int(item.get("completed_images") or 0) for item in plan)
    unrated = int(getattr(outcome, "unrated", 0) or 0)
    rated = max(images - unrated, 0)
    metadata = experiment.get("metadata") or {}
    arms = _lora_arms(experiment)
    files = _model_arms(payload)
    return {
        "id": identity,
        "title": plain(experiment.get("name") or "", 120),
        "variable": plain(
            phone.variable_label(lora_variant.PHONE_VARIABLE)
            if arms
            else experiment.get("variable_under_test") or "",
            40,
        ),
        "values": (
            [plain(text, 40) for text in arms.values()][:8]
            if arms
            else [_value_text(files.get(str(v), v)) for v in experiment.get("values") or ()][:8]
        ),
        "state": _STATES.get(
            classify_experiment_lifecycle(payload, saved_rating_count=rated), "draft"
        ),
        "outcome": plain(OUTCOME_LABELS.get(getattr(outcome, "code", ""), ""), 60),
        "images": images,
        "rated": rated,
        "phone": phone.PHONE_KEY in metadata,
        "rate": task,
    }


def _lora_arms(experiment: Mapping[str, Any]) -> dict[str, str]:
    """A phone LoRA test's candidate label (``A``, ``B``...) -> what it tested, written when the test was made."""

    block = ((experiment.get("metadata") or {}).get(phone.PHONE_KEY) or {}).get("lora") or {}
    arms = block.get("arms") if isinstance(block, Mapping) else None
    return {str(k): str(v) for k, v in arms.items()} if isinstance(arms, Mapping) else {}


def _arm(label: str, item: Mapping[str, Any], arms: Mapping[str, str] | None = None) -> str:
    """The reveal's name for a value; a value that is not a plain number or word is named by its variant.

    A phone LoRA test names its candidates by the LoRA strength they used (``arms``), not by their letter."""

    value = item.get("param_value")
    if arms and str(value) in arms:
        return plain(arms[str(value)], 120)
    if isinstance(value, str | int | float) and not isinstance(value, bool):
        return plain(f"{label} {_value_text(value)}", 120)
    return plain(f"{label} variant {item.get('variant_id') or ''}", 120)


def _model_arms(payload: Mapping[str, Any]) -> dict[str, str]:
    """``value -> file name`` for a test whose values are checkpoints or VAEs: a Model Comparison, or a Model or VAE
    Controlled Variable test (empty for any other)."""

    experiment = payload.get("current_experiment") or {}
    compared = experiment.get("variable_under_test") in ("Model", "VAE")
    if not compared and phone.study_of(payload) != "model_comparison":
        return {}
    values = [*(experiment.get("values") or ())]
    values += [item.get("param_value") for item in payload.get("plan") or []]
    return {str(value): phone.file_name(value) for value in values}


def task_id_for(experiment_id: str, round_number: int = 0) -> str:
    """The sitting's task id. Round 0 is the one every experiment always had; LEARN-PHONE-OPEN's later rounds are
    new sittings over what a finished one left unrated (``learning_open``)."""

    name = experiment_id if round_number == 0 else f"{experiment_id}#{round_number}"
    return TASK_PREFIX + hashlib.sha256(name.encode()).hexdigest()[:32]


MAX_ROUNDS = 8


def latest_task(folder: Path, experiment_id: str) -> tuple[str, int]:
    """``(task id, round)`` of the newest registered sitting of this experiment (``("", -1)`` when it has none)."""

    found = ("", -1)
    for number in range(MAX_ROUNDS):
        task_id = task_id_for(experiment_id, number)
        if (folder / f"{task_id}.json").exists():
            found = (task_id, number)
    return found


def rating_folder(context: ControlContext) -> Path | None:
    ledger = context.ledger
    return Path(ledger.path).parent / RATING_FOLDER if ledger is not None else None


class LearningSectionSource:
    """Builds the ``learning`` section; on the way, registers the sitting of every finished experiment (LOOP-5a)."""

    def __init__(
        self, context: ControlContext, *, rows: bool = False, probes: bool = False
    ) -> None:
        self._context = context
        #: LEARN-PHONE-RATE: also say what each row can do (a ``learning_rate_rows`` gateway).
        self._rows = rows
        #: LEARN-PHONE-PROBE: the gateway takes a probe review, so a probe row can be sent too.
        self._probes = probes
        #: The sitting folder as the last build left it; a sitting registered since (a ``rate`` act) is sent at once.
        self._seen: int | None = None
        #: The outcomes of the last build and what they were derived from (the rating log is read only on a change).
        self._outcomes: tuple[Any, dict[str, Any]] = (None, {})

    def _derived(
        self, payloads: Mapping[str, Mapping[str, Any]], records: Path | None
    ) -> dict[str, Any]:
        from src.learning.library_status import library_outcomes

        try:
            stat = records.stat() if records is not None else None
            log = (stat.st_size, stat.st_mtime_ns) if stat is not None else None
        except OSError:
            log = None
        sessions = hashlib.sha256(json.dumps(payloads, sort_keys=True, default=str).encode())
        key = (log, sessions.hexdigest(), VerdictStore().stamp())
        if self._outcomes[0] != key:
            self._outcomes = (key, dict(library_outcomes(payloads, records)))
        return self._outcomes[1]

    def _sitting_stamp(self) -> int:
        folder = rating_folder(self._context)
        try:
            return folder.stat().st_mtime_ns if folder is not None else 0
        except OSError:
            return 0

    def sittings_changed(self) -> bool:
        return self._sitting_stamp() != self._seen

    def __call__(self) -> tuple[Section, ...]:
        context = self._context
        self._seen = self._sitting_stamp()
        try:
            tab = _tab(context)
        except ActionRefused:
            return ()
        baseline, resources = on_ui(context.app, lambda: (_baseline(tab), _resources(tab)))
        service = tab.qualification_batch
        records = _records_path(context, tab)
        payloads, saved = self._recent(service.store)
        tasks = self._register_finished(service.store, payloads, saved, records)
        model = str((baseline.get("txt2img") or {}).get("model") or "")
        proposals: list[dict[str, Any]] = []
        try:
            _plan, runnable = phone.runnable_proposals(
                phone.planning_context(model, baseline, resources)
            )
            proposals = [_proposal_entry(found) for found in runnable[:MAX_PROPOSALS]]
        except (phone.TestRefused, ValueError, TypeError, KeyError) as error:
            log.info("No proposed Learning tests for the phone (%s)", type(error).__name__)
        from src.learning.study_catalog import OBJECTIVES

        outcomes = self._derived(payloads, records)
        body = {
            "model": plain(PureWindowsPath(model).name, 120),
            "variables": phone.test_variables(resources),
            "limits": {
                "values": [phone.MIN_VALUES, phone.MAX_VALUES],
                "images": [phone.MIN_IMAGES, phone.MAX_IMAGES],
            },
            "proposals": proposals,
            "experiments": [
                _experiment_entry(
                    identity, payload, outcomes.get(identity), tasks.get(identity, "")
                )
                for identity, payload in payloads.items()
            ],
            "objectives": [{"id": item.key, "label": item.label} for item in OBJECTIVES],
        }
        if self._rows:
            self._row_actions(body, service.store, payloads, outcomes, records)
        self._seen = self._sitting_stamp()
        return (Section("learning", body),)

    def _row_actions(
        self,
        body: dict[str, Any],
        store: Any,
        payloads: Mapping[str, Mapping[str, Any]],
        outcomes: Mapping[str, Any],
        records: Path | None,
    ) -> None:
        """LEARN-PHONE-RATE: what each row can do now. Only a row that is ``review`` offers anything new."""

        from src.app.phone_control import learning_open  # it imports this module
        from src.learning import experiment_abandon as abandon
        from src.learning import phone_open
        from src.learning.experiment_outcome import closure_of
        from src.learning.learning_digest import KIND_FINISH_OR_CLOSE, proposal_id_for
        from src.learning.library_status import ratings_by_experiment

        ratings = ratings_by_experiment(records)
        history = abandon.default_lookup()
        body["finish"] = proposal_id_for(KIND_FINISH_OR_CLOSE)
        folder = rating_folder(self._context)
        parts = (
            learning_open.Parts(store, records, folder, self._context)
            if folder is not None and records is not None
            else None
        )
        for row in body["experiments"]:
            payload, outcome = payloads[row["id"]], outcomes.get(row["id"])
            if closure_of(payload) is not None:
                row["rate"] = ""
                if row["state"] != "complete":
                    row["state"] = "closed"
                continue
            if row["state"] in ("queued", "running", "attention") and abandon.is_stuck(
                payload, history
            ):
                row["rate"] = ""
                row["pc"] = NEVER_FINISHED
                continue
            if parts is None:
                continue
            row["rate"] = learning_open.open_task(parts, row["id"])
            if row["state"] != "review" or row["rate"] or row["rated"] >= row["images"]:
                continue
            unrated = int(outcome.unrated or 0) if outcome is not None else 0
            left = phone_open.pictures_left(payload, ratings.get(row["id"], {})) if unrated else 0
            if unrated and not left:
                row["pc"] = phone_open.PICTURES_GONE
                continue
            revision = phone_open.rate_revision(payload, outcome) if outcome is not None else ""
            probe = phone.study_of(payload) == PROBE_STUDY
            if revision and (self._probes or not probe):
                row["send"] = revision
                if note := phone_open.pictures_note(unrated, left):
                    row["pc"] = note  # some are gone: how many the sitting can still show
            elif probe:
                row["pc"] = PC_ONLY_PROBE
            else:
                row["pc"] = PC_ONLY

    @staticmethod
    def _recent(store: Any) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        """The newest saved experiments and when each was last saved."""

        handles = sorted(store.list_handles(), key=lambda handle: handle.updated_at, reverse=True)
        found: dict[str, dict[str, Any]] = {}
        saved: dict[str, str] = {}
        for handle in handles:
            if len(found) >= MAX_EXPERIMENTS:
                break
            if not _EXPERIMENT_ID.fullmatch(handle.experiment_id):
                continue  # a legacy session without a usable id is not offered (the schema would refuse it)
            payload = store.load_session(handle.experiment_id)
            if isinstance(payload, dict) and payload.get("current_experiment"):
                found[handle.experiment_id] = payload
                saved[handle.experiment_id] = handle.updated_at
        return found, saved

    def _register_finished(
        self,
        store: Any,
        payloads: Mapping[str, Mapping[str, Any]],
        saved: Mapping[str, str],
        records: Path | None,
    ) -> dict[str, str]:
        """``experiment id -> task id`` of each recent experiment's sitting, registering the ones not yet made.

        LOOP-5a (OD-3): every finished, open, ordinary or controlled experiment gets one blind sitting, not only a
        phone test (``phone.sitting_blocker``). One the phone did not start gets a sitting only while it is recent
        (``phone.STALE_DAYS``): an older one is a bulk-close candidate (``tools/learning_close_finished.py``), and
        asking for its ratings is what stopped the desktop rating in the first place. A Model Comparison or a
        compatibility probe is never asked for unprompted: its row offers "Send to To rate" (LEARN-PHONE-RATE).
        """

        folder = rating_folder(self._context)
        found: dict[str, str] = {}
        if folder is None or records is None:
            return found
        now = datetime.now(UTC)
        builder = SittingBuilder(self._context, folder, Path(store.root), records)
        for identity, payload in payloads.items():
            task_id = task_id_for(identity)
            newest, _round = latest_task(folder, identity)
            if newest:
                found[identity] = newest
                continue
            own = phone.is_phone_test(payload)
            study = phone.study_of(payload)
            if study == PROBE_STUDY or (not own and study == "model_comparison"):
                continue
            if not own:
                age = phone.age_days(saved.get(identity, ""), now)
                if age is None or age > phone.STALE_DAYS:
                    continue
            try:
                if builder.register(payload, task_id, own=own):
                    found[identity] = task_id
            except (RatingSpecError, OSError, ValueError) as error:
                log.warning(
                    "A Learning experiment's sitting was not registered (%s)", type(error).__name__
                )
        return found


class SittingBuilder:
    """The RG-170 ``scores`` sitting of one ended phone test, with the ``learning_rating`` adapter."""

    def __init__(
        self, context: ControlContext, folder: Path, store_root: Path, records: Path
    ) -> None:
        self._context = context
        self._folder = folder
        self._store_root = store_root
        self._records = records

    def _stored_snapshot(self, payload: Mapping[str, Any]) -> str:
        from src.utils.experiment_snapshot_ref import snapshot_sha256

        snapshot = str(
            (payload.get("current_experiment") or {}).get("execution_snapshot_json") or ""
        )
        lookup = getattr(self._context.repository, "get_experiment_snapshot", None)
        if not snapshot or not callable(lookup):
            return ""
        digest = snapshot_sha256(snapshot)
        return digest if lookup(digest) == snapshot else ""

    def register(self, payload: Mapping[str, Any], task_id: str, *, own: bool = True) -> bool:
        """Register the sitting when every job of the experiment has ended; ``False`` while some are still to come.

        ``own`` is a phone test (up to ``phone.PHONE_SITTING_PICTURES`` pictures). Any other ordinary or controlled
        experiment gets at most ``phone.SITTING_PICTURES``, taken from each value in turn. Pictures that already
        have a saved rating are left out, and an experiment with none left gets no sitting.
        """

        from src.review.review_evidence import file_sha256

        if phone.row_blocker(payload):
            return False
        if phone.study_of(payload) == PROBE_STUDY:
            return self._register_probe(payload, task_id)
        experiment = payload.get("current_experiment") or {}
        arms = _lora_arms(experiment)
        label = (
            phone.variable_label(lora_variant.PHONE_VARIABLE)
            if arms
            else str(experiment.get("variable_under_test") or "Value")
        )
        models = _model_arms(payload)
        rated = learning_rating.current_ratings(self._records, str(experiment.get("experiment_id")))
        chosen = phone.sitting_pictures(
            payload,
            rated,
            phone.PHONE_SITTING_PICTURES if own else phone.SITTING_PICTURES,
            lambda ref: Path(ref).is_file(),
            completed_only=not own,
        )
        pictures: list[tuple[str, str, str]] = []
        for ref, item in chosen:
            digest = file_sha256(Path(ref))
            if digest:
                pictures.append((ref, digest, _arm(label, item, arms or models)))
        if not pictures:
            return False
        random.Random(task_id).shuffle(pictures)
        items = [
            learning_rating.SittingItem(f"i{number:02d}", "c1", ref, digest)
            for number, (ref, digest, _arm_label) in enumerate(pictures, start=1)
        ]
        root = self._folder / INDEX_FOLDER
        index_name, key_name = f"{task_id}.items.json", f"{task_id}.key.json"
        title = plain(f"Learning test: {label}", 120)
        registration = {
            "schema": SCHEMA,
            "task_id": task_id,
            "title": title,
            "kind": "scores",
            "instructions": _INSTRUCTIONS,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "root": str(root),
            "criteria": [
                {
                    "criterion_id": learning_rating.OVERALL,
                    "label": "Overall",
                    "type": "score",
                    "required": True,
                }
            ],
            "items": [
                {
                    "item_id": unit.item_id,
                    "clips": [{"clip_id": "c1", "label": "Picture", "path": unit.image_ref}],
                }
                for unit in items
            ],
            "result": {
                "adapter": learning_rating.ADAPTER,
                "records": str(self._records),
                "index": index_name,
                "key": key_name,
            },
        }
        learning_rating.write_json(
            root / index_name,
            learning_rating.index_document(
                task_id,
                str(experiment.get("experiment_id") or ""),
                self._store_root,
                self._stored_snapshot(payload),
                items,
            ),
        )
        learning_rating.write_json(
            root / key_name,
            {
                "key": {
                    unit.item_id: {"c1": arm}
                    for unit, (_r, _d, arm) in zip(items, pictures, strict=False)
                }
            },
        )
        register_rating_task(registration, self._folder)
        return True

    def _register_probe(self, payload: Mapping[str, Any], task_id: str) -> bool:
        """A compatibility probe's review: one sitting over all its pictures (``probe_rating``)."""

        root = self._folder / INDEX_FOLDER
        built = probe_rating.registration(
            payload, task_id, root, datetime.now(UTC).isoformat(timespec="seconds"), plain
        )
        if built is None:
            return False
        registration, index = built
        learning_rating.write_json(root / registration["result"]["index"], index)
        register_rating_task(registration, self._folder)
        return True


HANDLER = LearningHandler()

__all__ = [
    "BUILD_EVERY",
    "EXPERIMENT",
    "HANDLER",
    "PROPOSAL",
    "LearningHandler",
    "LearningSectionSource",
    "MAX_ROUNDS",
    "SittingBuilder",
    "latest_task",
    "plain",
    "task_id_for",
]
