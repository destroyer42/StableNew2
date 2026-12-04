"""ADETAILER-STUDY (ADS-2): the ``fix_strength`` Learning study type, its frozen cells and its record kind.

The question is how strong an ADetailer face or hand fix should be. The study is built like the Two-Axis Grid: the
cells are *source x one varied setting* (Denoise Strength, Steps or CFG Scale), every source has one frozen seed, and
the whole study is one Preview and one atomic admission through Learning's own ``JobService.submit_njrs`` path. Each
cell is one ``ReprocessJobBuilder`` job (the compiler a Review or phone re-work uses): a localized-only ADetailer pass on
the owner's or a generated picture, with the pass settings of ``adetailer_contract.fix_study_pass`` held fixed.

Verdicts are two raw answers per fixed picture, kept as one ``learning_fix_strength_rating`` row each. No 1-5 score is
invented from them, and the recommendation engine, analytics and profile publication never read the kind.

Lessons of the ADS-1 pilot that this design applies where the ADETAILER-STUDY design leaves room:

* the second-seed arm runs at the strength that won the first round (``second_seed.value`` / ``second_seed.values``),
  not at an arm that is too weak to show anything;
* a second-seed arm is made for sources picked so that each severity and face size is represented, taken round-robin
  over the (severity, size class) groups;
* a severity with no small or no large region and a severity with fewer than 8 sources are *warnings*, not blocks;
* "no mask" and "mask differs" sources stay in the study but are left out of the counts.

Nothing here uses Tk, a network or a GPU. Real blocks (a checkpoint that is not SDXL, a missing or changed picture, a
second varied setting, a seed that is not fixed) are refusals.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from src.learning.experiment_freeze import (
    SECOND_SEED_OFFSET,
    apply_source_seed,
    freeze_source_seeds,
)
from src.learning.intelligence_contracts import digest
from src.learning.stage_capabilities import fix_strength_variables
from src.pipeline.adetailer_contract import FIX_STUDY_REGIONS, fix_study_keys, fix_study_pass
from src.pipeline.adetailer_localized import (
    LOCALIZED_ONLY,
    evidence_summary,
    execution_mode,
    find_record,
)

STUDY_TYPE = "fix_strength"
RECORD_KIND = "learning_fix_strength_rating"
CONTRACT = "fix_strength/1"
#: The experiment-id prefix of a study made through the phone/PC preparation path.
ID_PREFIX = "fixstr-"
#: Variants carry their evidence here (``variant.execution_metadata``).
EVIDENCE_KEY = "fix_strength"

REGIONS = FIX_STUDY_REGIONS
SEVERITIES = ("minor", "major")
SIZE_CLASSES = ("small", "large")
SUBTYPES = (
    "eyes",
    "skin_blur",
    "asymmetry",
    "malformed_face",
    "finger_count",
    "malformed_hand",
    "other",
)
ROLE_GRID, ROLE_SECOND = "grid", "second_seed"

DENOISE, STEPS, CFG = "Denoise Strength", "Steps", "CFG Scale"
#: label -> (short name, short key, minimum, maximum, whole numbers only). Bounds are the pinned extension's schema.
VARIED: Mapping[str, tuple[str, str, float, float, bool]] = {
    DENOISE: ("Denoise", "denoise", 0.0, 1.0, False),
    STEPS: ("Steps", "steps", 1, 150, True),
    CFG: ("CFG", "cfg", 1.0, 24.0, False),
}
DEFAULT_STEPS = 28
MIN_VALUES, MAX_VALUES = 2, 8
MAX_SOURCES = 60
MAX_TEXT = 16000
#: Design 5.3: sources per cell to report, and to propose a preset.
MIN_TO_REPORT, MIN_TO_PROPOSE = 6, 8
FIXED_ANSWERS = ("fixed", "partly", "not_fixed", "worse")
SAME_ANSWERS = ("yes", "slightly", "no")

_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
_SHA = re.compile(r"[0-9a-f]{64}")
_TOP_KEYS = frozenset(
    {"region", "family", "varied", "values", "fixed", "sources", "second_seed", "seeds"}
)
_SOURCE_KEYS = frozenset(
    {
        "source_id",
        "path",
        "sha256",
        "severity",
        "size_class",
        "subtype",
        "prompt",
        "negative",
        "origin",
    }
)
_MAX_BASE_SEED = (2**32) - 1 - SECOND_SEED_OFFSET


class FixStrengthRefused(ValueError):
    """A design or a frozen study that cannot be used; the message says what to change."""


def _refuse(message: str) -> FixStrengthRefused:
    return FixStrengthRefused(message)


# ------------------------------------------------------------------------------------------------ the design


@dataclass(frozen=True)
class Design:
    """The authored study, validated: one region, one varied setting, its values and the sources."""

    region: str
    family: str
    varied: str
    values: tuple[float | int, ...]
    #: Held-fixed values of the settings that are not varied (``CFG Scale`` may be absent: the recipe's own).
    fixed: Mapping[str, float | int]
    sources: tuple[Mapping[str, Any], ...]
    seeds: Mapping[str, int]
    second_count: int = 0
    second_value: float | int | None = None
    second_values: Mapping[str, float | int] | None = None


def _number(value: Any, label: str, *, whole: bool, low: float, high: float) -> float | int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _refuse(
            f"{label} must be one number; a study varies exactly one setting, so no setting may hold a list or text."
        )
    number = float(value)
    if (
        number != number
        or not low <= number <= high
        or (label != STEPS and number == low and low == 0.0)
    ):
        raise _refuse(f"{label} {value!r} is outside what ADetailer accepts ({low:g} to {high:g}).")
    if whole:
        if number != int(number):
            raise _refuse(f"{label} must be a whole number, not {value!r}.")
        return int(number)
    return round(number, 4)


def _bounds(label: str) -> dict[str, Any]:
    _short, _key, low, high, whole = VARIED[label]
    return {"label": label, "whole": whole, "low": low, "high": high}


def _checked_number(value: Any, label: str) -> float | int:
    return _number(value, label, **{k: v for k, v in _bounds(label).items() if k != "label"})


def parse_design(spec: Any) -> Design:
    """Validate an authored design. Raises :class:`FixStrengthRefused`; reads no file."""

    if not isinstance(spec, Mapping):
        raise _refuse("A fix-strength design is an object.")
    extra = sorted(set(spec) - _TOP_KEYS)
    if extra:
        raise _refuse(
            f"A fix-strength study varies one setting and holds the rest fixed; remove {', '.join(map(str, extra))}."
        )
    region = spec.get("region")
    if region not in REGIONS:
        raise _refuse(f"A fix-strength study covers {' or '.join(REGIONS)}, not {region!r}.")
    varied = spec.get("varied")
    if not isinstance(varied, str):
        raise _refuse("Only one setting may vary in a fix-strength study; name exactly one.")
    if varied not in VARIED or varied not in fix_strength_variables():
        raise _refuse(
            f"{varied!r} cannot be varied. Choose one of {', '.join(fix_strength_variables())}."
        )

    raw_values = spec.get("values")
    if not isinstance(raw_values, Sequence) or isinstance(raw_values, str):
        raise _refuse("values must be a list of numbers for the one varied setting.")
    values = [_checked_number(value, varied) for value in raw_values]
    if len(set(values)) != len(values):
        raise _refuse("The tested values repeat.")
    if not MIN_VALUES <= len(values) <= MAX_VALUES:
        raise _refuse(f"Test {MIN_VALUES} to {MAX_VALUES} values of {varied}.")

    fixed_in = spec.get("fixed") or {}
    if not isinstance(fixed_in, Mapping):
        raise _refuse("fixed must name the settings that are held fixed.")
    fixed: dict[str, float | int] = {}
    for label, value in fixed_in.items():
        if label not in VARIED:
            raise _refuse(f"{label!r} is not a setting this study holds fixed.")
        if label == varied:
            raise _refuse(f"{varied} is the varied setting; it cannot also be held at one value.")
        fixed[label] = _checked_number(value, label)
    if varied != STEPS:
        fixed.setdefault(STEPS, DEFAULT_STEPS)
    if varied != DENOISE and DENOISE not in fixed:
        raise _refuse(f"Name the {DENOISE} to hold fixed while {varied} varies.")

    sources_in = spec.get("sources")
    if not isinstance(sources_in, Sequence) or isinstance(sources_in, str) or not sources_in:
        raise _refuse("Choose at least one source picture.")
    if len(sources_in) > MAX_SOURCES:
        raise _refuse(f"A study has at most {MAX_SOURCES} sources.")
    sources: list[dict[str, Any]] = []
    for raw in sources_in:
        sources.append(_source(raw))
    ids = [source["source_id"] for source in sources]
    if len(set(ids)) != len(ids):
        raise _refuse("A source id repeats.")

    seeds_in = spec.get("seeds") or {}
    if not isinstance(seeds_in, Mapping):
        raise _refuse("seeds must map a source id to one fixed seed.")
    seeds: dict[str, int] = {}
    for source_id, seed in seeds_in.items():
        if source_id not in ids:
            raise _refuse(f"A seed is given for {source_id!r}, which is not a source.")
        if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= _MAX_BASE_SEED:
            raise _refuse(
                f"Every source needs one fixed seed from 0 to {_MAX_BASE_SEED}; {source_id!r} has {seed!r}."
            )
        seeds[str(source_id)] = seed

    count, value, by_severity = 0, None, None
    second = spec.get("second_seed")
    if second is not None:
        if not isinstance(second, Mapping) or set(second) - {"count", "value", "values"}:
            raise _refuse("second_seed has count and one of value or values.")
        raw_count = second.get("count")
        if (
            isinstance(raw_count, bool)
            or not isinstance(raw_count, int)
            or not 1 <= raw_count <= len(sources)
        ):
            raise _refuse("second_seed.count must be a whole number of sources, at least 1.")
        count = raw_count
        if ("value" in second) == ("values" in second):
            raise _refuse(
                f"Name the {varied} for the second-seed arms: the strength that won the first round."
            )
        if "value" in second:
            value = _checked_number(second["value"], varied)
        else:
            raw_by = second["values"]
            if not isinstance(raw_by, Mapping) or set(raw_by) - set(SEVERITIES) or not raw_by:
                raise _refuse("second_seed.values maps minor and major to one value each.")
            by_severity = {key: _checked_number(item, varied) for key, item in raw_by.items()}
            missing = {s["severity"] for s in sources} - set(by_severity)
            if missing:
                raise _refuse(f"second_seed.values has no value for {', '.join(sorted(missing))}.")
    family = str(spec.get("family") or "").strip()
    if len(family) > 80:
        raise _refuse("family is too long.")
    return Design(
        region=str(region),
        family=family,
        varied=varied,
        values=tuple(sorted(values)),
        fixed=fixed,
        sources=tuple(sources),
        seeds=seeds,
        second_count=count,
        second_value=value,
        second_values=by_severity,
    )


def _source(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping) or set(raw) - _SOURCE_KEYS:
        raise _refuse(f"A source has only {', '.join(sorted(_SOURCE_KEYS))}.")
    source_id = raw.get("source_id")
    if not isinstance(source_id, str) or not _ID.fullmatch(source_id):
        raise _refuse(f"A source id is 1 to 40 of letters, digits, - and _, not {source_id!r}.")
    path = raw.get("path")
    if not isinstance(path, str) or not path.strip():
        raise _refuse(f"Source {source_id} has no picture file.")
    sha = raw.get("sha256")
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise _refuse(
            f"Source {source_id} has no SHA-256; a source is bound to its picture's bytes."
        )
    severity = raw.get("severity")
    if severity not in SEVERITIES:
        raise _refuse(f"Source {source_id}: severity is {' or '.join(SEVERITIES)}.")
    size = raw.get("size_class")
    if size is not None and size not in SIZE_CLASSES:
        raise _refuse(f"Source {source_id}: size_class is {' or '.join(SIZE_CLASSES)}.")
    subtype = raw.get("subtype")
    if subtype is not None and subtype not in SUBTYPES:
        raise _refuse(f"Source {source_id}: unknown sub-type {subtype!r}.")
    texts: dict[str, str] = {}
    for name in ("prompt", "negative"):
        text = raw.get(name, "")
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            raise _refuse(
                f"Source {source_id}: {name} must be text of at most {MAX_TEXT} characters."
            )
        texts[name] = text
    if not texts["prompt"].strip():
        raise _refuse(f"Source {source_id} has no prompt; the re-work uses the picture's own.")
    return {
        "source_id": source_id,
        "path": path,
        "sha256": sha,
        "severity": severity,
        "size_class": size,
        "subtype": subtype,
        "origin": str(raw.get("origin") or "")[:40],
        **texts,
    }


# ------------------------------------------------------------------------------------------------ cells


def _fmt(value: float | int) -> str:
    return (
        str(int(value))
        if float(value).is_integer() and not isinstance(value, float)
        else format(float(value), "g")
    )


def cell_label(source_id: str, varied: str, value: float | int, role: str = ROLE_GRID) -> str:
    """The unique ``param_value`` of one cell: ``"<source id> | Denoise 0.5"`` (``" | 2nd seed"`` for a second seed)."""

    label = f"{source_id} | {VARIED[varied][0]} {_fmt(value)}"
    return label + (" | 2nd seed" if role == ROLE_SECOND else "")


def cell_id(experiment_id: str, source_id: str, varied: str, value: float | int, role: str) -> str:
    return digest([experiment_id, source_id, varied, _fmt(value), role])[:16]


def second_seed_sources(design: Design) -> list[str]:
    """Source ids that get a second-seed arm: round-robin over (severity, size class) groups in digest order.

    Sorting a group by the digest of the source id (never by when it was added or by its strength) keeps the pick
    independent of any outcome; taking one from each group in turn is the pilot's lesson that each severity needs both
    small and large regions represented.
    """

    if not design.second_count:
        return []
    groups: dict[tuple[str, str], list[str]] = {}
    for source in design.sources:
        key = (str(source["severity"]), str(source["size_class"] or "unknown"))
        groups.setdefault(key, []).append(str(source["source_id"]))
    for members in groups.values():
        members.sort(key=lambda source_id: hashlib.sha256(source_id.encode()).hexdigest())
    chosen: list[str] = []
    queues = [groups[key] for key in sorted(groups)]
    while len(chosen) < design.second_count and any(queues):
        for queue in queues:
            if queue and len(chosen) < design.second_count:
                chosen.append(queue.pop(0))
    return chosen


def second_value_for(design: Design, severity: str) -> float | int:
    if design.second_value is not None:
        return design.second_value
    assert design.second_values is not None
    return design.second_values[severity]


def build_cells(
    design: Design, experiment_id: str, seeds: Mapping[str, Mapping[str, int]]
) -> list[dict[str, Any]]:
    """Every cell in a fixed order: each source's grid values ascending, then the second-seed arms."""

    cells: list[dict[str, Any]] = []
    for source in design.sources:
        source_id = str(source["source_id"])
        for value in design.values:
            cells.append(
                {
                    "cell_id": cell_id(experiment_id, source_id, design.varied, value, ROLE_GRID),
                    "label": cell_label(source_id, design.varied, value),
                    "source_id": source_id,
                    "value": value,
                    "role": ROLE_GRID,
                    "seed": seeds[source_id]["seed"],
                }
            )
    by_id = {str(s["source_id"]): s for s in design.sources}
    for source_id in second_seed_sources(design):
        value = second_value_for(design, str(by_id[source_id]["severity"]))
        cells.append(
            {
                "cell_id": cell_id(experiment_id, source_id, design.varied, value, ROLE_SECOND),
                "label": cell_label(source_id, design.varied, value, ROLE_SECOND),
                "source_id": source_id,
                "value": value,
                "role": ROLE_SECOND,
                "seed": seeds[source_id]["second_seed"],
            }
        )
    labels = [cell["label"] for cell in cells]
    if len(set(labels)) != len(labels):
        raise _refuse(
            "Two cells would have the same name; a second-seed value must not repeat a source."
        )
    return cells


