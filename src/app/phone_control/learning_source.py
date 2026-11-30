"""The picture a phone Learning test starts from: the txt2img job under it, looked up by job id in History.

A picture of any later stage (ADetailer, upscale, img2img) can be picked. When the same job made the txt2img picture,
its recorded result says which seed and settings that was (``src/learning/phone_source.py``). When a later job made the
picture from an earlier one (a fix or rework from Review or the phone), each earlier picture is read in turn, wherever
it now is (the output folder or its discard archive), until the txt2img job that began it. Every job is proven as for a
follow-up (its embedded job id and fingerprint name a completed job that recorded that file); nothing is searched for.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.site_media_files import SiteOutputError, open_scoped
from src.learning.phone_source import Trace, trace
from src.review.archive import archived_location

_SOURCE_BYTES = 256 * 1024 * 1024
_MAX_EARLIER = 8

CHANGED = "That picture changed on the PC since this phone got it. Refresh and pick it again."
UNPROVEN = (
    "The PC cannot match that picture to a finished job in its History (it may have been edited, renamed or made "
    "outside StableNew's queue). Pick another."
)
NO_TXT2IMG = (
    "That picture was made from another picture, and the PC cannot follow it back to a txt2img job, so there is no "
    "recipe to test. Pick another."
)


@dataclass(frozen=True)
class TestSource:
    """The txt2img job under the picked picture, and how the picked picture came from it."""

    __test__ = False  # not a pytest class

    record: Any
    #: The picture's own seed as its metadata records it, used when the job's result does not say.
    seed: int | None
    run: Trace
    #: The stage that wrote the picked picture ("" when unknown).
    picked: str
    #: The stages after txt2img that the picked picture went through, which the test does not repeat.
    later: tuple[str, ...]
    #: Made by a later job from an earlier picture: the recipe is the earlier job's.
    earlier: bool


def _refuse(code: str, why: str) -> ActionRefused:
    return ActionRefused(code, result={"why": why})


def _proven(context: ControlContext, path: Path, raw: bytes) -> Any:
    from src.app.site_phone_followup import verified_history_source, verified_recipe_source

    try:
        try:
            record, _snapshot = verified_history_source(context.repository, path, raw)
        except SiteOutputError:
            record, _snapshot = verified_recipe_source(context.repository, path, raw)
    except SiteOutputError as error:
        raise _refuse("provenance_unverified", UNPROVEN) from error
    return record


def _read(root: Path, path: Path) -> bytes:
    with open_scoped(root, path) as stream:
        raw = stream.read(_SOURCE_BYTES + 1)
    if len(raw) > _SOURCE_BYTES:
        raise SiteOutputError("media_changed")
    return raw


def _after_txt2img(stages: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(stage for stage in stages if stage != "txt2img")


def test_source(context: ControlContext, path: Path, digest: str) -> TestSource:
    """Follow the picked picture (its file ``path``, SHA-256 ``digest``) back to the txt2img job under it."""

    from src.app.review_gateway_settings import recorded_values

    if context.output_root is None or context.repository is None or context.host is None:
        raise ActionRefused("control_unavailable")
    raw = _read(context.output_root, path)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise _refuse("source_changed", CHANGED)
    record = _proven(context, path, raw)
    # ``name`` is where the job recorded the picture; ``file`` is where it is now.
    name = path
    file: Path | None = path
    picked, seen = "", {name}
    later: tuple[str, ...] = ()
    for _hop in range(_MAX_EARLIER + 1):
        entry = context.repository.get_job(record.job_id)
        run = trace(getattr(entry, "result", None), name)
        picked = picked or run.picked
        ran = run.stages or tuple(stage.stage_type for stage in record.stages if stage.enabled)
        later = tuple(dict.fromkeys((*_after_txt2img(ran), *later)))
        if record.stages and record.stages[0].stage_type == "txt2img":
            break
        earlier = run.earlier
        if earlier is None and len(record.input_image_paths) == 1:
            earlier = Path(record.input_image_paths[0]).absolute()
        if earlier is None or earlier in seen:
            raise _refuse("recipe_not_variable", NO_TXT2IMG)
        seen.add(earlier)
        found = earlier if earlier.is_file() else None
        found = found or archived_location(earlier, output_root=context.output_root)
        if found is None:
            raise _refuse("recipe_not_variable", NO_TXT2IMG)
        try:
            record = _proven(context, earlier, _read(context.output_root, found))
        except (ActionRefused, SiteOutputError, OSError) as error:
            raise _refuse("recipe_not_variable", NO_TXT2IMG) from error
        name, file = earlier, found
    else:
        raise _refuse("recipe_not_variable", NO_TXT2IMG)
    # The seed in the metadata of the txt2img picture itself; a later stage's own seed is not the picture's.
    made = run.txt2img.path if run.txt2img is not None else name
    if made != name:
        file = made if made.is_file() else archived_location(made, output_root=context.output_root)
    seed = None
    if file is not None and Path(file).is_file():
        found_seed = recorded_values(
            "another_model", context.host.gateway_recorded(Path(file))
        ).get("seed")
        if isinstance(found_seed, int) and not isinstance(found_seed, bool):
            seed = found_seed
    return TestSource(record, seed, run, picked, later, name != path)


__all__ = ["CHANGED", "NO_TXT2IMG", "UNPROVEN", "TestSource", "test_source"]
