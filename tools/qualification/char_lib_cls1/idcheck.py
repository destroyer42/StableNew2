"""ID-COLOUR: the colour report and the blind phone sitting of the InstantID colour check (reads finished pictures only; no GPU).

The check runs the screen's A3 (InstantID, no OpenPose) again on four of the screen's pictures with a different CFG, adapter
weight, keypoints weight or keypoints guidance end per variant (``plan_idcheck.json``). Variant ``V0`` is the screen's own A3
picture of the same case (reused from the screen's run folder, never regenerated) and the control is the screen's A0 picture of
the same character and case (same seed). Nothing here writes into the screen's folder.

``build_report`` measures each picture (Lab chroma 95th percentile, share of near-white pixels, share of pixels with a crushed
channel, luma contrast, mean HSV saturation) and prints each variant's change against that control. ``build_sitting`` makes one
blind task in the review-gateway ``scores`` format: per case the reference picture and V0 to V4 under neutral names in a
shuffled order, four questions per picture; the key (which picture is which variant) stays beside the folder on this PC.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tools.qualification.char_lib_cls1 import plan as plan_mod
from tools.qualification.char_lib_cls1 import sittings

TASK_ID = "idcolour-check"
SEED = 20261208
#: The measures of the colour investigation, in table order: key -> (column, decimals).
MEASURES: dict[str, tuple[str, int]] = {
    "chroma_p95": ("Lab chroma p95", 1),
    "clip_hi": ("share >=0.99", 3),
    "crush_lo": ("share <=0.01", 3),
    "contrast": ("luma std", 3),
    "saturation": ("mean HSV sat", 3),
}
_UNIT_NAMES = {"identity": "adapter", "identity_keypoints": "keypoints"}
YES_PARTLY_NO = (("yes", "Yes"), ("partly", "Partly"), ("no", "No"))
YES_NO = (("yes", "Yes"), ("no", "No"))
COLOUR = (("yes", "Yes"), ("a_bit_off", "A bit off"), ("clearly_off", "Clearly off"))
QUESTIONS: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "same_person": ("Same person as the reference", YES_PARTLY_NO),
    "colour": ("Natural colour", COLOUR),
    "framing": ("Framing matches the shot asked for", YES_NO),
    "keep": ("Would keep for the library", YES_NO),
}
INSTRUCTIONS = (
    "Each item shows the reference picture and five pictures of the same scene. Judge every picture on its own: is it the same "
    "person, is the colour natural, does the framing match the shot asked for, and would you keep it for a library of this "
    "character? Do not look for which setting made it."
)


class CheckRefused(Exception):
    """The report or the sitting cannot be made from what is on disk; ``problems`` says each reason. Nothing was written."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


# ------------------------------------------------------------------ the measures

_SRGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ]
)
_D65 = np.array([0.95047, 1.0, 1.08883])
_REC709 = np.array([0.2126, 0.7152, 0.0722])