def design_warnings(design: Design) -> list[str]:
    """What the owner should know before queueing. Warn, don't block (N1): none of these refuses the study."""

    notes: list[str] = []
    for severity in SEVERITIES:
        members = [s for s in design.sources if s["severity"] == severity]
        if not members:
            continue
        if len(members) < MIN_TO_PROPOSE:
            notes.append(
                f"{severity.capitalize()}: {len(members)} source(s); {MIN_TO_REPORT} are needed to report "
                f"counts and {MIN_TO_PROPOSE} to propose a preset."
            )
        sizes = {s["size_class"] for s in members if s["size_class"]}
        if not sizes:
            notes.append(
                f"{severity.capitalize()}: no source has a size class, so small and large regions "
                "cannot be compared."
            )
        elif sizes != set(SIZE_CLASSES):
            notes.append(
                f"{severity.capitalize()}: only {'/'.join(sorted(sizes))} regions are present; "
                "severity and region size go together, so add the other size to separate them."
            )
    if design.second_count and design.second_count < min(4, len(design.sources)):
        notes.append("Fewer than 4 second-seed arms; a seed check needs at least 4 sources.")
    return notes


# ------------------------------------------------------------------------------------------------ freezing


def file_sha256(path: str | Path) -> str | None:
    from src.review.review_evidence import file_sha256 as _sha

    return _sha(path)


