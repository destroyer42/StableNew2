"""One blind sitting and immutable evidence precheck, including existing specs (#936)."""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its clips are judged against their start picture.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import json
import math
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, register_rating_task, validate_spec
from tools.qualification.bernini_trial.plan import SourceRefused, file_sha256
from tools.qualification.bernini_trial.sittings import _neutral, neutral_encode
from tools.qualification.long_clip import plan as plan_mod

QUESTIONS = {
    "loops": "Does the motion repeat in a loop?",
    "drift": "Does the subject or scene drift away from the start picture?",
    "identity_end": "Is the subject's identity preserved at the end of the clip?",
}


def _positive(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def precheck(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[str]:
    """Experiment validity, never production admission or physical qualification."""
    reasons = []
    try:
        plan_mod.check_inputs(plan)
    except (SourceRefused, ValueError, KeyError, TypeError) as exc:
        reasons.append(f"invalid or changed plan inputs: {exc}")
    if results.get("plan_digest") != plan_mod.plan_digest(plan):
        reasons.append("results do not match plan digest")
    if results.get("stop_reason"):
        reasons.append(f"run stopped: {results['stop_reason']}")
    planned = {c["clip_id"]: c for c in plan["clips"]}
    rows = results.get("rows", [])
    if len(rows) != len(planned) or {r.get("clip_id") for r in rows} != set(planned):
        reasons.append("incomplete, duplicate or unexpected clip coverage")
    for row in rows:
        label = row.get("clip_id", "unknown")
        clip = planned.get(label)
        if not clip or any(row.get(k) != v for k, v in clip.items()):
            reasons.append(f"{label}: identity, seed, treatment or graph mismatch")
            continue
        if row.get("status") != "completed" or row.get("error") or row.get("error_class"):
            reasons.append(f"{label}: incomplete or faulted trial")
        peaks = row.get("peaks", {})
        host = peaks.get("host_commit_peak_percent")
        ram = peaks.get("host_ram_available_min_gib")
        samples = peaks.get("host_samples", [])
        if (
            not _positive(peaks.get("vram_used_mib"))
            or not _positive(ram)
            or not _positive(host)
            or host >= 90
            or peaks.get("stop_reason")
            or not samples
        ):
            reasons.append(f"{label}: missing or unsafe resource evidence")
        elif any(
            not _positive(s.get("commit_percent"))
            or s["commit_percent"] >= 90
            or not _positive(s.get("available_ram_gib"))
            for s in samples
        ):
            reasons.append(f"{label}: invalid raw host sample")
        elif host != max(s["commit_percent"] for s in samples) or ram != min(
            s["available_ram_gib"] for s in samples
        ):
            reasons.append(f"{label}: resource summary differs from samples")
        picture = plan_mod.picture_of(plan, clip)
        shape = row.get("shape", {})
        if [shape.get(k) for k in ("width", "height", "frames")] != [
            *picture["size"],
            clip["frames"],
        ]:
            reasons.append(f"{label}: incorrect or unknown clip shape")
        if not _positive(row.get("wall_seconds")) or not row.get("frames_sha256"):
            reasons.append(f"{label}: missing time or frame evidence")
        path = Path(row.get("path") or "")
        if not path.is_file() or file_sha256(path) != row.get("video_sha256"):
            reasons.append(f"{label}: clip missing or changed")
    return reasons


def write_report(plan: Mapping[str, Any], results: Mapping[str, Any], folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    reasons = precheck(plan, results)
    atomic_write_json(folder / "plan.json", dict(plan), indent=1)
    atomic_write_json(folder / "results.json", dict(results), indent=1)
    lines = [
        "# VIDEO-06B long clips",
        "",
        f"Plan: {plan_mod.plan_digest(plan)}",
        "",
        "HOLD: sitting must not be registered"
        if reasons
        else "Pre-rating checks PASS; owner ratings pending.",
        *[f"- {reason}" for reason in reasons],
        "",
        "| Clip | Status | Seconds | Peak VRAM MiB | Free RAM low GiB | Peak commit % | Seconds >=85% |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in results.get("rows", []):
        peaks = row.get("peaks", {})
        lines.append(
            f"| {row['clip_id']} | {row['status']} | {row.get('wall_seconds')} | "
            f"{peaks.get('vram_used_mib')} | {peaks.get('host_ram_available_min_gib')} | "
            f"{peaks.get('host_commit_peak_percent')} | {peaks.get('seconds_commit_at_least_85')} |"
        )
    lines += [
        "",
        "Qualification: NOT TESTED by this harness alone.",
        "Longest useful length: HOLD for the owner's blind ratings and recommendation.",
        "No default or production change is authorized by this report.",
    ]
    path = folder / "report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def build_sitting(
    plan: Mapping[str, Any],
    results: Mapping[str, Any],
    folder: Path,
    keys: Path,
    *,
    encode: Callable = neutral_encode,
) -> Path:
    if reasons := precheck(plan, results):
        raise ValueError("; ".join(reasons))
    if folder.exists() or keys.exists():
        raise ValueError(
            "sitting or keys already exist; preserve all captured evidence and answers"
        )
    folder.mkdir(parents=True)
    keys.mkdir(parents=True)
    digest = plan_mod.plan_digest(plan)
    task_id = f"long-clip-{digest[:16]}"
    rows = sorted(results["rows"], key=lambda r: _neutral(plan["seed"], task_id, r["clip_id"]))
    items, key = [], {}
    for n, row in enumerate(rows, 1):
        name = f"s{n:02d}"
        target = folder / "clips" / f"{name}.mp4"
        target.parent.mkdir(exist_ok=True)
        encode(Path(row["path"]), target)
        picture = plan_mod.picture_of(plan, row)
        reference = folder / "sources" / f"{name}.png"
        reference.parent.mkdir(exist_ok=True)
        reference.write_bytes(plan_mod.prepare_picture(Path(picture["image"])).to_png_bytes())
        items.append(
            {
                "item_id": name,
                "reference": f"sources/{name}.png",
                "clips": [{"clip_id": "A", "label": "A", "path": f"clips/{name}.mp4"}],
            }
        )
        key[name] = {"clip_id": row["clip_id"], "arm": row["arm"], "frames": row["frames"]}
    spec = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": "Clip continuity",
        "kind": "scores",
        "created_at": datetime.now(UTC).isoformat(),
        "root": str(folder.resolve()),
        "instructions": "Compare each clip with its start picture. Watch through to the end.",
        "criteria": [
            {
                "criterion_id": k,
                "label": label,
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": v.title()} for v in ("yes", "partly", "no")],
            }
            for k, label in QUESTIONS.items()
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
    }
    validate_spec(spec)
    atomic_write_json(keys / "key.json", key, indent=1)
    path = folder / "rating_set.json"
    atomic_write_json(path, spec, indent=1)
    atomic_write_json(
        keys / "manifest.json",
        {
            "plan_digest": digest,
            "results_digest": plan_mod.plan_digest(results),
            "files": {
                str(p.relative_to(folder)): file_sha256(p) for p in folder.rglob("*") if p.is_file()
            },
        },
        indent=1,
    )
    return path


def register_sitting(
    plan: Mapping[str, Any],
    results: Mapping[str, Any],
    folder: Path,
    keys: Path,
    rating_folder: Path,
) -> Path:
    # Re-check even when rating_set.json exists; never register a stale/failed experiment (#936).
    if reasons := precheck(plan, results):
        raise ValueError("; ".join(reasons))
    manifest = json.loads((keys / "manifest.json").read_text(encoding="utf-8"))
    if manifest["plan_digest"] != plan_mod.plan_digest(plan) or manifest[
        "results_digest"
    ] != plan_mod.plan_digest(results):
        raise ValueError("sitting no longer matches captured plan/results")
    for relative, digest in manifest["files"].items():
        path = folder / relative
        if not path.is_file() or file_sha256(path) != digest:
            raise ValueError("sitting spec or media changed; preserve evidence and do not register")
    spec = json.loads((folder / "rating_set.json").read_text(encoding="utf-8"))
    return register_rating_task(spec, rating_folder)
