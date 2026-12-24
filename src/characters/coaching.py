"""The training walkthrough as data (CTW-1): the steps, what the coach says, the gate checks and the next action.

The Character Training tab and the phone's Characters page both draw ``walkthrough``, so they cannot say different
things. Eight steps are shown over the six stored ones: set-up is two screens (what is trained, then the character), and
so are the training pictures (make them, then rate them). Nothing here writes, queues or trains.

A gate warns. Only what set-up needs (``blocks``) really holds a character back, as ``StepRunStore`` refuses it too.
A later package fills in a step: it clears the step's ``unavailable`` in ``step_runs`` and gives its action here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from src.characters import angle_rows, picture_rows
from src.characters.angle_rows import ANGLES_NEEDED
from src.characters.picture_rows import KEEPS_EARLY, KEEPS_NEEDED
from src.characters.picture_set import PictureSet, may_fill, picture_set
from src.characters.step_runs import (
    CANCELLED,
    DONE,
    FAILED,
    NOT_STARTED,
    RUNNING,
    SET_UP,
    WAITING,
    StepRun,
    StepView,
)
from src.generation_profiles.characters import Character, CharacterShelf

#: Beside the stored states: the clips step of a LoRA for pictures. It stays in the list.
NOT_NEEDED = "not_needed"
STATE_LABELS = {
    NOT_STARTED: "Not started",
    RUNNING: "Running",
    WAITING: "Waiting for you",
    DONE: "Done",
    FAILED: "Failed",
    CANCELLED: "Cancelled",
    NOT_NEEDED: "Not needed",
}
NOT_BUILT = "Not available yet"

REFERENCES_ADVISED = 3
CHECKPOINTS_NEEDED = 2


@dataclass(frozen=True)
class Choice:
    """One thing to choose in step 1; ``later`` when it cannot be chosen yet."""

    choice_id: str
    label: str
    about: str
    later: bool = False
    #: Always on: shown ticked, not a choice.
    fixed: bool = False


TYPES = (
    Choice("character", "One character", "One person: face first, then body."),
    Choice("face_only", "Face only", "Only the face, from fewer pictures.", later=True),
    Choice("outfit", "Outfit", "One outfit, on anyone.", later=True),
    Choice("setting", "Setting", "One place, at any time of day.", later=True),
    Choice("style", "Style", "One look, for any subject.", later=True),
)
FOCUS = (
    Choice("face", "Face", "Always on.", fixed=True),
    Choice("body", "Body", "Build and proportions. Leave it on for most characters."),
    Choice("hands", "Hands", "Add these later, if the test shows hand problems."),
    Choice("anatomy", "Feet and other anatomy", "An extra group. Off at first."),
)
USES = (
    Choice("stills", "Pictures", "A LoRA for pictures. This has worked in a test."),
    Choice("video", "Clips", "A LoRA for clips. Not proven: the last trial gave no gain."),
)


@dataclass(frozen=True)
class CoachStep:
    """One screen of the walkthrough and the stored step behind it."""

    step_id: str
    stored: str
    #: One word for the step bar.
    short: str
    title: str
    coach: tuple[str, ...]
    #: For AI Assist later. Empty for now; a screen shows it only when it holds words.
    advice: str = ""


STEPS = (
    CoachStep(
        "type",
        SET_UP,
        "Type",
        "What are you training?",
        (
            "A character LoRA teaches one person: face first, then body.",
            "Start with face and body. Add hands later, only if the test shows hand problems.",
            "One LoRA with more pictures of a weak part works better than several small LoRAs.",
        ),
    ),
    CoachStep(
        "reference",
        SET_UP,
        "Reference",
        "The character and its reference picture",
        (
            "One person. Face to the camera, or turned a little. Eyes open, neutral or a light smile.",
            "Sharp, even light. No hard shadow, sunglasses, hands or hair over the face.",
            "The face is at least 300 pixels wide. Head and shoulders is best. "
            "Add one waist-up and one full-body picture if Body is on.",
            "Plain clothes and a plain background: what is in the picture can leak into the LoRA.",
            "3 pictures are better than 1. They must clearly be the same person.",
        ),
    ),
    CoachStep(
        "angles",
        "reference_sheet",
        "Angles",
        "Angles: the reference sheet",
        (
            "The LoRA needs the face from several sides. We turn the head and keep the person.",
            "Approve at least one three-quarter view from each side and one side view.",
            "Keep only pictures where you would say 'same person' at once. "
            "Reject a nice picture of a different face.",
        ),
    ),
    CoachStep(
        "pictures",
        "training_stills",
        "Pictures",
        "Make the training pictures",
        (
            "The LoRA learns what stays the same. Keep the person the same and change everything else: "
            "clothes, place, light, expression, distance.",
            "If every picture has the same outfit, the outfit becomes part of the character.",
        ),
    ),
    CoachStep(
        "rate",
        "training_stills",
        "Rate",
        "Rate: keep or reject",
        (
            "Keep: clearly the same person, sharp, the right number of fingers.",
            "Reject when in doubt. 50 good pictures beat 80 mixed ones.",
            "Look twice at close-ups and full-body pictures: the edit tool often misses a change of distance.",
            f"You may train early from {KEEPS_EARLY} kept pictures. The result is weaker.",
        ),
    ),
    CoachStep(
        "clips",
        "training_clips",
        "Clips",
        "Clips",
        (
            "Only a LoRA for clips needs this step: short clips made from the pictures you kept.",
            "The first LoRA for clips changed a clip very little, so expect a trial, not a sure result.",
        ),
    ),
    CoachStep(
        "train",
        "training",
        "Train",
        "Train",
        (
            "Training uses the whole GPU. The queue is paused and continues after.",
            "It saves several checkpoints and you pick the best one next. The last one is often not the best.",
        ),
    ),
    CoachStep(
        "test",
        "test_and_use",
        "Test",
        "Test, fix and use",
        (
            "Pick the one that is the same person and still follows the prompt.",
            "A LoRA that only repeats the training pictures is trained too far.",
        ),
    ),
)


@dataclass(frozen=True)
class GateLine:
    """One line of a step's checklist. ``need`` is 0 for a plain yes or no."""

    label: str
    ok: bool
    have: int = 0
    need: int = 0
    #: The app refuses to go on without it. Every other line only warns.
    blocks: bool = False

    @property
    def text(self) -> str:
        return f"{self.label}: {self.have} of {self.need}" if self.need else self.label


