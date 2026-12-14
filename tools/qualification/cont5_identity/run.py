"""The CONT-5 runner: the harness's own ComfyUI, one job at a time, resumable.

Order: the first two hold clips, the join check, the other two hold clips, the four still edits (all with the baseline
launch), then a restart with the CK attention flag for the four redraw Continue clips and the four motion clips.

Before every job the app's queue must be empty, or paused and idle; otherwise the harness's ComfyUI is stopped and the
run waits. The app, its queue and its ComfyUI are never contacted or changed (the job database is read read-only).

Our hold-frames node is loaded from a copy in the run folder, named under ``custom_nodes`` only in the harness's private
copy of the model-path file. The live file is read, never written. Starting ComfyUI copies
StableNew's listed nodes, this one included, into the managed install (VIDEO-04).
"""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.utils.atomic_io import atomic_write_json
from tools.qualification.bernini_trial import files as files_mod
from tools.qualification.bernini_trial.run import (
    _error_text,
    _history_entry,
    _read,
    default_client,
    probe_clip,
    vram_used_mib,
)
from tools.qualification.char_lib_cls1.run import port_open
from tools.qualification.cont5_identity import graphs as graphs_mod
from tools.qualification.cont5_identity import join as join_mod
from tools.qualification.cont5_identity import plan as plan_mod
from tools.qualification.cont5_identity import redraw as redraw_mod
from tools.qualification.ident_screen.run import Sampler, classify_error

POLL_SECONDS = 2.0
IDLE_POLL_SECONDS = 30.0
SETTLED_VRAM_MIB = 2500
SETTLE_POLL_SECONDS = 10.0
SETTLE_CHECKS = 18
MAX_ATTEMPTS = 2
VIDEO_SUFFIXES = (".mp4", ".webm", ".mkv", ".mov")

NODE_FOLDER = "cont5_node"
NODE_SECTION = "cont5_hold_node"

PROFILE_OF = {"bernini_hold": "baseline", "edit": "baseline", "redraw": "ck", "motion": "ck"}

Log = Callable[[str], None]


class Refused(Exception):
    """The run is refused before anything starts; nothing was sent to a GPU."""


class RunStopped(Exception):
    """The run stops here (device loss, a crash, an ambiguous dispatch, a job that failed twice)."""


