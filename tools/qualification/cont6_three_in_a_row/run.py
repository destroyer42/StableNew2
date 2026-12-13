"""The CONT-6 jobs: chained hops on CONT-5's runner.

Every hop starts from the hop before it of the same picture and method, checked by SHA-256, so a job can never start from
the wrong parent. A job whose parent was never made is skipped; the other chains go on. A second run does only what is not
finished. Before each job ``Study.before_step`` writes that job's hand-off files (and, for the redraw method, its corrected
frame) into the run folder.

Order, chosen to swap models as rarely as possible: all held-frames hops and the first face edits (baseline launch); all of
today's hops and the first redraw hops (CK launch); the second and then the third face edits and redraw hops, one launch
each; then the motion clips.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from src.utils.atomic_io import atomic_write_json
from src.video.handoff_frame import PICK_SHARPEST, choose
from tools.qualification.cont5_identity import graphs as cont5_graphs
from tools.qualification.cont5_identity import join as join_mod
from tools.qualification.cont5_identity import plan as cont5_plan
from tools.qualification.cont5_identity import run as cont5
from tools.qualification.cont6_three_in_a_row import face as face_mod
from tools.qualification.cont6_three_in_a_row import plan as plan_mod

STAYS, RETURNS = "stays", "returns"
name_of = cont5_graphs.name_of
Detector = Callable[[Sequence[Path]], list[list[list[float]]]]


@dataclass(frozen=True)
class Job(cont5.Step):
    """One GPU job. ``method`` is the arm, ``output`` what its graph saves, ``launch`` the ComfyUI profile."""

    method: str = ""
    output: str = ""
    launch: str = ""
    picture: str = ""
    hop: int = 0  # 1 to 3 in part A; the motion clip's number in part B
    corrected: bool = False  # part B: the face-corrected hand-off frame is the reference

    @property
    def arm(self) -> str:
        return self.method

    @property
    def graph_kind(self) -> str:
        return self.output

    @property
    def profile(self) -> str:
        return self.launch

    @property
    def key(self) -> str:
        """The clip this job makes or corrects; an edit's retry shares its clip's key."""

        return self.step_id.split("__edit")[0]


def _clip(
    plan: Mapping[str, Any],
    key: str,
    method: str,
    picture: str,
    hop: int,
    *,
    corrected: bool = False,
) -> Job:
    seed = plan_mod.case_of(plan_mod.view(plan), key)["seed"]
    frames = int(plan["arms"][method]["frames"])
    output, launch = {
        "today": ("frames", "ck"),
        "redraw": ("frames", "ck"),
        "bernini_hold": ("frames", "baseline"),
        "motion": ("motion", "ck"),
    }[method]
    return Job(
        key,
        "clip",
        key,
        cont5_plan.Clip(key, key, method, int(seed), frames),
        "B" if method == "bernini_hold" else "",
        method=method,
        output=output,
        launch=launch,
        picture=picture,
        hop=hop,
        corrected=corrected,
    )


def _edits(key: str, picture: str, hop: int) -> list[Job]:
    """The face edit of one hand-off frame and its retry (skipped when the first lines up)."""

    return [
        Job(
            f"{key}__{suffix}",
            "edit",
            case,
            method="redraw",
            output="edit",
            launch="baseline",
            picture=picture,
            hop=hop,
        )
        for suffix, case in (("edit", key), ("edit2", plan_mod.retry_key(key)))
    ]


def steps_of(plan: Mapping[str, Any]) -> list[Job]:
    pictures = plan_mod.pictures(plan)
    hops = range(1, len(plan["cases"][0]["hops"]) + 1)

    def clips(method: str, number: int) -> list[Job]:
        return [
            _clip(plan, plan_mod.hop_key(p, method, number), method, p, number) for p in pictures
        ]

    def edits(number: int) -> list[Job]:
        return [
            job
            for p in pictures
            for job in _edits(plan_mod.hop_key(p, "redraw", number), p, number)
        ]

    steps = [job for number in hops for job in clips("bernini_hold", number)]
    steps += edits(1)
    steps += [job for number in hops for job in clips("today", number)]
    steps += clips("redraw", 1)
    for number in list(hops)[1:]:
        steps += edits(number) + clips("redraw", number)
    keys = plan_mod.part_b_keys(plan)
    first, second = (parent["case"] for parent in plan["part_b"]["parents"])
    steps.append(_clip(plan, keys["b1"], "motion", first, 1))
    steps.append(_clip(plan, keys["b2"], "motion", second, 2))
    steps += _edits(keys["b2c"], first, 2)
    steps.append(_clip(plan, keys["b2c"], "motion", first, 2, corrected=True))
    return steps


def _held_as_frames(view: Mapping[str, Any], job: Job) -> cont5_graphs.Graph:
    """CONT-5's setting B graph, saving its frames so every method's clip gets the same encode."""

    graph = cont5_graphs.bernini_graph(view, job.clip, cont5_graphs.SETTING_B)
    if (graph["19"]["class_type"], graph["20"]["class_type"]) != ("CreateVideo", "SaveVideo"):
        raise cont5.Refused("the Bernini-R graph no longer ends in CreateVideo and SaveVideo")
    pixels = graph["19"]["inputs"]["images"]
    del graph["20"]
    graph["19"] = {
        "class_type": "SaveImage",
        "inputs": {"images": pixels, "filename_prefix": f"cont6/{job.case}"},
    }
    return graph


def build(view: Mapping[str, Any], job: Job) -> cont5_graphs.Graph:
    if job.clip is None:
        return cont5_graphs.edit_graph(view, job.case)
    if job.method == "bernini_hold":
        return _held_as_frames(view, job)
    if job.method == "motion":
        reference = name_of(job.case, "redrawn") if job.corrected else None
        return cont5_graphs.motion_graph(view, job.clip, reference=reference)
    start = "handoff" if job.method == "today" else "redrawn"
    return cont5_graphs.continue_graph(view, job.clip, image=name_of(job.case, start))


def names(view: Mapping[str, Any], job: Job) -> dict[str, str]:
    """``label -> file name in the run folder's inputs`` of what one job uploads."""

    if job.method == "today":
        return {"handoff": name_of(job.case, "handoff")}
    found = cont5.input_names(view, job)
    if job.corrected:
        found = {
            "redrawn": name_of(job.case, "redrawn"),
            "handoff": found["handoff"],
            "driver": found["driver"],
        }
    return found


