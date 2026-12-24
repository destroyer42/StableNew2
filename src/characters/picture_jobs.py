"""What a character's training pictures vary, and the edit job of one picture (CHAR-TRAIN-3B1)."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.characters.picture_rows import KLEIN, QWEN
from src.characters.step_runs import StepRefused, StepRun
from src.generation_profiles.characters import Character

# What a new plan varies. The owner can edit the first two before the first batch.
OUTFITS = (
    "wearing a plain white T-shirt and blue jeans",
    "wearing a grey knitted sweater",
    "wearing a navy button-up shirt",
    "wearing a black leather jacket over a white T-shirt",
    "wearing a beige trench coat",
    "wearing a green hooded sweatshirt",
    "wearing a dark formal blazer over a light shirt",
    "wearing a red checked flannel shirt",
)
SETTINGS = (
    "in a bright kitchen",
    "on a quiet city street",
    "in a park with trees",
    "against a plain light grey studio wall",
    "in a book shop",
    "on a sandy beach",
    "in a cafe by the window",
    "in a modern office",
    "on a mountain trail",
    "in a living room with a sofa",
)
LIGHTS = (
    "soft daylight",
    "warm evening light",
    "even studio light",
    "overcast daylight",
    "bright midday sun",
    "warm indoor lamp light",
)
EXPRESSIONS = (
    "a neutral expression",
    "a light smile",
    "a broad smile",
    "a calm and serious expression",
    "a relaxed expression",
    "a thoughtful expression",
)


def plain(text: Any, limit: int) -> str:
    """One line without any word that holds a path of this PC."""

    words = [
        word
        for word in str(text or "").split()
        if "\\" not in word and not re.search(r"(?<![A-Za-z])[A-Za-z]:/", word)
    ]
    return " ".join(words)[:limit].rstrip()


def _klein_item(source: Path, prompt: str) -> Any:
    from src.image_backends.forge_klein_profile import KLEIN_EDIT_METADATA_KEY
    from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
    from src.pipeline.reprocess_builder import ReprocessSourceItem

    engine = {"engine": COMFY_IMAGE_BACKEND_ID}
    return ReprocessSourceItem(str(source), prompt, metadata={KLEIN_EDIT_METADATA_KEY: engine})


def _qwen_item(source: Path, prompt: str) -> Any:
    from src.image_backends.comfy_qwen_edit import QWEN_EDIT_METADATA_KEY
    from src.pipeline.reprocess_builder import ReprocessSourceItem

    return ReprocessSourceItem(str(source), prompt, metadata={QWEN_EDIT_METADATA_KEY: True})


#: How each tool's source item is made; the rest of a batch is the same for every tool.
BUILDERS: dict[str, Callable[[Path, str], Any]] = {KLEIN: _klein_item, QWEN: _qwen_item}


def edit_job(character: Character, run: StepRun, item: Mapping[str, Any], output_dir: str) -> Any:
    """The job of one picture: an ordinary Review edit with the plan's seed."""

    from src.pipeline.njr_compiler import NjrDerivation, derive_njr
    from src.pipeline.reprocess_builder import ReprocessJobBuilder

    tool = run.rows.get(item["id"], {}).get("tool") or run.inputs.recipe
    if tool not in BUILDERS:
        raise StepRefused(f"This app cannot make pictures with '{tool}'.")
    named = {"character": character.character_id, "run": run.run_id, "row": item["id"]}
    try:
        builder = ReprocessJobBuilder()  # type: ignore[no-untyped-call]  # existing unannotated constructor
        plan = builder.build_grouped_reprocess_jobs(
            items=[BUILDERS[tool](Path(item["reference"]["path"]), item["prompt"])],
            stages=["img2img"],
            pack_name="CharacterTraining",
            source="character_training",
            output_dir=output_dir,
            extra_metadata_builder=lambda _chunk, _folder: {"character_training": named},
        )
    except ValueError as exc:
        raise StepRefused(f"Nothing was queued: {plain(exc, 300)}") from exc
    [record] = plan.jobs
    provenance = replace(record.provenance, seed=int(item["seed"]))
    return derive_njr(record, NjrDerivation(job_id=record.job_id, provenance=provenance))


__all__ = ["BUILDERS", "EXPRESSIONS", "LIGHTS", "OUTFITS", "SETTINGS", "edit_job", "plain"]
