"""Post-run: the blind phone sittings and the cache comparison of the ANIM-LONG test (reads the finished run only).

Sittings are built on demand and never over an existing folder.  Each is the review gateway's pairs format (the same
builder as the CONT-3 screen, with its five questions: same person, anatomy, motion, artifacts, the one to keep), with
the baseline against one candidate, the sides shuffled by a fixed seed and the clips under neutral names.  Arm names
appear only in the key files, which stay on this PC.  The re-run of ``a_armor_wave`` is a single-clip "still the same
person" sitting (there is no 81-frame clip of that case to pair it with).
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its clips are judged against each other and their start picture.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from PIL import Image

from tools.qualification.anim_long.plan import RERUN_CASE, Case
from tools.qualification.cont3_svi_ref import sittings as shared

SEED: Final = 1210
#: sitting name -> (baseline arm, candidate arm).
PAIRS: Final[dict[str, tuple[str, str]]] = {
    "cache": ("base", "cache_on"),
    "ref-1-15": ("base", "ref_1.15"),
    "ref-1-30": ("base", "ref_1.30"),
    "pose-end-0-85": ("base", "pose_end_0.85"),
    "pose-end-0-70": ("base", "pose_end_0.70"),
    "blend": ("blend_0", "blend_4"),
    #: the same pair on the verified joined movies (ANIM-LONG-RECOVER; its own task id).
    "blend-joined": ("blend_0", "blend_4"),
}
RERUN: Final = "rerun"
NAMES: Final = (*PAIRS, RERUN)
SittingRefused = shared.SittingRefused


def load_run(workdir: Path) -> dict[str, Any]:
    try:
        data = json.loads((Path(workdir) / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SittingRefused(f"{workdir} holds no readable run.json: {error}") from error
    return data  # type: ignore[no-any-return]


def clips_by_case(record: Mapping[str, Any]) -> dict[str, dict[str, Path]]:
    """``case -> {arm: clip}`` for the completed jobs whose clip is still on disk."""

    clips: dict[str, dict[str, Path]] = {}
    for entry in record.get("jobs", {}).values():
        path = entry.get("video_path")
        if entry.get("status") == "completed" and path and Path(path).is_file():
            clips.setdefault(entry["case_id"], {})[entry["arm_id"]] = Path(path)
    return clips


def prepare_pictures(cases: Mapping[str, Case], folder: Path) -> dict[str, Path]:
    """One PNG copy of each case's picture (the sittings show it next to the clips)."""

    folder.mkdir(parents=True, exist_ok=True)
    pictures: dict[str, Path] = {}
    for case_id, case in cases.items():
        target = folder / f"{case_id}.png"
        if not target.exists():
            with Image.open(case.picture) as image:
                image.convert("RGB").save(target)
        pictures[case_id] = target
    return pictures


def build(
    name: str,
    record: Mapping[str, Any],
    cases: Mapping[str, Case],
    workdir: Path,
) -> dict[str, Any]:
    """Build one sitting (``name`` is in ``NAMES``) under ``<workdir>/sittings/<name>``; refuses to overwrite."""

    if name not in NAMES:
        raise SittingRefused(f"unknown sitting {name!r}; the choices are {', '.join(NAMES)}")
    folder = Path(workdir) / "sittings" / name
    if folder.exists():
        raise SittingRefused(f"{folder} exists; sittings are never rebuilt over their answers")
    clips = clips_by_case(record)
    pictures = prepare_pictures(cases, Path(workdir) / "sittings" / "_pictures")
    task_id = f"anim-long-{name}"
    if name == RERUN:
        wanted = {c: arms for c, arms in clips.items() if c == RERUN_CASE and "base" in arms}
        if not wanted:
            raise SittingRefused(f"the run has no completed base clip of {RERUN_CASE}")
        return shared.build_same_person_sitting(
            wanted,
            pictures,
            ("base",),
            folder,
            task_id=task_id,
            title="ANIM-LONG: is this still the person in the picture?",
            seed=SEED,
        )
    baseline, candidate = PAIRS[name]
    both = {c: arms for c, arms in clips.items() if baseline in arms and candidate in arms}
    if not both:
        raise SittingRefused(f"no case has a completed clip for both {baseline} and {candidate}")
    return shared.build_pairs_sitting(
        both,
        pictures,
        baseline,
        candidate,
        folder,
        task_id=task_id,
        title=f"ANIM-LONG: {name}",
        seed=SEED,
    )


def register(spec: Path, rating_folder: Path) -> Path:
    return shared.register(spec, rating_folder)


# ------------------------------------------------------------------ the cache comparison


def cache_report(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """For each case run with the cache off and on: wall time, peak host RAM used, and whether the outputs match.

    ``same_file`` is the file bytes (SHA-256), ``same_frames`` the decoded pictures (every frame's MD5); two runs of
    the same graph and seed on the same machine are expected to match, and a cache that changed the maths would not."""

    jobs = record.get("jobs", {})
    rows: list[dict[str, Any]] = []
    for _key, off in sorted(jobs.items()):
        if off.get("arm_id") != "base":
            continue
        on = jobs.get(f"{off['case_id']}__cache_on")
        if on is None:
            continue
        done = off.get("status") == "completed" and on.get("status") == "completed"
        row: dict[str, Any] = {
            "case_id": off["case_id"],
            "completed": done,
            "wall_seconds_off": off.get("wall_seconds"),
            "wall_seconds_on": on.get("wall_seconds"),
            "cold_warm_off": off.get("cold_warm"),
            "cold_warm_on": on.get("cold_warm"),
            "peak_ram_used_gb_off": off.get("peak_ram_used_gb"),
            "peak_ram_used_gb_on": on.get("peak_ram_used_gb"),
            "ram_available_min_gb_off": off.get("ram_available_min_gb"),
            "ram_available_min_gb_on": on.get("ram_available_min_gb"),
        }
        if done:
            row["same_file"] = bool(off.get("video_sha256")) and off.get("video_sha256") == on.get(
                "video_sha256"
            )
            fo, fn = off.get("frames_digest"), on.get("frames_digest")
            row["same_frames"] = None if not (fo and fn) else fo == fn
        rows.append(row)
    return rows


def cache_report_text(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "no case has both a cache-off and a cache-on job in this run"
    lines = ["cache off vs on (same picture, driver and seed):"]
    for row in rows:
        if not row["completed"]:
            lines.append(f"  {row['case_id']}: a job did not complete; no comparison")
            continue
        lines.append(
            f"  {row['case_id']}: wall {row['wall_seconds_off']} s off, {row['wall_seconds_on']} s on "
            f"({row['cold_warm_off']}/{row['cold_warm_on']}); peak host RAM used "
            f"{row['peak_ram_used_gb_off']} GB off, {row['peak_ram_used_gb_on']} GB on; "
            f"same file {row['same_file']}, same frames {row['same_frames']}"
        )
    return "\n".join(lines)


__all__ = [
    "NAMES",
    "PAIRS",
    "RERUN",
    "SEED",
    "SittingRefused",
    "build",
    "cache_report",
    "cache_report_text",
    "clips_by_case",
    "load_run",
    "prepare_pictures",
    "register",
]
