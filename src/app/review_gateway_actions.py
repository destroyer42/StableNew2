"""Phone actions from the review gateway (RG-140 slices 1 and 2): prepare a summary, then admit what it showed.

Slice 1: fix face, fix hands, fix both, more like this. Slice 2: run through another model, change the aspect ratio,
a small prompt tweak and Make Video; "more like this" also re-runs a whole multi-stage recipe with new seeds. A picker
action (another model, aspect ratio) first answers with the PC's options (``receipt.choices``) and is prepared again
with one of them. The clip actions (re-run, continue) stay reserved for V1's shared functions (N8).

PHONE-REWORK-KNOBS: a rework may name changed settings. ``review_gateway_settings`` is their only authority; the
changed values go into the same compilers as overrides, the summary shows each as "original → new", and the answer to
a prepare carries the settings with this image's own current values.

An ``action_request`` outbox record is untrusted input. ``RecordApplier`` has already checked its closed lists, the
device and its ``queue`` scope, and resolved the target by library id through this PC's publish ledger with the file
re-hashed (S3, invariant 3). PHONE-CONTROL: a ``control_request`` (``phone_control``) takes the same steps through this
module; its handler compiles it, and admission, the fingerprint and one admission per prepare are the same code. This
module then:

* **prepare** compiles exactly what the action would queue with the existing compilers (the Review re-work compile
  for the ADetailer fixes, the History variation compiler for "more like this"), admits nothing, and answers with an
  ``action_summary``: PC-written text, the job count, where the jobs go in the queue and every N1 warning, all
  scrubbed of paths (S7, S12);
* **queue** (RG-160), for a request made while this PC was away, compiles and admits in one step: the tap that made
  it accepted the warnings, which the receipt lists. What would pass by itself leaves it unanswered; only a certain
  failure refuses it, and the record id is its receipt id, so it can never be admitted twice;
* **confirm** compiles again and admits only when the fresh summary has the revision the phone showed. Admission is
  one call to ``admit_phone_records`` (``JobService.submit_njrs``; invariant 6) with deterministic job ids, the
  shown warnings frozen as accepted on the phone, fixes at the queue's existing HIGH priority (D8 first step) and
  "more like this" at NORMAL.

There is no quota on phone work (owner decision 2026-11-26, RG-140 Q3): phone and desktop are the same owner. What
stays is protection against duplicates, not against volume: one admission per prepare and deterministic job ids (S8),
and the input bound of 1 to 8 seeds for "more like this". Compiler failures become closed ``detail`` codes, never
their text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import Any, Protocol

from src.app.phone_control import recipes, registry
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    StillWorking,
    closed_detail,
)
from src.app.phone_control.queue_depth import queued_jobs
from src.app.phone_control.replay_job import missing_upscaler
from src.app.review_gateway_protocol import (
    ACTION_UNAVAILABLE,
    ADMISSION_REFUSED,
    CHOICE_ACTIONS,
    CLIP_ACTIONS,
    EXTENSION_ACTIONS,
    IN_PROGRESS,
    INVALID_RECORD,
    MAX_CHOICES,
    MAX_RECEIPT_JOBS,
    MAX_SEEDS,
    MAX_SUMMARY_LINES,
    PHONE_ACTIONS,
    PREPARE_REQUIRED,
    STORYBOARD_ACTIONS,
    SUMMARY_CHANGED,
    ActionChoices,
    ActionInput,
    ActionRequest,
    ActionSummary,
    ControlRecord,
    ControlRequest,
    OutboxRecord,
    SummaryWarning,
    parse_timestamp,
    utc_now,
    utc_text,
)
from src.app.review_gateway_setting_lines import checked_summary
from src.app.review_gateway_settings import (
    SETTINGS,
    ReworkAdjustment,
    adjustment,
    applied,
    change_entries,
    change_line,
    changed_values,
    clean,
    descriptors,
    effective_values,
    locked_settings,
    recorded_values,
    resolved_values,
    unsafe_file_tag,
)
from src.app.review_gateway_store import SyncLedger
from src.app.site_media_files import SiteOutputError
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.phone_settings_provenance import phone_control_block
from src.pipeline.policy_warnings import PolicyWarning, pending_warnings
from src.pipeline.reprocess_config import rework_notice_lines
from src.utils.picker_order import in_picker_order

log = logging.getLogger(__name__)

DEFAULT_SEEDS = 4
PREPARE_TTL = timedelta(minutes=30)
#: A backend list found missing is not asked for again before this, however many requests wait for it.
READY_RECHECK = timedelta(seconds=3)
#: A deferred request meeting one of these is left unanswered and tried again: it passes by itself.
_PASSING = frozenset({"app_busy", "app_shutting_down", "adetailer_unavailable"})
_SEED_LIMIT = 2**31
#: Design 5.5: above this many jobs the summary says how many. A warning, never a refusal.
_WARN_ABOVE_JOBS = 200

_TITLES = {
    "fix_face": "Fix face",
    "fix_hands": "Fix hands",
    "fix_both": "Fix face and hands",
    "more_like_this": "More like this",
    "another_model": "Run through another model",
    "aspect_ratio": "Make it larger",
    "prompt_tweak": "Tweak the prompt",
    "make_video": "Make a video",
    "continue_clip": "Continue the clip",
    "prompt_edit": "Edit the prompt",
    "rerun_clip": "Make the clip again",
    "follow_motion": "Follow a movement",
    "storyboard_from_image": "Storyboard from this picture",
    "storyboard_from_clip": "Storyboard from this clip",
    "branch_take": "Branch this take",
    "replay_job": "Run this again",
    "use_picture": "Use this picture",
    "fix_eyes": "Repair eyes",
    "motion_scene": "Use a movement",
}
_PASSES = {"fix_face": (True, False), "fix_hands": (False, True), "fix_both": (True, True)}
#: PHONE-FAST: actions that make one replacement of the image, so the phone compares the two and keeps one. The
#: gateway holds the same list.
REWORK_ACTIONS = frozenset(_PASSES) | {"fix_eyes", "another_model", "aspect_ratio"}


@dataclass(frozen=True)
class _Tuned:
    changes: tuple[Mapping[str, str], ...] = ()
    settings: Mapping[str, Any] = field(default_factory=dict)
    adjustable: Mapping[str, Any] | None = None
    resolved: Mapping[str, Any] = field(default_factory=dict)

    def apply(self, compiled: CompiledAction) -> CompiledAction:
        return replace(
            compiled,
            changes=self.changes,
            settings=self.settings,
            adjustable=self.adjustable,
            resolved=self.resolved,
        )


class ActionCompiler(Protocol):
    def compile(
        self,
        action: str,
        path: Path,
        digest: str,
        seeds: tuple[int, ...],
        options: ActionInput | None = None,
    ) -> CompiledAction: ...

    def choices(self, action: str, path: Path, digest: str) -> ActionChoices: ...

    def ready(self, action: str) -> bool: ...


#: ``(owner, receipt id, compiled action, warnings shown, runs next) -> admitted job ids``.
Admit = Callable[[str, str, CompiledAction, tuple[PolicyWarning, ...], bool], list[str]]
#: ``(owner, receipt id) -> the job ids already admitted under it``.
Admitted = Callable[[str, str], Sequence[str]]
#: IDLE-GPU-100 IG-1: held around a queue or confirm step, so idle-batch (``LOW``) work waits while the owner's request
#: is compiled and admitted. The queue bounds it at 30 s. The default gates nothing.
AdmissionGate = Callable[[str], AbstractContextManager[Any]]


def admission_claim(compiled: CompiledAction) -> dict[str, str]:
    """What each admitted job records about how it was asked for."""

    return {"channel": "review_gateway", **({"deferred": "true"} if compiled.deferred else {})}


def shown_warnings(compiled: CompiledAction) -> tuple[PolicyWarning, ...]:
    """Every N1 warning the summary shows: the compiler's and those attached to the jobs (one per code and subject)."""

    shown = {item.key: item for item in compiled.warnings}
    for job in compiled.records:
        for item in pending_warnings(job):
            shown.setdefault(item.key, item)
    return tuple(shown.values())