def lab_chroma(rgb: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """CIE Lab chroma (sqrt(a*^2 + b*^2), D65) of an ``(n, 3)`` array of sRGB values in 0 to 1."""

    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    xyz = (linear @ _SRGB_TO_XYZ.T) / _D65
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    a = 500 * (f[:, 0] - f[:, 1])
    b = 200 * (f[:, 1] - f[:, 2])
    return np.asarray(np.hypot(a, b))


def measure(path: Path) -> dict[str, float]:
    """The five colour measures of one picture (its pixels as sRGB; no profile is read or applied)."""

    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB"), dtype=np.float64).reshape(-1, 3) / 255.0
    top, bottom = rgb.max(axis=1), rgb.min(axis=1)
    saturation = np.divide(top - bottom, top, out=np.zeros_like(top), where=top > 0)
    return {
        "chroma_p95": float(np.percentile(lab_chroma(rgb), 95)),
        "clip_hi": float(np.mean(top >= 0.99)),
        "crush_lo": float(np.mean(bottom <= 0.01)),
        "contrast": float(np.std(rgb @ _REC709)),
        "saturation": float(np.mean(saturation)),
    }


# ------------------------------------------------------------------ the pictures of the check


def baseline_of(plan: Mapping[str, Any]) -> Mapping[str, Any]:
    return plan["check"]["baseline"]  # type: ignore[no-any-return]


def variant_labels(plan: Mapping[str, Any]) -> list[str]:
    """``V0`` (the screen's A3 picture) then the check's own variants, in plan order."""

    return [baseline_of(plan)["label"], *plan_mod.arms_of(plan)]


def screen_problems(plan: Mapping[str, Any], screen_dir: Path) -> list[str]:
    """Why the screen's run folder cannot be the baseline: it is another plan's, or a V0 or control picture is missing."""

    record_path = screen_dir / "screen.json"
    if not record_path.is_file():
        return [f"{screen_dir} holds no screen.json; the screen's run folder is the baseline"]
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if record.get("plan_digest") != plan["base"]["digest"]:
        return [
            f"{screen_dir} holds a run of another plan than the screen this check was written against"
        ]
    return []


def gather(
    plan: Mapping[str, Any], work: Path, screen_dir: Path
) -> tuple[dict[str, dict[tuple[str, str], Path]], dict[str, list[str]]]:
    """Each label's completed pictures by ``(character, case)``: the control and V0 from the screen, V1 on from ``work``.

    Also returns what is wrong, by label: a screen that is not the base plan's (under ``"screen"``) and each picture that is
    missing (under its label), so a caller can tell which gaps it can live with.
    """

    base = baseline_of(plan)
    found: dict[str, dict[tuple[str, str], Path]] = {}
    problems: dict[str, list[str]] = {"screen": screen_problems(plan, screen_dir)}

    def take(label: str, root: Path, arm: str) -> None:
        done = {
            str(row["job_id"]): Path(row["path"]) for row in sittings.completed_rows(root, [arm])
        }
        found[label], problems[label] = {}, []
        for job in plan_mod.jobs_of(plan, arm):
            if job.job_id in done:
                found[label][(job.character, job.case)] = done[job.job_id]
            else:
                problems[label].append(f"{label}: no completed picture {job.job_id} in {root}")

    take(base["control"], screen_dir, base["control"])
    take(base["label"], screen_dir, base["arm"])
    for arm in plan_mod.arms_of(plan):
        take(arm, work, arm)
    return found, problems


def baseline_problems(plan: Mapping[str, Any], screen_dir: Path) -> list[str]:
    """What is missing of the screen's V0 and control pictures (read-only; the check is not worth running without them)."""

    base = baseline_of(plan)
    problems = screen_problems(plan, screen_dir)
    for arm in (base["control"], base["arm"]):
        done = {str(row["job_id"]) for row in sittings.completed_rows(screen_dir, [arm])}
        problems += [
            f"{job.job_id} has no completed picture in {screen_dir}"
            for job in plan_mod.jobs_of(plan, arm)
            if job.job_id not in done
        ]
    return problems


# ------------------------------------------------------------------ the colour report


def settings_text(plan: Mapping[str, Any], label: str) -> str:
    """One line of what a variant changes: its CFG and each unit's weight and guidance end."""

    base = baseline_of(plan)
    if label == base["label"]:
        cfg, units = base["cfg_scale"], base["units"]
    else:
        cfg, units = plan_mod.cfg_scale_of(plan, label), plan["arms"][label]["identity_units"]
    parts = [
        f"{_UNIT_NAMES.get(u['modality'], u['modality'])} {u['weight']} (to {u['guidance_end']})"
        for u in units
    ]
    return f"CFG {cfg}; " + ", ".join(parts)


def build_report(
    plan: Mapping[str, Any],
    work: Path,
    screen_dir: Path,
    *,
    measurer: Callable[[Path], dict[str, float]] = measure,
) -> dict[str, Any]:
    """Measure every picture and its paired change against the screen's A0 control for the same character and case.

    The control and V0 pictures must all exist (the deltas need them); a variant picture that is not there yet is listed under
    ``missing`` and left out, so a half-finished run can still be read.
    """

    found, problems = gather(plan, work, screen_dir)
    base = baseline_of(plan)
    fatal = [p for label in ("screen", base["control"], base["label"]) for p in problems[label]]
    if fatal:
        raise CheckRefused(fatal)
    accept = float(plan["check"]["accept"]["chroma_p95_delta_max"])
    rows: list[dict[str, Any]] = []
    for character, case in plan_mod.cells_of(plan):
        cell = (character, case)
        control = measurer(found[base["control"]][cell])
        rows.append(
            {
                "label": base["control"],
                "character": character,
                "case": case,
                "settings": "control (the screen's A0)",
                "measures": control,
                "delta": None,
            }
        )
        for label in variant_labels(plan):
            if cell not in found[label]:
                continue
            values = measurer(found[label][cell])
            rows.append(
                {
                    "label": label,
                    "character": character,
                    "case": case,
                    "settings": settings_text(plan, label),
                    "measures": values,
                    "delta": {k: values[k] - control[k] for k in MEASURES},
                }
            )
    summary = []
    for label in variant_labels(plan):
        mine = [r for r in rows if r["label"] == label]
        if not mine:
            continue
        mean = {k: float(np.mean([r["measures"][k] for r in mine])) for k in MEASURES}
        delta = {k: float(np.mean([r["delta"][k] for r in mine])) for k in MEASURES}
        summary.append(
            {
                "label": label,
                "settings": settings_text(plan, label),
                "pictures": len(mine),
                "mean": mean,
                "mean_delta": delta,
                "chroma_within": sum(r["delta"]["chroma_p95"] <= accept for r in mine),
            }
        )
    return {
        "plan_digest": plan_mod.plan_digest(plan),
        "chroma_p95_delta_max": accept,
        "rows": rows,
        "summary": summary,
        "missing": [p for label, found_problems in problems.items() for p in found_problems],
    }


def _number(value: float, decimals: int, *, signed: bool = False) -> str:
    return f"{value:+.{decimals}f}" if signed else f"{value:.{decimals}f}"


def render_report(report: Mapping[str, Any]) -> str:
    """The report as Markdown tables: every picture with its change against the A0 control, then each variant's mean."""

    head = [
        "picture",
        "case",
        *(c for c, _d in MEASURES.values()),
        *(f"d {c}" for c, _d in MEASURES.values()),
    ]
    lines = [
        "Colour report: per picture, and its change against the screen's A0 control (same character and case).",
        "",
        "| " + " | ".join(head) + " |",
        "|" + "---|" * len(head),
    ]
    for row in report["rows"]:
        cells = [row["label"], f"{row['character']} {row['case']}"]
        cells += [_number(row["measures"][k], d) for k, (_c, d) in MEASURES.items()]
        cells += [
            "-" if row["delta"] is None else _number(row["delta"][k], d, signed=True)
            for k, (_c, d) in MEASURES.items()
        ]
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        f"Per variant, mean over its pictures (a variant passes the colour line when the change in Lab chroma p95 is at most "
        f"{report['chroma_p95_delta_max']:+g}):",
        "",
        "| variant | settings | n | chroma p95 within the line | "
        + " | ".join(f"mean d {c}" for c, _d in MEASURES.values())
        + " |",
        "|" + "---|" * (4 + len(MEASURES)),
    ]
    for item in report["summary"]:
        cells = [
            item["label"],
            item["settings"],
            str(item["pictures"]),
            f"{item['chroma_within']} of {item['pictures']}",
        ]
        cells += [_number(item["mean_delta"][k], d, signed=True) for k, (_c, d) in MEASURES.items()]
        lines.append("| " + " | ".join(cells) + " |")
    if report["missing"]:
        lines += ["", "Not yet in the report:", *(f"- {problem}" for problem in report["missing"])]
    return "\n".join(lines)