class JoinLook(Exception):
    """The first two hold clips are made; the session has to look at them before the run goes on."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ------------------------------------------------------------------------------ layout and steps


@dataclass(frozen=True)
class Layout:
    """The run folder: everything the study writes, in one place (the CONT-3 evidence is never written)."""

    root: Path

    @property
    def results(self) -> Path:
        return self.root / "results.json"

    @property
    def submitted(self) -> Path:
        return self.root / "submitted.json"

    @property
    def inputs(self) -> Path:
        return self.root / "inputs"

    @property
    def clips(self) -> Path:
        return self.root / "clips"

    @property
    def frames(self) -> Path:
        return self.root / "frames"

    @property
    def edits(self) -> Path:
        return self.root / "edits"

    @property
    def graphs(self) -> Path:
        return self.root / "graphs"

    @property
    def look(self) -> Path:
        return self.root / "look"

    @property
    def comfy_runtime(self) -> Path:
        return self.root / "comfy_runtime"

    @property
    def node_dir(self) -> Path:
        return self.comfy_runtime / NODE_FOLDER

    @property
    def hash_cache(self) -> Path:
        return self.root / "hashes.json"

    def clip_path(self, clip_id: str) -> Path:
        return self.clips / f"{clip_id}.mp4"


@dataclass(frozen=True)
class Step:
    step_id: str
    kind: str  # "clip" or "edit"
    case: str
    clip: plan_mod.Clip | None = None
    setting: str = ""  # the hold arm's "A" or "B"; empty for every other job

    @property
    def arm(self) -> str:
        return self.clip.arm if self.clip else "redraw"

    @property
    def graph_kind(self) -> str:
        return self.clip.arm if self.clip else "edit"

    @property
    def profile(self) -> str:
        return PROFILE_OF[self.graph_kind]


def steps_of(plan: Mapping[str, Any]) -> list[Step]:
    """The jobs in run order: the clips in plan order, with the still edits before the first redraw clip."""

    clips = plan_mod.clips_of(plan)
    edits = [
        Step(f"{clip.case}__edit", "edit", clip.case) for clip in clips if clip.arm == "redraw"
    ]
    steps: list[Step] = []
    for clip in clips:
        if clip.arm == "redraw" and edits:
            steps += edits
            edits = []
        setting = graphs_mod.SETTING_A if clip.arm == plan["join_check"]["arm"] else ""
        steps.append(Step(clip.clip_id, "clip", clip.case, clip, setting))
    return steps


def fallback_steps(plan: Mapping[str, Any]) -> list[Step]:
    """The hold clips after the join check, as they run when setting A fails it."""

    check = plan["join_check"]
    hold = [step for step in steps_of(plan) if step.arm == check["arm"]]
    return [
        replace(step, setting=graphs_mod.SETTING_B) for step in hold[int(check["after_clips"]) :]
    ]


def graph_for(plan: Mapping[str, Any], step: Step) -> graphs_mod.Graph:
    if step.clip is None:
        return graphs_mod.edit_graph(plan, step.case)
    return graphs_mod.build_graph(plan, step.clip, step.setting or graphs_mod.SETTING_A)


# ------------------------------------------------------------------------------ inputs


def input_names(plan: Mapping[str, Any], step: Step) -> dict[str, str]:
    """``label -> file name in the run folder's inputs`` of what one job uploads."""

    case = plan_mod.case_of(plan, step.case)
    name = graphs_mod.name_of
    if step.kind == "edit":
        return {
            "handoff_large": name(step.case, "handoff_large"),
            "picture": name(step.case, "picture"),
        }
    if step.arm == "bernini_hold":
        leads = plan["arms"]["bernini_hold"]["held_lead"]
        return {
            "picture": name(step.case, "picture"),
            **{f"lead{i:02d}": name(step.case, f"lead{i:02d}") for i in leads},
        }
    if step.arm == "redraw":
        return {"redrawn": name(step.case, "redrawn")}
    return {
        "picture": name(step.case, "picture"),
        "handoff": name(step.case, "handoff"),
        "driver": name(case["driver"], "driver", ".mp4"),
    }


def prepare_driver(
    plan: Mapping[str, Any], case: Mapping[str, Any], source: Path, picture: Path, work: Path
) -> Path:
    """The driving clip cut and converted the way the app prepares it for this workflow (CPU, ffmpeg)."""

    from src.video.driver_intent import working_cover
    from src.video.follow_clip import source_orientation
    from src.video.motion_source_preparation import prepare_for_form

    spec = graphs_mod.animate_spec(plan)
    request: dict[str, Any] = {
        "start": 0.0,
        "end": None,
        "unit": "seconds",
        "fps_conversion": "workflow_rate",
    }
    cover = working_cover(
        spec.backend_defaults.get("source_preparation"), source_orientation(picture)
    )
    if cover:
        request["cover"] = list(cover)
    outcome = prepare_for_form(
        spec,
        {"pose_video_path": str(source), "frame_count": plan["arms"]["motion"]["frames"]},
        request,
        work,
    )
    if not outcome.prepared:
        raise Refused(
            f"the driving clip for {case['case']} could not be prepared: {outcome.message}"
        )
    return Path(outcome.record["derived"]["path"])