def look_strip(picture: Path, handoff: Path, frames: np.ndarray, target: Path) -> Path:
    """For the look after the first motion clip: the original picture, the parent's hand-off frame, then ten frames of
    the clip spread over its whole length.
    """

    chosen = [round(i * (len(frames) - 1) / 9) for i in range(10)]
    with Image.open(picture) as one, Image.open(handoff) as two:
        cells = [("picture", one.convert("RGB")), ("hand-off", two.convert("RGB"))]
    cells += [(f"frame {i}", Image.fromarray(np.asarray(frames[i]))) for i in chosen]
    width, height = cells[0][1].width // 2, cells[0][1].height // 2
    sheet = Image.new("RGB", (6 * (width + 4), 2 * (height + 20)), "white")
    for position, (label, image) in enumerate(cells):
        left, top = (position % 6) * (width + 4), (position // 6) * (height + 20)
        sheet.paste(image.resize((width, height), Image.LANCZOS), (left, top + 20))
        ImageDraw.Draw(sheet).text((left + 4, top + 4), label, fill="black")
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, format="PNG")
    return target


class Study:
    """What the runner asks for between jobs: each job's inputs, and what is recorded about them."""

    def __init__(
        self,
        plan: Mapping[str, Any],
        layout: cont5.Layout,
        *,
        cont3_run: Path,
        cont5_run: Path,
        drivers: Path,
        detector: Detector,
        frames: Callable[[Path, Sequence[int]], Any] = join_mod.read_frames,
    ) -> None:
        self.plan, self.layout = plan, layout
        self.cont3_run, self.cont5_run, self.drivers = cont3_run, cont5_run, drivers
        self.detector, self.read_frames = detector, frames
        self.view = plan_mod.view(plan)
        self.digest = plan_mod.plan_digest(plan)
        self.records: dict[str, dict[str, Any]] = {}
        self.notes: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ hand-off files

    def record_path(self, key: str) -> Path:
        return self.layout.root / "handoffs" / f"{key}.json"

    def _input(self, key: str, what: str) -> Path:
        return self.layout.inputs / name_of(key, what)

    def hand_off(
        self,
        key: str,
        picture: str,
        parent: Path,
        parent_sha: str,
        *,
        first: bool = False,
        face: bool = False,
    ) -> dict[str, Any]:
        """The files a job takes from its parent clip, written once and checked ever after.

        ``first`` is a hop from the CONT-3 parent: its hand-off files are the ones CONT-5 used. Every other hand-off is the
        sharpest of the parent's last 8 frames, the product's rule.
        """

        record_path = self.record_path(key)
        if record_path.is_file():
            record = json.loads(record_path.read_text(encoding="utf-8"))
            if record["parent_sha256"] != parent_sha:
                raise cont5.Refused(
                    f"{key}: its hand-off files were taken from another parent clip"
                )
            for name, sha in record["files"].items():
                path = self.layout.inputs / name
                if not path.is_file() or plan_mod.file_sha256(path) != sha:
                    raise cont5.Refused(f"{key}: {path} is missing or has changed")
            self.records[key] = record
            return record

        leads = self.plan["arms"]["bernini_hold"]["held_lead"]
        edit = self.plan["arms"]["redraw"]["edit"]
        sources = {"picture": self._input(picture, "picture")}
        if first:
            index = int(plan_mod.case_of(self.plan, picture)["handoff"]["index"])
            sources["handoff"] = self._input(picture, "handoff")
            for lead in leads:
                sources[f"lead{lead:02d}"] = self._input(picture, f"lead{lead:02d}")
        else:
            folder = self.layout.root / "handoff_frames" / key
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
            found = []
            for number, frame in enumerate(self.read_frames(parent, self.plan["size"])):
                found.append(folder / f"{number:03d}.png")
                Image.fromarray(np.asarray(frame)).save(found[-1])
            index = choose([str(p) for p in found], PICK_SHARPEST).index
            if index is None or index < len(leads) - 1:
                raise cont5.Refused(f"{key}: no hand-off frame could be chosen from {parent}")
            sources["handoff"] = found[index]
            for offset, lead in enumerate(leads):
                sources[f"lead{lead:02d}"] = found[index - len(leads) + 1 + offset]

        cases = [key]
        if face:
            cases.append(plan_mod.retry_key(key))
        files = {}
        for case in cases:
            for what, source in sources.items():
                shutil.copyfile(source, self._input(case, what))
                files[name_of(case, what)] = plan_mod.file_sha256(self._input(case, what))
            with Image.open(sources["handoff"]) as handoff:
                handoff.convert("RGB").resize(
                    (int(edit["width"]), int(edit["height"])), Image.LANCZOS
                ).save(self._input(case, "handoff_large"), format="PNG")
            files[name_of(case, "handoff_large")] = plan_mod.file_sha256(
                self._input(case, "handoff_large")
            )

        record = {
            "parent": str(parent),
            "parent_sha256": parent_sha,
            "handoff_index": index,
            "handoff_sha256": plan_mod.file_sha256(sources["handoff"]),
            "files": files,
            "faces": None,
            "head": None,
        }
        if face:
            try:
                record["faces"] = self.detector([self._input(key, "handoff")])[0]
            except RuntimeError as exc:
                raise cont5.Refused(str(exc)) from exc
            record["head"] = face_mod.head_of(record["faces"], self.plan["arms"]["redraw"]["face"])
        record_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(record_path, record, indent=1)
        self.records[key] = record
        return record

    def first_parent(self, picture: str) -> tuple[Path, str]:
        parent = plan_mod.case_of(self.plan, picture)["parent"]
        return self.cont3_run / parent["path"], parent["sha256"]

    def part_b_parent(self, job: Job) -> tuple[Path, str]:
        which = "b2" if job.key == plan_mod.part_b_keys(self.plan)["b2"] else "b1"
        parent = plan_mod.part_b_parent(self.plan, which)
        return self.cont5_run / parent["run_file"], parent["sha256"]

    def prepare(self, driver_step: Callable[..., Path] = cont5.prepare_driver) -> None:
        """Every input that needs no new clip: CONT-5's copies and driving clips, the first hops' hand-offs and the
        motion clips' (which includes the face detector's first run).
        """

        cont5.prepare_inputs(
            self.plan,
            self.layout,
            self.cont3_run,
            self.drivers,
            driver_step=driver_step,
        )
        for job in steps_of(self.plan):
            if job.kind == "clip" and job.method != "motion" and job.hop == 1:
                parent, sha = self.first_parent(job.picture)
                self.hand_off(
                    job.key,
                    job.picture,
                    parent,
                    sha,
                    first=True,
                    face=job.method == "redraw",
                )
            elif job.kind == "clip" and job.method == "motion":
                parent, sha = self.part_b_parent(job)
                self.hand_off(job.key, job.picture, parent, sha, face=job.corrected)

    # ------------------------------------------------------------------ between jobs

    def before_step(self, job: Job, results: dict[str, Any]) -> str | None:
        """Ready ``job``'s inputs, or say why it is not run."""

        if job.method == "motion" or job.key == plan_mod.part_b_keys(self.plan)["b2c"]:
            skip = self._motion_skip(job, results)
            if skip:
                return skip
            parent, sha = self.part_b_parent(job)
            first, face = False, job.key == plan_mod.part_b_keys(self.plan)["b2c"]
        elif job.hop == 1:
            (parent, sha), first, face = (
                self.first_parent(job.picture),
                True,
                job.method == "redraw",
            )
        else:
            before = plan_mod.hop_key(job.picture, job.method, job.hop - 1)
            row = cont5.completed_row(results, before)
            if row is None:
                return "the hop before it was never made"
            parent, sha = Path(row["path"]), row["output_sha256"]
            first, face = False, job.method == "redraw"
        record = self.hand_off(job.key, job.picture, parent, sha, first=first, face=face)
        if job.kind == "edit":
            return self._edit_skip(job, record, results)
        if job.method == "redraw" or job.corrected:
            return self._correct(job.key, record, results)
        return None

    def _motion_skip(self, job: Job, results: dict[str, Any]) -> str | None:
        keys = plan_mod.part_b_keys(self.plan)
        if job.key == keys["b1"]:
            return None
        made = cont5.completed_row(results, keys["b1"])
        if made is None:
            return "the first motion clip was never made"
        decision = (results.get("look") or {}).get("decision")
        if decision is None:
            strip = look_strip(
                self._input(keys["b1"], "picture"),
                self._input(keys["b1"], "handoff"),
                self.read_frames(Path(made["path"]), self.plan["size"]),
                self.layout.look / "first_motion_clip.png",
            )
            raise cont5.JoinLook(f"look at {strip} and record stays or returns")
        wanted = STAYS if job.key == keys["b2"] else RETURNS
        return None if decision == wanted else f"the look says the new place {decision}"

    def _edit_skip(
        self, job: Job, record: Mapping[str, Any], results: Mapping[str, Any]
    ) -> str | None:
        if record["head"] is None:
            return "no face was found in the hand-off frame"
        if job.step_id.endswith("__edit2"):
            first = cont5.completed_row(results, f"{job.key}__edit")
            if first is not None and first["paste"]["aligned"] != "not_applied":
                return "the first edit lined up"
        for case in self.view["cases"]:
            if case["case"] == job.case:
                case["head"] = record["head"]
        return None

    def _correct(
        self, key: str, record: Mapping[str, Any], results: Mapping[str, Any]
    ) -> str | None:
        """Write the frame a redraw hop starts from and note where it came from."""

        target = self._input(key, "redrawn")
        first = cont5.completed_row(results, f"{key}__edit")
        second = cont5.completed_row(results, f"{key}__edit2")

        def lined_up(row: Mapping[str, Any] | None) -> bool:
            return row is not None and row["paste"]["aligned"] != "not_applied"

        note: dict[str, Any] = {"used": False, "from": "", "reason": "", "paste": None}
        if record["head"] is None:
            shutil.copyfile(self._input(key, "handoff"), target)
            note["reason"] = "no face was found; the hand-off frame is unchanged"
        elif lined_up(first):
            if not target.is_file() or plan_mod.file_sha256(target) != first["output_sha256"]:
                raise cont5.Refused(f"{key}: the corrected frame {target} is not the edit's")
            note.update({"used": True, "from": "edit", "paste": first["paste"]})
        elif lined_up(second):
            shutil.copyfile(self._input(plan_mod.retry_key(key), "redrawn"), target)
            note.update({"used": True, "from": "edit2", "paste": second["paste"]})
        elif first is not None or second is not None:
            shutil.copyfile(self._input(key, "handoff"), target)
            note["reason"] = "no edit lined up; the hand-off frame is unchanged"
        else:
            return "no edit of its face finished"
        self.notes[key] = note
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
        row.update(picture=job.picture, hop=job.hop)
        if job.kind == "clip":
            record = self.records[job.key]
            row["parent"] = {
                name: record[name]
                for name in ("parent", "parent_sha256", "handoff_index", "handoff_sha256")
            }
            if job.key in self.notes:
                row["correction"] = self.notes[job.key]
        cont5._collect(client, view, layout, job, items, input_digests, row, probe, encode)