def write_report(report: Mapping[str, Any], work: Path) -> tuple[Path, Path]:
    """Write ``colour_report.md`` and ``colour_report.json`` into the check's own folder (derived data, safe to rewrite)."""

    work.mkdir(parents=True, exist_ok=True)
    markdown, data = work / "colour_report.md", work / "colour_report.json"
    markdown.write_text(render_report(report) + "\n", encoding="utf-8")
    atomic_write_json(data, report, indent=1)
    return markdown, data


# ------------------------------------------------------------------ the blind sitting


def item_id(character: str, case: str) -> str:
    return f"i-{hashlib.sha256(f'{SEED}:{character}:{case}'.encode()).hexdigest()[:12]}"


def _order(character: str, case: str, labels: Sequence[str]) -> list[str]:
    """The labels in the shuffled order this case shows them (a digest of the case and the label, so it is repeatable)."""

    return sorted(
        labels,
        key=lambda label: hashlib.sha256(f"{SEED}:{character}:{case}:{label}".encode()).hexdigest(),
    )


def item_text(plan: Mapping[str, Any], case_id: str) -> tuple[str, str]:
    """The phone's ``(title, context)`` of a case: the shot and the setting asked for, and nothing about how it was made."""

    shot = str(plan["check"]["sitting"]["shot"])
    setting = str(plan_mod.case_of(plan, case_id)["setting"])
    title = f"Shot: {shot} · Setting: {setting.split(',')[0].strip()}"
    return title[:120], f"Shot asked for: {shot}. Setting asked for: {setting}."


def criteria() -> list[dict[str, Any]]:
    return [
        {
            "criterion_id": question,
            "label": label,
            "type": "enum",
            "required": True,
            "options": [{"value": value, "label": text} for value, text in options],
        }
        for question, (label, options) in QUESTIONS.items()
    ]