@dataclass(frozen=True)
class NextAction:
    """What to do now. ``button`` is false when there is nothing to press, and ``text`` says why."""

    action_id: str
    label: str
    text: str = ""
    button: bool = False


EDIT = "edit_character"
#: The buttons of the angles step (CTW-3) are in its own part of the screen; this one brings the owner there.
ANGLES = "make_angles"
RATE = "rate"
#: The three actions of the training pictures (CHAR-TRAIN-3B1).
PLAN = "plan_pictures"
MAKE = "make_pictures"
RETRY = "retry_pictures"
#: CHAR-TRAIN-3B2: the pictures the kept set still lacks.
FILL = "fill_pictures"


@dataclass(frozen=True)
class WalkStep:
    number: int
    step: CoachStep
    state: str
    label: str
    note: str
    gate: tuple[GateLine, ...]


@dataclass(frozen=True)
class Walk:
    """Where one character is. ``current`` is the number of the step to work on now."""

    steps: tuple[WalkStep, ...]
    current: int
    next: NextAction

    @property
    def place(self) -> str:
        """Where the character is, for the lists."""

        if self.next.action_id == "finished":
            return "All steps done"
        return f"Step {self.current} of {len(self.steps)}"


def may_train_early(kept: int) -> bool:
    return kept >= KEEPS_EARLY


def _counted(label: str, have: int, need: int, *, blocks: bool = False) -> GateLine:
    return GateLine(label, have >= need, have, need, blocks)


def _set_of(run: StepRun) -> PictureSet:
    return picture_set(run.inputs.plan, run.rows)


def _outputs(run: StepRun | None) -> int:
    """How many results the owner kept. Known only when the step is done: until then the outputs are not all rated."""

    return len(run.outputs) if run is not None and run.state == DONE else 0


def _has_rows(run: StepRun | None) -> bool:
    return run is not None and bool(run.rows)


