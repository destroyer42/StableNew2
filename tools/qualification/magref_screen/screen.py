"""MAGREF identity screen: plan with digest, graph, runner and blind sitting.

Four CONT-6 cases; the "today" arm is each case's pinned CONT-3 parent clip (no GPU), the "magref" arm is one new
``wan21_magref_i2v_v1`` clip per case. There is no numeric identity scorer. Today's
clips were made with a driver video, MAGREF has none, so this protocol's sitting is held by the precheck. The clip runner is Wan-Move's
``run_clip`` (BERNINI-TRIAL's runtime, sampler and layout underneath).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PIL import Image

from src.utils.atomic_io import atomic_write_json
from src.video.magref_reference_canvas import plan_reference_canvas, render_reference_canvas
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from src.video.workflow_catalog_wan_magref import (
    WAN_MAGREF_ID,
    WAN_MAGREF_MODEL_FILES,
    WAN_MAGREF_VERSION,
    _graph,
    build_wan_magref_spec,
)
from tools.qualification.bernini_trial.graphs import graph_problems
from tools.qualification.bernini_trial.plan import file_sha256
from tools.qualification.bernini_trial.run import (
    Layout,
    RunStopped,
    TrialRuntime,
    default_client,
    finished,
    load_results,
    load_submitted,
)
from tools.qualification.bernini_trial.sittings import (
    YES_PARTLY_NO,
    SittingRefused,
    _neutral,
    neutral_encode,
)
from tools.qualification.ident_screen.run import Sampler
from tools.qualification.wan_move import run as wan_run
from tools.review_gateway_rating import _now

PLAN_SCHEMA = "stablenew.magref-screen-plan.v1"
ARM_TODAY, ARM_MAGREF = "today", "magref"
SIZE = (480, 832)  # width, height: CONT-6's
FRAMES = 81
TASK_ID = "start-compare-07b"
QUESTIONS = {"identity": "Same person as the picture", "motion": "Motion looks natural"}
INSTRUCTIONS = (
    "Each item has one picture and two clips, A and B. Watch each clip to the end. Say whether the person is the "
    "same as in the picture, and whether the motion looks natural."
)
COMMENT = (
    "Identity is judged by this blind sitting only; there is no numeric scorer. Today's clips were made with a "
    "driver video and MAGREF has none, so the motion is not like for like."
)


@dataclass(frozen=True)
class Clip:
    clip_id: str
    arm: str
    picture: str
    seed: int
    frames: int = FRAMES
    path: str = ""
    strength: float = 0.0


def make_plan(
    cont6_plan: Path, cont3_run: Path, models_root: Path, *, home: Path | None = None
) -> dict[str, Any]:
    """Read the CONT-6 plan and verify each picture and parent clip by SHA-256; raises ``ValueError`` on a mismatch."""

    cont6 = json.loads(cont6_plan.read_text(encoding="utf-8"))
    spec = build_wan_magref_spec()
    pictures, problems = [], []
    for case in cont6["cases"]:
        image = cont3_run / "sources" / f"{case['case']}.png"
        parent = cont3_run / case["parent"]["path"]
        for what, path, want in (
            ("picture", image, case["picture_sha256"]),
            ("parent clip", parent, case["parent"]["sha256"]),
        ):
            if not path.is_file() or file_sha256(path) != want:
                problems.append(
                    f"{case['case']}: the {what} {path} is missing or differs from CONT-6's pin"
                )
        hop = case["hops"][0]
        pictures.append(
            {
                "id": case["case"],
                "image": str(image),
                "image_sha256": case["picture_sha256"],
                "parent": str(parent),
                "parent_sha256": case["parent"]["sha256"],
                "seed": int(hop["seed"]),
                "prompt": hop["prompt"],
                "size": list(SIZE),
            }
        )
    if problems:
        raise ValueError("; ".join(problems))
    return {
        "schema": PLAN_SCHEMA,
        "workflow": {"id": WAN_MAGREF_ID, "version": WAN_MAGREF_VERSION},
        "negative_prompt": spec.backend_defaults.get("default_negative_prompt", ""),
        "models": [
            {"id": i, "filename": f, "loader": loader, "sha256": sha}
            for i, f, loader, sha in WAN_MAGREF_MODEL_FILES
        ],
        "models_root": str(models_root),
        "pictures": pictures,
        "clips": [
            {"clip_id": f"{p['id']}__{arm}", "arm": arm, "picture": p["id"], "seed": p["seed"]}
            for p in pictures
            for arm in (ARM_MAGREF, ARM_TODAY)
        ],
        "run": {"clip_limit_minutes": 75},
        "sitting": {"seed": 7712, "task_id": TASK_ID},
        "comment": COMMENT,
    }


def plan_digest(plan: Mapping[str, Any]) -> str:
    text = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clips_of(plan: Mapping[str, Any], arm: str | None = None) -> list[Clip]:
    return [
        Clip(c["clip_id"], c["arm"], c["picture"], int(c["seed"]))
        for c in plan["clips"]
        if arm in (None, c["arm"])
    ]


def picture_of(plan: Mapping[str, Any], picture: str) -> Mapping[str, Any]:
    return next(p for p in plan["pictures"] if p["id"] == picture)


def prepared_name(entry: Mapping[str, Any]) -> str:
    return f"magref_{entry['id']}_{entry['image_sha256'][:12]}.png"


def prepare_inputs(plan: Mapping[str, Any], layout: Layout) -> None:
    """Each picture on MAGREF's reference canvas (the product's own layout), which is what is uploaded."""

    layout.inputs.mkdir(parents=True, exist_ok=True)
    for entry in plan["pictures"]:
        with Image.open(entry["image"]) as opened:
            image = opened.convert("RGB")
            layout_ = plan_reference_canvas(SIZE, [image.size])
            canvas, _mask = render_reference_canvas(layout_, [image])
        canvas.save(layout.inputs / prepared_name(entry))


def build_graph(plan: Mapping[str, Any], clip: Clip) -> tuple[dict[str, Any], None]:
    entry = picture_of(plan, clip.picture)
    values: dict[str, Any] = {
        "input.source_image": prepared_name(entry),
        "input.prompt": entry["prompt"],
        "input.negative_prompt": plan["negative_prompt"],
        "input.seed": clip.seed,
        "input.target_width": SIZE[0],
        "input.target_height": SIZE[1],
        "input.frame_count": clip.frames,
        "request.job_id": clip.clip_id,
    }
    graph = _graph()
    for node in graph.values():
        for key, value in node["inputs"].items():
            if isinstance(value, str) and value.startswith("{{") and value.endswith("}}"):
                node["inputs"][key] = values[value[2:-2]]
            elif isinstance(value, str) and "{{" in value:
                for name, item in values.items():
                    value = value.replace("{{" + name + "}}", str(item))
                node["inputs"][key] = value
    return graph, None


def private_models_root(plan: Mapping[str, Any], magref_dir: Path) -> Path:
    """A folder ComfyUI's private yaml can name: ``diffusion_models`` holding a hard link to the MAGREF weights."""

    root = Path(plan["models_root"])
    target_dir = root / "diffusion_models"
    target_dir.mkdir(parents=True, exist_ok=True)
    for pin in plan["models"]:
        if pin["loader"] != "UNETLoader.unet_name":
            continue
        link = target_dir / pin["filename"]
        if not link.exists():
            os.link(magref_dir / pin["filename"], link)
    return root