@dataclass(frozen=True)
class ActionOutcome:
    outcome: str
    reason: str = ""
    receipt: Mapping[str, Any] = field(default_factory=dict)


def _refused(reason: str, **receipt: Any) -> ActionOutcome:
    return ActionOutcome("refused", reason, receipt)


def detail_of(error: BaseException) -> str:
    return closed_detail(error)


def _warning(item: PolicyWarning) -> SummaryWarning:
    return SummaryWarning(
        item.code,
        PureWindowsPath(item.subject).name or item.subject,
        item.title,
        item.why,
        item.fix,
    )


def model_name(record: NormalizedJobRecord) -> str:
    return PureWindowsPath(str(record.base_model or "")).name or "the recorded checkpoint"


@dataclass(frozen=True)
class _Ask:
    """One request of either kind, reduced to what the steps need."""

    name: str  # the action or control
    options: ActionInput
    library_id: str = ""
    sha256: str = ""
    path: Path | None = None
    count: int = 0
    control: ControlRequest | None = None

    @property
    def kind(self) -> str:
        return "control_request" if self.control is not None else "action_request"


def _stored_control(request: ControlRequest) -> dict[str, Any]:
    """What a confirm compiles again: the prepare's request without its step."""

    stored = asdict(replace(request, step="prepare", prepared_record="", summary_revision=""))
    return {key: value for key, value in stored.items() if key != "step"}


def _restored_control(stored: Mapping[str, Any]) -> ControlRequest:
    recipe = stored.get("recipe")
    return ControlRequest(
        str(stored["control"]),
        "prepare",
        dict(stored["target"]),
        dict(stored["params"]),
        settings=tuple((key, value) for key, value in stored.get("settings") or ()),
        settings_version=stored.get("settings_version"),
        recipe=(recipe[0], recipe[1]) if recipe else None,
        suggestion=str(stored.get("suggestion") or ""),
    )


def _references(ask: _Ask) -> dict[str, Any]:
    """What the request said about where its values came from, as the fingerprint and provenance record it."""

    source: ActionInput | ControlRequest = ask.control if ask.control is not None else ask.options
    found: dict[str, Any] = {}
    if source.recipe is not None:
        found["recipe"] = {"id": source.recipe[0], "revision": source.recipe[1]}
    if source.suggestion:
        found["assist"] = {"suggestion_id": source.suggestion}
    if ask.control is None and ask.options.variants is not None:
        key, values = ask.options.variants
        found["variants"] = {"key": key, "values": list(values)}
    if ask.control is None and ask.options.batch is not None:
        batch_id, index, count = (
            ask.options.batch
        )  # PB-3a: recorded in provenance, never an input to the job
        found["batch"] = {"id": batch_id, "index": index, "count": count}
    return found


def _provenance(ask: _Ask, compiled: CompiledAction) -> dict[str, Any] | None:
    """The ``phone_control`` block (design 5.6): every control, and an action that changed or referenced something.
    An untouched action records none, so it queues exactly what it did before."""

    references = _references(ask)
    if ask.control is None and not (compiled.settings or references):
        return None
    source: ActionInput | ControlRequest = ask.control if ask.control is not None else ask.options
    return phone_control_block(
        kind=ask.kind,
        name=ask.name,
        settings=compiled.settings,
        settings_version=compiled.settings_version or source.settings_version,
        clamped=[entry["key"] for entry in compiled.changes if entry.get("note") == "clamped"],
        references={**references, **compiled.provenance_extra},
    )


