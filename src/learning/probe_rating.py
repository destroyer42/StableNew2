"""LEARN-PHONE-PROBE: the RG-170 result adapter ``probe_verdict``, a compatibility probe's review from the phone.

A finished probe sent to To rate becomes one ``choice`` sitting in the larger ``probe`` form: every picture, grouped by
recipe (a probe compares recipes, so nothing is hidden), and the verdict dialog's three answers (whether the checkpoint
runs here, its lineage, the best recipe) with its notes. Applying a submission records the checkpoint's verdict through
``probe_verdict.VerdictStore``, the one place a verdict is written: it replaces an earlier one, desk notes included
(owner, 2026-12-08; replaced notes are kept there). The same answers again change nothing. As from the desk, the
verdict is advisory: no sidecar, model policy or recommendation is touched.

Nothing here uses Tk, the network or a GPU, and no image is rewritten.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any

from src.learning.compatibility_probe import MAX_IMAGES_PER_RECIPE, STUDY_TYPE
from src.learning.probe_verdict import (
    LINEAGES,
    RUNS_LABELS,
    ProbeVerdict,
    VerdictStore,
    probe_sha256,
)
from src.review.review_evidence import file_sha256, normalize_digest
from src.utils import review_gateway_flags as gateway_flags
from src.video.video_eval_rating_task import (
    PROBE_FORM,
    PROBE_VERDICT,
    SCHEMA,
    RatingConflict,
    RatingSpec,
    RatingSpecError,
)

#: The gateway feature that accepts the ``probe`` form; a probe review is sent only to a gateway that lists it.
FEATURE = gateway_flags.PROBE_REVIEW
INDEX_SCHEMA = "stablenew.probe-rating-index.v1"
ITEM = "i01"
RUNS, LINEAGE, RECIPE = "runs", "lineage", "recipe"
NO_RECIPE = "none"
_INDEX_LIMIT = 256 * 1024
_INSTRUCTIONS = (
    "Does this checkpoint work here? The pictures are grouped by recipe. Your answers are saved as the checkpoint's "
    "probe verdict and replace an earlier one."
)


@dataclass(frozen=True)
class ProbeIndex:
    experiment_id: str
    sha256: str
    model: str
    #: Best-recipe option value -> the recipe's label as the verdict records it.
    recipes: Mapping[str, str]
    #: ``(picture, its SHA-256)``.
    pictures: tuple[tuple[str, str], ...]


def _index(spec: RatingSpec) -> ProbeIndex:
    try:
        raw = spec.result_path("index").read_bytes()
        if len(raw) > _INDEX_LIMIT:
            raise ValueError("too large")
        document = json.loads(raw)
        if document["schema"] != INDEX_SCHEMA or document["task_id"] != spec.task_id:
            raise ValueError("another sitting's index")
        found = ProbeIndex(
            str(document["experiment_id"]),
            normalize_digest(document["sha256"]),
            str(document["model"]),
            {str(k): str(v) for k, v in document["recipes"].items()},
            tuple((str(p["image_ref"]), str(p["sha256"])) for p in document["pictures"]),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        # Type only: a message may carry a path.
        raise RatingConflict(
            "write_failed", f"the probe index cannot be read ({type(error).__name__})"
        ) from error
    if not found.experiment_id or not found.sha256 or not found.pictures:
        raise RatingConflict("write_failed", "the probe index is incomplete")
    return found


def check_registration(spec: RatingSpec) -> None:
    try:
        _index(spec)
    except RatingConflict as error:
        raise RatingSpecError(str(error)) from None


def check_identity(spec: RatingSpec) -> None:
    """Every picture is still the bytes it was registered for, so a verdict is about what was shown."""

    for image_ref, digest in _index(spec).pictures:
        if file_sha256(Path(image_ref)) != digest:
            raise RatingConflict("clip_changed")


def is_rated(spec: RatingSpec) -> bool:
    """A recorded verdict covers this probe (from the desk, or applied before)."""

    try:
        index = _index(spec)
    except RatingConflict:
        return False
    verdict = VerdictStore().load(index.sha256)
    return verdict is not None and index.experiment_id in verdict.probe_ids


def apply(spec: RatingSpec, answers: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    """Record checked answers as the checkpoint's verdict. ``OSError`` is the caller's to retry."""

    index = _index(spec)
    check_identity(spec)
    answer = answers[(ITEM, "")]
    values = answer["values"]
    store = VerdictStore()
    before = store.load(index.sha256)
    covered = (*(before.probe_ids if before else ()), index.experiment_id)
    verdict = ProbeVerdict(
        sha256=index.sha256,
        model=(before.model if before else "") or index.model,
        runs=str(values[RUNS]),
        lineage=str(values[LINEAGE]),
        best_recipe=index.recipes.get(str(values[RECIPE]), "")[:400],
        notes=str(answer["notes"]),
        probe_ids=tuple(dict.fromkeys(covered)),
    )
    if before is not None and replace(verdict, recorded_at=before.recorded_at) == before:
        return
    store.save(verdict)


def _enum(criterion_id: str, label: str, options: Mapping[str, str]) -> dict[str, Any]:
    return {
        "criterion_id": criterion_id,
        "label": label,
        "type": "enum",
        "required": True,
        "options": [{"value": value, "label": text} for value, text in options.items()],
    }


def registration(
    payload: Mapping[str, Any],
    task_id: str,
    root: Path,
    created_at: str,
    text: Callable[[Any, int], str],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """``(rating set, item index)`` for a saved probe, or ``None`` when it has no picture to show.

    ``text`` makes a line safe for the phone. The caller writes the index under ``root`` and registers the set.
    """

    experiment = payload.get("current_experiment") or {}
    design = (experiment.get("metadata") or {}).get(STUDY_TYPE) or {}
    sha256 = probe_sha256(payload)
    if not sha256:
        return None
    clips: list[dict[str, str]] = []
    pictures: list[dict[str, str]] = []
    recipes: dict[str, str] = {}
    shown: dict[str, str] = {}
    legend: list[str] = []
    for number, recipe in enumerate(design.get("recipes") or ()):
        letter, label = chr(ord("A") + number), str(recipe.get("label") or "")
        refs = [
            str(ref)
            for item in payload.get("plan") or ()
            if item.get("param_value") == label
            for ref in item.get("image_refs") or ()
        ]
        found = [(ref, digest) for ref in refs if (digest := file_sha256(Path(ref)))]
        for position, (ref, digest) in enumerate(found[:MAX_IMAGES_PER_RECIPE], start=1):
            clip_id = f"c{len(clips) + 1:02d}"
            clips.append(
                {"clip_id": clip_id, "label": f"{letter} · picture {position}", "path": ref}
            )
            pictures.append({"image_ref": ref, "sha256": digest})
        legend.append(text(f"{letter}: {label}" + ("" if found else " (no pictures)"), 200))
        if found:
            value = f"r{number + 1}"
            recipes[value] = label
            shown[value] = text(f"{letter}: {label}", 120)
    if not clips:
        return None
    model = str(design.get("model") or "")
    name = text(PureWindowsPath(model).name, 90) or "checkpoint"
    index_name = f"{task_id}.items.json"
    data = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": text(f"Compatibility probe: {name}", 120),
        "kind": "choice",
        "form": PROBE_FORM,
        "instructions": _INSTRUCTIONS,
        "created_at": created_at,
        "root": str(root),
        "criteria": [
            _enum(RUNS, "Does it work here?", RUNS_LABELS),
            _enum(
                LINEAGE, "Which lineage does it look like?", {k: v[0] for k, v in LINEAGES.items()}
            ),
            _enum(RECIPE, "Best recipe", {**shown, NO_RECIPE: "None stood out"}),
        ],
        "items": [{"item_id": ITEM, "title": name, "context": "\n".join(legend), "clips": clips}],
        "result": {"adapter": PROBE_VERDICT, "index": index_name},
    }
    index = {
        "schema": INDEX_SCHEMA,
        "task_id": task_id,
        "experiment_id": str(experiment.get("experiment_id") or ""),
        "sha256": sha256,
        "model": model,
        "recipes": recipes,
        "pictures": pictures,
    }
    return data, index
