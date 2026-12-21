"""Gather each arm's pictures into ``pictures/<arm>/<entry>.png`` and judge the answered sitting."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.klein_comfy.study import (
    ARMS,
    COMFY,
    FORGE,
    PASS_AT,
    STUDY_ID,
    phase_dir,
    read_json,
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def collect_pictures(root: Path) -> dict[str, Any]:
    """Copy every completed job's picture and write ``collected.json``; a job without a picture is listed as missing."""

    document: dict[str, Any] = {"study": STUDY_ID, "arms": {}, "missing": []}
    for arm in ARMS:
        results = phase_dir(root, arm) / "results.json"
        if not results.is_file():
            document["missing"].append({"arm": arm, "reason": "not run"})
            continue
        rows: dict[str, Any] = {}
        for job in read_json(results)["jobs"]:
            source = Path(job.get("path") or "")
            if job["status"] != "completed" or not source.is_file():
                document["missing"].append(
                    {
                        "arm": arm,
                        "entry_id": job["entry_id"],
                        "reason": job.get("error") or job["status"],
                    }
                )
                continue
            target = root / "pictures" / arm / f"{job['entry_id']}.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            rows[job["entry_id"]] = {
                "file": f"pictures/{arm}/{target.name}",
                "sha256": sha256_file(target),
                "seed": job["seed"],
                "wall_seconds": job.get("wall_seconds"),
            }
        document["arms"][arm] = rows
    atomic_write_json(root / "collected.json", document, indent=1)
    return document


def paired_entries(collected: dict[str, Any]) -> list[str]:
    """Entries with a picture from both arms, in plan order."""

    forge = collected["arms"].get(FORGE, {})
    comfy = collected["arms"].get(COMFY, {})
    return [entry_id for entry_id in forge if entry_id in comfy]


def verdict(root: Path) -> dict[str, Any]:
    """Comfy wins, same and Forge wins over every answered sitting; Comfy passes when it is not worse on 6 pairs."""

    tally = {COMFY: 0, FORGE: 0, "same": 0}
    waiting = []
    for key_path in sorted((root / "sittings").glob("*.key.json")):
        task_id = key_path.name.removesuffix(".key.json")
        answers = root / "answers" / f"{task_id}.json"
        if not answers.is_file():
            waiting.append(task_id)
            continue
        key = read_json(key_path)
        for answer in read_json(answers)["answers"]:
            value = answer["values"].get("better", "")
            if value == "tie":
                tally["same"] += 1
            elif value in ("A", "B"):
                tally[key["items"][answer["item_id"]][value]] += 1
    answered = sum(tally.values())
    not_worse = tally[COMFY] + tally["same"]
    return {
        "answered": answered,
        "comfy_better": tally[COMFY],
        "forge_better": tally[FORGE],
        "same": tally["same"],
        "comfy_not_worse": not_worse,
        "waiting": waiting,
        "pass_at": PASS_AT,
        "passed": bool(answered and not waiting and not_worse >= PASS_AT),
    }