def source_changed(source: Mapping[str, Any]) -> str:
    """Why a frozen source can no longer be used (a missing or changed picture), else ``""``."""

    path = Path(str(source["path"]))
    if not path.is_file():
        return f"Source {source['source_id']}: its picture is missing. Rebuild Preview."
    if file_sha256(path) != source["sha256"]:
        return f"Source {source['source_id']}: its picture changed since it was chosen. Rebuild Preview."
    return ""


def frozen_sources(design: Design, seeds: Mapping[str, Mapping[str, int]]) -> list[dict[str, Any]]:
    """The design's sources with their seeds, each verified against its file (refused when missing or changed)."""

    frozen = []
    for source in design.sources:
        problem = source_changed(source)
        if problem:
            raise _refuse(problem)
        source_seeds = seeds[str(source["source_id"])]
        frozen.append(
            {
                **source,
                "bytes": Path(str(source["path"])).stat().st_size,
                "seed": source_seeds["seed"],
                "second_seed": source_seeds["second_seed"],
            }
        )
    return frozen


def baseline_recipe(baseline: Mapping[str, Any]) -> dict[str, Any]:
    """The checkpoint recipe the pass runs with: sampler and scheduler (and CFG, VAE, clip skip) of the baseline."""

    section = baseline.get("txt2img") or {}
    recipe = {
        "model": str(section.get("model") or ""),
        "vae": str(section.get("vae") or ""),
        "sampler": str(section.get("sampler_name") or ""),
        "scheduler": str(section.get("scheduler") or ""),
        "cfg_scale": section.get("cfg_scale"),
        "clip_skip": section.get("clip_skip"),
    }
    missing = [name for name in ("model", "sampler", "scheduler") if not recipe[name]]
    if missing:
        raise _refuse(
            f"The baseline recipe has no {', '.join(missing)}; the study runs with the checkpoint's own."
        )
    return recipe