def gate(
    character: Character,
    step_id: str,
    run: StepRun | None = None,
    *,
    kept: int = 0,
    missing_pictures: int = 0,
) -> tuple[GateLine, ...]:
    """The checklist of one step. ``kept`` is the number of kept training pictures."""

    if step_id == "type":
        return (GateLine("A type is chosen", bool(character.lora_type)),)
    if step_id == "reference":
        have = len(character.references)
        lines = [
            GateLine("Trigger word", bool(character.trigger), blocks=True),
            GateLine("Class word (woman or man)", bool(character.class_word), blocks=True),
            GateLine("Build phrase", bool(character.build_phrase), blocks=True),
            GateLine("Confirmed: an adult", character.confirmed_adult, blocks=True),
            GateLine("Confirmed: AI-generated", character.confirmed_ai_generated, blocks=True),
            GateLine("At least 1 reference picture", have > 0, blocks=True),
            _counted("Reference pictures advised", have, REFERENCES_ADVISED),
        ]
        if missing_pictures:
            there = have - missing_pictures
            lines.append(_counted("Picture files still there", there, have, blocks=True))
        return tuple(lines)
    if step_id == "angles":
        if _outputs(run) and not _has_rows(run):  # a run of before CTW-3 names no angle
            return (_counted("Approved angles", _outputs(run), ANGLES_NEEDED),)
        angles = angle_rows.approved(run, character)
        return (
            _counted("Approved angles", len(angles), ANGLES_NEEDED),
            *(GateLine(label, ok) for label, ok in angle_rows.views_needed(angles)),
        )
    if step_id == "pictures":
        ended = run is not None and run.state in (WAITING, DONE)
        if run is not None and run.rows:
            counts = picture_rows.count(run.rows)
            return (_counted("Pictures made", counts.made, counts.planned - counts.off),)
        return (GateLine("Every picture of the batch is made", ended),)
    if step_id == "rate":
        counted = (
            _counted("Kept pictures", kept, KEEPS_NEEDED),
            _counted("Enough to train early", kept, KEEPS_EARLY),
        )
        if run is None or not run.rows:
            return counted
        checked = any(one["state"] == "ready" for one in run.exports)
        return (
            *counted,
            GateLine("50 kept in the right mix of close-up, waist-up and body", _set_of(run).ready),
            GateLine("A training folder is made and checked", checked),
        )
    if step_id == "clips":
        return (GateLine("Clips are kept", _outputs(run) > 0),) if character.use == "video" else ()
    if step_id == "train":
        return (
            _counted("Kept pictures", kept, KEEPS_NEEDED),
            GateLine("The training has ended", run is not None and run.state == DONE),
            _counted("Checkpoints", _outputs(run), CHECKPOINTS_NEEDED),
        )
    if step_id == "test":
        ready = any(lora.kind == character.use for lora in character.loras)
        return (GateLine("A checkpoint and a strength are chosen", ready),)
    raise ValueError(f"unknown step {step_id!r}")


def _from_rows(step_id: str, run: StepRun) -> tuple[str, str, str]:
    """State, label and note of "make the pictures" or "rate" from the plan's own rows."""

    counts = picture_rows.count(run.rows)
    wanted = counts.planned - counts.off
    if step_id == "rate":
        rated = counts.kept + counts.rejected
        state = WAITING if counts.unrated else NOT_STARTED
        if rated and not counts.unrated and not (counts.queued or counts.sorting):
            # Rating goes on with the next batch, until the set is complete.
            if not counts.left or _set_of(run).ready:
                state = DONE
        note = f"{counts.kept} kept, {counts.rejected} rejected." if rated else ""
        if counts.unrated:
            note = f"{counts.unrated} pictures wait for your answer. {note}".strip()
        return state, STATE_LABELS[state], note
    if counts.queued or counts.sorting:
        return RUNNING, STATE_LABELS[RUNNING], run.reason
    if counts.failed:
        note = f"{counts.failed} pictures were not made."
        return FAILED, STATE_LABELS[FAILED], note
    now = _set_of(run)
    if now.ready:
        return DONE, STATE_LABELS[DONE], f"{counts.kept} pictures are kept, in the right mix."
    if counts.made and not counts.left:
        note = f"{counts.kept} of {KEEPS_NEEDED} pictures are kept; {now.missing} are missing."
        return NOT_STARTED, "Partly made", note
    if counts.left:
        label = "Partly made" if counts.made else "Planned"
        return NOT_STARTED, label, f"{counts.made} of {wanted} pictures are made."
    return DONE, STATE_LABELS[DONE], ""


