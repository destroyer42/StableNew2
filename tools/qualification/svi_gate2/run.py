"""Run the screen on a ComfyUI the harness starts itself.

The operator pauses the queue first; ``before_job`` may stop the run between two jobs (raise ``RunStopped``), and a later
call carries on from ``results.json``.  Sources under ``cont3_run`` are read only.
"""

from __future__ import annotations

import shutil
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from src.utils.atomic_io import atomic_write_json
from src.video.frames_out import encode_frames_out
from src.video.handoff_frame import sharpest_index
from tools.qualification.bernini_trial.plan import file_sha256
from tools.qualification.bernini_trial.run import (
    POLL_SECONDS,
    Layout,
    RunStopped,
    TrialRefused,
    TrialRuntime,
    _error_text,
    _history_entry,
    _read,
    default_client,
)
from tools.qualification.ident_screen.run import Sampler
from tools.qualification.svi_gate2 import graphs
from tools.qualification.svi_gate2 import plan as plan_mod
from tools.qualification.svi_gate2.verdict import CHALLENGER
from tools.qualification.wan_move.run import saved_frames

JOB_LIMIT_SECONDS = 15 * 60


@dataclass
class Screen:
    plan: Mapping[str, Any]
    layout: Layout
    cont3_run: Path  # CONT-6's parents, hand-off frames and pictures
    pictures: Path  # the hard cases' pictures
    log: Callable[[str], None] = print

    def __post_init__(self) -> None:
        self.cases = {case["case"]: case for case in plan_mod.cases(self.plan)}
        self.results: dict[str, Any] = _read(self.layout.results, {"jobs": {}})

    # -------------------------------------------------------------- sources

    def picture(self, name: str) -> Path:
        """The case's original picture, cut to the clip's shape: SVI Pro's anchor and the rating's reference."""

        case = self.cases[name]
        if case["group"] == plan_mod.MAIN:
            source = self.cont3_run / "sources" / f"{name}.png"
            if file_sha256(source) != case["picture_sha256"]:
                raise TrialRefused(f"{name}: the original picture changed")
        else:
            source = self.pictures / case["picture"]
        target = self.layout.inputs / f"svi_{name}_picture.png"
        if not target.is_file():
            self.layout.inputs.mkdir(parents=True, exist_ok=True)
            with Image.open(source) as image:
                ImageOps.fit(image.convert("RGB"), graphs.SIZE, Image.Resampling.LANCZOS).save(
                    target
                )
        return target

    def parent_clip(self, name: str) -> Path:
        case = self.cases[name]
        if case["group"] == plan_mod.MAIN:
            found = self.cont3_run / case["parent"]["path"]
            if file_sha256(found) != case["parent"]["sha256"]:
                raise TrialRefused(f"{name}: the parent clip changed")
            return found
        return Path(self.done(f"{name}__parent")["clip"])

    def handoff(self, name: str, hop: int) -> Path:
        """The frame today's Continue starts hop ``hop`` from."""

        case = self.cases[name]
        if hop == 1 and case["group"] == plan_mod.MAIN:
            wanted = case["handoff"]["sha256"]
            folder = self.cont3_run / "stages" / "C" / "workspace" / "output"
            for path in sorted(folder.glob(f"prepared_video_sources/{wanted[:20]}*.png")):
                if file_sha256(path) == wanted:
                    return path
            raise TrialRefused(f"{name}: CONT-6's hand-off frame was not found")
        before = f"{name}__parent" if hop == 1 else plan_mod.job_id(name, "today", hop - 1)
        frames = sorted(str(p) for p in Path(self.done(before)["frames"]).glob("*.png"))
        return Path(frames[sharpest_index(frames, int(self.plan["handoff_window"]))])

    def done(self, job_id: str) -> Mapping[str, Any]:
        row = self.results["jobs"].get(job_id)
        if not row or row["status"] != "completed":
            raise TrialRefused(f"{job_id} is needed first")
        return row

    # -------------------------------------------------------------- one job

    def inputs_and_graph(self, job: plan_mod.Job) -> tuple[list[Path], dict[str, Any]]:
        """Files to put in ComfyUI's input folder, and the graph that reads them."""

        self.layout.inputs.mkdir(parents=True, exist_ok=True)
        if job.kind == plan_mod.PARENT:
            start = self.picture(job.case)
            return [start], graphs.today_graph(
                image=start.name, prompt=job.prompt, seed=job.seed, name=job.job_id
            )
        if job.kind == plan_mod.LATENT:
            video = self.layout.inputs / f"svi_{job.case}_parent.mp4"
            shutil.copyfile(self.parent_clip(job.case), video)
            return [video], graphs.latent_graph(video=video.name, name=job.job_id)
        if job.arm == CHALLENGER:
            anchor = self.picture(job.case)
            before = (
                f"{job.case}__latent"
                if job.hop == 1
                else plan_mod.job_id(job.case, job.arm, job.hop - 1)
            )
            latent = Path(self.done(before)["latent"])
            return [anchor, latent], graphs.svi_graph(
                anchor=anchor.name,
                previous=latent.name,
                prompt=job.prompt,
                seed=job.seed,
                name=job.job_id,
            )
        start = self.layout.inputs / f"svi_{job.job_id}_start.png"
        shutil.copyfile(self.handoff(job.case, job.hop), start)
        return [start], graphs.today_graph(
            image=start.name, prompt=job.prompt, seed=job.seed, name=job.job_id
        )

    def run_job(self, client: Any, comfy_input: Path, job: plan_mod.Job) -> dict[str, Any]:
        inputs, graph = self.inputs_and_graph(job)
        comfy_input.mkdir(parents=True, exist_ok=True)
        for path in inputs:
            shutil.copyfile(path, comfy_input / path.name)
        atomic_write_json(self.layout.graphs / f"{job.job_id}.json", graph, indent=1)
        sampler = Sampler(None)
        started = time.monotonic()
        with sampler:
            reply = client.queue_prompt({"prompt": graph, "client_id": uuid.uuid4().hex})
            prompt_id = str(reply.get("prompt_id") or "")
            if not prompt_id:
                raise RunStopped(f"{job.job_id}: ComfyUI refused the prompt: {reply}")
            while (history := _history_entry(client, prompt_id)) is None:
                if time.monotonic() - started > JOB_LIMIT_SECONDS:
                    client.interrupt(prompt_id)
                    raise RunStopped(f"{job.job_id}: no result after 15 minutes")
                time.sleep(POLL_SECONDS)
        if (history.get("status") or {}).get("status_str") == "error":
            raise RunStopped(f"{job.job_id}: {_error_text(history)}")
        row: dict[str, Any] = {
            "status": "completed",
            "wall_seconds": round(time.monotonic() - started, 1),
            "peaks": sampler.as_dict(),
        }
        row.update(self.fetch(client, job, graph, history))
        return row

    def fetch(
        self, client: Any, job: plan_mod.Job, graph: Mapping[str, Any], history: Mapping[str, Any]
    ) -> dict[str, Any]:
        found: dict[str, Any] = {}
        latents = [
            item
            for output in (history.get("outputs") or {}).values()
            for item in output.get("latents") or []
        ]
        if latents:
            target = self.layout.root / "latents" / f"svi_{job.job_id}.latent"
            target.parent.mkdir(parents=True, exist_ok=True)
            client.download_view(
                latents[0]["filename"], target, subfolder=latents[0].get("subfolder", "")
            )
            found["latent"] = str(target)
        items = saved_frames(history, graph)
        if job.kind == plan_mod.LATENT:
            return found
        if len(items) != graphs.FRAMES:
            raise RunStopped(f"{job.job_id}: {len(items)} frames were saved, not {graphs.FRAMES}")
        folder = self.layout.root / "frames" / job.job_id
        folder.mkdir(parents=True, exist_ok=True)
        frames = []
        for number, item in enumerate(items):
            frames.append(folder / f"{number:05d}.png")
            client.download_view(item["filename"], frames[-1], subfolder=item.get("subfolder", ""))
        record = encode_frames_out(
            frame_paths=frames,
            output_dir=self.layout.clips,
            stem=job.job_id,
            fps=graphs.FPS,
            expected_frame_count=graphs.FRAMES,
        )
        return {**found, "frames": str(folder), "clip": str(record.video_path)}

    # -------------------------------------------------------------- the run

    def left(self) -> list[plan_mod.Job]:
        return [
            job
            for job in plan_mod.jobs(self.plan)
            if self.results["jobs"].get(job.job_id, {}).get("status") != "completed"
        ]

    def run(self, runtime: TrialRuntime, before_job: Callable[[], None] = lambda: None) -> None:
        todo = self.left()
        if not todo:
            return
        try:
            client = default_client(runtime.start())
            for job in todo:
                before_job()
                row = self.run_job(client, self.layout.comfy_runtime / "input", job)
                self.results["jobs"][job.job_id] = row
                atomic_write_json(self.layout.results, self.results, indent=1)
                self.log(f"{job.job_id}: {row['wall_seconds']} s; {row['peaks']}")
        finally:
            runtime.stop()