def freeze_study(
    design: Design,
    baseline: Mapping[str, Any],
    experiment_id: str,
    *,
    extra_warnings: Sequence[str] = (),
) -> dict[str, Any]:
    """The frozen study block of the snapshot: settings, sources, seeds and cells (nothing is compiled here)."""

    recipe = baseline_recipe(baseline)
    settings = dict(design.fixed)
    if design.varied != CFG:
        cfg = recipe["cfg_scale"]
        if cfg is None:
            raise _refuse("The baseline recipe has no CFG Scale to hold fixed.")
        settings[CFG] = _checked_number(cfg, CFG)
    seeds = freeze_source_seeds(
        {str(s["source_id"]): str(s["sha256"]) for s in design.sources},
        preserved={key: {"seed": value} for key, value in design.seeds.items()},
    )
    sources = frozen_sources(design, seeds)
    cells = build_cells(design, experiment_id, seeds)
    block: dict[str, Any] = {
        "contract": CONTRACT,
        "region": design.region,
        "family": design.family,
        "varied": design.varied,
        "values": list(design.values),
        "settings": settings,
        "recipe": recipe,
        "pass": fix_study_pass(design.region),
        "sources": sources,
        "cells": cells,
        "second_seed": (
            {
                "count": design.second_count,
                "sources": second_seed_sources(design),
                "value": design.second_value,
                "values": dict(design.second_values) if design.second_values else None,
            }
            if design.second_count
            else None
        ),
        "warnings": [*design_warnings(design), *extra_warnings],
    }
    block["digest"] = digest(block)
    return block


