"""LEARNED-3: "Test it" from the PC's Suggestions pane, by the phone's own test flow.

The pane picks one of the PC's proven start pictures (``learning_start``; "Pick another" is the next one), and this
module does what the phone's ``learning_experiment`` control does for a card: ``test_source`` proves the picture,
``picture_recipe`` reads its recipe, ``prepare_picture_test`` freezes the draft in the Experiment Library without
queueing, and ``admit_test`` queues it through Learning's admission once the owner has confirmed the summary. The card
then records the queued test (``record_test``), so it leaves the Suggestions while the test is open.

``prepare`` and ``admit`` block and belong on a worker. The Learning lists must have been read on the GUI thread first
(``LearningLoop.capture``).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.app.phone_control import learning_start
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections_learned import TEST_VARIABLES, words
from src.learning import phone_experiment as phone
from src.learning.learning_digest import MAX_TEST_IMAGES, Proposal
from src.learning.proposal_decisions import DecisionRefused
from src.utils.checkpoint_identity import same_checkpoint

log = logging.getLogger(__name__)

#: Pictures made for each value; three values make six, inside the card's bound of ``MAX_TEST_IMAGES``.
IMAGES_PER_VALUE = 2
#: A model-level card does not name a setting; the first sweep is CFG, as the phone's builder offers it first.
DEFAULT_VARIABLE = "cfg_scale"


class PcTestRefused(DecisionRefused):
    """Nothing was prepared or queued; the message says why, in words for the owner."""


@dataclass(frozen=True)
class PcTest:
    """A prepared (frozen, not queued) test and the summary the owner confirms."""

    proposal: Proposal
    prepared: Any
    lines: tuple[str, ...]
    experiment_id: str


def _numbers(values: Sequence[Any]) -> list[float] | None:
    found = []
    for value in values:
        try:
            found.append(float(str(value).strip().split()[-1]))
        except (ValueError, IndexError):
            return None
    return found


def _sweep(variable: str, recipe: phone.PictureRecipe, targets: Sequence[str]) -> list[Any]:
    """The values to test: the options the card says differ when they make an even sweep (or are sampler names),
    else a first sweep around the picture's own value."""

    section = recipe.baseline["txt2img"]
    if variable == "sampler":
        names = [str(name) for name in targets]
        if len(names) >= phone.MIN_VALUES:
            return names[: phone.MAX_VALUES]
        raise PcTestRefused(
            "This card does not say which samplers to compare. Pick the samplers in the Learning tab's Design step."
        )
    numbers = _numbers(targets) if targets else None
    if numbers and len(numbers) >= phone.MIN_VALUES:
        return numbers
    if variable == "steps":
        steps = int(section["steps"])
        return [steps, steps + 5, steps + 10] if steps <= 5 else [steps - 5, steps, steps + 5]
    cfg = float(section["cfg_scale"])
    return [max(cfg - 1.0, 1.0), cfg, cfg + 1.0] if cfg > 1.0 else [cfg, cfg + 1.0, cfg + 2.0]


class PcTester:
    """One PC's Test it. ``finder`` is the app's ``learning_start.StartFinder``."""

    def __init__(self, context: ControlContext, finder: learning_start.StartFinder) -> None:
        self._context = context
        self.finder = finder

    def prepare(
        self,
        proposal: Proposal,
        index: int,
        resources: Mapping[str, Sequence[Any]] | None,
    ) -> PcTest:
        """Freeze the test the card suggests on start picture number ``index`` (wrapping). Queues nothing."""

        from src.app.phone_control.learning import _tab
        from src.app.phone_control.learning_source import test_source

        found = self.finder.starts_of(proposal)
        if not found:
            raise PcTestRefused(learning_start.NONE_FOUND.format(model=words(proposal.model, 120)))
        if resources is None:
            raise PcTestRefused("The Learning lists were not read; press Refresh and try again.")
        start = found[index % len(found)]
        card = proposal.proposal_id
        try:
            tab = _tab(self._context)
            if start.path is None:
                raise PcTestRefused("That picture's file is not known on this PC.")
            source = test_source(self._context, start.path, start.file_digest)
            recipe = phone.picture_recipe(source.record, seed=source.seed, run=source.run)
            if not same_checkpoint(recipe.model, proposal.model):
                learning_start.log_refused(learning_start.OTHER_MODEL, start.path, card=card)
                raise PcTestRefused(f"That picture was not made with {words(proposal.model, 120)}.")
            variable = TEST_VARIABLES.get(proposal.factor, DEFAULT_VARIABLE)
            values = _sweep(variable, recipe, proposal.targets)
            if len(values) * IMAGES_PER_VALUE > MAX_TEST_IMAGES:
                values = values[: MAX_TEST_IMAGES // IMAGES_PER_VALUE]
            chosen, notes = phone.checked_values(variable, values, resources)
            payload = phone.picture_payload(
                recipe, start.file_digest, variable, chosen, IMAGES_PER_VALUE
            )
            planning = phone.planning_context(recipe.model, recipe.baseline, resources)
            prepared = phone.prepare_picture_test(tab.qualification_batch, planning, payload)
        except ActionRefused as refused:
            if start.path is not None and refused.detail in {
                "source_changed",
                "provenance_unverified",
                "recipe_not_variable",
            }:
                learning_start.log_refused(
                    learning_start.reason_of(refused.detail), start.path, card=card
                )
            why = (refused.result or {}).get("why") if isinstance(refused.result, Mapping) else ""
            raise PcTestRefused(
                str(
                    why
                    or f"The PC cannot prepare this test ({refused.detail}). Pick another picture."
                )
            ) from refused
        except phone.TestRefused as refused:
            if start.path is not None:
                learning_start.log_refused(learning_start.NO_SEED, start.path, card=card)
            raise PcTestRefused(
                str(refused.why or f"The PC cannot prepare this test ({refused.code}).")
            ) from refused
        label = phone.variable_label(variable)
        pictures = sum(int(item.planned_images or 0) for item in prepared.state.plan)
        lines = (
            f"{proposal.title}",
            f"Tests {label} on the recipe of one picture made with {words(proposal.model, 120)}: "
            f"{', '.join(str(value) for value in chosen)}.",
            *notes,
            f"{pictures} pictures: {IMAGES_PER_VALUE} per value, the same seeds for every value.",
            "Rate them blind once they are done; no setting changes.",
            "It is in the Learning tab's Experiment Library like any other test.",
        )
        return PcTest(proposal, prepared, tuple(lines), prepared.experiment.experiment_id)

    def admit(self, test: PcTest, record: Any) -> str:
        """Queue the prepared test and record it for its card; ``record(proposal, experiment_id, receipt)``."""

        from src.app.phone_control.learning import _tab

        try:
            tab = _tab(self._context)
            phone.admit_test(tab.qualification_batch, test.prepared, test.prepared.records)
        except (ActionRefused, phone.TestRefused) as refused:
            raise PcTestRefused(
                f"The test was not queued ({getattr(refused, 'code', None) or refused})."
            ) from refused
        try:
            record(test.proposal, test.experiment_id, uuid.uuid4().hex)
        except (
            OSError,
            RuntimeError,
        ) as error:  # the test is queued; only its card's note is missing
            log.warning("A queued Learned test could not be recorded for its card", exc_info=True)
            return f"The test is queued, but it could not be noted on the card ({type(error).__name__})."
        return "The test is queued. It is in the Learning tab's Experiment Library."


__all__ = ["PcTest", "PcTestRefused", "PcTester"]