# ------------------------------------------------------------------ the run's own records


def verify_chain(plan: Mapping[str, Any], results: Mapping[str, Any]) -> None:
    """Every finished clip is still the file that was made, and every hop's parent is the hop before it."""

    for job in steps_of(plan):
        row = cont5.completed_row(results, job.step_id) if job.kind == "clip" else None
        if row is None:
            continue
        path = Path(row["path"])
        if not path.is_file() or plan_mod.file_sha256(path) != row["output_sha256"]:
            raise cont5.Refused(
                f"{job.step_id}: {path} is missing or has changed since it was made"
            )
        if job.method != "motion" and job.hop > 1:
            before = cont5.completed_row(
                results, plan_mod.hop_key(job.picture, job.method, job.hop - 1)
            )
            if before is None or row["parent"]["parent_sha256"] != before["output_sha256"]:
                raise cont5.Refused(f"{job.step_id}: its recorded parent is not the hop before it")


def record_look(layout: cont5.Layout, digest: str, decision: str, reason: str) -> dict[str, Any]:
    """What the session saw in the first motion clip; it chooses the second one. Recorded once."""

    results = cont5.load_results(layout, digest)
    if results.get("look"):
        raise cont5.Refused(f"the look is already recorded: {results['look']['decision']}")
    if decision not in (STAYS, RETURNS) or not reason.strip():
        raise cont5.Refused("the look is stays or returns, with a reason")
    if not any(
        r["step_id"].endswith("__b1") and r["status"] == "completed" for r in results["rows"]
    ):
        raise cont5.Refused("the first motion clip has not been made")
    results["look"] = {"decision": decision, "reason": reason.strip(), "at": cont5._now()}
    cont5.save_results(layout, results)
    return results["look"]


