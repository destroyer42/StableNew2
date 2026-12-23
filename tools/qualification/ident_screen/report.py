"""The stage I measurement report: colour, scale against the reference, time and memory for every new picture (reads only).

Colour is ``char_lib_cls1.idcheck.measure`` (not forked): the Lab chroma p95 of each picture and its change against the A0 picture
of the same cell. The scale check is report-only (no threshold, the owner reads it): each Qwen output is compared with its
reference over a small grid of zoom and shift, because Qwen-Edit can shift or zoom the person (EDIT-CAM section 5.1 caveat).
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.utils.atomic_io import atomic_write_json
from tools.qualification.char_lib_cls1 import idcheck
from tools.qualification.char_lib_cls1 import retry as cls1_retry
from tools.qualification.ident_screen import plan as plan_mod

SMALL = (96, 128)
ZOOMS = tuple(round(0.90 + 0.02 * i, 2) for i in range(11))
SHIFTS = tuple(range(-8, 9, 2))


def _gray(path: Path) -> np.ndarray[Any, Any]:
    with Image.open(path) as image:
        return (
            np.asarray(image.convert("L").resize(SMALL, Image.BILINEAR), dtype=np.float64) / 255.0
        )


def scale_check(reference: Path, output: Path) -> dict[str, Any]:
    """The zoom and shift (in 96x128 pixels) that best bring the output back onto the reference, and the error before/after.

    A best zoom of 1.00 and shift 0 means the person sits where the reference has them; the numbers are for the owner to read.
    """

    ref = _gray(reference)
    with Image.open(output) as image:
        out = image.convert("L").resize(SMALL, Image.BILINEAR)
    width, height = SMALL
    cx, cy = width / 2, height / 2
    best: tuple[float, float, int, int] | None = None
    identity = float(np.mean((np.asarray(out, dtype=np.float64) / 255.0 - ref) ** 2))
    for zoom in ZOOMS:
        for dx in SHIFTS:
            for dy in SHIFTS:
                moved = out.transform(
                    SMALL,
                    Image.AFFINE,
                    (1 / zoom, 0, cx - cx / zoom - dx, 0, 1 / zoom, cy - cy / zoom - dy),
                    resample=Image.BILINEAR,
                )
                error = float(np.mean((np.asarray(moved, dtype=np.float64) / 255.0 - ref) ** 2))
                if best is None or error < best[0]:
                    best = (error, zoom, dx, dy)
    assert best is not None
    return {
        "best_zoom": best[1],
        "best_shift_x": best[2],
        "best_shift_y": best[3],
        "error_best": round(best[0], 5),
        "error_unmoved": round(identity, 5),
        "grid": f"zoom {ZOOMS[0]}-{ZOOMS[-1]}, shift {SHIFTS[0]} to {SHIFTS[-1]} px of {width}x{height}",
    }


def _rows(root: Path, arm: str) -> list[dict[str, Any]]:
    return [
        r
        for r in cls1_retry.merged_rows(root, arm)
        if r.get("status") == "completed" and r.get("path") and Path(r["path"]).is_file()
    ]


def build_report(
    plan: Mapping[str, Any],
    workdir: Path,
    screen_dir: Path,
    references: Mapping[str, Path],
    arms: Sequence[str],
) -> dict[str, Any]:
    """Per picture: colour, chroma change against A0, scale check (Qwen arms), time, peaks; per arm: medians."""

    control_arm = str(plan["pass_rule"]["chroma_control"])
    control = {
        (r["character"], r["case"]): idcheck.measure(Path(r["path"]))["chroma_p95"]
        for r in _rows(screen_dir, control_arm)
    }
    pictures: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for arm in arms:
        family = plan["arms"][arm]["family"]
        arm_rows = []
        for row in _rows(workdir, arm):
            colour = idcheck.measure(Path(row["path"]))
            item: dict[str, Any] = {
                "job_id": row["job_id"],
                "arm": arm,
                "character": row["character"],
                "case": row["case"],
                "colour": colour,
                "chroma_change_vs_a0": (
                    colour["chroma_p95"] - control[(row["character"], row["case"])]
                    if (row["character"], row["case"]) in control
                    else None
                ),
                "wall_seconds": row.get("wall_seconds"),
                "warm": row.get("warm"),
                "prompt_id": row.get("prompt_id"),
                "graph_digest": row.get("graph_digest"),
                "peaks": row.get("peaks"),
            }
            if family == "qwen":
                item["scale"] = scale_check(references[row["character"]], Path(row["path"]))
            arm_rows.append(item)
        pictures += arm_rows
        changes = [
            p["chroma_change_vs_a0"] for p in arm_rows if p["chroma_change_vs_a0"] is not None
        ]
        warm = [p["wall_seconds"] for p in arm_rows if p["warm"] and p["wall_seconds"]]
        cold = [p["wall_seconds"] for p in arm_rows if not p["warm"] and p["wall_seconds"]]
        summary[arm] = {
            "pictures": len(arm_rows),
            "median_chroma_change_vs_a0": statistics.median(changes) if changes else None,
            "median_warm_seconds": statistics.median(warm) if warm else None,
            "cold_seconds": cold,
            "peak_vram_mib": max(
                (
                    p["peaks"]["vram_used_mib"]
                    for p in arm_rows
                    if p["peaks"] and p["peaks"].get("vram_used_mib") is not None
                ),
                default=None,
            ),
        }
    return {"plan": plan["arm_order"], "summary": summary, "pictures": pictures}


def render_report(report: Mapping[str, Any]) -> str:
    def num(value: Any, digits: int = 1) -> str:
        return "-" if value is None else f"{value:.{digits}f}"

    lines = ["# Identity screen, stage I: measurements", ""]
    lines += [
        "| arm | pictures | median chroma change vs A0 | median warm s | cold s | peak VRAM MiB |"
    ]
    lines += ["|---|---|---|---|---|---|"]
    for arm, s in report["summary"].items():
        lines.append(
            f"| {arm} | {s['pictures']} | {num(s['median_chroma_change_vs_a0'], 2)} | {num(s['median_warm_seconds'])} | "
            f"{', '.join(num(c) for c in s['cold_seconds']) or '-'} | {num(s['peak_vram_mib'], 0)} |"
        )
    lines += [
        "",
        "## Scale against the reference (Qwen arms, for the owner to read; no threshold)",
        "",
    ]
    lines += [
        "| picture | best zoom | shift x | shift y | error unmoved | error best |",
        "|---|---|---|---|---|---|",
    ]
    for p in report["pictures"]:
        if "scale" in p:
            sc = p["scale"]
            lines.append(
                f"| {p['job_id']} | {sc['best_zoom']} | {sc['best_shift_x']} | {sc['best_shift_y']} | "
                f"{sc['error_unmoved']} | {sc['error_best']} |"
            )
    return "\n".join(lines) + "\n"


def write_report(report: Mapping[str, Any], workdir: Path) -> tuple[Path, Path]:
    json_path, md_path = workdir / "report.json", workdir / "report.md"
    atomic_write_json(json_path, dict(report), indent=1)
    md_path.write_text(render_report(report), encoding="utf-8")
    return json_path, md_path


def load_report(workdir: Path) -> dict[str, Any]:
    return json.loads((workdir / "report.json").read_text(encoding="utf-8"))


def pose_names(plan: Mapping[str, Any]) -> list[str]:
    return [plan_mod.pose_input_name(p) for p in plan["poses"]]
