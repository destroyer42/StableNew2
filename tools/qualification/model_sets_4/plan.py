"""The four tests as plain frozen data: cases, arms, seeds, pass rules, model files and time estimates.

Every test has its own run folder and plan, so each runs alone. The pass rule is part of the plan, so it is fixed (and in the
plan's digest) before anything runs.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from tools.qualification.bernini_trial.graphs import graph_digest
from tools.qualification.bernini_trial.plan import SourceRefused, file_sha256
from tools.qualification.cnet_pose.library import INDEX_NAME, library_folder
from tools.qualification.wan_move.plan import prepare_picture

VAE, LIGHTNING, CONTROL, ORBIT = "vae", "lightning", "control", "orbit"
TESTS = (VAE, LIGHTNING, CONTROL, ORBIT)
STOCK, FIXED = "stock", "fixed"
STEPS20, LIGHT8 = "steps20", "light8"
NO_CONTROL = "none"
PLAIN, WITH_ORBIT = "plain", "orbit"
SEEDS = {VAE: 2100, LIGHTNING: 2200, CONTROL: 2300, ORBIT: 2400}
STRENGTHS = (0.65, 1.0)
FRAMES, FPS = 81, 16

TEXTURE_VAE = "texture_fix_vae_for_qwen_image_2.1_bf16.safetensors"
LIGHTNING_LORA = "Qwen-Image-Lightning-8steps-V2.0-bf16.safetensors"
CONTROL_PATCH = "Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2602-8steps.safetensors"
ORBIT_LORAS = {
    "high": "wan22_14b_i2v_orbit_high_noise.safetensors",
    "low": "wan22_14b_i2v_orbit_low_noise.safetensors",
}
#: The files under test: test -> (model folder, file name). Size and SHA-256 are read from the provenance file beside each.
NEW_FILES: dict[str, tuple[tuple[str, str], ...]] = {
    VAE: (("vae", TEXTURE_VAE),),
    LIGHTNING: (("loras", LIGHTNING_LORA),),
    CONTROL: (("model_patches", CONTROL_PATCH),),
    ORBIT: tuple(("loras", name) for name in ORBIT_LORAS.values()),
}

#: Skin, cloth, hair and leaves: where a grid or a waxy surface shows.
VAE_PROMPTS = (
    "Close-up photo of an old fisherman's face, deep wrinkles, visible skin pores, grey stubble, soft window light",
    "Close-up photo of a young woman with freckles, bare skin without make-up, loose hairs across her cheek, daylight",
    "Photo of a man with long curly dark hair seen from behind, single strands lit by low evening sun",
    "Macro photo of a folded woollen tweed jacket, coarse weave, loose fibres, side light",
    "Photo of a woman in a plain white linen shirt, creased cloth, seams and buttons sharp, overcast light",
    "Photo of a dense beech hedge in spring, thousands of small fresh leaves, sharp from edge to edge",
    "Photo of an old oak tree with moss on the bark and ferns around the roots, damp forest, soft light",
    "Close-up photo of two hands holding a knitted scarf, skin lines, short nails, thick wool stitches",
)
LIGHTNING_PROMPTS = (
    "Portrait photo of a middle-aged baker with flour on his apron, a brick oven behind him, warm light",
    "Photo of a woman riding a bicycle over a cobbled bridge in the rain, a red umbrella, reflections on the stones",
    'Photo of a small bookshop front with a wooden sign that reads "OPEN LATE", evening, warm light in the window',
    "Photo of three friends sharing a picnic on a lawn, plates of fruit and bread, summer afternoon",
    "Photo of a red fox standing in fresh snow at the edge of a pine forest, early morning",
    "Watercolour painting of a harbour with fishing boats, loose brush strokes, pale blue and ochre",
    "Photo of a tidy kitchen with copper pans on the wall, a bowl of lemons on a marble worktop, morning sun",
    "Full-body photo of a dancer in a green dress in the middle of a jump, plain grey studio background",
)
#: One per pose map. Clothes and place only: the pose comes from the map, or from nothing in the arm without control.
CONTROL_PROMPTS = (
    "Full-body photo of a woman in a blue raincoat and brown boots on a stone path in a park, soft daylight, sharp details",
    "Full-body photo of a man in a grey tracksuit and white trainers in a bright sports hall, wooden floor, sharp details",
    "Full-body photo of a woman in a yellow summer dress and sandals on a quiet beach, clear morning light, sharp details",
    "Full-body photo of a man in a dark coat and scarf on a wide city pavement in autumn, fallen leaves, sharp details",
    "Full-body photo of a woman in jeans and a white shirt beside a wooden bench in a sunny courtyard, sharp details",
    "Full-body photo of a man in a green jacket and hiking boots on a mountain meadow, blue sky, sharp details",
    "Full-body photo of a woman in a red jumper and dark trousers in a plain light studio with a low cube, sharp details",
    "Full-body photo of a man in a white shirt and black trousers on an empty theatre stage, warm light, sharp details",
)
#: ``orbit 360`` is the trigger of the LoRA's page. The page names no direction, so the prompt states one.
ORBIT_PROMPT = (
    "orbit 360 around the person. The camera circles around them to the left, showing them from the side and from behind, "
    "while they stand still."
)

#: Written down before any run.
RULES: dict[str, dict[str, Any]] = {
    VAE: {
        "text": "Passes when the texture-fix VAE is rated better in at least 5 of 8 pairs and worse in at most 1. "
        "Otherwise there is no visible gain and the normal VAE stays.",
        "min_wins": 5,
        "max_losses": 1,
    },
    LIGHTNING: {
        "text": "Passes when 8 steps is rated better than or the same as 20 steps in at least 5 of 8 pairs, a fault is seen "
        "in it in at most 1 pair more than in 20 steps, and its median sampling time is at most half.",
        "min_not_worse": 5,
        "max_extra_faults": 1,
        "max_time_ratio": 0.5,
    },
    CONTROL: {
        "text": "A strength passes when the mean share of pose points found within 10% of body height is at least 0.80, and "
        "its mean look (1 to 5) is at most 0.5 below the pictures without control. One more strength is worth a run only "
        "when both strengths miss, each by no more than 0.10 (pose) and 0.5 (look).",
        "min_pck": 0.8,
        "max_look_loss": 0.5,
        "near_pck": 0.1,
        "near_look": 0.5,
    },
    ORBIT: {
        "text": "CAM-343's rule for one move: with the LoRA the camera really circles and the person stays the same in every "
        "start picture; it circles in more pictures than without the LoRA, or in as many with at least the same overall "
        "score; and its mean overall score is at most 0.5 below. The direction seen is reported beside it.",
        "max_overall_loss": 0.5,
    },
}

#: Seconds per job by arm, the discarded warm-up, and where the figure comes from.
TIMES: dict[str, dict[str, Any]] = {
    VAE: {
        "warmup": 32,
        "arms": {"both": 27},
        "basis": "measured 23 December: 25 s with one decode, 1.5 s for the second",
    },
    LIGHTNING: {
        "warmup": 120,
        "arms": {STEPS20: 123, LIGHT8: 33},
        "basis": "measured 23 December at the same size: 118 to 128 s and 32 to 36 s",
    },
    CONTROL: {
        "warmup": 68,
        "arms": {NO_CONTROL: 18, "control": 27},
        "basis": "18 s measured in the other engine at 9 steps; the control arms are assumed 1.5 times that (not measured)",
    },
    ORBIT: {
        "warmup": 205,
        "arms": {PLAIN: 120, WITH_ORBIT: 120},
        "basis": "measured 93 to 120 s for the plain 2+2 step graph; the LoRA pair is assumed to add nothing (not measured)",
    },
}
STARTUP_SECONDS = 60


@dataclass(frozen=True)
class Job:
    """One prompt sent to ComfyUI. The VAE test's one job yields a picture for each of its two arms."""

    job_id: str
    arm: str
    case: str
    seed: int
    strength: float = 0.0


