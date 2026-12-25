"""LORA-LABEL-IN-APP: the ``lora_labels`` section and control: what each LoRA is labelled for, and changing it.

The PC does all of it: the phone presses "Look up new LoRAs", stops it, or names a model from the list for one LoRA. It
sends a LoRA's key from the section, never a file or a folder.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Final

from src.app.phone_control import picture_loras
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.sections_recipes import MAX_SECTION_BYTES
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.generation_profiles.lora_lookup import DESK, DISCLOSURE, LookupState, LoraLabelDesk
from src.image_backends.lora_labels import (
    FAMILIES,
    LabelError,
    family_by_id,
    label_of,
    suggest_family,
)
from src.utils import review_gateway_flags as gateway_flags
from src.utils.picker_order import in_picker_order

CONTROL: Final = "lora_labels"
SECTION: Final = "lora_labels"
FEATURE: Final = gateway_flags.LORA_LABELS
ACTS: Final = ("look_up", "stop", "set")


def key_of(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def _shown(context: ControlContext, resources: Iterable[Any]) -> list[Any]:
    from src.gui_v2.lora_browser import visible_resource

    state = getattr(context.app, "app_state", None)
    mode = str(getattr(state, "content_visibility_mode", None) or "nsfw")
    return [item for item in resources if item.record is not None and visible_resource(item, mode)]


def labels_body(
    resources: Iterable[Any], state: LookupState, *, limit: int = MAX_SECTION_BYTES
) -> tuple[dict[str, Any], bool]:
    """``({families, loras, run, ...}, truncated)``; the LoRAs without a label come first."""

    rows = []
    for item in in_picker_order(resources, key=lambda found: found.name):
        label = label_of(item.record, item.path)
        hint = suggest_family(item.path, item.record) if label.missing else None
        rows.append(
            {
                "id": key_of(item.name),
                "name": item.name[:120],
                "family": label.family.id if label.family else "",
                "label": label.words[:160],
                "missing": label.missing,
                "suggestion": hint.family.id if hint else "",
                "why": hint.why if hint else "",
            }
        )
    rows.sort(key=lambda row: not row["missing"])
    body = {
        "families": [{"id": family.id, "name": family.name} for family in FAMILIES],
        "loras": rows,
        "not_listed": 0,
        "about": DISCLOSURE,
        "running": state.running,
        # While files are read the PC's own line names one, which this phone may not be shown.
        "text": "Reading the LoRA files."
        if state.running and not state.total
        else state.text[:400],
        "done": state.done,
        "total": state.total,
    }
    listed = len(rows)
    while rows and len(encode_json(body)) > limit:
        del rows[-max(1, len(rows) // 20) :]
        body["not_listed"] = listed - len(rows)
    return body, len(rows) < listed


class LoraLabelsHandler(ControlHandler):
    """``act`` is look_up, stop or set; ``lora`` and ``family`` are ids from the section, empty otherwise."""

    def __init__(self, desk: LoraLabelDesk = DESK) -> None:
        self._desk = desk

    def _mark(self) -> tuple[int, bool, int]:
        state = self._desk.state
        return self._desk.changes, state.running, state.done

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        seen: list[Any] = [None]

        def build() -> tuple[Section, ...]:
            seen[0] = self._mark()
            found = picture_loras.inventory() if context.host is not None else None
            if found is None:
                return ()
            shown = _shown(context, found.resources.values())
            return (Section(SECTION, *labels_body(shown, self._desk.state)),)

        return (
            SectionSource(
                build,
                picture_loras.BUILD_SECONDS,
                due=lambda: self._mark() != seen[0],
                feature=FEATURE,
            ),
        )

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if request.settings or request.recipe is not None:
            raise ActionRefused("setting_unknown")
        act, lora, chosen = (
            str(request.params.get(name) or "") for name in ("act", "lora", "family")
        )
        if act not in ACTS:
            raise ActionRefused("setting_invalid")
        if act == "set":
            lines, apply = self._set(context, lora, chosen)
        elif act == "stop":
            lines, apply = ("Stop looking up LoRAs",), self._stop
        else:
            lines, apply = ("Look up new LoRAs", DISCLOSURE), self._look_up
        return CompiledAction(
            (),
            lines,
            (),
            (CONTROL, act, lora, chosen),
            reprocess=False,
            kind="followup",
            title="LoRA labels",
            apply=apply,
        )

    def _look_up(self, _receipt: str) -> Mapping[str, Any]:
        self._desk.start()  # a second press while it runs changes nothing
        return {"text": self._desk.state.text[:400]}

    def _stop(self, _receipt: str) -> Mapping[str, Any]:
        self._desk.stop()
        return {"text": "Stopping."}

    def _set(
        self, context: ControlContext, lora: str, chosen: str
    ) -> tuple[tuple[str, ...], Callable[[str], Mapping[str, Any]]]:
        family = family_by_id(chosen)
        found = picture_loras.inventory()
        if family is None or found is None:
            raise ActionRefused("choice_unavailable")
        resource = next(
            (one for one in _shown(context, found.resources.values()) if key_of(one.name) == lora),
            None,
        )
        if resource is None:
            raise ActionRefused("choice_unavailable")

        def apply(_receipt: str) -> Mapping[str, Any]:
            hint = suggest_family(resource.path, resource.record)
            missing = label_of(resource.record, resource.path).missing
            try:
                text = self._desk.set_family(
                    resource.path,
                    family,
                    suggested=missing and hint is not None and hint.family is family,
                    record=resource.record,
                )
            except LabelError as error:
                raise ActionRefused("compile_failed", result={"text": str(error)}) from error
            return {"text": text}

        return (f"{resource.name[:120]}: {family.name}",), apply


HANDLER = LoraLabelsHandler()

__all__ = ["CONTROL", "FEATURE", "HANDLER", "SECTION", "LoraLabelsHandler", "key_of", "labels_body"]