def check_frozen(block: Mapping[str, Any]) -> None:
    """Refuse a frozen study block whose digest no longer matches (tampered or corrupt)."""

    body = {key: value for key, value in block.items() if key != "digest"}
    if block.get("contract") != CONTRACT or digest(body) != block.get("digest"):
        raise _refuse("The frozen fix-strength study is corrupt. Rebuild Preview.")


def frozen_cell(block: Mapping[str, Any], label: Any) -> dict[str, Any]:
    for cell in block["cells"]:
        if cell["label"] == label:
            return dict(cell)
    raise _refuse("A variant is outside the frozen fix-strength study.")


def frozen_source(block: Mapping[str, Any], source_id: str) -> dict[str, Any]:
    for source in block["sources"]:
        if source["source_id"] == source_id:
            return dict(source)
    raise _refuse("A cell names a source that is not in the frozen study.")


# ------------------------------------------------------------------------------------------------ the target


def require_target(policy: Any, baseline: Mapping[str, Any]) -> Any:
    """Raise for a real block; return the N1b SDXL target (run with ``target.policy``, freeze ``target.warnings``).

    Z-Image (OD-A8) and every other non-SDXL family are refused: ADetailer on an existing picture has not been
    confirmed for them, and the ADS-1 pilot measured SDXL only.
    """

    from src.image_backends.sdxl_target import OP_ADETAILER
    from src.learning.sdxl_study_target import study_target

    name = str(getattr(policy, "display_name", "") or "").lower().replace("-", "").replace("_", "")
    if "zimage" in name.replace(" ", ""):
        raise _refuse(
            "Z-Image is not supported by the fix-strength study: ADetailer on an existing Z-Image picture "
            "is not confirmed here. Select an SDXL checkpoint."
        )
    target = study_target(
        policy, baseline, operation=OP_ADETAILER, feature="Fix Strength"
    ).require()
    if any(
        bool((section.get("prompt_optimizer") or {}).get("enabled"))
        for section in (baseline, baseline.get("txt2img") or {})
    ):
        raise _refuse(
            "Disable the prompt optimizer in the independent Learning baseline before Preview."
        )
    return target


# ------------------------------------------------------------------------------------------------ compiling


def cell_config(
    block: Mapping[str, Any],
    source: Mapping[str, Any],
    cell: Mapping[str, Any],
    baseline: Mapping[str, Any],
) -> dict[str, Any]:
    """The configuration of one cell's job: the held-fixed pass block, the cell's value and the source's seed."""

    keys = fix_study_keys(block["region"])
    values = dict(block["settings"])
    values[block["varied"]] = cell["value"]
    recipe = block["recipe"]
    section = dict(block["pass"])
    section.update(
        {
            keys["denoise"]: float(values[DENOISE]),
            keys["steps"]: int(values[STEPS]),
            keys["cfg"]: float(values[CFG]),
            keys["sampler"]: recipe["sampler"],
            keys["scheduler"]: recipe["scheduler"],
            "sampler_name": recipe["sampler"],
            "scheduler": recipe["scheduler"],
        }
    )
    txt2img: dict[str, Any] = {}
    if recipe.get("clip_skip") is not None:
        txt2img["clip_skip"] = recipe["clip_skip"]
    config: dict[str, Any] = {
        "adetailer": section,
        "txt2img": txt2img,
        "pipeline": {
            "apply_global_negative_txt2img": False,
            "apply_global_positive_txt2img": False,
        },
    }
    # The runner reads a frozen seed from ``txt2img.seed`` (Learning's frozen seed policy).
    apply_source_seed(config, {"seed": cell["seed"]})
    if baseline.get("backend_options"):
        config["backend_options"] = copy.deepcopy(dict(baseline["backend_options"]))
    return config


def projection(record: Any) -> dict[str, Any]:
    """Executable inputs only (no identity, location or Learning labels): what two cells may differ in."""

    from src.pipeline.njr_core_v26 import thaw_json

    return {
        "config": thaw_json(record.workload.config),
        "positive": record.positive_prompt,
        "negative": record.negative_prompt,
        "inputs": [str(path) for path in getattr(record.workload, "input_image_paths", ())],
        "stages": [stage.to_dict() for stage in record.stage_chain if stage.enabled],
        "seed": record.seed,
        "backend_options": thaw_json(record.workload.backend_options),
    }