def prepare_inputs(
    plan: Mapping[str, Any],
    layout: Layout,
    cont3_run: Path,
    driver_dir: Path,
    *,
    driver_step: Callable[..., Path] = prepare_driver,
) -> None:
    """Check every read-only input against the plan, then write the files the graphs load into the run folder."""

    paths = plan_mod.check_inputs(plan, cont3_run, driver_dir)
    layout.inputs.mkdir(parents=True, exist_ok=True)
    name = graphs_mod.name_of
    edit = plan["arms"]["redraw"]["edit"]
    for case in plan["cases"]:
        key = case["case"]
        copies = {name(key, "picture"): "picture", name(key, "handoff"): "handoff"}
        for index in plan["arms"]["bernini_hold"]["held_lead"]:
            copies[name(key, f"lead{index:02d}")] = f"lead{index:02d}"
        for target, label in copies.items():
            shutil.copyfile(paths[f"{key}/{label}"], layout.inputs / target)
        with Image.open(paths[f"{key}/handoff"]) as handoff:
            handoff.convert("RGB").resize(
                (int(edit["width"]), int(edit["height"])), Image.LANCZOS
            ).save(layout.inputs / name(key, "handoff_large"), format="PNG")
        driver_target = layout.inputs / name(case["driver"], "driver", ".mp4")
        if not driver_target.is_file():
            derived = driver_step(
                plan,
                case,
                paths[f"driver/{case['driver']}"],
                paths[f"{key}/picture"],
                layout.root / "driver_prep",
            )
            shutil.copyfile(derived, driver_target)


# ------------------------------------------------------------------------------ runtime


def node_section(runtime_dir: Path) -> str:
    """The private yaml's section naming the folder that holds only our node."""

    base = str(runtime_dir).replace("\\", "/")
    return (
        "\n# CONT-5: our own hold-frames node, for this harness's ComfyUI only.\n"
        f"{NODE_SECTION}:\n"
        f"  base_path: {base}\n"
        f"  custom_nodes: {NODE_FOLDER}\n"
    )


def install_node(layout: Layout, source: Path = plan_mod.NODE_FILE) -> Path:
    """Copy our node, and nothing else, into the folder the private yaml names."""

    folder = layout.node_dir
    folder.mkdir(parents=True, exist_ok=True)
    strays = [p.name for p in folder.iterdir() if p.name not in {source.name, "__pycache__"}]
    if strays:
        raise Refused(f"{folder} holds files that are not ours: {sorted(strays)}")
    target = folder / source.name
    shutil.copyfile(source, target)
    if plan_mod.node_sha256(target) != plan_mod.node_sha256(source):
        raise Refused("the copied node differs from the one in the repository")
    return target


def private_yaml(live_text: str, models_root: Path, runtime_dir: Path) -> str:
    return files_mod.with_trial_models(live_text, models_root) + node_section(runtime_dir)


class Runtime:
    """The managed ComfyUI, started from a private runtime folder. The live yaml is copied and extended, never edited."""

    def __init__(self, layout: Layout, models_root: Path, *, port: int) -> None:
        self._layout, self._models_root, self._port = layout, models_root, port
        self._manager: Any = None
        self._detection: Any = None
        self.profile: str | None = None
        self.base_url = f"http://127.0.0.1:{port}"

    @property
    def pid(self) -> int | None:
        return self._manager.pid if self._manager is not None else None

    @property
    def running(self) -> bool:
        return self._manager is not None

    def prepare(self) -> dict[str, list[Path]]:
        """Write the private runtime folder and yaml; return the model search folders (nothing is started)."""

        from src.video.managed_comfy_runtime import (
            detect_managed_comfy,
            load_managed_comfy_contract,
        )

        contract = load_managed_comfy_contract()
        live = detect_managed_comfy(contract, port=self._port)
        runtime = self._layout.comfy_runtime
        for folder in contract.runtime_folders:
            (runtime / folder).mkdir(parents=True, exist_ok=True)
        source = live.runtime_dir / contract.extra_model_paths_file
        target = runtime / contract.extra_model_paths_file
        if not source.is_file():
            raise Refused(f"the live model path config is missing: {source}")
        if target.resolve() == source.resolve():
            raise Refused(
                "the run folder is the live runtime folder; the live file is never written"
            )
        install_node(self._layout)
        target.write_text(
            private_yaml(source.read_text(encoding="utf-8"), self._models_root, runtime),
            encoding="utf-8",
        )
        self._detection = detect_managed_comfy(contract, port=self._port, runtime_dir=runtime)
        if not self._detection.command:
            raise Refused(
                "the managed ComfyUI is not ready: " + "; ".join(self._detection.problems)
            )
        return files_mod.search_folders(target, Path(self._detection.workdir))

    def command(self, profile: str) -> list[str]:
        from src.video.managed_comfy_runtime import plan_comfy_launch

        if self._detection is None:
            self.prepare()
        return list(
            plan_comfy_launch(
                list(self._detection.command),
                self._detection.workdir,
                (),
                attention_profile=profile,
            )
        )

    def start(self, profile: str) -> str:
        from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager

        command = self.command(profile)
        if port_open("127.0.0.1", self._port):
            raise Refused(
                f"something already listens on port {self._port}; this harness never adopts, probes or stops "
                "a ComfyUI it did not start"
            )
        config = ComfyProcessConfig(
            command=command,
            working_dir=self._detection.workdir,
            base_url=self._detection.base_url,
            startup_timeout_seconds=300.0,
            log_path=self._layout.comfy_runtime / f"comfy_{profile}.log",
        )
        self._manager = ComfyProcessManager(config)
        if not self._manager.ensure_running():
            self.stop()
            raise RunStopped("the harness's ComfyUI did not become ready")
        self.profile = profile
        self.base_url = str(self._detection.base_url)
        return self.base_url

    def stop(self) -> None:
        if self._manager is not None:
            self._manager.stop()
            self._manager = None
        self.profile = None