class GatewayActions:
    def __init__(
        self,
        ledger: SyncLedger,
        compiler: ActionCompiler,
        admit: Admit,
        *,
        owner_of: Callable[[str], str],
        clock: Callable[[], datetime] = utc_now,
        seeds: Callable[[], int] = lambda: secrets.randbelow(_SEED_LIMIT),
        admitted: Admitted = lambda _owner, _receipt: (),
        controls: Mapping[str, ControlHandler] = registry.CONTROLS,
        context: ControlContext | None = None,
        admission_gate: AdmissionGate = lambda _token: nullcontext(),
        suggestion_applied: Callable[[str], None] = lambda _suggestion_id: None,
    ) -> None:
        self._suggestion_applied = suggestion_applied
        self._admission_gate = admission_gate
        self._controls = controls
        self._context = context or ControlContext(ledger=ledger)
        self._ledger = ledger
        self._compiler = compiler
        self._admit = admit
        self._owner_of = owner_of
        self._clock = clock
        self._seeds = seeds
        self.admitted = admitted
        self._not_ready: dict[str, datetime] = {}

    def admitted_before(self, record: OutboxRecord | ControlRecord) -> ActionOutcome | None:
        """The receipt of a deferred request already admitted (a restart before it was answered), else ``None``."""

        receipt_id = record.record_id.replace("-", "")
        job_ids = list(self.admitted(self._owner_of(record.device_id), receipt_id))
        if not job_ids:
            return None
        if isinstance(record, OutboxRecord):
            request = record.action_request
            assert request is not None
            if request.action in REWORK_ACTIONS:
                target = record.target
                file_sha = self._ledger.file_digest(target.library_id, target.sha256)
                self._ledger.remember_rework(job_ids, target.library_id, file_sha)
        return ActionOutcome("applied", receipt=_jobs_receipt(job_ids))

    def ready(self, action: str, request: ActionRequest | None = None) -> bool:
        """Whether this PC can compile ``action`` now. ``False`` only for what passes by itself.

        A request that a package compiles (a new action, or settings or variants) is also asked of its handler.
        """

        extended = getattr(self._compiler, "extension_ready", None)
        if (
            extended is None
            or request is None
            or not (action in EXTENSION_ACTIONS or request.settings or request.variants)
        ):
            return self._ready(action, lambda: self._compiler.ready(action))
        return self._ready(
            f"{action}+", lambda: extended(action, request) and self._compiler.ready(action)
        )

    def ready_control(self, request: ControlRequest) -> bool:
        handler = self._controls[request.control]
        return self._ready(request.control, lambda: handler.ready(self._context, request))

    def _ready(self, name: str, check: Callable[[], bool]) -> bool:
        now = self._clock()
        found = self._not_ready.get(name)
        if found is not None and now - found < READY_RECHECK:
            return False
        try:
            ready = bool(check())
        except Exception as error:  # noqa: BLE001 - a busy or closing app is asked again later
            log.debug("A waiting phone action is not ready (%s)", type(error).__name__)
            ready = False
        if ready:
            self._not_ready.pop(name, None)
        else:
            self._not_ready[name] = now
        return ready

    def handle(self, record: OutboxRecord, path: Path) -> ActionOutcome:
        request = record.action_request
        assert request is not None
        if request.action not in PHONE_ACTIONS:
            return _refused(INVALID_RECORD)
        count = self._seed_count(request.action, request.count)
        if request.step != "confirm" and count > MAX_SEEDS:
            return _refused(
                INVALID_RECORD
            )  # already refused by the codec; an input bound, not a quota
        ask = _Ask(
            request.action,
            ActionInput.of(request),
            record.target.library_id,
            record.target.sha256,
            path,
            count,
        )
        return self._step(
            record, ask, request.step, request.prepared_record, request.summary_revision
        )

    def handle_control(self, record: ControlRecord, path: Path | None) -> ActionOutcome:
        """A ``control_request``; ``path`` is its item target's file, already re-hashed."""

        request = record.request
        item = record.target
        ask = _Ask(
            request.control,
            ActionInput(),
            item.library_id if item else "",
            item.sha256 if item else "",
            path,
            control=request,
        )
        return self._step(
            record, ask, request.step, request.prepared_record, request.summary_revision
        )

    def _step(
        self,
        record: OutboxRecord | ControlRecord,
        ask: _Ask,
        step: str,
        prepared_record: str,
        revision: str,
    ) -> ActionOutcome:
        now = self._clock()
        try:
            if step == "prepare":
                return self._prepare(record, ask, now)
            with self._admission_gate(record.record_id):
                if step == "queue":
                    return self._queue(record, ask, now)
                return self._confirm(record, ask, prepared_record, revision, now)
        except StillWorking:
            return ActionOutcome(IN_PROGRESS)

    # -- steps -----------------------------------------------------------------------------------------------------

    def _seed_count(self, action: str, requested: int | None) -> int:
        if action == "more_like_this":
            return requested or DEFAULT_SEEDS
        # One clip, and a fresh seed each step (a package's new action may keep the recorded one instead).
        one = ("make_video", "continue_clip", "branch_take", *EXTENSION_ACTIONS)
        return 1 if action in one else 0

    def _guarded(self, compile_step: Callable[[], Any]) -> Any:
        """Run a compiler call; every failure becomes a closed ``ActionRefused`` code, never its text."""

        try:
            return compile_step()
        except (ActionRefused, StillWorking):
            raise
        except (SiteOutputError, ValueError, OSError) as error:
            raise ActionRefused(detail_of(error)) from error
        except Exception as error:  # noqa: BLE001 - one bad record must never stall the outbox behind it
            log.error("A phone action could not be compiled (%s)", type(error).__name__)
            raise ActionRefused("compile_failed") from error

    def _compile(
        self, ask: _Ask, now: datetime, *, explain: bool = False
    ) -> tuple[CompiledAction, ActionSummary]:
        """``explain`` (a check the phone shows, UXM-05): the summary also says what decided each setting."""

        compiled: CompiledAction
        if ask.control is None:
            seeds = tuple(self._seeds() for _ in range(ask.count))
            path = ask.path
            assert path is not None  # every action names an item
            compiled = self._guarded(
                lambda: self._compiler.compile(ask.name, path, ask.sha256, seeds, ask.options)
            )
            # The compilers make one job per fix, per seed or per variant; anything else is a compiler fault, not a
            # request. A package's new action says itself what it queues.
            variants = ask.options.variants
            expected = len(variants[1]) if variants else max(ask.count, 1)
            if (
                compiled.build is None
                and compiled.apply is None
                and ask.name not in EXTENSION_ACTIONS
                and len(compiled.records) != expected
            ):
                raise ActionRefused("compile_failed")
            if compiled.build is None and compiled.apply is None and not compiled.records:
                raise ActionRefused("compile_failed")
        else:
            request = ask.control
            handler = self._controls[ask.name]
            context = replace(self._context, explain=True) if explain else self._context
            item = (ask.path, ask.sha256) if ask.path is not None else None
            compiled = self._guarded(lambda: handler.compile(context, request, item, self._seeds))
            if compiled.apply is None and compiled.build is None and not compiled.records:
                if compiled.result is None:
                    raise ActionRefused("compile_failed")  # nothing to queue, change or answer
        # P5: a recipe the form was filled from is resolved again now and said in the summary.
        named = (ask.control or ask.options).recipe
        if named is not None and not ask.name.startswith("recipe_"):
            compiled = recipes.with_reference(self._context, named, compiled)
        # What is sent or stored must be writable: a handler's mistake is refused, never raised past the outbox.
        self._guarded(lambda: json.dumps([compiled.settings, compiled.result, compiled.adjustable]))
        compiled = replace(compiled, provenance=_provenance(ask, compiled))
        summary: ActionSummary = self._guarded(lambda: self._summary(ask, compiled, now))
        if explain:  # not in the revision: the words change nothing that runs
            summary = checked_summary(summary, compiled.sources)
        return compiled, summary

    def _refusal(self, refusal: ActionRefused, name: str = "") -> ActionOutcome:
        current: dict[str, Any] = (
            {"settings": _receipt_settings(refusal.settings)} if refusal.settings else {}
        )
        if refusal.result and name:
            current["result"] = {name: dict(refusal.result)}  # P7, LOOP-3: why, in the PC's words
        return _refused(ACTION_UNAVAILABLE, detail=refusal.detail, **current)

    def _prepare(
        self, record: OutboxRecord | ControlRecord, ask: _Ask, now: datetime
    ) -> ActionOutcome:
        options = ask.options
        if ask.name == "prompt_tweak" and not options.text:
            return _refused(ACTION_UNAVAILABLE, detail="prompt_required")
        if ask.name in CHOICE_ACTIONS and not options.choice:
            # Slice 2: first the PC's options; the phone prepares again with one of them. Nothing to confirm yet.
            path = ask.path
            assert path is not None
            try:
                listed: ActionChoices = self._guarded(
                    lambda: self._compiler.choices(ask.name, path, ask.sha256)
                )
                return ActionOutcome("applied", receipt={"choices": listed.payload()})
            except ActionRefused as refusal:
                return self._refusal(refusal)
        try:
            compiled, summary = self._compile(ask, now, explain=True)
        except ActionRefused as refusal:
            return self._refusal(refusal, ask.name)
        self._remember(record, ask, summary, now)
        receipt: dict[str, Any] = {"action_summary": summary.payload()}
        if compiled.choices is not None:
            receipt["choices"] = replace(compiled.choices, selected=options.choice).payload()
        if compiled.adjustable is not None:
            receipt["settings"] = _receipt_settings(compiled.adjustable)
        if compiled.result is not None:
            receipt["result"] = {ask.name: dict(compiled.result)}
        return ActionOutcome("applied", receipt=receipt)

    def _queue(
        self, record: OutboxRecord | ControlRecord, ask: _Ask, now: datetime
    ) -> ActionOutcome:
        """RG-160: compile against what is true now and admit at once."""

        done = self._done_before(ask, record.record_id.replace("-", ""))
        if done is not None:
            return done
        if ask.name == "prompt_tweak" and not ask.options.text:
            return _refused(ACTION_UNAVAILABLE, detail="prompt_required")
        try:
            compiled, summary = self._compile(ask, now)
        except ActionRefused as refusal:
            if refusal.detail in _PASSING:
                return ActionOutcome(IN_PROGRESS)
            return self._refusal(refusal, ask.name)
        provenance = compiled.provenance
        if provenance is not None:
            provenance = {**provenance, "deferred": True}
        outcome = self._admit_compiled(
            record,
            ask,
            record.record_id.replace("-", ""),
            replace(compiled, deferred=True, provenance=provenance),
            summary,
        )
        if outcome.reason == ADMISSION_REFUSED and outcome.receipt.get("detail") in _PASSING:
            return ActionOutcome(IN_PROGRESS)
        return outcome

    def _confirm(
        self,
        record: OutboxRecord | ControlRecord,
        ask: _Ask,
        prepared_record: str,
        revision: str,
        now: datetime,
    ) -> ActionOutcome:
        prepared = self._ledger.prepared(prepared_record)
        if (
            prepared is None
            or prepared["device_id"] != record.device_id
            or (prepared["library_id"], prepared["sha256"]) != (ask.library_id, ask.sha256)
            or prepared["action"] != ask.name
            or parse_timestamp(prepared["at"]) + PREPARE_TTL < now
        ):
            return _refused(PREPARE_REQUIRED)
        control = None
        if ask.control is not None:
            stored = self._ledger.prepared_control(prepared)
            if stored is None:
                return _refused(PREPARE_REQUIRED)
            control = _restored_control(stored)
            # A confirm is about what its prepare was about, and may repeat only what that prepare said.
            if control.target != dict(ask.control.target) or any(
                control.params.get(key) != value for key, value in ask.control.params.items()
            ):
                return _refused(PREPARE_REQUIRED)
        if prepared["admitted_by"] is not None:
            # S8: one admission per prepare. A second confirm answers with the first receipt.
            return ActionOutcome("duplicate", receipt=json.loads(prepared["receipt"] or "{}"))
        if prepared["revision"] != revision:
            return _refused(SUMMARY_CHANGED)
        done = self._done_before(ask, str(prepared["record_id"]).replace("-", ""))
        if done is not None:
            self._ledger.mark_prepare_admitted(
                str(prepared["record_id"]), record.record_id, done.receipt
            )
            return done
        if control is None:
            ask = replace(
                ask,
                options=self._ledger.prepare_options(prepared),
                count=self._seed_count(ask.name, int(prepared["seeds"] or 0) or None),
            )
        else:
            ask = replace(ask, control=control)
        try:
            compiled, summary = self._compile(ask, now)
        except ActionRefused as refusal:
            return self._refusal(refusal, ask.name)
        if summary.revision != prepared["revision"]:
            # The phone shows this one instead; confirming this record admits it (it acts as a prepare).
            if control is not None and self._controls[ask.name].explains:
                try:
                    compiled, summary = self._compile(ask, now, explain=True)
                except ActionRefused as refusal:
                    return self._refusal(refusal, ask.name)
            else:
                summary = checked_summary(summary, compiled.sources)
            self._remember(record, ask, summary, now)
            shown = (
                {"settings": _receipt_settings(compiled.adjustable)} if compiled.adjustable else {}
            )
            if compiled.result is not None:  # PB-2: a batch re-shows which pictures it now skips
                shown["result"] = {ask.name: dict(compiled.result)}
            return _refused(SUMMARY_CHANGED, action_summary=summary.payload(), **shown)
        outcome = self._admit_compiled(
            record, ask, str(prepared["record_id"]).replace("-", ""), compiled, summary
        )
        if outcome.outcome == "applied":
            self._ledger.mark_prepare_admitted(
                str(prepared["record_id"]), record.record_id, outcome.receipt
            )
        return outcome

    def _done_before(self, ask: _Ask, receipt_id: str) -> ActionOutcome | None:
        """A control that queues nothing and already ran under this receipt (a restart before it was answered)."""

        if ask.control is None:
            return None
        try:
            done = self._controls[ask.name].done_before(self._context, receipt_id)
        except ActionRefused:
            return None
        except Exception as error:  # noqa: BLE001 - compiling then says what is wrong
            log.warning("An earlier receipt could not be looked up (%s)", type(error).__name__)
            return None
        return (
            None
            if done is None
            else ActionOutcome("applied", receipt={"result": {ask.name: dict(done)}})
        )

    def _admit_compiled(
        self,
        record: OutboxRecord | ControlRecord,
        ask: _Ask,
        receipt_id: str,
        compiled: CompiledAction,
        summary: ActionSummary,
    ) -> ActionOutcome:
        """Admit (or apply) what was compiled. Every path goes through here, so each rework is remembered."""

        try:
            compiled.require_current()
            if compiled.apply is not None:
                result = json.loads(json.dumps(dict(compiled.apply(receipt_id))))
                job_ids = []
            else:
                result = dict(compiled.result or {})
                job_ids = self._admit(
                    self._owner_of(record.device_id),
                    receipt_id,
                    compiled,
                    shown_warnings(compiled),
                    summary.queue_position == "next",
                )
        except StillWorking:
            raise  # PHONE-MOTION: a background harvest has not ended; the record stays unanswered
        except ActionRefused as refusal:
            why: dict[str, Any] = (
                {"result": {ask.name: dict(refusal.result)}} if refusal.result else {}
            )
            if refusal.settings:  # its hint says why, as for a refusal at prepare
                why["settings"] = _receipt_settings(refusal.settings)
            return _refused(ADMISSION_REFUSED, detail=refusal.detail, **why)
        except (SiteOutputError, ValueError, OSError) as error:
            log.info("A phone action was not admitted (%s)", detail_of(error))
            return _refused(ADMISSION_REFUSED, detail=detail_of(error))
        except Exception as error:  # noqa: BLE001 - answered, never retried into a second admission
            log.error("A phone action was not admitted (%s)", type(error).__name__)
            return _refused(ADMISSION_REFUSED, detail="compile_failed")
        if ask.control is None and (ask.name in REWORK_ACTIONS or compiled.pairs_original):
            self._ledger.remember_rework(job_ids, ask.library_id, ask.sha256)
        if compiled.after_admit is not None:
            try:
                compiled.after_admit(receipt_id, job_ids)
            except Exception as error:  # noqa: BLE001 - the jobs are admitted; only the note is missing
                log.warning("An admitted phone request was not noted (%s)", type(error).__name__)
        suggestion = (ask.control if ask.control is not None else ask.options).suggestion
        if suggestion:
            try:
                self._suggestion_applied(suggestion)
            except Exception as error:  # noqa: BLE001 - the jobs are admitted; only the count is missing
                log.warning("An applied suggestion was not counted (%s)", type(error).__name__)
        receipt = {
            **(_jobs_receipt(job_ids) if compiled.apply is None else {}),
            **({"result": {ask.name: result}} if result else {}),
            "action_summary": summary.payload(),
        }
        return ActionOutcome("applied", receipt=receipt)

    # -- summary ---------------------------------------------------------------------------------------------------

    def _remember(
        self,
        record: OutboxRecord | ControlRecord,
        ask: _Ask,
        summary: ActionSummary,
        now: datetime,
    ) -> None:
        options = ask.options
        stored: dict[str, Any] | None = None
        if ask.control is not None:
            stored = {"control": _stored_control(ask.control)}
        elif options != ActionInput():
            stored = {"choice": options.choice, "text": options.text}
            if options.settings:
                stored["settings"] = dict(options.settings)
            for name in (
                "settings_version",
                "recipe",
                "variants",
                "suggestion",
                "batch",
                "drawing",
            ):
                value = getattr(options, name)
                if value:
                    stored[name] = value
        self._ledger.remember_prepare(
            record.record_id,
            record.device_id,
            ask.library_id,
            ask.sha256,
            ask.name,
            ask.count if ask.name == "more_like_this" else None,
            summary.revision,
            utc_text(now),
            options=stored,
        )

    def _summary(self, ask: _Ask, compiled: CompiledAction, now: datetime) -> ActionSummary:
        warnings = tuple(_warning(item) for item in shown_warnings(compiled))
        queues = compiled.apply is None and bool(compiled.records or compiled.build is not None)
        position = compiled.queue_position or ("next" if ask.name in _PASSES else "last")
        position = position if queues else "none"
        jobs = 0 if not queues else 1 if compiled.build is not None else len(compiled.records)
        title = compiled.title or _TITLES.get(ask.name, "") or ask.name
        many = (f"This queues {jobs} jobs.",) if jobs > _WARN_ABOVE_JOBS else ()
        where = {"next": "Runs next, after the current job.", "last": "Joins the end of the queue."}
        tail = (where[position],) if queues else ()
        # The phone shows the first lines only; the one saying where the jobs go is always among them.
        lines = (*(*many, *compiled.lines)[: MAX_SUMMARY_LINES - len(tail)], *tail)
        body = {
            "action": ask.name,
            "title": title,
            "lines": list(lines),
            "job_count": jobs,
            "queue_position": position,
            "warnings": [item.payload() for item in warnings],
            "identity": list(compiled.identity),
        }
        if compiled.settings:
            body["settings"] = dict(compiled.settings)
            body["changes"] = [dict(entry) for entry in compiled.changes]
        if compiled.resolved:
            body["settings_resolved"] = dict(compiled.resolved)
        if ask.control is not None:
            body["request"] = _stored_control(ask.control)
        body.update(_references(ask))
        revision = hashlib.sha256(
            json.dumps(body, sort_keys=True, ensure_ascii=True).encode()
        ).hexdigest()
        return ActionSummary(
            action=ask.name,
            revision=revision,
            title=title,
            lines=tuple(lines),
            job_count=jobs,
            queue_position=position,
            warnings=warnings,
            expires_at=now + PREPARE_TTL,
            changes=compiled.changes,
            resolved=compiled.resolved,
        )