def requested_seed(record: Any) -> int | None:
    """The seed the runner will request (``record.seed``, then ``txt2img.seed``, then ``seed``)."""

    config = projection(record)["config"]
    for value in (record.seed, (config.get("txt2img") or {}).get("seed"), config.get("seed")):
        if value is not None:
            return int(value)
    return None


def materialize(controller: Any, experiment: Any, snapshot: Mapping[str, Any], variant: Any) -> Any:
    """Compile one cell into the canonical NJR (an ADetailer-only re-work of its source, ``source="learning"``)."""

    import uuid

    from src.pipeline.job_models_v2 import LearningJobContext
    from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem

    block = snapshot[STUDY_TYPE]
    check_frozen(block)
    cell = frozen_cell(block, variant.param_value)
    source = frozen_source(block, cell["source_id"])
    problem = source_changed(source)
    if problem:
        raise _refuse(problem)
    baseline = snapshot["baseline_config"]
    config = cell_config(block, source, cell, baseline)
    index = list(snapshot["variant_values"]).index(variant.param_value)
    total = len(snapshot["variant_values"])
    frozen_experiment = replace(
        experiment,
        stage="adetailer",
        variable_under_test=block["varied"],
        images_per_value=1,
        prompt_text="",
    )
    metadata = controller._build_learning_metadata(
        experiment=frozen_experiment,
        variant=variant,
        stage_name="adetailer",
        final_config=config,
    )
    metadata[STUDY_TYPE] = {
        "contract": CONTRACT,
        "cell_id": cell["cell_id"],
        "role": cell["role"],
        "source_id": source["source_id"],
        "source_sha256": source["sha256"],
        "region": block["region"],
        "varied": block["varied"],
        "value": cell["value"],
        "digest": block["digest"],
    }
    variant.executed_config = copy.deepcopy(config)
    recipe = block["recipe"]
    item = ReprocessSourceItem(
        input_image_path=str(source["path"]),
        prompt=str(source["prompt"]),
        negative_prompt=str(source["negative"]),
        model=recipe["model"],
        vae=recipe["vae"] or None,
        config=config,
    )
    job_id = f"learning_{snapshot['experiment_id']}_{uuid.uuid4().hex}"
    builder = ReprocessJobBuilder(id_fn=lambda: job_id)  # type: ignore[no-untyped-call]
    plan = builder.build_grouped_reprocess_jobs(
        items=[item],
        stages=["adetailer"],
        pack_name=f"learning_{experiment.name}",
        source="learning",
        output_dir=str(controller._resolve_learning_output_dir(baseline) or "output"),
        extra_metadata_builder=lambda _chunk, _output: metadata,
    )
    if len(plan.jobs) != 1:
        raise _refuse("A fix-strength cell compiled to more than one job.")
    record = plan.jobs[0]
    context = LearningJobContext(
        experiment_id=experiment.experiment_id,
        experiment_name=experiment.name,
        variant_index=index,
        variable_under_test=block["varied"],
        variant_value=variant.param_value,
    )
    from src.pipeline.njr_compiler import NjrDerivation, derive_njr

    # The same identity with its provenance labelled for this variant (the one boundary that re-assembles a record).
    labelled = replace(
        record.provenance,
        variant_index=index,
        variant_total=total,
        learning_context=context,
    )
    return derive_njr(record, NjrDerivation(job_id=record.job_id, provenance=labelled))


def _allowed_keys(
    block: Mapping[str, Any], reference: Mapping[str, Any], cell: Mapping[str, Any]
) -> set[str]:
    keys = fix_study_keys(block["region"])
    allowed: set[str] = set()
    if cell["value"] != reference["value"]:
        allowed |= {
            DENOISE: {keys["denoise"], "denoising_strength"},
            STEPS: {keys["steps"], "steps"},
            CFG: {keys["cfg"], "cfg_scale"},
        }[block["varied"]]
    if cell["seed"] != reference["seed"]:
        allowed.add("seed")
    return allowed


def _leaves(node: Any, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], Any]:
    if isinstance(node, Mapping) and node:
        return {
            k: v for key, item in node.items() for k, v in _leaves(item, (*path, str(key))).items()
        }
    if isinstance(node, list) and node:
        return {
            k: v for i, item in enumerate(node) for k, v in _leaves(item, (*path, str(i))).items()
        }
    return {path: node}