# ------------------------------------------------------------------------------ state files


def load_results(layout: Layout, digest: str) -> dict[str, Any]:
    data = _read(layout.results, {"plan_digest": digest, "rows": [], "join_check": None})
    if data.get("plan_digest") != digest:
        raise Refused(
            "results.json was written for a different plan digest; this run folder is not reused"
        )
    return data


def save_results(layout: Layout, results: Mapping[str, Any]) -> None:
    atomic_write_json(layout.results, dict(results), indent=1)


def load_submitted(layout: Layout) -> dict[str, Any]:
    return _read(layout.submitted, {"attempts": {}})


def attempts_of(submitted: Mapping[str, Any], step_id: str) -> int:
    return len(submitted.get("attempts", {}).get(step_id, []))


def completed_row(results: Mapping[str, Any], step_id: str) -> Mapping[str, Any] | None:
    for row in results["rows"]:
        if row["step_id"] == step_id and row["status"] == "completed":
            return row
    return None


def switched(results: Mapping[str, Any]) -> bool:
    """Whether setting A failed the join check, so the later hold clips run with setting B."""

    return (results.get("join_check") or {}).get("decision") == join_mod.SWITCH


# ------------------------------------------------------------------------------ one job


def saved_outputs(
    entry: Mapping[str, Any], graph: Mapping[str, Any], graph_kind: str
) -> list[Mapping[str, Any]]:
    """The files the graph's one save node wrote, in order.

    Never just any file in the entry: an input loader reports its own source file there too, as ``type: input``.
    """

    outputs = entry.get("outputs") or {}
    save_class = graphs_mod.SAVE_CLASS[graph_kind]
    suffixes = VIDEO_SUFFIXES if save_class == "SaveVideo" else (".png",)
    nodes = [node_id for node_id, node in graph.items() if node["class_type"] == save_class]
    if len(nodes) != 1:
        raise ValueError(f"the {graph_kind} graph has {len(nodes)} {save_class} nodes, not one")
    found = []
    for key in ("images", "videos", "gifs"):
        for item in (outputs.get(nodes[0]) or {}).get(key) or []:
            if str(item.get("filename", "")).lower().endswith(suffixes) and (
                str(item.get("type") or "output") == "output"
            ):
                found.append(item)
    return found


def _download(client: Any, item: Mapping[str, Any], target: Path) -> Path:
    client.download_view(
        item["filename"],
        target,
        subfolder=item.get("subfolder", ""),
        file_type=item.get("type", "output"),
    )
    return target


