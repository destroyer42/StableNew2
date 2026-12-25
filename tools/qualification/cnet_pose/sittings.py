"""The blind phone sittings and their registration, through the existing ``answer_file`` adapter.

Only the first seed of every (map, arm) is rated: ten maps x four arms = 40 pictures in sittings of 14. An item shows the pose map
(the same image for every arm, so the no-ControlNet items look like the others) as its reference picture and one output as its only
clip. Item ids are digests, items are ordered by them, and the arm stays in ``sittings/<task_id>.key.json`` in the study folder,
never in the sitting. The second seed is scored automatically and kept in the table, not rated.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its instructions carry the question and the pose is what is judged.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import hashlib
import shutil
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.cnet_pose import plan as plan_mod

PER_SITTING = 14
POSE = "pose"
QUALITY = "quality"
CRITERIA = [
    {
        "criterion_id": POSE,
        "label": "Does the person take the pose shown in the picture on top?",
        "type": "enum",
        "required": True,
        "options": [
            {"value": "yes", "label": "Yes"},
            {"value": "partly", "label": "Partly"},
            {"value": "no", "label": "No"},
        ],
    },
    {
        "criterion_id": QUALITY,
        "label": "Is it a good picture? (1 to 5)",
        "type": "score",
        "required": True,
    },
]
INSTRUCTIONS = (
    "The picture on top is a pose map: a stick figure on black. Say whether the person in the photo takes that pose "
    "(arms, legs, head, which way they face; not clothes or style), then how good a picture it is."
)


class SittingRefused(Exception):
    pass


def _reference_view(source: Path, target: Path) -> None:
    """The pose map fitted into 512x512 on black."""

    from PIL import Image

    sheet = Image.new("RGB", (512, 512))
    with Image.open(source) as image:
        fitted = image.convert("RGB")
        fitted.thumbnail((512, 512))
        sheet.paste(fitted, ((512 - fitted.width) // 2, (512 - fitted.height) // 2))
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, format="PNG")


def build_sittings(
    workspace: Any,
    collected: dict[str, Any],
    map_files: dict[str, Path],
    *,
    rating_folder: Path | None,
    register: bool,
    register_fn: Any = None,
) -> list[dict[str, Any]]:
    """Build (and with ``register`` register) the sittings of the completed first-seed jobs. Refuses when sittings exist."""

    root = workspace.root
    if list((root / "sittings").glob("*.key.json")):
        raise SittingRefused(f"{root / 'sittings'} already holds sittings; they are built once")
    done = [
        j
        for j in collected["jobs"]
        if j.get("picture") and not j.get("warmup") and j["seed_index"] == 0
    ]
    if not done:
        raise SittingRefused("no first-seed picture completed; there is nothing to rate")
    for job in done:
        if not (root / job["picture"]).is_file():
            raise SittingRefused(f"{job['picture']} is missing; run --collect again")
    items: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for job in done:
        item_id = f"i-{hashlib.sha256(job['job_id'].encode()).hexdigest()[:12]}"
        shown = f"sittings/pictures/{item_id}.png"
        (root / shown).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / job["picture"], root / shown)
        reference_view = f"sittings/references/{job['map']}.png"
        if not (root / reference_view).is_file():
            _reference_view(map_files[job["map"]], root / reference_view)
        items.append(
            (
                {
                    "item_id": item_id,
                    "reference": reference_view,
                    "clips": [{"clip_id": "A", "label": "Picture", "path": shown}],
                },
                {
                    "job_id": job["job_id"],
                    "map": job["map"],
                    "arm": job["arm"],
                    "model": job.get("model"),
                    "strength": job.get("strength"),
                    "pixel_sha256": job.get("pixel_sha256"),
                },
            )
        )
    items.sort(key=lambda pair: pair[0]["item_id"])
    chunks = [items[i : i + PER_SITTING] for i in range(0, len(items), PER_SITTING)]
    built = []
    for number, chunk in enumerate(chunks, start=1):
        task_id = f"{plan_mod.STUDY_ID}-sdxl-openpose-{number:02d}"
        spec = {
            "schema": _schema(),
            "task_id": task_id,
            "title": f"OpenPose pose test, set {number}",
            "kind": "scores",
            "instructions": INSTRUCTIONS,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "root": str(root),
            "criteria": CRITERIA,
            "items": [item for item, _key in chunk],
            "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
        }
        (root / "answers").mkdir(parents=True, exist_ok=True)
        spec_path = root / "sittings" / f"{task_id}.spec.json"
        atomic_write_json(spec_path, spec, indent=1)
        atomic_write_json(
            root / "sittings" / f"{task_id}.key.json",
            {"items": {item["item_id"]: key for item, key in chunk}},
            indent=1,
        )
        record = {
            "task_id": task_id,
            "items": len(chunk),
            "spec": str(spec_path),
            "registered": None,
        }
        if register:
            record["registered"] = str((register_fn or _register)(spec, rating_folder))
        built.append(record)
    return built


def _schema() -> str:
    from src.video.video_eval_rating_task import SCHEMA

    return SCHEMA


def _register(spec: dict[str, Any], rating_folder: Path | None) -> Path:
    from src.app.review_gateway_ratings import default_rating_folder
    from src.video.video_eval_rating_task import register_rating_task

    return register_rating_task(spec, rating_folder or default_rating_folder())


def task_ids(workspace: Any) -> Sequence[str]:
    return sorted(
        p.name.removesuffix(".key.json") for p in (workspace.root / "sittings").glob("*.key.json")
    )