# -- the running application ------------------------------------------------------------------------------------------

_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_HASH_LIMIT = 256 * 1024 * 1024


#: ``aspect_ratio`` choices: id, label, width and height of the ratio. Outpainting only adds space around the image.
ASPECT_RATIOS = (
    ("1x1", "Square 1:1", 1, 1),
    ("4x5", "Portrait 4:5", 4, 5),
    ("2x3", "Portrait 2:3", 2, 3),
    ("9x16", "Tall 9:16", 9, 16),
    ("5x4", "Landscape 5:4", 5, 4),
    ("3x2", "Landscape 3:2", 3, 2),
    ("16x9", "Wide 16:9", 16, 9),
)


def model_choice_id(name: str) -> str:
    """A checkpoint's choice id: stable for the name, and never the name or a path itself."""

    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def _same_model(left: str, right: str) -> bool:
    def key(value: str) -> str:
        return PureWindowsPath(value.split(" [", 1)[0].strip()).name.casefold()

    return bool(left) and key(left) == key(right)


#: ``(output root, image, its sha256, prompt, seed, **what a continuation carries) -> (spec, preview input)``.
GatewayVideo = Callable[..., tuple[Any, Any]]


def _receipt_settings(found: Mapping[str, Any]) -> dict[str, Any]:
    """A descriptor set as a receipt carries it: named by ``action``, where the catalog section names ``target``."""

    shown = {key: value for key, value in found.items() if key != "target"}
    if "action" not in shown:
        shown["action"] = found.get("target")
    return shown


