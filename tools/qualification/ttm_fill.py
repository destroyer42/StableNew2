"""TTM-DRAG-INPAINT-FILL: fill the hole behind a dragged subject with the app's masked edit, then make the drag clips.

    python -m tools.qualification.ttm_fill request --inputs DIR --work DIR
    python -m tools.qualification.ttm_fill fill    --work DIR --prompts FILE [--dry]
    python -m tools.qualification.ttm_fill clips   --inputs DIR --work DIR [--seed N] [--picks FILE]

``--inputs`` holds one folder per picture (``start.png``, ``cutout.png``) and ``spec.json``: ``{name: {"offset": [dx, dy]}}``
in fractions of the picture's width and height.  ``--prompts`` is ``{name: "what the empty background looks like"}``.
``request`` (CPU) writes each edit's source and mask.  ``fill`` compiles one Review masked edit per picture and seed and runs
them through its own queue on a managed Forge it starts and stops (the app must be closed); ``--dry`` only compiles.
``clips`` (CPU) checks each result, writes ``filled.png`` and the drag clip.  ``--picks`` is ``{name: seed}`` where another
seed than ``--seed`` looked better.

Exit codes: 0 ok, 1 refused, 2 stopped, 3 refused at the guards (the app or a Forge is up), 5 a picture did not complete.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from PIL import Image

from src.pipeline.policy_warnings import (
    SURFACE_DESKTOP,
    accepted_warning_records,
    pending_warnings,
    with_accepted_warnings,
)
from src.video import drag_background as fill
from src.video.drag_video_maker import DragRefused, make_drag_clip, with_fill_file, write_clip
from tools.qualification.char_lib_cls1 import run as base
from tools.qualification.cnet_sdxl.plan import CHECKPOINT, RECIPE

SEEDS = (2100, 2101)
#: Discarded: it carries the model load.
WARMUP_SEED = 2099
FRAMES = 81
NEGATIVE = "person, people, animal, creature, monster, statue, body, face, text, watermark"
RUN = "fill_run"
SAMPLING = ("steps", "cfg_scale", "sampler_name", "scheduler", "clip_skip")


def _picture(path: Path) -> np.ndarray:
    with Image.open(path) as opened:
        return np.asarray(opened.convert("RGB")).copy()


def _inputs(folder: Path) -> tuple[np.ndarray, np.ndarray]:
    with Image.open(folder / "cutout.png") as opened:
        hole = np.asarray(opened.convert("L")) > 127
    return _picture(folder / "start.png"), hole


def _spec(inputs: Path) -> dict[str, Any]:
    return dict(json.loads((inputs / "spec.json").read_text(encoding="utf-8")))


def write_requests(inputs: Path, work: Path) -> list[str]:
    """``<work>/<name>/source.png`` and ``mask.png`` for every picture of ``inputs``."""

    names = list(_spec(inputs))
    for name in names:
        request = fill.edit_request(*_inputs(inputs / name))
        folder = work / name
        folder.mkdir(parents=True, exist_ok=True)
        Image.fromarray(request.source).save(folder / "source.png")
        Image.fromarray((request.mask * 255).astype(np.uint8)).save(folder / "mask.png")
    return names


def fill_job(folder: Path, prompt: str, seed: int, output_dir: Path) -> Any:
    """One masked edit of ``<folder>/source.png``, by the builder Review's mask editor uses.  Nothing is submitted.

    Its warnings are recorded as accepted, as Review's Queue button does; ``fill --dry`` prints them.
    """

    from src.controller.masked_edit_service import MaskEditSettings, prepare_mask_edit

    source = folder / "source.png"
    sampling = {key: RECIPE[key] for key in SAMPLING}
    job = prepare_mask_edit(
        source_path=str(source),
        source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        mask_data=(folder / "mask.png").read_bytes(),
        settings=MaskEditSettings(
            prompt,
            denoise=fill.EDIT_DENOISE,
            mask_blur=fill.EDIT_MASK_BLUR,
            only_masked=fill.EDIT_ONLY_MASKED,
        ),
        fallback_config={
            "model": CHECKPOINT,
            "seed": seed,
            "img2img": {**sampling, "model": CHECKPOINT, "seed": seed},
        },
        baseline={"model": CHECKPOINT, "negative_prompt": NEGATIVE, "vae": RECIPE["vae"]},
        output_dir=str(output_dir),
    ).job
    return with_accepted_warnings(job, pending_warnings(job), surface=SURFACE_DESKTOP)


def cases(prompts: Mapping[str, str]) -> list[tuple[str, int]]:
    """The warm-up, then every picture at the first seed, then every picture at the next one."""

    names = list(prompts)
    return [(names[0], WARMUP_SEED), *((name, seed) for seed in SEEDS for name in names)]


def compile_jobs(
    work: Path, prompts: Mapping[str, str]
) -> tuple[list[tuple[Any, Any]], dict[str, dict[str, Any]]]:
    """``(pairs, descriptions)`` as ``char_lib_cls1.run.run_arm`` takes them."""

    pairs: list[tuple[Any, Any]] = []
    rows: dict[str, dict[str, Any]] = {}
    for name, seed in cases(prompts):
        record = fill_job(work / name, prompts[name], seed, work / RUN / "output")
        pairs.append((SimpleNamespace(job_id=record.job_id), record))
        rows[record.job_id] = {"job_id": record.job_id, "picture": name, "seed": seed}
    return pairs, rows


def run_fills(
    work: Path,
    prompts: Mapping[str, str],
    *,
    guards: base.Guards | None = None,
    forge: base.ForgeSession | None = None,
    stack_builder: Callable[[Path, Path], Any] | None = None,
    sampler: Any = None,
) -> base.ArmRun:
    """Compile, start the managed Forge, run every edit once and stop the Forge again (an owned process only)."""

    from src.utils.checkpoint_identity import checkpoint_key
    from tools.acceptance.img_forge_120_default_acceptance import build_default_stack

    (guards or base.Guards()).check()
    pairs, rows = compile_jobs(work, prompts)
    digest = hashlib.sha256(json.dumps(list(rows.values())).encode()).hexdigest()
    with Image.open(work / next(iter(prompts)) / "source.png") as opened:
        size = opened.size
    session = forge or base.ForgeSession()
    build = stack_builder or build_default_stack

    def stack_factory(state_dir: Path, output_dir: Path) -> Any:
        stack = build(state_dir, output_dir)
        base.wait_for_checkpoint(stack.client.get_models, CHECKPOINT, key=checkpoint_key)
        return stack

    try:
        started = session.acquire(("sdxl", CHECKPOINT))
        return base.run_arm(
            None,
            "ttm_fill",
            pairs,
            rows,
            plan_sha=digest,
            intent_sha=digest,
            size=size,
            stack_factory=stack_factory,
            sampler=sampler,
            folder=work / RUN,
            forge=started,
        )
    finally:
        session.close()


def write_clips(
    inputs: Path, work: Path, seed: int, picks: Mapping[str, int] | None = None
) -> dict[str, str]:
    """Each picture's ``filled.png`` and ``drag/``; ``{name: "ok" or why it was refused}``."""

    document = json.loads((work / RUN / "results.json").read_text(encoding="utf-8"))
    made = {(row["picture"], row["seed"]): row.get("path") for row in document["jobs"]}
    said: dict[str, str] = {}
    for name, spec in _spec(inputs).items():
        path = made.get((name, (picks or {}).get(name, seed)))
        if not path:
            said[name] = "no finished picture for that seed"
            continue
        picture, hole = _inputs(inputs / name)
        height, width = hole.shape
        dx, dy = spec["offset"]
        target = work / name / "filled.png"
        try:
            Image.fromarray(fill.filled_from_edit(picture, hole, _picture(Path(path)))).save(target)
            clip = make_drag_clip(
                picture,
                hole,
                [(0, 0), (dx * width, dy * height)],
                FRAMES,
                filled=_picture(target),
            )
        except DragRefused as exc:
            said[name] = str(exc)
            continue
        write_clip(with_fill_file(clip, target), work / name / "drag")
        said[name] = "ok"
    return said