def encode_frames(folder: Path, fps: int, target: Path) -> Path:
    """``folder``'s ``000.png`` onwards as one clip (the redraw arm's Continue saves frames, not a video)."""

    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            join_mod.ffmpeg_exe(),
            "-y",
            "-v",
            "error",
            "-framerate",
            str(int(fps)),
            "-i",
            str(folder / "%03d.png"),
            "-c:v",
            "libx264",
            "-crf",
            "17",
            "-pix_fmt",
            "yuv420p",
            str(target),
        ],
        check=True,
        timeout=600,
    )
    return target


def _collect(
    client: Any,
    plan: Mapping[str, Any],
    layout: Layout,
    step: Step,
    items: Sequence[Mapping[str, Any]],
    input_digests: set[str],
    row: dict[str, Any],
    probe: Callable[[Path], dict[str, Any]],
    encode: Callable[[Path, int, Path], Path],
) -> None:
    """Fetch the job's result into the run folder and check it; sets ``row``'s status."""

    if step.clip is None:
        edited = _download(client, items[0], layout.edits / f"{step.case}.png")
        target = layout.inputs / graphs_mod.name_of(step.case, "redrawn")
        record = redraw_mod.redraw_frame(
            layout.inputs / graphs_mod.name_of(step.case, "handoff"),
            edited,
            target,
            plan_mod.case_of(plan, step.case)["head"],
            plan["arms"]["redraw"]["paste"],
        )
        row.update(
            paste=record,
            path=str(target),
            output_sha256=plan_mod.file_sha256(target),
            status="completed",
        )
        return
    clip = step.clip
    target = layout.clip_path(clip.clip_id)
    if graphs_mod.SAVE_CLASS[step.graph_kind] == "SaveVideo":
        _download(client, items[0], target)
        if plan_mod.file_sha256(target) in input_digests:
            row["error"] = "the saved clip is byte for byte one of its own inputs"
            return
    else:
        folder = layout.frames / clip.clip_id
        shutil.rmtree(folder, ignore_errors=True)
        if len(items) != clip.frames:
            row["status"] = "wrong_shape"
            row["error"] = f"{len(items)} frames were saved; the plan says {clip.frames}"
            return
        for number, item in enumerate(items):
            _download(client, item, folder / f"{number:03d}.png")
        encode(folder, int(plan["arms"][clip.arm]["fps"]), target)
    row["path"] = str(target)
    row["output_sha256"] = plan_mod.file_sha256(target)
    row["shape"] = probe(target)
    want = [int(plan["size"][0]), int(plan["size"][1]), clip.frames]
    got = [row["shape"]["width"], row["shape"]["height"], row["shape"]["frames"]]
    if got != want:
        row["status"] = "wrong_shape"
        row["error"] = f"the clip is {got[0]}x{got[1]} with {got[2]} frames; the plan says {want}"
        return
    row["status"] = "completed"