def _from_angles(run: StepRun, character: Character) -> tuple[str, str, str]:
    """State, label and note of the angles step from its newest set. Too few angles warn and never hold anything."""

    counts = picture_rows.count(run.rows)
    if counts.queued or counts.sorting:
        return RUNNING, STATE_LABELS[RUNNING], run.reason
    if counts.unrated:
        note = f"{counts.unrated} pictures wait for your answer."
        return WAITING, STATE_LABELS[WAITING], note
    angles = angle_rows.approved(run, character)
    if angle_rows.gate_met(angles):
        return DONE, STATE_LABELS[DONE], f"{len(angles)} angles are approved."
    if angles:
        note = (
            f"{len(angles)} of {ANGLES_NEEDED} angles are approved. "
            "You may go on with step 4, but the missing angles make a better LoRA."
        )
        return NOT_STARTED, "Partly approved", note
    if counts.failed:
        return FAILED, STATE_LABELS[FAILED], f"{counts.failed} pictures were not made."
    if counts.left:
        return NOT_STARTED, STATE_LABELS[NOT_STARTED], f"{counts.left} pictures are not made yet."
    return NOT_STARTED, "None approved", "No angle picture was approved."


def _state(step_id: str, view: StepView, character: Character) -> str:
    """The state of one shown step. The two that share the training pictures split its one stored state."""

    if step_id == "type":
        return DONE
    # Stopped while the pictures were rated: they were made.
    rated = view.run is not None and bool(view.run.rating_task_id)
    stopped_rating = rated and view.state in (FAILED, CANCELLED)
    if step_id == "clips" and character.use != "video" and view.state == NOT_STARTED:
        return NOT_NEEDED
    if step_id == "pictures":
        return DONE if view.state == WAITING or stopped_rating else view.state
    if step_id == "rate":
        shown = view.state in (WAITING, DONE) or stopped_rating
        return view.state if shown else NOT_STARTED
    return view.state


def _current(steps: Sequence[WalkStep], pictures_planned: bool = False) -> WalkStep:
    """Set-up first, then what waits for the owner, then what runs, then the first step that is not done.

    A step that is not built is passed over when a later one can be done, and so are the angles once the training
    pictures are planned."""

    if steps[1].state != DONE:
        return steps[1]
    for state in (WAITING, RUNNING):
        for step in steps:
            if step.state == state:
                return step
    left = [step for step in steps if step.state not in (DONE, NOT_NEEDED)]
    # "Rate" opens by itself when a batch is made; before that there is nothing to do in it.
    passed = ("rate", "angles") if pictures_planned else ("rate",)
    can = [step for step in left if step.label != NOT_BUILT and step.step.step_id not in passed]
    # What follows the last finished step is where the work is, also when an earlier step was not built then.
    last = max(step.number for step in steps if step.state == DONE)
    return next(iter([*can, *(step for step in left if step.number > last), *left]), steps[-1])


def _picture_action(character: Character, current: WalkStep, run: StepRun | None) -> NextAction:
    """What to press in "make the training pictures" when no batch is in the queue."""

    if run is None or not run.rows:
        text = "It shows what will be made. Nothing is queued."
        have = len(character.references)
        if have < REFERENCES_ADVISED:
            text += f" You have {have} reference picture(s); {REFERENCES_ADVISED} are better."
        return NextAction(PLAN, "Make the picture plan", text, True)
    if current.state == FAILED:
        return NextAction(RETRY, "Look at the failed pictures", current.note, True)
    left = picture_rows.count(run.rows).left
    if may_fill(run.inputs.plan, run.rows):
        needed = _set_of(run).to_make
        # The plan goes first while more than one batch is needed; after that only what is missing is made.
        if not left or needed <= picture_rows.BATCH:
            text = f"{current.note} The step below says why this many."
            return NextAction(
                FILL, f"Make the missing ones ({min(needed, picture_rows.BATCH)})", text, True
            )
    if not left:
        return NextAction("look", "Look at the kept pictures", current.note)
    count = min(left, picture_rows.BATCH)
    return NextAction(MAKE, f"Make the next {count}", current.note, True)


