"""FARM-PHONE-WORKER-CHOICE: the phone says which computer makes a pack run, as the PC's Preview panel can.

It wraps the pack run's own handler and adds one optional member, ``worker``. Without it, or with ``pc``, the run is
exactly the one it was. ``mac`` is checked and queued by the PC's own Mac picture route, at the prepare, at the confirm
and again just before the job is admitted. A job the Mac cannot take is refused with that route's words; it is never
queued for this PC instead.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.app.phone_control import run_pack
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.review_gateway_protocol import ActionInput, ActionRequest, ControlRequest, scrub_text
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.queue.serial_attempt import CONSENT_KEY, AttemptConflict
from src.services.mac_image_consent import WARNING, MacImagePreview
from src.services.worker_choice import farm_on, preview_for_mac, queue_for_mac
from src.utils.review_gateway_flags import WORKER_CHOICE

_WHY_MAX = 300
RUNS_ON_MAC = "It runs on the Mac, not on this PC."


def _checked(context: ControlContext, records: Sequence[NormalizedJobRecord]) -> MacImagePreview:
    """The route's own check. Its refusal keeps its words."""
    try:
        return preview_for_mac(context.app, records)
    except (AttemptConflict, ValueError) as error:
        why = scrub_text(error, _WHY_MAX)
        raise ActionRefused("setting_invalid", result={"why": why}) from error


def _for_the_mac(context: ControlContext, compiled: CompiledAction) -> CompiledAction:
    preview = _checked(context, compiled.records)
    before = compiled.require_current

    def require_current() -> None:
        before()
        _checked(context, compiled.records)

    return replace(
        compiled,
        lines=(RUNS_ON_MAC, *compiled.lines),  # first: a long summary is cut at the end
        warnings=(*compiled.warnings, WARNING),
        # Another approval is another summary, so the phone is asked again.
        identity=(
            *compiled.identity,
            "worker:mac",
            str(preview.record.extra_metadata[CONSENT_KEY]["approval_sha256"]),
        ),
        queue_position="",
        require_current=require_current,
        submit=lambda records: queue_for_mac(context.app, records),
        result={**(compiled.result or {}), "worker": {"chosen": "mac", "mac": True, "why": ""}},
    )


class WorkerChoiceHandler(ControlHandler):
    """The wrapped handler does everything except the choice."""

    def __init__(self, inner: ControlHandler) -> None:
        self.inner = inner

    def ready(
        self, context: ControlContext, request: ControlRequest | ActionRequest | None
    ) -> bool:
        return self.inner.ready(context, request)

    def done_before(self, context: ControlContext, receipt_id: str) -> Mapping[str, Any] | None:
        return self.inner.done_before(context, receipt_id)

    def setting_sets(self, context: ControlContext) -> list[dict[str, Any]]:
        return self.inner.setting_sets(context)

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        own = SectionSource(
            lambda: (Section(WORKER_CHOICE, {"offered": farm_on(context.app)}),),
            feature=WORKER_CHOICE,
        )
        return (*self.inner.section_sources(context), own)

    def compile_action(
        self,
        context: ControlContext,
        action: str,
        path: Path,
        digest: str,
        seeds: tuple[int, ...],
        options: ActionInput,
    ) -> CompiledAction:
        return self.inner.compile_action(context, action, path, digest, seeds, options)

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        params = dict(request.params)
        worker = params.pop("worker", None)
        if worker not in (None, "pc", "mac"):
            raise ActionRefused("setting_invalid")
        compiled = self.inner.compile(context, replace(request, params=params), item, seeds)
        if worker == "mac":
            return _for_the_mac(context, compiled)
        if worker is None or not farm_on(context.app):
            return compiled  # nothing about a choice is said
        why = ""
        try:
            _checked(context, compiled.records)
        except ActionRefused as refusal:
            why = str((refusal.result or {}).get("why") or "")
        said = {"chosen": "pc", "mac": not why, "why": why}
        return replace(compiled, result={**(compiled.result or {}), "worker": said})


HANDLER = WorkerChoiceHandler(run_pack.HANDLER)

__all__ = ["HANDLER", "RUNS_ON_MAC", "WorkerChoiceHandler"]