def run_step(
    client: Any,
    plan: Mapping[str, Any],
    layout: Layout,
    step: Step,
    *,
    sampler: Sampler,
    attempt: int,
    submitted: dict[str, Any],
    probe: Callable[[Path], dict[str, Any]] = probe_clip,
    encode: Callable[[Path, int, Path], Path] = encode_frames,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    build: Callable[..., graphs_mod.Graph] = graph_for,
    names: Callable[..., dict[str, str]] = input_names,
    collect: Callable[..., None] = _collect,
) -> dict[str, Any]:
    """Run one job; the returned row is what ``results.json`` keeps. Raises ``RunStopped`` where the run must stop."""

    from src.api.http_transport import DispatchOutcomeUnknown, HttpTransportError

    limit = float(plan["run"]["clip_limit_minutes"]) * 60.0
    graph = build(plan, step)
    digest = graphs_mod.graph_digest(graph)
    row: dict[str, Any] = {
        "step_id": step.step_id,
        "kind": step.kind,
        "case": step.case,
        "arm": step.arm,
        "setting": step.setting,
        "seed": plan_mod.case_of(plan, step.case)["seed"],
        "frames": step.clip.frames if step.clip else 1,
        "attempt": attempt,
        "launch_profile": step.profile,
        "graph_digest": digest,
        "started_at": _now(),
        "status": "failed",
        "path": None,
        "prompt_id": None,
        "error": "",
        "wall_seconds": None,
    }
    atomic_write_json(layout.graphs / f"{step.step_id}.json", graph, indent=1)
    started = clock()
    try:
        with sampler:
            input_digests = set()
            row["inputs"] = names(plan, step)
            for name in row["inputs"].values():
                path = layout.inputs / name
                input_digest = plan_mod.file_sha256(path)
                input_digests.add(input_digest)
                client.upload_image(path, overwrite=True, expected_sha256=input_digest)
            submitted.setdefault("attempts", {}).setdefault(step.step_id, []).append(
                {"at": _now(), "graph_digest": digest, "attempt": attempt}
            )
            atomic_write_json(layout.submitted, submitted, indent=1)
            try:
                reply = client.queue_prompt({"prompt": graph, "client_id": uuid.uuid4().hex})
            except DispatchOutcomeUnknown as exc:
                row["error"] = f"dispatch outcome unknown: {exc}"
                row["status"] = "ambiguous"
                raise RunStopped(row["error"]) from exc
            prompt_id = str(reply.get("prompt_id") or "")
            row["prompt_id"] = prompt_id
            if not prompt_id:
                row["error"] = f"ComfyUI refused the prompt: {reply}"
                return row
            deadline = clock() + limit
            while (entry := _history_entry(client, prompt_id)) is None:
                if clock() >= deadline:
                    try:
                        client.interrupt(prompt_id)
                    except Exception:  # noqa: BLE001 - recorded as a timeout either way
                        pass
                    row["status"] = "timeout"
                    row["error"] = f"no result after {limit / 60:.0f} minutes"
                    return row
                sleep(POLL_SECONDS)
            if (entry.get("status") or {}).get("status_str") == "error":
                row["error"] = _error_text(entry)
                return row
            items = saved_outputs(entry, graph, step.graph_kind)
            if not items:
                row["error"] = "the history entry has no saved result"
                return row
            collect(client, plan, layout, step, items, input_digests, row, probe, encode)
    except RunStopped:
        raise
    except HttpTransportError as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"
        row["status"] = "crashed"
        raise RunStopped(row["error"]) from exc
    finally:
        row["wall_seconds"] = round(clock() - started, 1)
        row["peaks"] = sampler.as_dict()
    return row


# ------------------------------------------------------------------------------ the join check


def check_join(
    plan: Mapping[str, Any],
    layout: Layout,
    results: Mapping[str, Any],
    parents: Mapping[str, Path],
    *,
    frames: Callable[[Path, Sequence[int]], Any] = join_mod.read_frames,
) -> dict[str, Any]:
    """Measure the first hold clips and write the stills; the result goes into ``results.json``."""

    limits = plan["join_check"]
    arm = limits["arm"]
    drop_first = int(plan["arms"][arm]["drop_first"])
    first = [c for c in plan_mod.clips_of(plan) if c.arm == arm][: int(limits["after_clips"])]
    measures, stills = [], []
    for clip in first:
        if completed_row(results, clip.clip_id) is None:
            continue
        with Image.open(layout.inputs / graphs_mod.name_of(clip.case, "handoff")) as handoff:
            start = np.asarray(handoff.convert("RGB"))
        made = frames(layout.clip_path(clip.clip_id), plan["size"])
        measures.append(
            {"clip_id": clip.clip_id, **join_mod.measure(start, made, drop_first, limits)}
        )
        index = int(plan_mod.case_of(plan, clip.case)["handoff"]["index"])
        parent = frames(parents[clip.case], plan["size"])
        target = layout.look / f"join_{clip.case}.png"
        stills.append(str(join_mod.strip(parent, index, made, drop_first, target)))
    suggested = join_mod.suggest(measures, len(first))
    return {
        "arm": arm,
        "measured": measures,
        "stills": stills,
        "suggested": suggested,
        "decision": join_mod.SWITCH if suggested == join_mod.SWITCH else None,
        "reason": "the measured rule of the plan" if suggested == join_mod.SWITCH else "",
        "at": _now(),
    }