def verify_cells(block: Mapping[str, Any], pairs: Sequence[tuple[Mapping[str, Any], Any]]) -> None:
    """The Preview check (design 6.1): refuse every cell unless each record is ``localized_only``, carries its frozen
    seed, and differs from its source's first cell only in the one varied value (and, for a second seed, the seed)."""

    first: dict[str, tuple[Mapping[str, Any], dict[tuple[str, ...], Any]]] = {}
    for cell, record in pairs:
        name = cell["label"]
        stages = [stage for stage in record.stage_chain if stage.enabled]
        if [stage.stage_type for stage in stages] != ["adetailer"]:
            raise _refuse(f"{name}: not an ADetailer-only job.")
        stage = stages[0].to_dict()
        merged = {**stage, **(stage.get("extra") or {})}
        if execution_mode(merged) != LOCALIZED_ONLY:
            raise _refuse(f"{name}: ADetailer would not run localized_only.")
        if requested_seed(record) != cell["seed"]:
            raise _refuse(
                f"{name}: the frozen seed is not in the record; every source needs one fixed seed."
            )
        leaves = _leaves(projection(record))
        source_id = cell["source_id"]
        if source_id not in first:
            first[source_id] = (cell, leaves)
            continue
        reference, expected = first[source_id]
        allowed = _allowed_keys(block, reference, cell)
        differing = {
            path
            for path in leaves.keys() | expected.keys()
            if leaves.get(path) != expected.get(path)
        }
        stray = sorted(".".join(path) for path in differing if not path or path[-1] not in allowed)
        if stray:
            raise _refuse(
                f"{name}: differs from {reference['label']} in {stray}; only {block['varied']} may vary."
            )


def compiled_plan(records: Sequence[tuple[Mapping[str, Any], Any]]) -> list[dict[str, str]]:
    return [
        {"label": cell["label"], "input_digest": digest(projection(record))}
        for cell, record in records
    ]


# ------------------------------------------------------------------------------------------------ completion


def interpret_completion(
    variant: Any, snapshot: Mapping[str, Any], result: Mapping[str, Any]
) -> None:
    """Read one finished job's localized record into the variant (the study's completion evidence).

    A cell is *controlled* when its pass ran ``localized_only`` with preservation verified, whatever the mask found: a
    source with no mask is still evidence (it is left out of the counts). A job without the record is uncontrolled.
    """

    block = snapshot.get(STUDY_TYPE) or {}
    cell = frozen_cell(block, variant.param_value) if block else {}
    found = find_record(result)
    meta = dict(getattr(variant, "execution_metadata", {}) or {})
    reason = ""
    evidence: dict[str, Any] = {}
    if found is None:
        reason = "localized_record_missing"
    else:
        stage, record = found
        evidence = evidence_summary(record)
        if evidence["execution_mode"] != LOCALIZED_ONLY:
            reason = "not_localized_only"
        elif not evidence["preservation_verified"]:
            reason = "preservation_unverified"
        evidence["output_path"] = (
            str(stage.get("path") or "") if evidence["output_pixel_sha256"] else ""
        )
    controlled = not reason
    meta.update(
        {
            "controlled_evidence_valid": controlled,
            "variable_validation_reason": reason or "valid",
            "seed_validation_reason": "valid",
            "requested_seed": cell.get("seed"),
            "requested_sample_count": 1,
            "actual_all_seeds": [],
            EVIDENCE_KEY: {
                **evidence,
                "cell_id": cell.get("cell_id", ""),
                "role": cell.get("role", ""),
                "source_id": cell.get("source_id", ""),
            },
        }
    )
    variant.execution_metadata = meta
    variant.status = "completed" if controlled else "uncontrolled"


def rateable(variant: Any) -> bool:
    """A completed cell that has a fixed picture of its own to judge (a mask, a sampled pass, a published file)."""

    evidence = (getattr(variant, "execution_metadata", {}) or {}).get(EVIDENCE_KEY) or {}
    return bool(
        getattr(variant, "status", "") == "completed"
        and evidence.get("mask_count")
        and evidence.get("output_pixel_sha256")
        and evidence.get("output_path")
    )


# ------------------------------------------------------------------------------------------------ the row


