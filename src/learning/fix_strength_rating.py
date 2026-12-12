"""ADETAILER-STUDY ADS-2: the RG-170 result adapter ``fix_strength``, a phone sitting's answers as study evidence.

Two sittings share the adapter, told apart by the ``role`` of the item index:

* ``verdict``: for each fixed picture of a finished fix-strength study, two questions (is the problem fixed; is it
  still the same picture) with the original beside it. Identical outputs of one source are shown once and the answer
  is written for every cell that made them. Applying writes one ``learning_fix_strength_rating`` row per cell
  (``fix_strength.rating_record``): the raw answers and the facts of the pass, never a 1-5 score, so the engine,
  analytics and profile publication, which read only ``user_rating``, ignore them.
* ``classify``: for each candidate source picture, how bad the face or hands are (Fine / Minor / Major) and, for a
  defect, which kind. Minor and Major write the picture's ``review_inspection`` row (skipped when it already has
  one); Fine writes nothing. The answers are kept in a small file keyed by the picture's SHA-256, which the study's
  design reads to choose sources so each severity has small and large regions.

Both are all or nothing: a picture whose bytes changed, or one already answered differently, refuses the whole
submission before anything is written; the same answer again is left as it is. Nothing here uses Tk, the network or a
GPU, queues a job or rewrites a picture. The registration format is RG-170's own; this module adds only an adapter.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.learning import fix_strength as study
from src.learning import fix_strength_outcome as outcome
from src.learning.learning_record import evidence_file_lock
from src.review.review_evidence import file_sha256, normalize_digest
from src.utils.atomic_io import atomic_write_bytes
from src.utils.file_cache import FileCache
from src.video.video_eval_rating_task import (
    SCHEMA,
    RatingConflict,
    RatingSpec,
    RatingSpecError,
    register_rating_task,
)

ADAPTER = "fix_strength"
RESULT_PATHS = ("records", "index")
INDEX_SCHEMA = "stablenew.fix-strength-index.v1"
ROLE_VERDICT, ROLE_CLASSIFY = "verdict", "classify"
CRITERION_FIXED, CRITERION_SAME = "fixed", "same"
CRITERION_SEVERITY, CRITERION_SUBTYPE = "severity", "subtype"
SEVERITY_FINE, SEVERITY_MINOR, SEVERITY_MAJOR = "fine", "minor", "major"
SEVERITY_ANSWERS = (SEVERITY_FINE, SEVERITY_MINOR, SEVERITY_MAJOR)
ITEMS_PER_SITTING = 16
_INDEX_LIMIT = 256 * 1024
_CLASSES_LIMIT = 1024 * 1024
_CLASSES_SCHEMA = "stablenew.fix-strength-classes.v1"
_VERDICT_TASK = "fixstr-v-"
_CLASSIFY_TASK = "fixstr-c-"

_FIXED_LABELS = {
    "fixed": "Fixed",
    "partly": "Partly fixed",
    "not_fixed": "Not fixed",
    "worse": "Worse",
}
_SAME_LABELS = {
    "yes": "Same picture",
    "slightly": "Slightly different",
    "no": "A different picture",
}
_SEVERITY_LABELS = {"fine": "Fine", "minor": "Minor", "major": "Major"}
_SUBTYPE_LABELS = {
    "eyes": "Eyes",
    "skin_blur": "Skin or blur",
    "asymmetry": "Asymmetry",
    "malformed_face": "Malformed face",
    "finger_count": "Finger count",
    "malformed_hand": "Malformed hand",
    "other": "Other",
}
_VERDICT_INSTRUCTIONS = (
    "The original is shown beside each fixed picture. Answer both questions for each picture."
)
_CLASSIFY_INSTRUCTIONS = "Rate how bad the problem is in each picture: Fine, Minor or Major. For a problem, say what kind."


# ------------------------------------------------------------------------------------------------ the index


@dataclass(frozen=True)
class Cell:
    """One study cell that a verdict item stands for: its variant, picture and file hash."""

    variant_id: str
    image_ref: str
    sha256: str


@dataclass(frozen=True)
class Item:
    item_id: str
    clip_id: str
    image_ref: str
    sha256: str
    #: Verdict items only: every cell that made this picture (identical outputs are merged into one item).
    cells: tuple[Cell, ...] = ()


@dataclass(frozen=True)
class Index:
    role: str
    experiment_id: str
    store_root: Path
    classes: Path | None
    region: str
    items: tuple[Item, ...]


def _read_index(spec: RatingSpec) -> Index:
    try:
        raw = spec.result_path("index").read_bytes()
        if len(raw) > _INDEX_LIMIT:
            raise ValueError("too large")
        document = json.loads(raw)
    except (OSError, ValueError, RecursionError) as error:
        # Type only: a message may carry a path.
        raise RatingConflict(
            "write_failed", f"the item index cannot be read ({type(error).__name__})"
        ) from error
    if not isinstance(document, dict) or document.get("schema") != INDEX_SCHEMA:
        raise RatingConflict("write_failed", "the item index is not a fix-strength index")
    entries = document.get("items")
    role = document.get("role")
    if document.get("task_id") != spec.task_id or not isinstance(entries, dict):
        raise RatingConflict("write_failed", "the item index is for another sitting")
    if role not in (ROLE_VERDICT, ROLE_CLASSIFY):
        raise RatingConflict("write_failed", "the item index has no role")
    found: list[Item] = []
    for item in spec.items:
        entry = entries.get(item["item_id"])
        if not isinstance(entry, dict) or len(item["clips"]) != 1:
            raise RatingConflict(
                "write_failed", f"the item index has no picture for {item['item_id']}"
            )
        digest = normalize_digest(entry.get("sha256"))
        image_ref = str(entry.get("image_ref") or "")
        cells: list[Cell] = []
        for raw_cell in entry.get("cells") or []:
            cell_digest = (
                normalize_digest(raw_cell.get("sha256")) if isinstance(raw_cell, dict) else ""
            )
            if not cell_digest or not str(raw_cell.get("image_ref") or ""):
                raise RatingConflict("write_failed", "a cell of the item index is incomplete")
            cells.append(
                Cell(str(raw_cell.get("variant_id") or ""), str(raw_cell["image_ref"]), cell_digest)
            )
        if not digest or not image_ref or (role == ROLE_VERDICT and not cells):
            raise RatingConflict(
                "write_failed", f"the item index has no picture for {item['item_id']}"
            )
        found.append(
            Item(item["item_id"], item["clips"][0]["clip_id"], image_ref, digest, tuple(cells))
        )
    classes = document.get("classes")
    return Index(
        str(role),
        str(document.get("experiment_id") or ""),
        Path(str(document.get("store_root") or "")),
        Path(str(classes)) if classes else None,
        str(document.get("region") or ""),
        tuple(found),
    )


def check_registration(spec: RatingSpec) -> None:
    """At registration: the index names every item and the criteria fit the role. Raises ``RatingSpecError``."""

    try:
        index = _read_index(spec)
    except RatingConflict as error:
        raise RatingSpecError(str(error)) from None
    ids = {criterion["criterion_id"] for criterion in spec.criteria}
    required = set(spec.required())
    if index.role == ROLE_VERDICT:
        if not index.experiment_id:
            raise RatingSpecError("the item index names no experiment")
        if not {CRITERION_FIXED, CRITERION_SAME} <= required or ids != {
            CRITERION_FIXED,
            CRITERION_SAME,
        }:
            raise RatingSpecError("a verdict sitting asks exactly the two verdict questions")
    else:
        if index.classes is None or index.region not in study.REGIONS:
            raise RatingSpecError("a classification sitting names its answers file and region")
        if CRITERION_SEVERITY not in required or not ids <= {CRITERION_SEVERITY, CRITERION_SUBTYPE}:
            raise RatingSpecError("a classification sitting asks severity (and optionally kind)")


def check_identity(spec: RatingSpec) -> None:
    """Every picture is still the bytes it was registered for, so an answer never lands on other bytes."""

    index = _read_index(spec)
    for item in index.items:
        if index.role == ROLE_VERDICT:
            for cell in item.cells:
                if file_sha256(Path(cell.image_ref)) != cell.sha256:
                    raise RatingConflict("clip_changed")
        elif file_sha256(Path(item.image_ref)) != item.sha256:
            raise RatingConflict("clip_changed")


# ------------------------------------------------------------------------------------------------ what is saved


_CURRENT = FileCache()


def current_answers(records: Path, experiment_id: str) -> dict[str, dict[str, str]]:
    """``image_ref -> answers`` of this study's latest verdict per picture (read-only, append order).

    The log is read again only when it changed.
    """

    found = _CURRENT.read(
        records,
        lambda: outcome.answers_from_rows(outcome.read_rows(records, experiment_id)),
        experiment_id,
    )
    return {image: dict(answers) for image, answers in found.items()}


def read_classes(path: Path | None) -> dict[str, dict[str, str]]:
    """``sha256 -> {severity, subtype}`` of every classified picture; an unreadable file reads as none."""

    if path is None or not path.is_file():
        return {}
    try:
        raw = path.read_bytes()
        if len(raw) > _CLASSES_LIMIT:
            return {}
        document = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return {}
    entries = document.get("classes") if isinstance(document, dict) else None
    found: dict[str, dict[str, str]] = {}
    for digest, entry in entries.items() if isinstance(entries, dict) else ():
        if isinstance(entry, dict) and entry.get(CRITERION_SEVERITY) in SEVERITY_ANSWERS:
            found[str(digest)] = {
                CRITERION_SEVERITY: str(entry[CRITERION_SEVERITY]),
                CRITERION_SUBTYPE: str(entry.get(CRITERION_SUBTYPE) or ""),
            }
    return found


def is_rated(spec: RatingSpec) -> bool:
    """Every item has a saved answer (answered at the desk, or applied before)."""

    try:
        index = _read_index(spec)
        if index.role == ROLE_VERDICT:
            rated = current_answers(spec.result_path("records"), index.experiment_id)
            return all(cell.image_ref in rated for item in index.items for cell in item.cells)
        classes = read_classes(index.classes)
        return all(item.sha256 in classes for item in index.items)
    except (OSError, RatingConflict):
        return False


# ------------------------------------------------------------------------------------------------ applying


def _load_experiment(index: Index) -> tuple[Any, Any, dict[str, Any]]:
    """The saved experiment, its plan variants by id and its thawed snapshot (nothing is bound or run)."""

    from src.gui.learning_state import LearningState
    from src.learning.experiment_execution import thaw_snapshot
    from src.learning.experiment_store import LearningExperimentStore

    payload = LearningExperimentStore(index.store_root).load_session(index.experiment_id)
    if payload is None:
        raise RatingConflict("write_failed", "the experiment is not in the Experiment Library")
    state = LearningState.from_dict(payload)
    experiment = state.current_experiment
    if experiment is None or experiment.experiment_id != index.experiment_id:
        raise RatingConflict("write_failed", "the saved experiment is another one")
    if getattr(experiment, "metadata", {}).get("study_type") != study.STUDY_TYPE:
        raise RatingConflict("write_failed", "the saved experiment is not a fix-strength study")
    try:
        snapshot = thaw_snapshot(experiment.execution_snapshot_json)
        study.check_frozen(snapshot[study.STUDY_TYPE])
    except (KeyError, ValueError, TypeError) as error:
        raise RatingConflict("write_failed", "the frozen study cannot be read") from error
    return experiment, {variant.variant_id: variant for variant in state.plan}, snapshot


def _append_all(records: Path, rows: Sequence[Any]) -> None:
    """Every row in one append (one write, one fsync) so a submission lands whole or not at all."""

    import os

    data = "".join(row.to_json() + "\n" for row in rows).encode("utf-8")
    records.parent.mkdir(parents=True, exist_ok=True)
    if records.is_file() and records.stat().st_size:
        with open(records, "rb") as tail:
            tail.seek(-1, os.SEEK_END)
            if tail.read(1) != b"\n":
                data = b"\n" + data
    with open(records, "ab") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def apply(spec: RatingSpec, answers: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    """Write checked answers (``video_eval_rating_task._checked``) as study evidence, all or nothing.

    Raises ``RatingConflict`` with nothing written, or ``OSError`` for the caller to retry.
    """

    index = _read_index(spec)
    check_identity(spec)
    if index.role == ROLE_VERDICT:
        _apply_verdicts(spec, index, answers)
    else:
        _apply_classes(spec, index, answers)


def _apply_verdicts(
    spec: RatingSpec, index: Index, answers: Mapping[tuple[str, str], Mapping[str, Any]]
) -> None:
    records = spec.result_path("records")
    with evidence_file_lock(records):
        rated = current_answers(records, index.experiment_id)
        pending: list[tuple[Cell, dict[str, str]]] = []
        for item in index.items:
            values = answers[(item.item_id, item.clip_id)]["values"]
            given = {"fixed": str(values[CRITERION_FIXED]), "same": str(values[CRITERION_SAME])}
            for cell in item.cells:
                before = rated.get(cell.image_ref)
                if before is not None:
                    if before != given:
                        raise RatingConflict("already_rated")
                    continue
                pending.append((cell, given))
        if not pending:
            return
        experiment, variants, snapshot = _load_experiment(index)
        rows = []
        for cell, given in pending:
            variant = variants.get(cell.variant_id)
            if variant is None or cell.image_ref not in [str(ref) for ref in variant.image_refs]:
                raise RatingConflict("write_failed", "a picture is not in the study's plan")
            if not study.rateable(variant):
                raise RatingConflict("write_failed", "a picture has no fix to judge")
            try:
                rows.append(
                    study.rating_record(
                        snapshot,
                        variant,
                        answers=given,
                        image_ref=cell.image_ref,
                        artifact_sha256=cell.sha256,
                        experiment_name=str(getattr(experiment, "name", "")),
                    )
                )
            except (study.FixStrengthRefused, KeyError, ValueError) as error:
                raise RatingConflict("write_failed", "a verdict row could not be built") from error
        try:
            _append_all(records, rows)
        except OSError as error:
            raise OSError("the verdicts could not be written") from error


def _finding(path: Path, region: str, severity: str) -> Any:
    from src.review.findings import (
        Category,
        Certainty,
        Confirmation,
        Finding,
        Origin,
        Severity,
    )
    from src.review.inspection import inspect_source

    guided = inspect_source(path, (0, 0))
    return Finding(
        guided.source,
        None,
        Category.FACE if region == "face" else Category.HANDS,
        Origin.OPERATOR,
        f"Classified {severity} for a fix-strength study.",
        certainty=Certainty.CLEAR,
        confirmation=Confirmation.CONFIRMED,
        severity=Severity(severity),
    )


def _apply_classes(
    spec: RatingSpec, index: Index, answers: Mapping[tuple[str, str], Mapping[str, Any]]
) -> None:
    from src.review.review_evidence import (
        VERDICT_DEFECTS,
        build_inspection_record,
        lookup_inspection,
    )

    records = spec.result_path("records")
    classes_path = index.classes
    assert classes_path is not None
    with evidence_file_lock(records), evidence_file_lock(classes_path):
        saved = read_classes(classes_path)
        pending: list[tuple[Item, dict[str, str]]] = []
        for item in index.items:
            values = answers[(item.item_id, item.clip_id)]["values"]
            given = {
                CRITERION_SEVERITY: str(values[CRITERION_SEVERITY]),
                CRITERION_SUBTYPE: str(values.get(CRITERION_SUBTYPE) or ""),
            }
            before = saved.get(item.sha256)
            if before is not None:
                if before != given:
                    raise RatingConflict("already_rated")
                continue
            pending.append((item, given))
        if not pending:
            return
        rows = []
        for item, given in pending:
            if given[CRITERION_SEVERITY] == SEVERITY_FINE:
                continue
            if lookup_inspection(records, item.image_ref, item.sha256).record is not None:
                continue
            try:
                rows.append(
                    build_inspection_record(
                        image_path=item.image_ref,
                        verdict=VERDICT_DEFECTS,
                        findings=[
                            _finding(Path(item.image_ref), index.region, given[CRITERION_SEVERITY])
                        ],
                        artifact_sha256=item.sha256,
                    )
                )
            except (ValueError, OSError) as error:
                raise RatingConflict("write_failed", "an inspection could not be built") from error
        try:
            if rows:
                _append_all(records, rows)
            merged = {**saved, **{item.sha256: given for item, given in pending}}
            write_json(classes_path, {"schema": _CLASSES_SCHEMA, "classes": merged})
        except OSError as error:
            # A retry completes it: inspections already written are recognised and skipped.
            raise OSError("the classification could not be written") from error


# ------------------------------------------------------------------------------------------------ registering


def index_document(
    task_id: str,
    role: str,
    experiment_id: str,
    store_root: Path,
    items: Sequence[Item],
    *,
    classes: Path | None = None,
    region: str = "",
) -> dict[str, Any]:
    return {
        "schema": INDEX_SCHEMA,
        "task_id": task_id,
        "role": role,
        "experiment_id": experiment_id,
        "store_root": str(store_root),
        "classes": str(classes) if classes is not None else "",
        "region": region,
        "items": {
            item.item_id: {
                "sha256": item.sha256,
                "image_ref": item.image_ref,
                "cells": [
                    {"variant_id": c.variant_id, "image_ref": c.image_ref, "sha256": c.sha256}
                    for c in item.cells
                ],
            }
            for item in items
        },
    }


def write_json(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, (json.dumps(dict(document), indent=1) + "\n").encode("utf-8"))


def _options(labels: Mapping[str, str]) -> list[dict[str, str]]:
    return [{"value": value, "label": label} for value, label in labels.items()]


def _registration(
    task_id: str,
    title: str,
    instructions: str,
    root: Path,
    criteria: list[dict[str, Any]],
    items: list[dict[str, Any]],
    records: Path,
    index_name: str,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": title,
        "kind": "scores",
        "instructions": instructions,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(root),
        "criteria": criteria,
        "items": items,
        "result": {"adapter": ADAPTER, "records": str(records), "index": index_name},
    }


def _chunks(entries: Sequence[Any], size: int) -> list[list[Any]]:
    return [list(entries[start : start + size]) for start in range(0, len(entries), size)]


def _task_id(prefix: str, key: str, number: int) -> str:
    return f"{prefix}{hashlib.sha256(key.encode()).hexdigest()[:24]}-{number:02d}"


def verdict_pictures(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The pictures to judge in a finished study: ``{source_id, reference, cells}``, one per source and distinct
    output, leaving out sources with no mask (nothing was fixed) or masks that differ between arms (not comparable).
    """

    from src.learning.experiment_execution import thaw_snapshot

    experiment = payload.get("current_experiment") or {}
    snapshot = thaw_snapshot(str(experiment.get("execution_snapshot_json") or ""))
    block = snapshot.get(study.STUDY_TYPE) or {}
    plan = [item for item in payload.get("plan") or [] if isinstance(item, Mapping)]
    labels = {str(cell["label"]): str(cell["source_id"]) for cell in block.get("cells") or []}
    skipped = outcome.excluded_sources(plan, labels)
    sources = {str(s["source_id"]): s for s in block.get("sources") or []}
    groups: dict[tuple[str, str], list[Cell]] = {}
    references: dict[tuple[str, str], str] = {}
    for variant in plan:
        label = str(variant.get("param_value"))
        source_id = labels.get(label)
        meta = variant.get("execution_metadata") or {}
        evidence = meta.get(study.EVIDENCE_KEY) if isinstance(meta, Mapping) else None
        if source_id is None or source_id in skipped or not isinstance(evidence, Mapping):
            continue
        if not (
            variant.get("status") == "completed"
            and evidence.get("mask_count")
            and evidence.get("output_pixel_sha256")
            and evidence.get("output_path")
        ):
            continue
        refs = [str(ref) for ref in variant.get("image_refs") or []]
        ref = refs[0] if refs else str(evidence["output_path"])
        path = Path(ref)
        digest = file_sha256(path) if path.is_file() else None
        if not digest:
            continue
        key = (source_id, str(evidence["output_pixel_sha256"]))
        groups.setdefault(key, []).append(Cell(str(variant.get("variant_id") or ""), ref, digest))
        references[key] = str(sources[source_id]["path"])
    return [
        {"source_id": key[0], "reference": references[key], "cells": cells}
        for key, cells in groups.items()
    ]