def record_join(layout: Layout, digest: str, decision: str, reason: str) -> dict[str, Any]:
    """The session's decision after looking at the stills; recorded once."""

    results = load_results(layout, digest)
    check = results.get("join_check")
    if not check:
        raise Refused("the join check has not been measured yet")
    if check.get("decision"):
        raise Refused(f"the join check is already decided: {check['decision']}")
    if decision not in (join_mod.KEEP, join_mod.SWITCH) or not reason.strip():
        raise Refused("the decision is keep or switch, with a reason")
    check.update(decision=decision, reason=reason.strip(), decided_at=_now())
    save_results(layout, results)
    return check


# ------------------------------------------------------------------------------ the run


def _needs_corrected_frame(step: Step, results: Mapping[str, Any]) -> str | None:
    if step.kind == "clip" and step.arm == "redraw":
        if completed_row(results, f"{step.case}__edit") is None:
            return "its corrected frame was never made"
    return None


def run_study(
    plan: Mapping[str, Any],
    layout: Layout,
    runtime: Any,
    *,
    parents: Mapping[str, Path],
    queue_count: Callable[[], int],
    client_factory: Callable[[str], Any] = default_client,
    sampler_factory: Callable[[Callable[[], int | None]], Sampler] | None = None,
    probe: Callable[[Path], dict[str, Any]] = probe_clip,
    encode: Callable[[Path, int, Path], Path] = encode_frames,
    join_check: Callable[..., dict[str, Any]] = check_join,
    log: Log = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    vram_probe: Callable[[], int | None] = vram_used_mib,
    steps: Sequence[Step] | None = None,
    before_step: Callable[[Step, dict[str, Any]], str | None] = _needs_corrected_frame,
    build: Callable[..., graphs_mod.Graph] = graph_for,
    names: Callable[..., dict[str, str]] = input_names,
    collect: Callable[..., None] = _collect,
    digest: str = "",
) -> dict[str, Any]:
    """Run every job that is not finished, in order. Returns the saved results.

    A later study passes its own ``steps`` (which have no join check), how to build, feed and collect each one, its plan
    digest, and ``before_step``: it readies a job's inputs and returns why the job is skipped, or ``None``.
    """

    digest = digest or plan_mod.plan_digest(plan)
    results = load_results(layout, digest)
    submitted = load_submitted(layout)
    state: dict[str, Any] = {"client": None}
    make_sampler = sampler_factory or (lambda pid: Sampler(pid, vram=vram_used_mib))
    max_wait = float(plan["run"]["queue_wait_hours"]) * 3600.0
    fallbacks = {} if steps is not None else {s.step_id: s for s in fallback_steps(plan)}
    steps = steps_of(plan) if steps is None else list(steps)

    def stop_runtime() -> None:
        runtime.stop()
        state["client"] = None

    def gate(step_id: str) -> float:
        if queue_count() == 0:
            return 0.0
        log(
            f"{step_id}: the app has jobs; the harness's ComfyUI is stopped, waiting for an empty or paused queue"
        )
        stop_runtime()
        began = clock()
        while queue_count() != 0:
            if clock() - began > max_wait:
                raise RunStopped(f"the app's queue did not empty in {max_wait / 3600:.0f} hours")
            sleep(IDLE_POLL_SECONDS)
        log(f"{step_id}: the queue is empty or paused; going on")
        return round(clock() - began, 1)

    def let_the_card_settle() -> None:
        """Give the last job's memory up to 3 minutes to be released before this harness loads its own models."""

        used = vram_probe()
        for _ in range(SETTLE_CHECKS):
            if used is None or used < SETTLED_VRAM_MIB:
                return
            sleep(SETTLE_POLL_SECONDS)
            used = vram_probe()
        log(f"the card still holds {used} MiB; going on")

    def client_for(step: Step) -> Any:
        if state["client"] is not None and runtime.profile != step.profile:
            log(f"restarting the harness's ComfyUI with the {step.profile} launch")
            stop_runtime()
        if state["client"] is None:
            let_the_card_settle()
            base_url = runtime.start(step.profile)
            client = client_factory(base_url)
            info = client.get_object_info()
            problems: set[str] = set()
            # setting B's graphs are checked now too, not only once the join check has failed
            wanted = [s for s in [*steps, *fallbacks.values()] if s.profile == step.profile]
            for other in {(s.arm, s.graph_kind, s.setting): s for s in wanted}.values():
                problems.update(graphs_mod.graph_problems(build(plan, other), info))
            if problems:
                raise RunStopped(
                    "the graphs do not match this ComfyUI: " + "; ".join(sorted(problems))
                )
            state["client"] = client
            log(f"the harness's ComfyUI is up at {base_url} ({step.profile})")
        return state["client"]

    try:
        for step in steps:
            if completed_row(results, step.step_id) is not None:
                continue
            if step.step_id in fallbacks:
                if results.get("join_check") is None:
                    stop_runtime()
                    results["join_check"] = join_check(plan, layout, results, parents)
                    save_results(layout, results)
                if results["join_check"]["decision"] is None:
                    raise JoinLook(
                        "look at the stills and record keep or switch: "
                        + ", ".join(results["join_check"]["stills"])
                    )
                if switched(results):
                    step = fallbacks[step.step_id]
                    log(f"{step.step_id}: setting A failed the join check; running setting B")
            if attempts_of(submitted, step.step_id) >= MAX_ATTEMPTS:
                log(f"{step.step_id}: already attempted {MAX_ATTEMPTS} times; skipped")
                continue
            skip = before_step(step, results)
            if skip:
                log(f"{step.step_id}: {skip}; skipped")
                continue
            while True:
                waited = gate(step.step_id)
                client = client_for(step)
                attempt = attempts_of(submitted, step.step_id) + 1
                log(f"{step.step_id}: attempt {attempt}")
                row = run_step(
                    client,
                    plan,
                    layout,
                    step,
                    sampler=make_sampler(lambda: runtime.pid),
                    attempt=attempt,
                    submitted=submitted,
                    probe=probe,
                    encode=encode,
                    sleep=sleep,
                    clock=clock,
                    build=build,
                    names=names,
                    collect=collect,
                )
                row["queue_waited_seconds"] = waited
                row["error_class"] = classify_error(row["error"]) if row["error"] else ""
                results["rows"].append(row)
                save_results(layout, results)
                log(f"{step.step_id}: {row['status']} in {row['wall_seconds']} s")
                if row["status"] == "completed":
                    break
                log(f"{step.step_id}: {row['error']}")
                if row["error_class"] == "device_lost":
                    raise RunStopped(f"{step.step_id}: the GPU reported a device loss")
                if attempt >= MAX_ATTEMPTS:
                    raise RunStopped(
                        f"{step.step_id} failed {MAX_ATTEMPTS} times; the run stops for a look"
                    )
                try:
                    client.free_memory()
                except Exception:  # noqa: BLE001 - the retry still goes ahead
                    pass
    finally:
        runtime.stop()
    return results


def summary(plan: Mapping[str, Any], layout: Layout) -> dict[str, Any]:
    """Which planned clips exist, which are missing and which setting each hold clip used."""

    results = load_results(layout, plan_mod.plan_digest(plan))
    clips = plan_mod.clips_of(plan)
    made = [c.clip_id for c in clips if completed_row(results, c.clip_id) is not None]
    return {
        "made": made,
        "missing": [c.clip_id for c in clips if c.clip_id not in made],
        "settings": {
            row["step_id"]: row["setting"]
            for row in results["rows"]
            if row["status"] == "completed" and row.get("setting")
        },
        "join_check": results.get("join_check"),
        "paste": {
            row["case"]: row["paste"]
            for row in results["rows"]
            if row["kind"] == "edit" and row["status"] == "completed"
        },
        "seconds": {
            row["step_id"]: row["wall_seconds"]
            for row in results["rows"]
            if row["status"] == "completed"
        },
    }
