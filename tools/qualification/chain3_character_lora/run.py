"""The CHAIN-3 jobs on CONT-5's runner: one warm-up, then every person's two arms hop by hop, taking turns.

A hop starts from the hop before it of the same person and arm, checked by SHA-256. A job whose parent was never made is
skipped and the other chains go on. A second run does only what is not finished.
"""

from __future__ import annotations

import json
import os
import shutil
import statistics
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from src.utils.atomic_io import atomic_write_json
from src.video.handoff_frame import PICK_SHARPEST, choose
from tools.qualification.chain3_character_lora import plan as plan_mod
from tools.qualification.cont5_identity import graphs as cont5_graphs
from tools.qualification.cont5_identity import join as join_mod
from tools.qualification.cont5_identity import plan as cont5_plan
from tools.qualification.cont5_identity import run as cont5
from tools.qualification.cont6_three_in_a_row.run import Job

name_of = cont5_graphs.name_of
LOADER = "LoraLoaderModelOnly"
#: Node ids of the character LoRA, the app's own for an imported LoRA's first slot.
LORA_NODE = {"high": "100", "low": "200"}
SPEED_LORA = {"high": "a14b_lora_high", "low": "a14b_lora_low"}


# ------------------------------------------------------------------ jobs


def _job(plan: Mapping[str, Any], key: str, arm: str, seed: int, pid: str, hop: int) -> Job:
    clip = cont5_plan.Clip(key, key, arm, int(seed), int(plan["arms"][arm]["frames"]))
    # ``setting`` names the LoRA's person, so the runner checks every person's LoRA against ComfyUI's list
    return Job(
        key,
        "clip",
        key,
        clip,
        pid if arm == plan_mod.LORA else "",
        method=arm,
        output="frames",
        launch=plan["launch"],
        picture=pid,
        hop=hop,
    )


def clips_of(plan: Mapping[str, Any], people: Sequence[Mapping[str, Any]]) -> list[Job]:
    """The counted clips in run order: people with a LoRA first, and the arm that goes first changes with every pair."""

    jobs: list[Job] = []
    pairs = 0
    for person in sorted(people, key=lambda p: not p["loras"]):
        for hop in plan_mod.HOPS:
            arms = plan_mod.arms_of(person)
            if len(arms) == 2:
                arms = arms if pairs % 2 == 0 else arms[::-1]
                pairs += 1
            pid, seed = person["id"], person["seeds"][hop - 1]
            jobs += [_job(plan, plan_mod.hop_key(pid, a, hop), a, seed, pid, hop) for a in arms]
    return jobs


def steps_of(
    plan: Mapping[str, Any], people: Sequence[Mapping[str, Any]], *, canary: bool = False
) -> list[Job]:
    """The warm-up and the counted clips; for the canary only the first pair of them."""

    clips = clips_of(plan, people)
    warm = _job(plan, plan_mod.WARM_UP, "today", plan["warm_up_seed"], clips[0].picture, 1)
    return [warm, *(clips[:2] if canary else clips)]


# ------------------------------------------------------------------ graphs


def with_character_lora(
    plan: Mapping[str, Any], graph: cont5_graphs.Graph, person: Mapping[str, Any]
) -> cont5_graphs.Graph:
    """``graph`` with the person's LoRA between each expert's speed LoRA and what used it, as the app chains one."""

    graph = json.loads(json.dumps(graph))
    for half, lora in person["loras"].items():
        speed_name = plan["models"][SPEED_LORA[half]]["filename"]
        speed = [
            key
            for key, node in graph.items()
            if node["class_type"] == LOADER and node["inputs"]["lora_name"] == speed_name
        ]
        users = [
            (node, name)
            for node in graph.values()
            for name, value in node["inputs"].items()
            if speed and value == [speed[0], 0]
        ]
        node_id = LORA_NODE[half]
        if len(speed) != 1 or len(users) != 1 or node_id in graph:
            raise cont5.Refused(
                f"the Continue graph has no single {half}-noise speed LoRA to follow"
            )
        node, name = users[0]
        node["inputs"][name] = [node_id, 0]
        graph[node_id] = {
            "class_type": LOADER,
            "inputs": {
                "model": [speed[0], 0],
                "lora_name": plan_mod.lora_name(person, half),
                "strength_model": lora["strength"],
            },
        }
    return graph


def names(_view: Mapping[str, Any], job: Job) -> dict[str, str]:
    return {"handoff": name_of(job.case, "handoff")}


def continue_spec(plan: Mapping[str, Any]) -> Any:
    from src.app.site_phone_video import DefaultWorkflowRegistryPort

    return DefaultWorkflowRegistryPort().get(*plan["workflow"])


def moved_on(plan: Mapping[str, Any]) -> str:
    """Why the plan's workflow is not today's Continue any more, or an empty string."""

    from src.app.site_phone_video import DefaultWorkflowRegistryPort, _phone_specs, make_video_spec
    from src.video.workflow_catalog_wan_a14b import a14b_launch_attention

    spec = make_video_spec(_phone_specs(DefaultWorkflowRegistryPort()))
    now = [*spec.registry_key, a14b_launch_attention(spec)] if spec else None
    wanted = [*plan["workflow"], plan["launch"]]
    return "" if now == wanted else f"the plan runs {wanted}, but today's Continue is {now}"


