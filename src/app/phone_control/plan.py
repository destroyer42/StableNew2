"""What a phone request compiles to, and the handler a package writes for its controls (design 5.3 to 5.5).

``GatewayActions`` (``src/app/review_gateway_actions.py``) owns the steps (prepare, confirm, queue), the fingerprint
and the admission. A handler only says what a request would do, as a ``CompiledAction``: the jobs, compiled with the
existing compilers, or, for a change that queues nothing, an ``apply`` that makes it. Handlers never admit.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.app.review_gateway_protocol import (
    DETAILS,
    EXTENSION_ACTIONS,
    ActionChoices,
    ActionInput,
    ActionRequest,
    ControlRequest,
)
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.policy_warnings import PolicyWarning
from src.pipeline.setting_source_lines import SourceLines


@dataclass(frozen=True)
class CompiledAction:
    """What a request would queue or change, plus what the phone is shown about it."""

    records: tuple[NormalizedJobRecord, ...]
    lines: tuple[str, ...]
    warnings: tuple[PolicyWarning, ...]
    #: Everything that decides what runs, beside what is shown; the revision fingerprints it.
    identity: tuple[str, ...]
    reprocess: bool
    #: One of the phone queue's kinds (``site_phone_queue._KINDS``) when jobs are admitted.
    kind: str
    require_current: Callable[[], None] = lambda: None
    #: Slice 2: for a ``CHOICE_ACTIONS`` action, the options with the one compiled selected, so the phone can change it.
    choices: ActionChoices | None = None
    #: RG-160: made while the PC was away, so admitted without a summary first.
    deferred: bool = False
    #: V1-6: a Storyboard take, built only when admitted (``records`` is then empty): it is given the admission
    #: of its records and returns the admitted job ids.
    build: Callable[[Callable[[list[Any]], Sequence[str]]], list[str]] | None = None
    #: PHONE-AGAIN-TAKES-2: the one clip it makes replaces the clip acted on, so the phone shows the two side by side
    #: and the owner chooses (the same pairing a picture's re-work gets).
    pairs_original: bool = False
    #: The settings the phone changed (``{key, label, from, to, note}``), their values, and the settings it may
    #: change with their current values (``None`` when there are none).
    changes: tuple[Mapping[str, str], ...] = ()
    settings: Mapping[str, Any] = field(default_factory=dict)
    adjustable: Mapping[str, Any] | None = None
    #: What the source picture was made with, setting by setting (``settings_resolved``).
    resolved: Mapping[str, Any] = field(default_factory=dict)
    #: UXM-05: what will run and what decided each setting, in words (``None``: not asked for, or not known here).
    sources: SourceLines | None = None
    #: PHONE-CONTROL. The summary's title (a control names its own).
    title: str = ""
    #: ``next`` runs after the current job; empty leaves the action's usual place (the end of the queue).
    queue_position: str = ""
    #: The set version the values were checked against.
    settings_version: int = 0
    #: A change that queues no job. Called once with the receipt id; it MUST be idempotent by that id, because a
    #: restart before the answer calls it again. Returns what the phone is told (``receipt.result.<control>``).
    apply: Callable[[str], Mapping[str, Any]] | None = None
    #: An answer that is the point of a prepare (``receipt.result.<control>``).
    result: Mapping[str, Any] | None = None
    #: The ``phone_control`` provenance block; ``GatewayActions`` writes it, admission records it on each job.
    provenance: Mapping[str, Any] | None = None
    #: P6: the existing admission these jobs belong to (Learning's ``submit_experiment_jobs``). Admission still
    #: derives the phone's job identities and checks for a receipt first, then calls this with the phone-owned
    #: records instead of ``JobService.submit_njrs``; it returns the admitted ids. ``None``: ``submit_njrs``.
    submit: Callable[[Sequence[NormalizedJobRecord]], Sequence[str]] | None = None
    #: LOOP-3: called with the receipt id and the admitted job ids once the jobs are admitted, to record what they
    #: were queued for. It MUST be idempotent by that id; a failure is logged and the jobs stay admitted.
    after_admit: Callable[[str, Sequence[str]], None] | None = None
    #: PHONE-MOTION PM-3: members added to the ``phone_control`` block beside the usual ones (a followed clip's
    #: ``source_clip``). Plain, bounded values only; they are provenance and never an input to a job.
    provenance_extra: Mapping[str, Any] = field(default_factory=dict)


#: Compiler and admission refusals that keep their own name on the phone; anything else is ``compile_failed``.
DETAIL_ALIASES = {
    "followup_provenance_unverified": "provenance_unverified",
    "media_changed": "source_changed",
    "preview_changed": "source_changed",
    "preview_unavailable": "app_busy",
}


def closed_detail(error: BaseException | str) -> str:
    """The closed ``receipt.detail`` code for an error or a code: never compiler text, which can name paths."""

    code = DETAIL_ALIASES.get(str(error), str(error))
    return code if code in DETAILS else "compile_failed"


class ActionRefused(Exception):
    """A request this PC cannot prepare or admit now; ``detail`` is one of the schema's closed codes.

    ``settings`` is the current descriptor set (``descriptors.setting_set``), for a phone whose own is stale.
    ``result`` is what a prepare's refusal tells the phone beside its code (``receipt.result.<control>``).
    """

    def __init__(
        self,
        detail: str,
        *,
        settings: Mapping[str, Any] | None = None,
        result: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail if detail in DETAILS else "compile_failed"
        self.settings = settings
        self.result = result


class StillWorking(Exception):
    """The answer is not ready (an AI worker is running): the record is left unanswered and asked again."""


@dataclass(frozen=True)
class Section:
    """One catalog section (design 5.1). ``body`` is checked by the gateway against ``section_body_<name>``."""

    name: str
    body: Mapping[str, Any]
    truncated: bool = False


@dataclass(frozen=True)
class SectionSource:
    """Builds sections for the sync worker, at most every ``build_every`` seconds, or at once when ``due()`` says
    what it shows has changed (a control just wrote it)."""

    build: Callable[[], Iterable[Section]]
    build_every: float = 15.0
    due: Callable[[], bool] | None = None
    #: A gateway feature this source's sections need: nothing is built for a gateway that does not list it.
    feature: str = ""
    #: The reverse: nothing is built for a gateway that lists it (another source publishes the section there).
    without: str = ""


@dataclass(frozen=True)
class ControlContext:
    """What a handler may read. Every member is optional so a handler can be built and tested on its own."""

    app: Any = None
    host: Any = None  # PhonePreviewHost
    repository: Any = None
    output_root: Path | None = None
    records_path: Path | None = None
    ledger: Any = None
    #: PHONE-MOTION: the application's one Video Workflow controller, resolved when the stack is built (its lazy
    #: creation is not thread-safe). Its Motion Library store is the desktop's, so neither loses the other's change.
    video: Any = None
    #: The Review tab's batch reader for a job id, for a row a handler writes as the desktop does.
    batch_of_job: Callable[[str], Mapping[str, Any] | None] | None = None
    #: UXM-05: this compile is a check the phone shows, so say what decided each setting. Never on a compile that queues.
    explain: bool = False


class ControlHandler:
    """One package's controls, settings sets and extra actions. A package replaces what it brings; the rest refuses."""

    #: UXM-05: ``compile`` fills ``CompiledAction.sources`` when ``context.explain`` is set.
    explains: bool = False

    def ready(
        self, context: ControlContext, request: ControlRequest | ActionRequest | None
    ) -> bool:
        """Whether a request made while the PC was away can be compiled now. ``False`` only for what passes by
        itself."""

        return True

    def done_before(self, context: ControlContext, receipt_id: str) -> Mapping[str, Any] | None:
        """What a control that queues no job already did under ``receipt_id``, else ``None``. Asked before a confirm
        or queue step is compiled again, so a replayed receipt is answered and not refused as out of date."""

        return None

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        """What ``request`` would do now. ``item`` is ``(file, SHA-256)`` of an item target, already re-hashed.

        ``request`` is untrusted: check every member. Raise ``ActionRefused`` or ``StillWorking``.
        """

        raise ActionRefused("control_unavailable")

    def setting_sets(self, context: ControlContext) -> list[dict[str, Any]]:
        """This package's sets of the ``settings`` catalog section (``descriptors.setting_set``)."""

        return []

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        """The catalog sections this package publishes (``packs``, ``engines``, ``recipes`` and so on)."""

        return ()

    def compile_action(
        self,
        context: ControlContext,
        action: str,
        path: Path,
        digest: str,
        seeds: tuple[int, ...],
        options: ActionInput,
    ) -> CompiledAction:
        """An item action this package compiles: a new one, or an existing one carrying settings or variants."""

        if action in EXTENSION_ACTIONS or options.variants:
            raise ActionRefused("control_unavailable")
        raise ActionRefused("setting_unknown")


__all__ = [
    "ActionRefused",
    "CompiledAction",
    "ControlContext",
    "ControlHandler",
    "Section",
    "SectionSource",
    "StillWorking",
    "closed_detail",
]