def _fill_command(work: Path, prompts: Mapping[str, str], dry: bool) -> int:
    if dry:
        pairs, _rows = compile_jobs(work, prompts)
        for warning in accepted_warning_records(pairs[0][1].extra_metadata):
            print("accepted warning:", warning.get("title"))
        print(f"{len(pairs)} masked edits compile; nothing was started")
        return 0
    from tools.qualification.vid110.monitor import ResourceSampler

    (work / RUN).mkdir(parents=True, exist_ok=True)
    try:
        result = run_fills(
            work, prompts, sampler=ResourceSampler(log_path=work / RUN / "telemetry.csv")
        )
    except base.RunRefused as exc:
        print(f"refused: {exc}")
        return 3
    for row in result.rows:
        print(row["picture"], row["seed"], row["status"], row.get("wall_seconds"), row["error"])
    if result.device_lost:
        return 2
    return 0 if all(row.get("path") for row in result.rows) else 5


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fill the hole behind a dragged subject.")
    commands = parser.add_subparsers(dest="command", required=True)
    request, run, clips = (commands.add_parser(name) for name in ("request", "fill", "clips"))
    for command in (request, clips):
        command.add_argument("--inputs", type=Path, required=True)
    for command in (request, run, clips):
        command.add_argument("--work", type=Path, required=True)
    run.add_argument("--prompts", type=Path, required=True)
    run.add_argument("--dry", action="store_true")
    clips.add_argument("--seed", type=int, default=SEEDS[0])
    clips.add_argument("--picks", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "request":
            print("written:", ", ".join(write_requests(args.inputs, args.work)))
            return 0
        if args.command == "fill":
            prompts = json.loads(args.prompts.read_text(encoding="utf-8"))
            return _fill_command(args.work, prompts, args.dry)
        picks = json.loads(args.picks.read_text(encoding="utf-8")) if args.picks else None
        said = write_clips(args.inputs, args.work, args.seed, picks)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}")
        return 1
    for name, text in said.items():
        print(f"{name}: {text}")
    return 0 if all(text == "ok" for text in said.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