def run_clips(
    plan: Mapping[str, Any],
    layout: Layout,
    runtime: Any,
    *,
    clips: Sequence[Clip] | None = None,
    client_factory: Callable[[str], Any] = default_client,
    log: Callable[[str], None] = print,
    **run_kwargs: Any,
) -> dict[str, Any]:
    """The MAGREF clips in order, each once. The caller has checked that the app is closed (no queue is read)."""

    results = load_results(layout, plan_digest(plan))
    submitted = load_submitted(layout)
    todo = clips_of(plan, ARM_MAGREF) if clips is None else list(clips)
    shim = SimpleNamespace(
        build_graph=build_graph, picture_of=picture_of, prepared_name=prepared_name
    )
    original = wan_run.plan_mod
    wan_run.plan_mod = shim
    try:
        client = client_factory(runtime.start())
        info = client.get_object_info()
        problems = {p for c in todo for p in graph_problems(build_graph(plan, c)[0], info)}
        if problems:
            raise RunStopped("the graphs do not match this ComfyUI: " + "; ".join(sorted(problems)))
        for number, clip in enumerate(todo):
            if finished(results, clip.clip_id):
                continue
            log(f"{clip.clip_id}: {clip.frames} frames")
            row = wan_run.run_clip(
                client,
                plan,
                layout,
                clip,
                sampler=Sampler(lambda: runtime.pid, vram=wan_run.vram_used_mib),
                submitted=submitted,
                attempt=1,
                warm=number > 0,
                **run_kwargs,
            )
            results["rows"].append(row)
            atomic_write_json(layout.results, results, indent=1)
            log(f"{clip.clip_id}: {row['status']} in {row['wall_seconds']} s; {row['peaks']}")
            if row["status"] != "completed":
                raise RunStopped(f"{clip.clip_id}: {row['status']}: {row['error']}")
    finally:
        wan_run.plan_mod = original
        runtime.stop()
    return results


