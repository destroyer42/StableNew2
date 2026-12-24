"""MOVE-B2: what one saved "Movement setup" answer may hold, for the phone gateway and the PC.

``services/review_gateway/review_gateway/movement_setup.py`` is this file with its one import line changed (the phone
gateway never imports ``src``); a parity test holds them together.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.utils import review_gateway_flags as gateway_flags
from src.video.movement_paths import (
    MovementPathsError,
    compile_movement_paths,
    parse_movement_paths,
)

FORM = "setup"
FEATURE = gateway_flags.MOVEMENT_SETUP
MIN_SETUPS, MAX_SETUPS = 4, 12
MAX_PER_ITEM = 2
MAX_PROMPT = 500
#: The output frames of the Wan-Move cover crop: landscape, and portrait or square.
FRAMES = ((832, 480), (480, 832))
#: The pilot's fit clip and its full clips.
LENGTHS = (17, 81)


class SetupError(ValueError):
    """The answer cannot be used; the message says why, in words for the person drawing."""


def check_answer(value: Any) -> int:
    """Check one picture's answer and return how many setups it holds (0 for a skipped picture)."""

    if not isinstance(value, Mapping) or not isinstance(value.get("use"), bool):
        raise SetupError("say whether to use this picture")
    if not value["use"]:
        if set(value) != {"use"}:
            raise SetupError("a skipped picture has no setups")
        return 0
    setups = value.get("setups")
    if (
        set(value) != {"use", "setups"}
        or not isinstance(setups, list)
        or not 1 <= len(setups) <= MAX_PER_ITEM
    ):
        raise SetupError(f"a used picture has 1 to {MAX_PER_ITEM} setups")
    for number, setup in enumerate(setups, 1):
        try:
            _check_setup(setup)
        except (SetupError, MovementPathsError) as error:
            raise SetupError(f"setup {number}: {error}") from None
    return len(setups)


def _check_setup(setup: Any) -> None:
    if not isinstance(setup, Mapping) or set(setup) != {"prompt", "paths"}:
        raise SetupError("needs a motion prompt and paths")
    prompt = setup["prompt"]
    if not isinstance(prompt, str) or not prompt.strip():
        raise SetupError("write a motion prompt")
    if len(prompt) > MAX_PROMPT:
        raise SetupError(f"the motion prompt is over {MAX_PROMPT} characters")
    document = parse_movement_paths(setup["paths"])
    if (document.width, document.height) not in FRAMES:
        raise SetupError("the frame must be 832x480 or 480x832")
    if sum(path.kind == "move" for path in document.paths) != 1:
        raise SetupError("draw exactly one path")
    # Compile what the pilot will compile: both clip lengths, the whole circle and its centre alone.
    for length in LENGTHS:
        for single_point in (False, True):
            compile_movement_paths(
                document,
                width=document.width,
                height=document.height,
                length=length,
                single_point=single_point,
            )