def next_action(
    character: Character,
    current: WalkStep,
    missing_pictures: int = 0,
    pictures: StepRun | None = None,
    angles: StepRun | None = None,
) -> NextAction:
    """The one thing to do now, for the main button of both screens."""

    if current.step.step_id == "reference":
        held = [line.label for line in current.gate if line.blocks and not line.ok]
        return NextAction(EDIT, "Finish the set-up", f"Still needed: {', '.join(held)}.", True)
    if missing_pictures:
        return NextAction(
            EDIT,
            "Replace the missing pictures",
            f"{missing_pictures} reference picture file(s) are gone. No step can start without them.",
            True,
        )
    if current.state == WAITING:
        return NextAction(RATE, "Rate in To Rate", "The results wait for your answer.", True)
    if current.state == RUNNING:
        return NextAction("wait", "Wait for the queue", current.note or "The jobs are running.")
    if (
        current.step.step_id == "angles"
        and current.state != DONE
        and (angles is None or _has_rows(angles))
    ):
        offered = angle_rows.actions(angles, character)
        if offered:
            first = offered[0]
            return NextAction(ANGLES, first.label, f"{current.note} {first.text}".strip(), True)
    if current.step.step_id == "pictures" and (
        current.state == NOT_STARTED or (pictures and pictures.rows)
    ):
        return _picture_action(character, current, pictures)
    if current.state in (FAILED, CANCELLED):
        said = current.note or "The jobs did not finish."
        return NextAction("look", f"{current.step.title}: {current.label.lower()}", said)
    if current.state == DONE:
        return NextAction("finished", "All steps are done", "The LoRA is ready to use.")
    if current.label == NOT_BUILT:
        have = len(character.references)
        if have < REFERENCES_ADVISED:
            return NextAction(
                EDIT,
                "Add reference pictures",
                f"You have {have}; {REFERENCES_ADVISED} are better. The step after this is not built yet.",
                True,
            )
        return NextAction("not_built", "Nothing to do yet", current.note)
    return NextAction("not_started", f"Next: {current.step.title}")


def walkthrough(shelf: CharacterShelf, character: Character, views: Sequence[StepView]) -> Walk:
    """What both screens draw for ``character``; ``views`` is ``StepRunStore.overview`` of it."""

    stored = {view.step.step_id: view for view in views}
    pictures = stored["training_stills"].run
    planned = pictures if pictures is not None and pictures.rows else None
    kept = picture_rows.count(planned.rows).kept if planned else _outputs(pictures)
    missing = shelf.missing_pictures(character)
    steps = []
    for number, step in enumerate(STEPS, start=1):
        view = stored[step.stored]
        state = _state(step.step_id, view, character)
        label, note = STATE_LABELS[state], view.detail if state == view.state else ""
        if planned and step.stored == "training_stills":
            state, label, note = _from_rows(step.step_id, planned)
        elif step.step_id == "angles" and view.run is not None and view.run.rows:
            state, label, note = _from_angles(view.run, character)
        elif step.step_id == "type":
            note = ""
        elif state == NOT_STARTED and view.step.unavailable:
            label, note = NOT_BUILT, f"Not built yet: {view.step.unavailable}."
        elif state == NOT_NEEDED:
            note = "This LoRA is for pictures. Choose Clips in step 1 to use this step."
        if step.step_id == "train" and may_train_early(kept) and kept < KEEPS_NEEDED:
            early = f"{kept} pictures kept: you may train early, but {KEEPS_NEEDED} are better."
            note = f"{note} {early}".strip()
        lines = gate(character, step.step_id, view.run, kept=kept, missing_pictures=missing)
        steps.append(WalkStep(number, step, state, label, note, lines))
    current = _current(steps, planned is not None)
    angles = stored[angle_rows.STEP].run
    following = next_action(character, current, missing, pictures, angles)
    return Walk(tuple(steps), current.number, following)


def plan_line(character: Character) -> str:
    """Type, focus and use in one line."""

    labels = {item.choice_id: item.label for item in (*TYPES, *FOCUS, *USES)}
    parts = ", ".join(labels[part] for part in character.focus)
    return f"{labels[character.lora_type]} · {parts} · {labels[character.use]}"


__all__ = [
    "ANGLES",
    "EDIT",
    "FILL",
    "FOCUS",
    "KEEPS_EARLY",
    "KEEPS_NEEDED",
    "MAKE",
    "NOT_BUILT",
    "NOT_NEEDED",
    "PLAN",
    "RATE",
    "RETRY",
    "STATE_LABELS",
    "STEPS",
    "TYPES",
    "USES",
    "Choice",
    "CoachStep",
    "GateLine",
    "NextAction",
    "Walk",
    "WalkStep",
    "gate",
    "may_train_early",
    "next_action",
    "plan_line",
    "walkthrough",
]