def control_arm(strength: float) -> str:
    return f"control{round(strength * 100):03d}"


def _pose_cases(webui_models: Path) -> list[dict[str, Any]]:
    folder = library_folder(webui_models / "OpenPose")
    index = folder / INDEX_NAME
    if not index.is_file():
        raise SourceRefused([f"the pose maps of cnet_pose are missing: {index}"])
    maps = [m for m in json.loads(index.read_text(encoding="utf-8"))["maps"] if m["qual"]]
    if len(maps) != len(CONTROL_PROMPTS):
        raise SourceRefused(
            [f"{len(maps)} pose maps are marked for use, not {len(CONTROL_PROMPTS)}"]
        )
    cases = []
    for number, (entry, prompt) in enumerate(zip(maps, CONTROL_PROMPTS, strict=True), start=1):
        image = folder / Path(entry["identity"]).name
        if not image.is_file() or file_sha256(image) != entry["sha256"]:
            raise SourceRefused([f"pose map {entry['map_id']} is missing or changed"])
        cases.append(
            {
                "id": f"c{number}",
                "prompt": prompt,
                "size": [entry["width"], entry["height"]],
                "image": str(image),
                "sha256": entry["sha256"],
                "keypoints": entry["keypoints"],
            }
        )
    return cases


def _picture_cases(inputs: Path) -> list[dict[str, Any]]:
    """The four start pictures of ``{"pictures": [path, ...]}``."""

    data = json.loads(inputs.read_text(encoding="utf-8"))
    pictures = data.get("pictures") if isinstance(data, dict) else None
    if not isinstance(pictures, list) or len(pictures) != 4 or len(set(pictures)) != 4:
        raise SourceRefused(["the inputs file needs four different start pictures"])
    cases = []
    for number, name in enumerate(pictures, start=1):
        image = Path(name)
        if not image.is_file():
            raise SourceRefused([f"start picture {number} does not exist"])
        size = prepare_picture(image).geometry.prepared_dimensions
        cases.append(
            {
                "id": f"c{number}",
                "prompt": ORBIT_PROMPT,
                "size": [size["width"], size["height"]],
                "image": str(image),
                "sha256": file_sha256(image),
            }
        )
    return cases