def expected_clips(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[Job]:
    """The clips a finished run holds: every hop, the first motion clip and the second one the look chose."""

    keys = plan_mod.part_b_keys(plan)
    decision = (results.get("look") or {}).get("decision")
    unused = {STAYS: {keys["b2c"]}, RETURNS: {keys["b2"]}}.get(decision, {keys["b2c"]})
    return [j for j in steps_of(plan) if j.kind == "clip" and j.step_id not in unused]


def summary(plan: Mapping[str, Any], layout: cont5.Layout) -> dict[str, Any]:
    results = cont5.load_results(layout, plan_mod.plan_digest(plan))
    rows = []
    for row in results["rows"]:
        kept = {k: row.get(k) for k in ("step_id", "status", "attempt", "wall_seconds", "error")}
        if row.get("correction"):
            kept["correction"] = {k: row["correction"][k] for k in ("used", "from", "reason")}
        if row.get("paste"):
            kept["aligned"] = row["paste"]["aligned"]
        if row.get("parent"):
            kept["handoff_index"] = row["parent"]["handoff_index"]
        rows.append(kept)
    missing = [
        j.step_id
        for j in expected_clips(plan, results)
        if cont5.completed_row(results, j.step_id) is None
    ]
    return {"rows": rows, "look": results.get("look"), "missing": missing}
