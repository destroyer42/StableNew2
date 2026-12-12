"""PHONE-PACK-VARIATIONS: the ``slot_proposal`` ask about one row of a pack (``assist``; design 8).

One ask serves both desktop AI helps. A row whose words already mark a slot of the pack gets **more values** for those
slots (``SLOT_VARIETY``); any other row gets **a new slot**, with the marker's place in its words (``SLOT_PROPOSAL``).
The request builders and judges are the desktop's (``gui_v2.ai_slot_proposal`` and ``ai_slot_variety``). A suggestion
is offered only when the judge passes it and is never repaired. Nothing is written or applied: the phone shows what
passed and the owner ticks it into the run (``pack_variations``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.ai_assist.contracts import (
    DEFAULT_VARIETY_PER_SLOT,
    MAX_VARIETY_EXISTING_VALUES,
    MAX_VARIETY_REQUESTED_TOTAL,
    MAX_VARIETY_SLOTS,
    AssistRequest,
    AssistSuggestion,
)
from src.app.phone_control.pack_variations import markers
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections_packs import LIMITS, find_pack, row_words, shown_slots
from src.app.phone_control.validate import SettingError, plain_words
from src.app.review_gateway_protocol import ControlRequest
from src.gui_v2.ai_slot_proposal import (
    ProposalContext,
    build_context,
    build_proposal_request,
    judge_proposals,
    place_marker,
)
from src.gui_v2.ai_slot_variety import (
    SlotState,
    build_variety_request,
    judge_variety,
    matrix_state,
)
from src.utils.prompt_pack_utils import normalize_matrix_slot_name

#: The ask's ``for``: a pack row's words, not a settings form.
TARGET = "pack_row"
CONTENT_CLASS = "sensitive"
NEW_SLOT_GOAL = "Add one new thing that can change from picture to picture."
MORE_VALUES_GOAL = "More values that fit this picture."
MAX_WHY = 300


@dataclass(frozen=True)
class _Slot:
    name: str
    values: tuple[Any, ...]


@dataclass(frozen=True)
class PackAsk:
    """What one ask was built from: the answer is judged against it."""

    request: AssistRequest
    slots: tuple[SlotState, ...]
    matrix: Any
    context: ProposalContext | None = None  # a new slot; ``None`` asks for more values


def question(
    context: ControlContext, request: ControlRequest, said: str, request_id: str
) -> PackAsk:
    """The AI request for row ``params.row`` of the target pack, checked as ``run_pack`` checks a pack. The words are
    the run's (``settings.positive``) when the owner has changed them."""

    target = dict(request.target)
    pack = find_pack(context, str(target.get("pack") or ""))
    if pack is None:
        raise ActionRefused("choice_unavailable")
    if pack.digest != target.get("digest"):
        raise ActionRefused("source_changed")
    number = request.params.get("row")
    if type(number) is not int or not 1 <= number <= len(pack.rows):
        raise ActionRefused("choice_unavailable")
    positive, negative = row_words(pack.rows[number - 1])
    edited = dict(request.settings).get("positive")
    if edited is not None:
        try:
            positive, _cut = plain_words(edited, LIMITS["positive"])
        except SettingError as error:
            raise ActionRefused(error.code) from error
    if not positive:
        raise ActionRefused("prompt_required")
    offered = shown_slots(pack)
    if offered is None:
        raise ActionRefused("operation_unsupported")
    slots = tuple(_Slot(name, values) for name, values in pack.slots)
    used = set(markers(positive, negative))
    editable = [
        slot.name
        for slot, shown in zip(slots, offered, strict=True)
        if not shown.get("fixed") and normalize_matrix_slot_name(slot.name) in used
    ]
    try:
        if editable:
            return _more_values(request_id, said, slots, editable, pack.matrix)
        return _new_slot(request_id, said, positive, slots, pack.matrix)
    except ValueError as error:  # the words or the slots are past what the AI takes
        raise ActionRefused("size_unsupported") from error


def _more_values(
    request_id: str, said: str, slots: tuple[_Slot, ...], editable: list[str], matrix: Any
) -> PackAsk:
    states = matrix_state(slots)
    able = {state.name for state in states if state.editable}
    chosen: list[str] = []
    held = 0
    for state in states:  # as many of the row's slots as one request takes, in the pack's order
        if state.name not in editable or state.name not in able:
            continue
        if (
            len(chosen) == MAX_VARIETY_SLOTS
            or held + len(state.values) > MAX_VARIETY_EXISTING_VALUES
        ):
            break
        chosen.append(state.name)
        held += len(state.values)
    if not chosen:
        raise ActionRefused("operation_unsupported")
    per_slot = max(1, min(DEFAULT_VARIETY_PER_SLOT, MAX_VARIETY_REQUESTED_TOTAL // len(chosen)))
    asked = build_variety_request(
        request_id,
        said or MORE_VALUES_GOAL,
        states,
        content_class=CONTENT_CLASS,
        selected=chosen,
        per_slot=per_slot,
    )
    return PackAsk(asked, states, matrix)


def _new_slot(
    request_id: str, said: str, positive: str, slots: tuple[_Slot, ...], matrix: Any
) -> PackAsk:
    states = matrix_state(slots)
    asked, points = build_proposal_request(
        request_id, said or NEW_SLOT_GOAL, positive, states, content_class=CONTENT_CLASS
    )
    found = build_context(0, 0, 0, positive, slots, points, "")
    return PackAsk(asked, states, matrix, found)


def variations(ask: PackAsk, suggestion: AssistSuggestion) -> list[dict[str, Any]]:
    """The suggestions that passed the judge. A new slot: ``{name, values, positive, why}``, ``positive`` being the
    row's words with its marker placed. More values: ``{name, values}`` for each slot that gained any."""

    if ask.context is None:
        found: dict[str, list[str]] = {}
        for row in judge_variety(suggestion, ask.slots, is_visible=_visible):
            if row.offered:
                found.setdefault(row.slot, []).append(row.value)
        return [{"name": name, "values": values} for name, values in found.items()]
    offered: list[dict[str, Any]] = []
    matrix: Mapping[str, Any] = ask.matrix if isinstance(ask.matrix, Mapping) else {}
    for proposal in judge_proposals(
        suggestion, ask.request, ask.context, matrix_mapping=matrix, is_visible=_visible
    ):
        if not proposal.offered:
            continue
        words = place_marker(
            ask.context.sentence, ask.context.offsets[proposal.point], proposal.slot_name
        )
        # The marker must be one the compiler reads, and the words still fit a row edit.
        if len(words) > LIMITS["positive"] or normalize_matrix_slot_name(
            proposal.slot_name
        ) not in markers(words):
            continue
        offered.append(
            {
                "name": proposal.slot_name,
                "values": list(proposal.values),
                "positive": words,
                "why": " ".join(proposal.rationale.split())[:MAX_WHY],
            }
        )
    return offered


def _visible(_text: str) -> bool:
    """The phone offers only packs the PC shows, and hides no word of its AI's other answers."""

    return True


__all__ = ["TARGET", "PackAsk", "question", "variations"]