def build_sitting(
    plan: Mapping[str, Any],
    work: Path,
    screen_dir: Path,
    out_dir: Path,
    *,
    references: Mapping[str, Path],
) -> dict[str, Any]:
    """Build the one sitting under ``out_dir`` and return its ``{task_id, spec, items, pictures}``.

    Needs every picture (V0 to the last variant, each case). Refuses a folder or key that exists (answers are never rebuilt
    over) and a check that is not finished. Result pictures are re-saved from their pixels, so no generation metadata reaches
    the phone; the key is written beside the folder, outside what the phone is served.
    """

    found, gaps = gather(plan, work, screen_dir)
    labels = variant_labels(plan)
    problems = [p for label in ("screen", *labels) for p in gaps[label]]
    if problems:
        raise CheckRefused(problems)
    root = out_dir / TASK_ID
    if root.exists() or (out_dir / f"{TASK_ID}.key.json").exists():
        raise sittings.SittingRefused(
            f"{root} exists; sittings are never rebuilt over their answers"
        )
    spec_items, key = [], {}
    for character, case in plan_mod.cells_of(plan):
        ident = item_id(character, case)
        sittings._strip(references[character], root / "reference" / f"{ident}.png")
        clips, clip_key = [], {}
        for number, label in enumerate(_order(character, case, labels), start=1):
            clip_id = f"p{number}"
            sittings._strip(
                found[label][(character, case)], root / "results" / ident / f"{clip_id}.png"
            )
            clips.append(
                {
                    "clip_id": clip_id,
                    "label": f"Picture {number}",
                    "path": f"results/{ident}/{clip_id}.png",
                }
            )
            clip_key[clip_id] = {
                "variant": label,
                "job_id": f"cls1-{_arm_of(plan, label).lower()}-{character}-{case}",
            }
        title, context = item_text(plan, case)
        spec_items.append(
            {
                "item_id": ident,
                "title": title,
                "context": context,
                "reference": f"reference/{ident}.png",
                "clips": clips,
            }
        )
        key[ident] = {"character": character, "case": case, "clips": clip_key}
    spec_items.sort(key=lambda item: str(item["item_id"]))
    spec = {
        "schema": SCHEMA,
        "task_id": TASK_ID,
        "title": "Character colour check",
        "kind": "scores",
        "instructions": INSTRUCTIONS,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(root.resolve()),
        "criteria": criteria(),
        "items": spec_items,
        "result": {"adapter": "answer_file", "path": f"answers/{TASK_ID}.json"},
    }
    validate_spec(spec)
    (root / "answers").mkdir(parents=True, exist_ok=True)
    (root / "rating_set.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    atomic_write_json(out_dir / f"{TASK_ID}.key.json", {"seed": SEED, "key": key}, indent=1)
    return {
        "task_id": TASK_ID,
        "spec": str(root / "rating_set.json"),
        "items": len(spec_items),
        "pictures": sum(len(item["clips"]) for item in spec_items),
    }


def _arm_of(plan: Mapping[str, Any], label: str) -> str:
    """The arm whose job id names the picture: the screen's baseline arm for V0, the variant itself otherwise."""

    base = baseline_of(plan)
    return str(base["arm"]) if label == base["label"] else label


def answered(out_dir: Path) -> list[dict[str, Any]]:
    """Every answered picture as ``{variant, character, case, values}`` (empty while the sitting has no answer file)."""

    key_file = out_dir / f"{TASK_ID}.key.json"
    if not key_file.is_file():
        raise sittings.SittingRefused(f"no sitting is built in {out_dir} yet")
    key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
    answers = out_dir / TASK_ID / "answers" / f"{TASK_ID}.json"
    if not answers.is_file():
        return []
    rows = []
    for answer in json.loads(answers.read_text(encoding="utf-8")).get("answers", []):
        entry = key[answer["item_id"]]
        rows.append(
            {
                "variant": entry["clips"][answer["clip_id"]]["variant"],
                "character": entry["character"],
                "case": entry["case"],
                "values": dict(answer["values"]),
            }
        )
    return rows


def tally(rows: Sequence[Mapping[str, Any]], labels: Sequence[str]) -> list[str]:
    """The unblinded answers per variant, one line each (same person, colour, framing, keep), then each picture."""

    lines = []
    for label in labels:
        mine = [r for r in rows if r["variant"] == label]
        parts = []
        for question, (_text, options) in QUESTIONS.items():
            counts = [
                f"{text} {sum(r['values'].get(question) == value for r in mine)}"
                for value, text in options
            ]
            parts.append(f"{question}: " + ", ".join(counts))
        lines.append(f"{label} ({len(mine)} answered): " + "; ".join(parts))
    for row in sorted(rows, key=lambda r: (r["character"], r["case"], str(r["variant"]))):
        shown = ", ".join(f"{q}={row['values'].get(q)}" for q in QUESTIONS)
        lines.append(f"  {row['character']} {row['case']} {row['variant']}: {shown}")
    return lines