def build_plan(
    test: str,
    *,
    webui_models: Path | None = None,
    inputs: Path | None = None,
    strengths: Sequence[float] = STRENGTHS,
) -> dict[str, Any]:
    """The frozen plan of one test."""

    if test in (VAE, LIGHTNING):
        prompts = VAE_PROMPTS if test == VAE else LIGHTNING_PROMPTS
        cases = [
            {"id": f"c{n}", "prompt": prompt, "size": [1328, 1328]}
            for n, prompt in enumerate(prompts, start=1)
        ]
    elif test == CONTROL:
        if webui_models is None:
            raise SourceRefused(["the control test needs the folder that holds OpenPose"])
        if not strengths or len({control_arm(s) for s in strengths}) != len(strengths):
            raise SourceRefused(["the control strengths must be different"])
        cases = _pose_cases(webui_models)
    elif test == ORBIT:
        if inputs is None:
            raise SourceRefused(["the orbit test needs --inputs with four start pictures"])
        cases = _picture_cases(inputs)
    else:
        raise SourceRefused([f"unknown test {test}"])
    seed = SEEDS[test]
    plan: dict[str, Any] = {
        "schema": "stablenew.model-sets-4.v1",
        "test": test,
        "seed": seed,
        "rule": RULES[test],
        "cases": cases,
        "run": {"job_limit_minutes": 20},
    }
    if test == CONTROL:
        plan["strengths"] = [float(s) for s in strengths]
    if test == ORBIT:
        plan["frames"] = FRAMES
    plan["jobs"] = [asdict(job) for job in job_list(plan)]
    return plan


def arms_of(plan: Mapping[str, Any]) -> list[tuple[str, float]]:
    """``(arm, control strength)`` of every kind of job the plan sends."""

    if plan["test"] == VAE:
        return [("both", 0.0)]
    if plan["test"] == LIGHTNING:
        return [(STEPS20, 0.0), (LIGHT8, 0.0)]
    if plan["test"] == ORBIT:
        return [(PLAIN, 0.0), (WITH_ORBIT, 0.0)]
    return [(NO_CONTROL, 0.0), *((control_arm(s), s) for s in plan["strengths"])]


def job_list(plan: Mapping[str, Any]) -> list[Job]:
    """All arms of one case follow each other with one seed; which arm goes first changes from case to case."""

    arms = arms_of(plan)
    jobs = []
    for number, case in enumerate(plan["cases"]):
        turn = number % len(arms)
        jobs += [
            Job(f"{case['id']}-{arm}", arm, case["id"], plan["seed"] + number, strength)
            for arm, strength in arms[turn:] + arms[:turn]
        ]
    return jobs


def warmup_job(plan: Mapping[str, Any]) -> Job:
    """Run first after every start, with a seed of its own, and thrown away."""

    arm, strength = arms_of(plan)[-1]
    return Job("warmup", arm, plan["cases"][0]["id"], plan["seed"] + 999, strength)


def jobs_of(plan: Mapping[str, Any]) -> list[Job]:
    return [Job(**entry) for entry in plan["jobs"]]


def case_of(plan: Mapping[str, Any], ident: str) -> Mapping[str, Any]:
    return next(case for case in plan["cases"] if case["id"] == ident)


def outputs_of(plan: Mapping[str, Any], job: Job) -> tuple[str, ...]:
    """The arms whose result one job yields."""

    return (STOCK, FIXED) if plan["test"] == VAE else (job.arm,)


def plan_digest(plan: Mapping[str, Any]) -> str:
    return graph_digest(dict(plan))


def input_name(case: Mapping[str, Any]) -> str:
    return f"ms4_{case['sha256'][:16]}.png"


def estimate(plan: Mapping[str, Any], jobs: Sequence[Job] | None = None) -> dict[str, Any]:
    """Minutes for ``jobs`` (all by default) with the start of ComfyUI and the warm-up, from earlier measured times."""

    times = TIMES[plan["test"]]
    todo = jobs_of(plan) if jobs is None else jobs
    seconds = sum(times["arms"].get(job.arm, times["arms"].get("control", 0)) for job in todo)
    total = seconds + times["warmup"] + STARTUP_SECONDS if todo else 0
    return {"jobs": len(todo), "minutes": round(total / 60, 1), "basis": times["basis"]}


def file_problems(test: str, models_root: Path) -> list[str]:
    """One line for each file under test that is missing or does not match the provenance file beside it."""

    problems = []
    for folder, name in NEW_FILES[test]:
        path = models_root / folder / name
        note = path.with_name(name + ".provenance.json")
        if not path.is_file() or not note.is_file():
            problems.append(f"missing: {folder}/{name} or its provenance file")
            continue
        want = json.loads(note.read_text(encoding="utf-8"))
        if path.stat().st_size != want["size"]:
            problems.append(f"{folder}/{name} has {path.stat().st_size} bytes, not {want['size']}")
        elif file_sha256(path) != want["sha256"]:
            problems.append(f"{folder}/{name} has another SHA-256 than its provenance file")
    return problems