def register_verdict_sittings(
    payload: Mapping[str, Any], folder: Path, records: Path, store_root: Path
) -> list[str]:
    """Register the verdict sittings of one finished fix-strength study; ``[]`` while any job is still to come.

    Pictures are shuffled, so the order tells nothing about the setting, and the setting is never shown. A sitting
    already registered is left as it is. Raises ``RatingSpecError`` when a registration is refused.
    """

    from src.learning.experiment_reconciliation import TERMINAL

    experiment = payload.get("current_experiment") or {}
    admission = ((experiment.get("metadata") or {}).get("qualification_batch") or {}).get(
        "admission"
    )
    plan = [item for item in payload.get("plan") or [] if isinstance(item, Mapping)]
    if (
        admission != "confirmed"
        or not plan
        or any(item.get("status") not in TERMINAL for item in plan)
    ):
        return []
    experiment_id = str(experiment.get("experiment_id") or "")
    pictures = verdict_pictures(payload)
    random.Random(experiment_id).shuffle(pictures)
    made: list[str] = []
    root = folder / "fix_strength_index"
    for number, chunk in enumerate(_chunks(pictures, ITEMS_PER_SITTING), start=1):
        task_id = _task_id(_VERDICT_TASK, experiment_id, number)
        made.append(task_id)
        if (folder / f"{task_id}.json").exists():
            continue
        items = [
            Item(
                f"i{n:02d}",
                "c1",
                picture["cells"][0].image_ref,
                picture["cells"][0].sha256,
                tuple(picture["cells"]),
            )
            for n, picture in enumerate(chunk, start=1)
        ]
        spec_items = [
            {
                "item_id": item.item_id,
                "title": f"Picture {n}",
                "reference": picture["reference"],
                "clips": [{"clip_id": "c1", "label": "Fixed", "path": item.image_ref}],
            }
            for n, (item, picture) in enumerate(zip(items, chunk, strict=True), start=1)
        ]
        index_name = f"{task_id}.items.json"
        write_json(
            root / index_name,
            index_document(task_id, ROLE_VERDICT, experiment_id, store_root, items),
        )
        criteria = [
            {
                "criterion_id": CRITERION_FIXED,
                "label": "Is the problem fixed?",
                "type": "enum",
                "required": True,
                "options": _options(_FIXED_LABELS),
            },
            {
                "criterion_id": CRITERION_SAME,
                "label": "Is it still the same picture?",
                "type": "enum",
                "required": True,
                "options": _options(_SAME_LABELS),
            },
        ]
        register_rating_task(
            _registration(
                task_id,
                "Fix strength: how did the fix look?",
                _VERDICT_INSTRUCTIONS,
                root,
                criteria,
                spec_items,
                records,
                index_name,
            ),
            folder,
        )
    return made