# ------------------------------------------------------------------ the run


class Study:
    """Readies each job's start frame from its parent, builds its graph and records where it came from."""

    def __init__(
        self,
        plan: Mapping[str, Any],
        people: Sequence[Mapping[str, Any]],
        layout: cont5.Layout,
        *,
        frames: Callable[[Path, Sequence[int]], Any] = join_mod.read_frames,
    ) -> None:
        self.plan, self.people, self.layout = plan, people, layout
        self.read_frames = frames
        self.view = plan_mod.view(plan, people)
        self.digest = plan_mod.run_digest(plan, people)
        self.spec = continue_spec(plan)
        self.records: dict[str, dict[str, Any]] = {}
        self._client: Any = None

    def _input(self, key: str, what: str) -> Path:
        return self.layout.inputs / name_of(key, what)

    def prepare(self) -> None:
        """The start pictures at their run size and the originals for the sitting, both without metadata."""

        self.layout.inputs.mkdir(parents=True, exist_ok=True)
        for person in self.people:
            for field, what in (("start_picture", "start"), ("original_picture", "picture")):
                with Image.open(person[field]["path"]) as source:
                    image = ImageOps.exif_transpose(source).convert("RGB")
                if what == "start":
                    image = ImageOps.fit(image, tuple(person["size"]), Image.LANCZOS)
                Image.fromarray(np.asarray(image)).save(self._input(person["id"], what))

    def build(self, _view: Mapping[str, Any], job: Job) -> cont5_graphs.Graph:
        from src.video.workflow_catalog_wan_a14b import WAN_A14B_DEFAULT_NEGATIVE

        case = cont5_plan.case_of(self.view, job.case)
        request = cont5_graphs._request(
            job.clip,
            {
                "seed": job.clip.seed,
                "frame_count": job.clip.frames,
                "source_preparation": {
                    "target_dimensions": {"width": case["size"][0], "height": case["size"][1]}
                },
            },
            name_of(job.case, "handoff"),
            case["prompt"],
            WAN_A14B_DEFAULT_NEGATIVE,
        )
        graph = cont5_graphs._compile(self.spec, request)
        if job.method == plan_mod.LORA:
            graph = with_character_lora(
                self.plan, graph, plan_mod.person_of(self.people, job.picture)
            )
        return graph

    def _hand_off(self, job: Job, parent: Path, parent_sha: str) -> None:
        """The job's start frame, written once from its parent and checked ever after."""

        target = self._input(job.key, "handoff")
        record_path = self.layout.root / "handoffs" / f"{job.key}.json"
        if record_path.is_file():
            record = json.loads(record_path.read_text(encoding="utf-8"))
            if record["parent_sha256"] != parent_sha:
                raise cont5.Refused(f"{job.key}: its start frame was taken from another parent")
            if not target.is_file() or plan_mod.file_sha256(target) != record["handoff_sha256"]:
                raise cont5.Refused(f"{job.key}: {target} is missing or has changed")
            self.records[job.key] = record
            return
        index = None
        if job.hop == 1:
            shutil.copyfile(parent, target)
        else:
            folder = self.layout.root / "handoff_frames" / job.key
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
            size = plan_mod.person_of(self.people, job.picture)["size"]
            found = []
            for number, frame in enumerate(self.read_frames(parent, size)):
                found.append(folder / f"{number:03d}.png")
                Image.fromarray(np.asarray(frame)).save(found[-1])
            index = choose([str(p) for p in found], PICK_SHARPEST).index
            if index is None:
                raise cont5.Refused(f"{job.key}: no start frame could be chosen from {parent}")
            shutil.copyfile(found[index], target)
        record = {
            "parent": str(parent),
            "parent_sha256": parent_sha,
            "handoff_index": index,
            "handoff_sha256": plan_mod.file_sha256(target),
        }
        record_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(record_path, record, indent=1)
        self.records[job.key] = record

    def before_step(self, job: Job, results: dict[str, Any]) -> str | None:
        """Ready the job's start frame, or say why it is not run."""

        if job.hop == 1:
            parent = self._input(job.picture, "start")
            self._hand_off(job, parent, plan_mod.file_sha256(parent))
            return None
        before = cont5.completed_row(
            results, plan_mod.hop_key(job.picture, job.method, job.hop - 1)
        )
        if before is None:
            return "the hop before it was never made"
        if job.method == plan_mod.LORA:
            pair = pair_difference(self.plan, self.layout, results, job.picture)
            if pair is not None and not pair["changes_the_clip"]:
                return f"the person's LoRA changed only {pair['percent']}% of the first clip"
        self._hand_off(job, Path(before["path"]), before["output_sha256"])
        return None

    def collect(
        self,
        client: Any,
        view: Mapping[str, Any],
        layout: cont5.Layout,
        job: Job,
        items: Sequence[Mapping[str, Any]],
        input_digests: set[str],
        row: dict[str, Any],
        probe: Callable[[Path], dict[str, Any]],
        encode: Callable[[Path, int, Path], Path],
    ) -> None:
        row.update(picture=job.picture, hop=job.hop, parent=self.records[job.key])
        # the first job after a start of ComfyUI also loads the models; its time is not a clip time
        row["cold"], self._client = client is not self._client, client
        sized = {**view, "size": cont5_plan.case_of(self.view, job.case)["size"]}
        cont5._collect(client, sized, layout, job, items, input_digests, row, probe, encode)