def rating_record(
    snapshot: Mapping[str, Any],
    variant: Any,
    *,
    answers: Mapping[str, str],
    image_ref: str,
    artifact_sha256: str,
    experiment_name: str = "",
) -> Any:
    """One ``learning_fix_strength_rating`` row: raw answers and the facts of the pass, no 1-5 score.

    ``experiment_id``, ``job_id`` and ``image_path`` are the identity strings the evidence readers key a row by.
    """

    from src.learning.learning_record import LearningRecord

    fixed, same = answers.get("fixed"), answers.get("same")
    if fixed not in FIXED_ANSWERS or same not in SAME_ANSWERS:
        raise _refuse("A fix-strength verdict has one answer to each of the two questions.")
    block = snapshot[STUDY_TYPE]
    cell = frozen_cell(block, variant.param_value)
    source = frozen_source(block, cell["source_id"])
    evidence = dict((variant.execution_metadata or {}).get(EVIDENCE_KEY) or {})
    config = cell_config(block, source, cell, snapshot["baseline_config"])
    experiment_id = str(snapshot["experiment_id"])
    settings = dict(block["settings"])
    settings[block["varied"]] = cell["value"]
    recipe = block["recipe"]

    def primary(_config: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "model": recipe["model"],
            "sampler": recipe["sampler"],
            "scheduler": recipe["scheduler"],
            "steps": settings[STEPS],
            "cfg_scale": settings[CFG],
        }

    facts = {
        "contract": CONTRACT,
        "study_id": experiment_id,
        "family": block["family"],
        "checkpoint": dict(snapshot.get("model_identity") or {}),
        "region": block["region"],
        "severity": source["severity"],
        "size_class": source["size_class"],
        "subtype": source["subtype"],
        "source_id": source["source_id"],
        "source_sha256": source["sha256"],
        "role": cell["role"],
        "pass_settings": config["adetailer"],
        "varied": block["varied"],
        "varied_value": cell["value"],
        "settings": settings,
        "seed": cell["seed"],
        "answers": {"fixed": fixed, "same": same},
        "mask": {
            "count": evidence.get("mask_count"),
            "pixels": evidence.get("mask_pixels"),
            "fraction": evidence.get("mask_fraction"),
            "authorized_fraction": evidence.get("authorized_fraction"),
            "signature": evidence.get("mask_signature"),
        },
        "changed_pixels": evidence.get("changed_pixels"),
        "output_pixel_sha256": evidence.get("output_pixel_sha256"),
        "job_id": variant.job_id,
        "artifact_sha256": artifact_sha256,
    }
    return LearningRecord.from_pipeline_context(
        base_config={},
        variant_configs=[config["adetailer"]],
        randomizer_mode="fix_strength",
        randomizer_plan_size=1,
        extract_primary=primary,
        metadata={
            "record_kind": RECORD_KIND,
            "study_type": STUDY_TYPE,
            "source": "fix_strength_sitting",
            "experiment_id": experiment_id,
            "experiment_name": experiment_name,
            "variable_under_test": block["varied"],
            "variant_value": variant.param_value,
            "variant_id": variant.variant_id,
            "job_id": str(variant.job_id),
            "image_path": str(image_ref),
            "artifact_sha256": artifact_sha256,
            "fix_strength": facts,
        },
    )


# ------------------------------------------------------------------------------------------------ the draft


def fix_strength_payload(
    spec: Mapping[str, Any],
    baseline: Mapping[str, Any],
    *,
    name: str = "",
    description: str = "",
) -> dict[str, Any]:
    """The Learning draft of a fix-strength study, in the shape the Experiment Library saves (nothing is frozen yet).

    ``baseline`` is the checkpoint's txt2img recipe (a ``PictureRecipe.baseline``): model, VAE, sampler, scheduler, CFG
    and size. The design is validated here, so a malformed one never reaches the Library.
    """

    from src.gui.learning_state import LearningExperiment, LearningState
    from src.learning import baseline_authoring as authoring

    design = parse_design(spec)
    identity = (
        ID_PREFIX
        + digest({"spec": json.loads(json.dumps(spec, default=str)), "baseline": baseline})[:32]
    )
    recipe_baseline = copy.deepcopy(dict(baseline))
    seeds = freeze_source_seeds({str(s["source_id"]): str(s["sha256"]) for s in design.sources})
    first = str(design.sources[0]["source_id"])
    section = recipe_baseline.setdefault("txt2img", {})
    section.setdefault("seed", seeds[first]["seed"])
    authored = authoring.new_authoring(authoring.ORIGIN_LEARNING, source="fix_strength")
    title = name or f"Fix strength: {design.region} {design.varied}"
    state = LearningState()
    state.baseline_draft = {"config": copy.deepcopy(recipe_baseline), "authoring": authored}
    state.current_experiment = LearningExperiment(
        name=title,
        experiment_id=identity,
        description=description
        or f"How strong should a {design.region} fix be? One setting ({design.varied}) varies per source.",
        baseline_config=copy.deepcopy(recipe_baseline),
        baseline_authoring=copy.deepcopy(authored),
        prompt_text="",
        stage="adetailer",
        variable_under_test=design.varied,
        values=[],
        images_per_value=1,
        metadata={
            "study_type": STUDY_TYPE,
            "prompt_source": "custom",
            STUDY_TYPE: json.loads(json.dumps(spec, default=str)),
        },
    )
    payload = state.to_dict()
    payload.update(workflow_state="designing", learning_enabled=True, resume_schema_version=1)
    return payload


__all__ = [
    "CFG",
    "CONTRACT",
    "DENOISE",
    "EVIDENCE_KEY",
    "FIXED_ANSWERS",
    "ID_PREFIX",
    "MIN_TO_PROPOSE",
    "MIN_TO_REPORT",
    "RECORD_KIND",
    "REGIONS",
    "ROLE_GRID",
    "ROLE_SECOND",
    "SAME_ANSWERS",
    "SEVERITIES",
    "SIZE_CLASSES",
    "STEPS",
    "STUDY_TYPE",
    "SUBTYPES",
    "VARIED",
    "Design",
    "FixStrengthRefused",
    "build_cells",
    "cell_config",
    "cell_id",
    "cell_label",
    "check_frozen",
    "compiled_plan",
    "design_warnings",
    "fix_strength_payload",
    "freeze_study",
    "frozen_cell",
    "frozen_source",
    "interpret_completion",
    "materialize",
    "parse_design",
    "projection",
    "rateable",
    "rating_record",
    "require_target",
    "requested_seed",
    "second_seed_sources",
    "source_changed",
    "verify_cells",
]