def register_classification_sittings(
    pictures: Sequence[str | Path],
    region: str,
    folder: Path,
    records: Path,
    classes: Path,
    store_root: Path,
    *,
    name: str = "candidates",
) -> list[str]:
    """Register sittings that classify candidate source pictures (Fine, Minor or Major) for a face or hands study.

    A picture already classified (``classes``) or missing is left out; ``[]`` when none is left. Raises
    ``RatingSpecError`` when a registration is refused.
    """

    if region not in study.REGIONS:
        raise RatingSpecError(f"a classification covers {' or '.join(study.REGIONS)}")
    saved = read_classes(classes)
    todo: list[tuple[str, str]] = []
    for picture in pictures:
        path = Path(picture)
        digest = file_sha256(path) if path.is_file() else None
        if digest and digest not in saved and all(digest != known for _p, known in todo):
            todo.append((str(path), digest))
    random.Random(f"{region}:{name}").shuffle(todo)
    made: list[str] = []
    root = folder / "fix_strength_index"
    for number, chunk in enumerate(_chunks(todo, ITEMS_PER_SITTING), start=1):
        key = f"{region}:{name}:{','.join(digest for _p, digest in chunk)}"
        task_id = _task_id(_CLASSIFY_TASK, key, number)
        made.append(task_id)
        if (folder / f"{task_id}.json").exists():
            continue
        items = [
            Item(f"i{n:02d}", "c1", path, digest) for n, (path, digest) in enumerate(chunk, start=1)
        ]
        spec_items = [
            {
                "item_id": item.item_id,
                "title": f"Picture {n}",
                "clips": [{"clip_id": "c1", "label": "Picture", "path": item.image_ref}],
            }
            for n, item in enumerate(items, start=1)
        ]
        index_name = f"{task_id}.items.json"
        write_json(
            root / index_name,
            index_document(
                task_id, ROLE_CLASSIFY, "", store_root, items, classes=classes, region=region
            ),
        )
        criteria = [
            {
                "criterion_id": CRITERION_SEVERITY,
                "label": f"How bad is the {region}?",
                "type": "enum",
                "required": True,
                "options": _options(_SEVERITY_LABELS),
            },
            {
                "criterion_id": CRITERION_SUBTYPE,
                "label": "What kind of problem?",
                "type": "enum",
                "required": False,
                "options": _options(_SUBTYPE_LABELS),
            },
        ]
        register_rating_task(
            _registration(
                task_id,
                f"Fix strength: classify {region} problems",
                _CLASSIFY_INSTRUCTIONS,
                root,
                criteria,
                spec_items,
                records,
                index_name,
            ),
            folder,
        )
    return made


__all__ = [
    "ADAPTER",
    "INDEX_SCHEMA",
    "ITEMS_PER_SITTING",
    "RESULT_PATHS",
    "ROLE_CLASSIFY",
    "ROLE_VERDICT",
    "Cell",
    "Index",
    "Item",
    "apply",
    "check_identity",
    "check_registration",
    "current_answers",
    "index_document",
    "is_rated",
    "read_classes",
    "register_classification_sittings",
    "register_verdict_sittings",
    "verdict_pictures",
    "write_json",
]