def _jobs_receipt(job_ids: Sequence[str]) -> dict[str, Any]:
    """The first job ids (a transport bound); the queue lists them all."""

    cut = {"job_ids_truncated": True} if len(job_ids) > MAX_RECEIPT_JOBS else {}
    return {"job_ids": list(job_ids[:MAX_RECEIPT_JOBS]), **cut}


def _adjusting(adjust: ReworkAdjustment | None) -> dict[str, Any]:
    """The host's ``adjust`` argument, only when something was changed."""

    return {} if adjust is None else {"adjust": adjust}


def _default_video(
    root: Path, path: Path, digest: str, prompt: str, seed: int, **carried: Any
) -> tuple[Any, Any]:
    from src.app.site_phone_video import gateway_make_video

    return gateway_make_video(root, path, digest, prompt, seed, **carried)


class AppActionCompiler:
    """Phone action compiles on the running application, through the existing Preview, follow-up and video services.

    Slice 1: the ADetailer fixes and "more like this". Slice 2: another model and a prompt tweak (the Review img2img
    re-work), an aspect ratio (Review's canvas extension) and Make Video (the desktop's Make Video hand-off), and
    "more like this" of a whole multi-stage recipe (a reseeded Replay).
    """

    def __init__(
        self,
        host: Any,
        repository: Any,
        output_root: Path,
        *,
        video: GatewayVideo = _default_video,
        context: ControlContext | None = None,
        extensions: Mapping[str, ControlHandler] = registry.ACTIONS,
    ) -> None:
        self._extensions = extensions
        self._context = context or ControlContext(
            host=host, repository=repository, output_root=output_root
        )
        self._host = host
        self._repository = repository
        self._root = output_root
        self._video = video

    def extension_ready(self, action: str, request: ActionRequest) -> bool:
        """Whether the package that compiles this request can do so now (``True`` where none does)."""

        extension = self._extensions.get(action)
        return extension is None or extension.ready(self._context, request)

    def ready(self, action: str) -> bool:
        """Whether the backend list ``action`` is compiled from is loaded (RG-160); the other actions need none."""

        if action in _PASSES:
            return bool(self._host.gateway_detectors())
        if action == "another_model":
            return bool(self._host.gateway_models())
        return True

    def compile(
        self,
        action: str,
        path: Path,
        digest: str,
        seeds: tuple[int, ...],
        options: ActionInput | None = None,
    ) -> CompiledAction:
        options = options or ActionInput()
        if unsafe_file_tag(
            options.text
        ):  # tweak, motion and continuation words are prompt text too
            raise ActionRefused("setting_invalid")
        settings = dict(options.settings)
        # PHONE-CONTROL: a package compiles its new actions, and any of its others that carry more than before.
        extension = self._extensions.get(action)
        # CONT-EDIT: a clip action too, so an untouched Continue also answers with what fills the phone's sheet.
        always = EXTENSION_ACTIONS | CLIP_ACTIONS | STORYBOARD_ACTIONS
        if extension is not None and (action in always or settings or options.variants):
            return extension.compile_action(self._context, action, path, digest, seeds, options)
        if options.variants:
            raise ActionRefused("control_unavailable")
        if settings and action not in SETTINGS:
            raise ActionRefused("setting_unknown")
        if path.suffix.lower() not in _IMAGE_SUFFIXES:
            raise ActionRefused("not_an_image")
        if action in _PASSES:
            return self._fix(action, path, digest, settings, options.batch)
        if action == "more_like_this":
            return self._more(path, digest, seeds)
        if action == "another_model":
            return self._another_model(path, digest, options.choice, settings)
        if action == "aspect_ratio":
            return self._aspect_ratio(path, digest, options.choice, settings)
        if action == "prompt_tweak":
            return self._prompt_tweak(path, digest, options.text)
        if action == "make_video":
            return self._make_video(path, digest, seeds, options.text)
        raise ActionRefused("compile_failed")

    def choices(self, action: str, path: Path, digest: str) -> ActionChoices:
        """What the phone may pick for ``another_model`` (this PC's checkpoints) or ``aspect_ratio``."""

        if path.suffix.lower() not in _IMAGE_SUFFIXES:
            raise ActionRefused("not_an_image")
        if action == "another_model":
            return self._models(path)[0]
        if action == "aspect_ratio":
            from PIL import Image, ImageOps

            from src.pipeline.outpaint_canvas import has_aspect

            with Image.open(path) as image:
                size = ImageOps.exif_transpose(image).size
            return ActionChoices(
                action,
                tuple(
                    (key, label, has_aspect(size, (width, height)))
                    for key, label, width, height in ASPECT_RATIOS
                ),
            )
        raise ActionRefused("compile_failed")

    def _resolved(self, action: str, path: Path, job: NormalizedJobRecord) -> Mapping[str, Any]:
        """What the picture was made with. Only shown, so an unreadable picture just leaves it out."""

        try:
            recorded = recorded_values(action, self._host.gateway_recorded(path))
            return resolved_values(action, job, recorded)
        except Exception as error:  # noqa: BLE001 - extra information; the action does not need it
            log.debug("The picture's own settings could not be read (%s)", type(error).__name__)
            return {}

    def _adjusted(
        self,
        action: str,
        path: Path,
        build: Callable[[ReworkAdjustment | None], Any],
        requested: Mapping[str, Any],
    ) -> tuple[Any, _Tuned]:
        """The rework ``build`` compiles, with what the phone changed (PHONE-REWORK-KNOBS).

        It is compiled as today first: that job says what each setting is now. Only a value that differs is compiled
        again, as an override, and the result is checked to run with it. With nothing changed, today's job is what is
        queued.
        """

        draft = build(None)
        [job] = draft.records
        samplers: tuple[str, ...] = ()
        locked: Mapping[str, str] = {}
        if "sampler" in requested:
            samplers = tuple(self._host.gateway_samplers())
            if not samplers:
                raise ActionRefused("app_busy")  # the backend's lists are not loaded yet
        try:
            before = effective_values(action, job)
            listed = samplers
            if not listed and any(item.kind == "choice" for item in SETTINGS[action]):
                listed = tuple(self._host.gateway_samplers())
            locked = locked_settings(action, job)  # Z-Image Turbo: shown fixed, never changed
            adjustable = descriptors(action, samplers=listed, defaults=before, locked=locked)
        except Exception as error:  # noqa: BLE001 - the list of fields is extra; today's action does not need it
            if requested:
                raise
            log.debug("Rework settings could not be listed (%s)", type(error).__name__)
            return draft, _Tuned()
        resolved = self._resolved(action, path, job)
        values, clamped = clean(action, requested, samplers=samplers)
        values = changed_values(values, clamped, before)
        values = {key: value for key, value in values.items() if key not in locked}
        if not values:
            return draft, _Tuned(adjustable=adjustable, resolved=resolved)
        entries = change_entries(action, before, values, clamped)
        tuned = build(adjustment(action, values, [change_line(entry) for entry in entries]))
        [job] = tuned.records
        if not applied(action, values, job):
            log.error("A phone setting did not reach the compiled job")
            raise ActionRefused("compile_failed")
        return tuned, _Tuned(entries, values, adjustable, resolved)

    def _fix(
        self,
        action: str,
        path: Path,
        digest: str,
        requested: Mapping[str, Any],
        batch: tuple[str, int, int] | None = None,
    ) -> CompiledAction:
        face, hands = _PASSES[action]
        shared = (batch[0], batch[2]) if batch else None  # PB-3a: the N fixes are one Review batch
        draft, tuned = self._adjusted(
            action,
            path,
            lambda adjust: self._host.compile_gateway_fix(
                path,
                digest,
                face=face,
                hands=hands,
                **({"batch": shared} if shared else {}),
                **_adjusting(adjust),
            ),
            requested,
        )
        [job] = draft.records
        block = job.config.get("adetailer")
        settings = block if isinstance(block, Mapping) else {}
        detectors = [
            PureWindowsPath(str(settings.get(key) or "")).name
            for key, enabled in (("adetailer_model", face), ("adetailer_hands_model", hands))
            if enabled
        ]
        passes = {
            "fix_face": "ADetailer face pass",
            "fix_hands": "ADetailer hand pass",
            "fix_both": "ADetailer face pass, then the hand pass",
        }[action]
        lines = (
            f"{passes} on this exact image ({', '.join(name for name in detectors if name) or 'default detector'}).",
            "The original stays as it is; the result is a new image in Reprocess.",
            f"Checkpoint {model_name(job)}.",
        )
        identity = (
            action,
            str(job.base_model or ""),
            ",".join(job.stage_chain_labels),
            *detectors,
            digest,
        )
        ahead = (
            queued_jobs(self._repository) if batch else None
        )  # how many queued jobs a HIGH fix runs before
        return tuned.apply(
            CompiledAction(
                tuple(draft.records),
                lines,
                (),
                identity,
                reprocess=True,
                kind="rework",
                require_current=draft.require_current,
                # PB-3a: beside the summary, not in it, so a queue that moved never forces a second confirm.
                result=None if ahead is None else {"runs_before": ahead},
            )
        )

    def _more(self, path: Path, digest: str, seeds: tuple[int, ...]) -> CompiledAction:
        """New seeds for this image's recipe.

        A single-stage txt2img recipe goes through the History variation compiler, as in slice 1. Anything else whose
        whole recipe can be re-run (a multi-stage chain, an N5 batch member) is a Replay with a new seed per job
        (``reseed_refusals``): every frozen value is kept, the stages after txt2img included.
        """

        from src.app.site_media_files import open_scoped
        from src.app.site_phone_followup import verified_history_source, verified_recipe_source
        from src.image_backends.model_policy_warnings import shown_model_warnings
        from src.pipeline.history_variation_compiler import (
            HistoryVariationDraft,
            HistoryVariationRefused,
            compile_history_variation,
        )
        from src.pipeline.replay_njr_compiler import (
            ReplayIntent,
            compile_replay_intent,
            reseed_refusals,
        )

        if not seeds:
            raise ActionRefused("compile_failed")

        def source() -> tuple[NormalizedJobRecord, str, bool]:
            with open_scoped(self._root, path) as stream:
                raw = stream.read(_HASH_LIMIT + 1)
            if len(raw) > _HASH_LIMIT or hashlib.sha256(raw).hexdigest() != digest:
                raise ActionRefused("source_changed")
            try:
                return (*verified_history_source(self._repository, path, raw), True)
            except SiteOutputError:
                return (*verified_recipe_source(self._repository, path, raw), False)

        record, snapshot, variable = source()
        artifact = f"sha256:{digest}"
        try:
            if variable:
                draft = HistoryVariationDraft.from_source(record, parent_artifact_id=artifact)
                jobs = tuple(
                    compile_history_variation(draft.with_edits(seed=seed)) for seed in seeds
                )
            elif reseed_refusals(record):
                raise ActionRefused("recipe_not_variable")
            else:
                jobs = tuple(
                    compile_replay_intent(
                        ReplayIntent(record, parent_artifact_id=artifact, seed=seed)
                    )
                    for seed in seeds
                )
        except (HistoryVariationRefused, ValueError, RuntimeError) as error:
            raise ActionRefused("recipe_not_variable") from error

        if missing_upscaler(self._context, jobs):
            raise ActionRefused("choice_unavailable")  # this receipt has no field for words

        def require_current() -> None:
            if source()[1] != snapshot:
                raise ActionRefused("source_changed")

        count = len(jobs)
        plural = "s" if count != 1 else ""
        chain = " → ".join(record.stage_chain_labels)
        how = (
            ("Same prompt, checkpoint and settings as this image.",)
            if variable
            else (
                f"Re-runs this image's whole recipe ({chain}) with only the seed changed.",
                "Same prompt, checkpoint and settings in every stage.",
            )
        )
        return CompiledAction(
            jobs,
            (
                f"{count} new image{plural}, each with a new seed.",
                *how,
                f"Checkpoint {model_name(record)}.",
            ),
            tuple(shown_model_warnings(record)),
            (
                "more_like_this",
                record.job_id,
                snapshot,
                str(count),
                "variation" if variable else "recipe",
            ),
            reprocess=False,
            kind="followup",
            require_current=require_current,
        )

    # -- slice 2 -------------------------------------------------------------------------------------------------------

    def _rework(
        self,
        action: str,
        draft: Any,
        lines: tuple[str, ...],
        identity: tuple[str, ...],
        choices: ActionChoices | None = None,
    ) -> CompiledAction:
        from src.image_backends.model_policy_warnings import shown_model_warnings

        [job] = draft.records  # one job per re-work
        return CompiledAction(
            tuple(draft.records),
            (
                *lines,
                *(note[:200] for note in rework_notice_lines(job.extra_metadata)),
                "The original stays as it is; the result is a new image in Reprocess.",
                f"Checkpoint {model_name(job)}.",
            ),
            tuple(shown_model_warnings(job)),
            (action, str(job.base_model or ""), ",".join(job.stage_chain_labels), *identity),
            reprocess=True,
            kind="rework",
            require_current=draft.require_current,
            choices=choices,
        )

    @staticmethod
    def _denoise(job: NormalizedJobRecord) -> str:
        block = job.config.get("img2img")
        value = block.get("denoising_strength") if isinstance(block, Mapping) else None
        return f" at denoise {value:g}" if isinstance(value, int | float) else ""

    def _models(self, path: Path) -> tuple[ActionChoices, dict[str, str], str]:
        """This PC's checkpoints as choices, by choice id, and the image's own checkpoint."""

        models = self._host.gateway_models()
        if not models:
            raise ActionRefused("model_unavailable")
        current = str(self._host.image_baseline(path).get("model") or "")
        ordered = sorted(models, key=str.casefold)
        shown = in_picker_order(ordered[:MAX_CHOICES], key=lambda name: PureWindowsPath(name).name)
        listed = ActionChoices(
            "another_model",
            tuple(
                (
                    model_choice_id(name),
                    PureWindowsPath(name).name or name,
                    _same_model(current, name),
                )
                for name in shown
            ),
        )
        return listed, {model_choice_id(name): name for name in ordered}, current

    def _another_model(
        self, path: Path, digest: str, choice: str, settings: Mapping[str, Any]
    ) -> CompiledAction:
        listed, by_id, current = self._models(path)
        name = by_id.get(choice)
        if name is None:
            raise ActionRefused("choice_unavailable")
        if _same_model(current, name):
            raise ActionRefused("no_change")
        draft, tuned = self._adjusted(
            "another_model",
            path,
            lambda adjust: self._host.compile_gateway_img2img(
                path, digest, model=name, **_adjusting(adjust)
            ),
            settings,
        )
        [job] = draft.records
        return tuned.apply(
            self._rework(
                "another_model",
                draft,
                (f"img2img of this exact image through {model_name(job)}{self._denoise(job)}.",),
                (choice, digest),
                listed,
            )
        )

    def _aspect_ratio(
        self, path: Path, digest: str, choice: str, settings: Mapping[str, Any]
    ) -> CompiledAction:
        listed = self.choices("aspect_ratio", path, digest)
        ratio = next((entry for entry in ASPECT_RATIOS if entry[0] == choice), None)
        if ratio is None:
            raise ActionRefused("choice_unavailable")
        key, label, width, height = ratio
        draft, tuned = self._adjusted(
            "aspect_ratio",
            path,
            lambda adjust: self._host.compile_gateway_outpaint(
                path, digest, ratio=(width, height), **_adjusting(adjust)
            ),
            settings,
        )
        [job] = draft.records
        block = job.config.get("img2img")
        stage = block if isinstance(block, Mapping) else {}
        size = (
            f" ({stage['width']} × {stage['height']})"
            if isinstance(stage.get("width"), int) and isinstance(stage.get("height"), int)
            else ""
        )
        return tuned.apply(
            self._rework(
                "aspect_ratio",
                draft,
                (
                    f"Extends the canvas to {label}{size}: every original pixel is kept and only the new space is "
                    "generated.",
                    "The new space follows the image's own prompt.",
                ),
                (key, size, digest),
                listed,
            )
        )

    def _prompt_tweak(self, path: Path, digest: str, text: str) -> CompiledAction:
        words = " ".join(text.split())
        if not words:
            raise ActionRefused("prompt_required")
        draft = self._host.compile_gateway_img2img(path, digest, prompt_add=words)
        [job] = draft.records
        return self._rework(
            "prompt_tweak",
            draft,
            (
                f"Adds to the prompt: “{words}”.",
                f"img2img of this exact image{self._denoise(job)}, same checkpoint.",
            ),
            (words, digest),
        )

    def _make_video(
        self, path: Path, digest: str, seeds: tuple[int, ...], text: str
    ) -> CompiledAction:
        if len(seeds) != 1:
            raise ActionRefused("compile_failed")
        words = " ".join(text.split())
        prompt = words or " ".join(str(self._host.image_baseline(path).get("prompt") or "").split())
        if not prompt:
            raise ActionRefused("prompt_required")
        from src.video.workflow_frame_count import frame_count_policy

        spec, draft = self._video(self._root, path, digest, prompt, seeds[0])

        frames = frame_count_policy(spec) or {}
        count, fps = frames.get("default"), frames.get("fps")
        length = (
            f", about {count / fps:.1f} s at {fps:g} fps"
            if isinstance(count, int) and isinstance(fps, int | float) and fps
            else ""
        )
        return CompiledAction(
            tuple(draft.records),
            (
                f"{spec.display_name}: a {count}-frame clip from this image{length}.",
                f"Motion prompt: “{words}”." if words else "Motion prompt: the image's own prompt.",
                "Negative prompt: the workflow's default.",
                "The clip comes back to the inbox when it is published.",
            ),
            (),
            ("make_video", *spec.registry_key, str(count), prompt, digest),
            reprocess=False,
            kind="video",
            require_current=draft.require_current,
        )