def precheck(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[str]:
    """Pinned CONT-3 parents have a driver; MAGREF has none, even in plans without a comment.

    A like-for-like protocol needs a new, owner-authorized experiment, not an override here.
    """

    reasons = ["arms are not like for like: today uses a driver video; MAGREF has none"]
    if results.get("plan_digest") != plan_digest(plan):
        reasons.append("results do not match the plan digest")
    done = {r["clip_id"] for r in results["rows"] if r["status"] == "completed"}
    missing = [c.clip_id for c in clips_of(plan, ARM_MAGREF) if c.clip_id not in done]
    if missing:
        reasons.append("planned MAGREF clips not completed: " + ", ".join(missing))
    return reasons


def write_report(plan: Mapping[str, Any], results: Mapping[str, Any], folder: Path) -> Path:
    """Report separately; never rewrite the captured plan, results or sitting."""

    reasons = precheck(plan, results)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "report.md"
    target.write_text(
        "# MAGREF pre-registration precheck\n\n"
        f"Plan digest `{plan_digest(plan)}`.\n\n"
        "HOLD: sitting must not be registered.\n\n"
        + "\n".join(f"- {reason}" for reason in reasons)
        + "\n",
        encoding="utf-8",
    )
    return target


def build_sitting(
    plan: Mapping[str, Any],
    results: Mapping[str, Any],
    sitting_dir: Path,
    keys_dir: Path,
    *,
    encode: Callable[[Path, Path], None] = neutral_encode,
) -> dict[str, Any]:
    """One item per case: the picture and its two clips in an order only the keys folder knows."""

    if reasons := precheck(plan, results):
        raise SittingRefused("; ".join(reasons))
    if sitting_dir.exists():
        raise SittingRefused(f"{sitting_dir} exists; a sitting is never rebuilt over its answers")
    seed, task_id = int(plan["sitting"]["seed"]), plan["sitting"]["task_id"]
    done = {r["clip_id"]: r["path"] for r in results["rows"] if r["status"] == "completed"}
    (sitting_dir / "clips").mkdir(parents=True)
    (sitting_dir / "sources").mkdir()
    items, key = [], {}
    for number, entry in enumerate(plan["pictures"], start=1):
        pair = {ARM_TODAY: entry["parent"], ARM_MAGREF: done.get(f"{entry['id']}__{ARM_MAGREF}")}
        if pair[ARM_MAGREF] is None:
            continue
        item_id = f"s{number:02d}"
        order = sorted(pair, key=lambda arm: _neutral(seed, task_id, f"{entry['id']}:{arm}"))
        clips = []
        for letter, arm in zip("AB", order, strict=True):
            encode(Path(pair[arm]), sitting_dir / "clips" / f"{item_id}{letter}.mp4")
            clips.append(
                {"clip_id": letter, "label": letter, "path": f"clips/{item_id}{letter}.mp4"}
            )
            key.setdefault(item_id, {"case": entry["id"]})[letter] = arm
        with Image.open(entry["image"]) as picture:
            picture.save(sitting_dir / "sources" / f"{item_id}.png")
        items.append({"item_id": item_id, "reference": f"sources/{item_id}.png", "clips": clips})
    if not items:
        raise SittingRefused("no MAGREF clip finished, so there is nothing to rate")
    keys_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(keys_dir / "key.json", {"task_id": task_id, "key": key}, indent=1)
    spec = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": "Same person? Two starts compared",
        "kind": "scores",
        "instructions": INSTRUCTIONS,
        "created_at": _now(),
        "root": str(sitting_dir.resolve()),
        "criteria": [
            {
                "criterion_id": cid,
                "label": label,
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": t} for v, t in YES_PARTLY_NO],
            }
            for cid, label in QUESTIONS.items()
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
    }
    validate_spec(spec)
    shown = json.dumps({k: v for k, v in spec.items() if k != "root"}).lower()
    for word in ("magref", "today", "driver", "arm"):
        if word in shown:
            raise SittingRefused(f"the sitting text contains {word!r}")
    spec_path = sitting_dir / "rating_set.json"
    spec_path.write_text(json.dumps(spec, indent=1), encoding="utf-8")
    return {"items": len(items), "spec": str(spec_path)}


def clear_copy(sitting_dir: Path) -> None:
    if sitting_dir.is_dir() and not (sitting_dir / "rating_set.json").exists():
        shutil.rmtree(sitting_dir)


__all__ = ["TrialRuntime", "build_graph", "build_sitting", "make_plan", "run_clips"]