def stage_loras(people: Sequence[Mapping[str, Any]], models_root: Path) -> dict[str, Any]:
    """Put every LoRA where this test's ComfyUI looks (a hard link, or a copy); returns their pins for the model check."""

    pins = {}
    for folder in ("loras", "diffusion_models"):
        (models_root / folder).mkdir(parents=True, exist_ok=True)
    for person in people:
        for half, lora in person["loras"].items():
            name = plan_mod.lora_name(person, half)
            source, target = Path(lora["path"]), models_root / "loras" / name
            if not target.is_file():
                try:
                    os.link(source, target)
                except OSError:
                    partial = target.with_suffix(".partial")
                    shutil.copyfile(source, partial)
                    partial.replace(target)
            pins[f"{person['id']} {half}-noise LoRA"] = {
                "role": "loras",
                "filename": name,
                "size": source.stat().st_size,
                "sha256": lora["sha256"],
            }
    return pins


# ------------------------------------------------------------------ the run's own records


def verify_chain(
    plan: Mapping[str, Any], people: Sequence[Mapping[str, Any]], results: Mapping[str, Any]
) -> None:
    """Every finished clip is still the file that was made, and every hop's parent is the hop before it."""

    for job in clips_of(plan, people):
        row = cont5.completed_row(results, job.step_id)
        if row is None:
            continue
        path = Path(row["path"])
        if not path.is_file() or plan_mod.file_sha256(path) != row["output_sha256"]:
            raise cont5.Refused(
                f"{job.step_id}: {path} is missing or has changed since it was made"
            )
        if job.hop > 1:
            before = cont5.completed_row(
                results, plan_mod.hop_key(job.picture, job.method, job.hop - 1)
            )
            if before is None or row["parent"]["parent_sha256"] != before["output_sha256"]:
                raise cont5.Refused(f"{job.step_id}: its recorded parent is not the hop before it")


def pair_difference(
    plan: Mapping[str, Any], layout: cont5.Layout, results: Mapping[str, Any], pid: str
) -> dict[str, Any] | None:
    """How far a person's two first clips differ, from the frames ComfyUI saved (both start from the same picture)."""

    folders = []
    for arm in plan_mod.ARMS:
        key = plan_mod.hop_key(pid, arm, 1)
        if cont5.completed_row(results, key) is None:
            return None
        folders.append(sorted((layout.frames / key).glob("*.png")))
    if not folders[0] or len(folders[0]) != len(folders[1]):
        raise cont5.Refused(f"{pid}: the saved frames of its first two clips are not complete")
    shares = []
    for one, other in zip(*folders, strict=True):
        with Image.open(one) as a, Image.open(other) as b:
            left, right = np.asarray(a.convert("RGB")), np.asarray(b.convert("RGB"))
        shares.append(join_mod.difference(left, right) / 255 * 100)
    mean = statistics.fmean(shares)
    return {
        "person": pid,
        "percent": round(mean, 3),
        "largest_frame_percent": round(max(shares), 3),
        "changes_the_clip": mean >= float(plan["canary"]["min_percent"]),
    }


def canary_person(plan: Mapping[str, Any], people: Sequence[Mapping[str, Any]]) -> str | None:
    """Whose pair is the canary, or ``None`` when nobody has a LoRA."""

    first = clips_of(plan, people)[0].picture
    return first if plan_mod.person_of(people, first)["loras"] else None


def summary(
    plan: Mapping[str, Any], people: Sequence[Mapping[str, Any]], layout: cont5.Layout
) -> dict[str, Any]:
    results = cont5.load_results(layout, plan_mod.run_digest(plan, people))
    fields = ("step_id", "arm", "status", "attempt", "wall_seconds", "cold", "error")
    clips = clips_of(plan, people)
    warm = {
        arm: [
            row["wall_seconds"]
            for row in results["rows"]
            if row["status"] == "completed"
            and row["arm"] == arm
            and not row.get("cold")
            and row["step_id"] != plan_mod.WARM_UP
        ]
        for arm in plan_mod.ARMS
    }
    pairs = [pair_difference(plan, layout, results, p["id"]) for p in people if p["loras"]]
    return {
        "rows": [{k: row.get(k) for k in fields} for row in results["rows"]],
        "median_seconds": {a: statistics.median(v) if v else None for a, v in warm.items()},
        "first_clip_differences": [p for p in pairs if p],
        "today_arm_only": [p["id"] for p in people if not p["loras"]],
        "missing": [j.step_id for j in clips if cont5.completed_row(results, j.step_id) is None],
    }
