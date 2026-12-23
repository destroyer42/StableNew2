"""IDENT-SCREEN stage I (IDENT-0): the plan and its digest, the graphs, file visibility, the guarded run, the blind sitting, the
verdict and the report.

Hermetic and GPU-free: ComfyUI, its process and the files it loads are replaced by fakes, synthetic pictures stand in for the
owner's, and nothing starts or contacts ComfyUI, Forge, the app or the network.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.api.http_transport import DispatchOutcomeUnknown
from tools.qualification import qwen_edit_graph
from tools.qualification.char_lib_cls1 import plan as cls1_plan
from tools.qualification.ident_screen import __main__ as cli
from tools.qualification.ident_screen import files as files_mod
from tools.qualification.ident_screen import graphs as graphs_mod
from tools.qualification.ident_screen import plan as plan_mod
from tools.qualification.ident_screen import report as report_mod
from tools.qualification.ident_screen import run as run_mod
from tools.qualification.ident_screen import sittings as sittings_mod
from tools.qualification.ident_screen import verdict as verdict_mod

pytestmark = pytest.mark.tool_nightly

BASE_DIGEST = "c26312d17acea4b0fce65ea1a603389dbc783660590bba74f20a2e9250645ccc"
PLAN_DIGEST = "3b143c8edb122a3e8b6cffdb37324785960edb1e7861618fd42c2056396b896b"


@pytest.fixture
def plan() -> dict[str, Any]:
    return plan_mod.load_plan()


def _png(path: Path, shade: int = 100, size: tuple[int, int] = (96, 128)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, (shade, 90, 60))
    for x in range(0, size[0], 7):
        image.putpixel((x, shade % size[1]), (255, 255, 255))
    image.save(path)
    return path


# ------------------------------------------------------------------------------ plan


def test_the_plan_expands_onto_the_pinned_cl_s1_plan_and_has_a_pinned_digest(plan) -> None:
    assert plan["base"]["digest"] == BASE_DIGEST
    assert plan_mod.plan_digest(plan) == PLAN_DIGEST
    assert plan_mod.arms_of(plan) == ("Q1", "Q2", "K2")
    assert plan_mod.job_count(plan) == 36
    ids = [job.job_id for job in plan_mod.all_jobs(plan)]
    assert len(set(ids)) == 36 and ids[0] == "ident-q1-jasnah-c1"
    assert plan_mod.estimate_minutes(plan) == (83, 140)
    # the seeds are CL-S1's: the same cell has the same seed in every arm
    seeds = {(j.character, j.case): j.seed for j in plan_mod.jobs_of(plan, "Q1")}
    assert all(
        {(j.character, j.case): j.seed for j in plan_mod.jobs_of(plan, arm)} == seeds
        for arm in ("Q2", "K2")
    )


def test_a_base_plan_that_changed_refuses_the_whole_plan(tmp_path: Path) -> None:
    block = json.loads(plan_mod.PLAN_FILE.read_text(encoding="utf-8"))
    block["base"] = {
        **block["base"],
        "file": str(Path(plan_mod.PLAN_FILE).parent / block["base"]["file"]),
    }
    block["base"]["digest"] = "0" * 64
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(block), encoding="utf-8")
    with pytest.raises(ValueError, match="no longer has the digest"):
        plan_mod.load_plan(path)


def test_any_change_to_the_plan_changes_its_digest(plan) -> None:
    changed = copy.deepcopy(plan)
    changed["recipe"]["qwen"]["steps"] = 8
    assert plan_mod.plan_digest(changed) != plan_mod.plan_digest(plan)


def test_prompts_and_input_names_follow_the_arm(plan) -> None:
    q1, q2, k2 = (plan_mod.jobs_of(plan, arm)[0] for arm in ("Q1", "Q2", "K2"))
    assert plan_mod.prompt_for(plan, q1).startswith("Keep the same person's face and hair. ")
    assert "image 2" not in plan_mod.prompt_for(plan, q1)
    assert "stick figure in image 2" in plan_mod.prompt_for(plan, q2)
    assert plan_mod.prompt_for(plan, q2) == plan_mod.prompt_for(plan, k2)
    assert plan_mod.input_names(plan, q1) == ["ident_ref_jasnah.png"]
    assert plan_mod.input_names(plan, q2) == ["ident_ref_jasnah.png", "ident_pose_standing.png"]


# ------------------------------------------------------------------------------ graphs


def _by_class(graph: Mapping[str, Any], name: str) -> list[Mapping[str, Any]]:
    return [n for n in graph.values() if n["class_type"] == name]


def test_the_qwen_graphs_load_one_or_two_pictures_and_the_pinned_files(plan) -> None:
    g1 = graphs_mod.build_graph(plan, plan_mod.jobs_of(plan, "Q1")[0])
    g2 = graphs_mod.build_graph(plan, plan_mod.jobs_of(plan, "Q2")[0])
    assert len(_by_class(g1, "LoadImage")) == 1 and len(_by_class(g2, "LoadImage")) == 2
    files = qwen_edit_graph.loaded_files(g2)
    pinned = {plan["models"][m]["filename"] for m in plan["arms"]["Q2"]["models"]}
    assert {
        name for names in files.values() for name in names if name.endswith(".safetensors")
    } == pinned
    ksampler = _by_class(g2, "KSampler")[0]["inputs"]
    assert (ksampler["steps"], ksampler["cfg"], ksampler["seed"]) == (4, 1.0, 7101)
    assert graphs_mod.graph_digest(g1) != graphs_mod.graph_digest(g2)
    assert _by_class(g2, "SaveImage")[0]["inputs"]["filename_prefix"] == "ident-q2-jasnah-c1"


def test_the_klein_graph_chains_a_reference_latent_per_picture_on_core_nodes(plan) -> None:
    graph = graphs_mod.build_graph(plan, plan_mod.jobs_of(plan, "K2")[0])
    assert len(_by_class(graph, "ReferenceLatent")) == 2
    assert len(_by_class(graph, "LoadImage")) == 2
    assert graphs_mod.classes_of(graph) <= set(graphs_mod.KLEIN_CLASSES) | {
        "LoadImage",
        "SaveImage",
    }
    assert _by_class(graph, "RandomNoise")[0]["inputs"]["noise_seed"] == 7101
    assert graphs_mod.graph_digest(graph) == graphs_mod.graph_digest(
        graphs_mod.build_graph(plan, plan_mod.jobs_of(plan, "K2")[0])
    )


def test_every_job_has_its_own_graph_digest_and_the_node_classes_are_core(plan) -> None:
    digests = graphs_mod.arm_graph_digests(plan)
    assert len(digests) == 36 and len(set(digests.values())) == 36
    # a class the source does not define is named; nothing else is
    graph = graphs_mod.build_graph(plan, plan_mod.jobs_of(plan, "Q1")[0])
    defined = graphs_mod.classes_of(graph) - {"CFGNorm"}
    assert list(graphs_mod.classes_missing(graph, defined)) == [
        "node 6: class 'CFGNorm' not defined in the Comfy source"
    ]


# ------------------------------------------------------------------------------ files


def _model_world(
    tmp_path: Path, plan: Mapping[str, Any], *, skip: tuple[str, ...] = ()
) -> dict[str, list[Path]]:
    folders: dict[str, list[Path]] = {}
    for key, pin in plan["models"].items():
        folder = tmp_path / pin["role"]
        folders.setdefault(pin["role"], [folder])
        if key in skip:
            continue
        folder.mkdir(parents=True, exist_ok=True)
        (folder / pin["filename"]).write_bytes(b"x" * 8)
    return folders


def _small(plan: Mapping[str, Any]) -> dict[str, Any]:
    small = copy.deepcopy(dict(plan))
    for pin in small["models"].values():
        pin["size"] = 8
    return small


def test_an_arm_is_ready_only_when_every_file_is_visible_with_its_size(
    plan, tmp_path: Path
) -> None:
    small = _small(plan)
    folders = _model_world(tmp_path, small, skip=("klein_text_encoder",))
    status = files_mod.check_plan(small, folders)
    assert status["Q1"].ready and status["Q2"].ready and not status["K2"].ready
    assert status["K2"].problems == [
        "text_encoders/qwen_3_4b.safetensors: not visible to the managed ComfyUI"
    ]
    (tmp_path / "loras" / small["models"]["qwen_lora"]["filename"]).write_bytes(b"xx")
    assert (
        files_mod.check_arm(small, "Q1", folders)
        .problems[0]
        .endswith("size 2 differs from the plan's 8")
    )


def test_hashing_names_a_file_that_is_not_the_pinned_bytes(plan, tmp_path: Path) -> None:
    small = _small(plan)
    folders = _model_world(tmp_path, small)
    arm = files_mod.check_arm(small, "Q1", folders, hash_files=True)
    assert not arm.ready and all("SHA-256" in p for p in arm.problems)
    for pin in small["models"].values():
        pin["sha256"] = cls1_plan.file_sha256(tmp_path / pin["role"] / pin["filename"])
    assert files_mod.check_arm(small, "Q1", folders, hash_files=True).ready


def test_search_folders_reads_the_yaml_with_relative_bases_and_the_older_names(
    tmp_path: Path,
) -> None:
    (tmp_path / "extra_model_paths.yaml").write_text(
        "one:\n  base_path: models\n  unet: unet\n  clip: |\n    clip\n    clip2\n  loras: loras\n",
        encoding="utf-8",
    )
    folders = files_mod.search_folders(tmp_path / "extra_model_paths.yaml")
    assert folders["diffusion_models"] == [tmp_path / "models" / "unet"]
    assert folders["text_encoders"] == [tmp_path / "models" / "clip", tmp_path / "models" / "clip2"]
    assert files_mod.search_folders(None) == {}


# ------------------------------------------------------------------------------ run


class FakeRuntime:
    starts: list[str] = []

    def __init__(self, workspace: run_mod.Workspace) -> None:
        self.pid = 4321

    def start(self) -> str:
        FakeRuntime.starts.append("start")
        return "http://127.0.0.1:1"

    def stop(self) -> None:
        FakeRuntime.starts.append("stop")


class FakeClient:
    """Answers like ComfyUI: ``behaviour(job_id)`` is ``None`` (completes), ``"oom"``, ``"lost"``, ``"unknown"`` or ``"hang"``."""

    def __init__(self, behaviour: Callable[[str], str | None] = lambda _job: None) -> None:
        self.behaviour, self.uploads, self.queued, self.history = behaviour, [], [], {}
        self.interrupted: list[str] = []

    def get_object_info(self) -> dict[str, Any]:
        return {}

    def upload_image(self, path: Path, **_kw: Any) -> dict[str, Any]:
        assert Path(path).is_file()
        self.uploads.append(Path(path).name)
        return {"name": Path(path).name}

    def queue_prompt(self, payload: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        graph = payload["prompt"]
        save = next(n for n in graph.values() if n["class_type"] == "SaveImage")
        job = save["inputs"]["filename_prefix"]
        self.queued.append(job)
        mode = self.behaviour(job)
        if mode == "unknown":
            raise DispatchOutcomeUnknown("POST /prompt: no answer", method="POST", path="/prompt")
        prompt_id = f"p-{len(self.queued)}"
        if mode == "hang":
            return {"prompt_id": prompt_id}
        node = next(k for k, n in graph.items() if n["class_type"] == "SaveImage")
        if mode in ("oom", "lost"):
            text = "CUDA out of memory" if mode == "oom" else "CUDA error: device lost"
            self.history[prompt_id] = {
                "status": {
                    "status_str": "error",
                    "completed": False,
                    "messages": [
                        ["execution_error", {"exception_type": "X", "exception_message": text}]
                    ],
                },
                "outputs": {},
            }
        else:
            self.history[prompt_id] = {
                "status": {"status_str": "success", "completed": True, "messages": []},
                "outputs": {
                    node: {
                        "images": [
                            {"filename": f"{job}_00001_.png", "subfolder": "", "type": "output"}
                        ]
                    }
                },
            }
        return {"prompt_id": prompt_id}

    def get_history(self, prompt_id: str) -> dict[str, Any]:
        return {prompt_id: self.history[prompt_id]} if prompt_id in self.history else {}

    def download_view(self, filename: str, destination: Path, **_kw: Any) -> Path:
        return _png(Path(destination), 80)

    def interrupt(self, prompt_id: str | None = None) -> None:
        self.interrupted.append(str(prompt_id))


def _guards(app: bool = False, forge: str | None = None) -> run_mod.Guards:
    return run_mod.Guards(app_running=lambda: app, forge_listening=lambda: forge)


def _ready(
    plan: Mapping[str, Any], *, not_ready: tuple[str, ...] = ()
) -> dict[str, files_mod.ArmFiles]:
    out = {}
    for arm in plan_mod.arms_of(plan):
        item = files_mod.FileStatus(
            "k", "r", "f", 8, "h", path=Path("x"), size_ok=arm not in not_ready
        )
        if arm in not_ready:
            item.path, item.size_ok = None, None
        out[arm] = files_mod.ArmFiles(arm, [item])
    return out


def _workspace(plan: Mapping[str, Any], tmp_path: Path) -> run_mod.Workspace:
    inputs = tmp_path / "inputs"
    for job in plan_mod.all_jobs(plan):
        for name in plan_mod.input_names(plan, job):
            _png(inputs / name)
    return run_mod.Workspace(tmp_path / "work", {}, inputs)


def _sampler(_pid: Callable[[], int | None]) -> run_mod.Sampler:
    return run_mod.Sampler(
        _pid, vram=lambda: 9000, ram=lambda: 21.5, tree=lambda _p: 7000.0, interval=60
    )


@pytest.fixture
def stage(plan, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    FakeRuntime.starts = []
    monkeypatch.setattr(graphs_mod, "graph_problems", lambda graph, info: [])

    def go(client: FakeClient, arms=("Q1", "Q2", "K2"), ready=None, guards=None, **kw):
        workspace = _workspace(plan, tmp_path)
        result = run_mod.run_stage(
            plan,
            workspace,
            list(arms),
            plan_sha=PLAN_DIGEST,
            ready=ready if ready is not None else _ready(plan),
            guards=guards or _guards(),
            runtime_factory=FakeRuntime,
            client_factory=lambda _url: client,
            sampler_factory=_sampler,
            comfy_listening=lambda: False,
            sleep=lambda _s: None,
            **kw,
        )
        return workspace, result

    return go


def test_a_full_run_writes_each_arm_with_its_evidence_and_starts_one_runtime_per_family(
    stage, plan
) -> None:
    client = FakeClient()
    workspace, result = stage(client)
    assert result.complete and not result.skipped and result.stopped is None
    assert FakeRuntime.starts == [
        "start",
        "stop",
        "start",
        "stop",
    ]  # Qwen arms share one start; Klein has its own
    q1 = json.loads((workspace.arm_dir("Q1") / "results.json").read_text(encoding="utf-8"))
    assert q1["complete"] and len(q1["jobs"]) == 12
    first, second = q1["jobs"][0], q1["jobs"][1]
    assert (first["warm"], second["warm"]) == (False, True)
    assert first["graph_digest"] == graphs_mod.arm_graph_digests(plan)["ident-q1-jasnah-c1"]
    assert (
        first["prompt_id"] == "p-1"
        and first["status"] == "completed"
        and Path(first["path"]).is_file()
    )
    assert first["peaks"]["vram_used_mib"] == 9000 and first["peaks"]["tree_private_mib"] == 7000.0
    assert q1["peaks"]["ram_available_min_gb"] == 21.5
    assert (workspace.arm_dir("Q1") / "graphs" / "ident-q1-jasnah-c1.json").is_file()
    k2 = json.loads((workspace.arm_dir("K2") / "results.json").read_text(encoding="utf-8"))
    assert k2["jobs"][0]["warm"] is False  # a new family is cold again
    # the pose maps go up only for the arms that use them
    assert (
        client.uploads[0] == "ident_ref_jasnah.png"
    )  # Q1's first job sends only the character picture
    assert (
        "ident_pose_standing.png" in client.uploads
    )  # and the pose map goes up for the arms that use it
    q1_jobs = json.loads((workspace.arm_dir("Q1") / "results.json").read_text(encoding="utf-8"))[
        "jobs"
    ]
    assert all(len(j["inputs"]) == 1 for j in q1_jobs)
    assert (
        json.loads((workspace.root / "screen.json").read_text(encoding="utf-8"))["plan_sha256"]
        == PLAN_DIGEST
    )


def test_the_graph_check_runs_after_the_pictures_it_names_are_uploaded(
    stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ComfyUI's ``LoadImage`` lists only its input folder, which starts empty in this harness's own runtime."""

    class ListingClient(FakeClient):
        def get_object_info(self) -> dict[str, Any]:
            return {"LoadImage": {"images": list(self.uploads)}}

    def unlisted(graph: Mapping[str, Any], info: Mapping[str, Any]) -> list[str]:
        names = [n["inputs"]["image"] for n in graph.values() if n["class_type"] == "LoadImage"]
        return [n for n in names if n not in info["LoadImage"]["images"]]

    monkeypatch.setattr(graphs_mod, "graph_problems", unlisted)
    _workspace_, result = stage(ListingClient())
    assert result.stopped is None and result.complete


def test_an_arm_whose_files_are_not_visible_is_skipped_with_the_reason_recorded(
    stage, plan
) -> None:
    workspace, result = stage(FakeClient(), ready=_ready(plan, not_ready=("K2",)))
    assert list(result.rows) == ["Q1", "Q2"] and "K2" in result.skipped and not result.complete
    assert "not visible to the managed ComfyUI" in result.skipped["K2"]
    assert not (workspace.arm_dir("K2") / "submitted.json").exists()
    recorded = json.loads((workspace.root / "screen.json").read_text(encoding="utf-8"))
    assert "K2" in recorded["skipped"]


def test_nothing_starts_when_a_guard_fails_or_nothing_is_ready(stage, plan) -> None:
    for guards, text in (
        (_guards(app=True), "StableNew is running"),
        (_guards(forge="http://127.0.0.1:7860"), "already listens"),
    ):
        with pytest.raises(run_mod.RunRefused, match=text):
            stage(FakeClient(), guards=guards)
    with pytest.raises(run_mod.RunRefused, match="no selected arm is ready"):
        stage(FakeClient(), ready=_ready(plan, not_ready=("Q1", "Q2", "K2")))
    assert FakeRuntime.starts == []


def test_an_arm_is_never_submitted_twice(stage, plan, tmp_path: Path) -> None:
    workspace, _ = stage(FakeClient(), arms=("K2",))
    with pytest.raises(run_mod.RunRefused, match="already submitted"):
        run_mod.run_stage(
            plan,
            workspace,
            ["K2"],
            plan_sha=PLAN_DIGEST,
            ready=_ready(plan),
            guards=_guards(),
            runtime_factory=FakeRuntime,
            client_factory=lambda _u: FakeClient(),
            comfy_listening=lambda: False,
        )


def test_two_errors_end_an_arm_and_the_next_arm_still_runs(stage) -> None:
    bad = {"ident-q1-jasnah-c2", "ident-q1-jasnah-c3"}
    workspace, result = stage(
        FakeClient(lambda job: "oom" if job in bad else None), arms=("Q1", "Q2")
    )
    assert "Q1" in result.ended and "oom" in result.ended["Q1"]
    q1 = json.loads((workspace.arm_dir("Q1") / "results.json").read_text(encoding="utf-8"))
    assert [r["status"] for r in q1["jobs"]][:3] == ["completed", "failed", "failed"] and len(
        q1["jobs"]
    ) == 3
    assert len(result.rows["Q2"]) == 12 and result.stopped is None


@pytest.mark.parametrize(
    ("mode", "text"),
    [("lost", "device lost"), ("unknown", "dispatch outcome unknown"), ("hang", "no result after")],
)
def test_device_loss_an_unknown_dispatch_and_a_timeout_stop_the_whole_run(
    stage, mode: str, text: str
) -> None:
    client = FakeClient(lambda job: mode if job == "ident-q1-jasnah-c2" else None)
    _, result = stage(client, arms=("Q1", "Q2"), timeout_seconds=0.0 if mode == "hang" else 900.0)
    assert result.stopped and text in result.stopped
    assert "Q2" not in result.rows
    assert FakeRuntime.starts[-1] == "stop"


def test_a_graph_the_runtime_cannot_run_refuses_before_the_first_picture(
    stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        graphs_mod, "graph_problems", lambda graph, info: ["node 1: class 'X' unknown"]
    )
    client = FakeClient()
    _, result = stage(client, arms=("Q1",))
    assert result.stopped and "class 'X' unknown" in result.stopped and client.queued == []


def test_a_failed_reading_is_recorded_as_unknown_never_as_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_gpu(*_args: Any, **_kwargs: Any) -> str:
        raise OSError("no nvidia-smi")

    monkeypatch.setattr(run_mod.subprocess, "check_output", no_gpu)
    sampler = run_mod.Sampler(ram=lambda: 20.0)
    sampler.sample()
    peaks = sampler.as_dict()
    assert peaks["vram_used_mib"] is None and peaks["tree_private_mib"] is None
    assert run_mod._arm_peaks([{"peaks": peaks}])["vram_used_mib"] is None

    monkeypatch.setattr(run_mod.subprocess, "check_output", lambda *a, **k: "8123\n")
    sampler.sample()
    assert sampler.as_dict()["vram_used_mib"] == 8123


def test_the_sampler_keeps_peaks_from_injected_probes() -> None:
    values = iter([1000, 3000, 2000])
    sampler = run_mod.Sampler(
        lambda: 1, vram=lambda: next(values), ram=lambda: 12.0, tree=lambda _p: 5.0
    )
    for _ in range(3):
        sampler.sample()
    assert sampler.as_dict() == {
        "vram_used_mib": 3000,
        "ram_available_min_gb": 12.0,
        "tree_private_mib": 5.0,
        "samples": 3,
    }
    assert run_mod.classify_error("CUDA out of memory") == "oom"
    assert run_mod.classify_error("CUDA error: device lost") == "device_lost"
    assert run_mod.classify_error("bad input") == "error"


# ------------------------------------------------------------------------------ sitting


def _rows(plan, root: Path, arm: str, prefix: str, tmp: Path, *, warm: bool = True) -> None:
    rows = []
    for number, (character, case) in enumerate(plan_mod.cells_of(plan)):
        rows.append(
            {
                "job_id": f"{prefix}-{character}-{case}",
                "arm": arm,
                "character": character,
                "case": case,
                "status": "completed",
                "path": str(_png(tmp / "pics" / f"{prefix}-{character}-{case}.png", 30 + number)),
                "wall_seconds": 20.0,
                **({"warm": number > 0} if warm else {}),
            }
        )
    folder = root / "arms" / arm
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "results.json").write_text(
        json.dumps({"complete": True, "jobs": rows, "peaks": None}), encoding="utf-8"
    )


@pytest.fixture
def finished(plan, tmp_path: Path):
    work, screen = tmp_path / "run", tmp_path / "screen"
    for arm in ("Q1", "Q2", "K2"):
        _rows(plan, work, arm, f"ident-{arm.lower()}", tmp_path)
    for arm in ("A0", "A3", "A4"):
        _rows(plan, screen, arm, f"cls1-{arm.lower()}", tmp_path, warm=False)
    references = {
        c["id"]: _png(tmp_path / "refs" / f"{c['id']}.png", 5) for c in plan["characters"]
    }
    return work, screen, references


def test_the_sitting_is_one_blind_valid_task_of_sixty_with_the_key_off_the_phone(
    plan, finished, tmp_path: Path
) -> None:
    from src.video.video_eval_rating_task import validate_spec

    work, screen, references = finished
    built = sittings_mod.build_sitting(plan, work, screen, work / "sittings", references=references)
    assert built["items"] == 60 and built["task_id"] == "ident-screen"
    spec = json.loads(Path(built["spec"]).read_text(encoding="utf-8"))
    validate_spec(spec)
    ids = [item["item_id"] for item in spec["items"]]
    assert ids == sorted(ids) and len(set(ids)) == 60
    text = Path(built["spec"]).read_text(encoding="utf-8").lower()
    for secret in (
        "keep the same person",
        "q1",
        "q2",
        "k2",
        "qwen",
        "klein",
        "instantid",
        "ident-q",
    ):
        assert secret not in text
    key = json.loads((work / "sittings" / "ident-screen.key.json").read_text(encoding="utf-8"))[
        "key"
    ]
    assert sorted({v["arm"] for v in key.values()}) == ["A3", "A4", "K2", "Q1", "Q2"]
    for item in spec["items"]:
        with Image.open(Path(spec["root"]) / item["clips"][0]["path"]) as picture:
            assert not picture.info  # pixels only: no generation metadata reaches the phone
    with pytest.raises(sittings_mod.SittingRefused, match="never rebuilt"):
        sittings_mod.build_sitting(plan, work, screen, work / "sittings", references=references)


def test_a_sitting_needs_new_pictures_and_stays_within_sixty(
    plan, finished, tmp_path: Path
) -> None:
    work, screen, references = finished
    with pytest.raises(sittings_mod.SittingRefused, match="no completed picture"):
        sittings_mod.build_sitting(
            plan, tmp_path / "empty", screen, tmp_path / "o", references=references
        )
    small = copy.deepcopy(plan)
    small["sitting"]["max_items_per_sitting"] = 59
    with pytest.raises(sittings_mod.SittingRefused, match="more than the sitting's 59"):
        sittings_mod.build_sitting(small, work, screen, tmp_path / "o2", references=references)


def test_answers_read_back_per_item_and_a_missing_file_is_waiting(plan, finished) -> None:
    work, screen, references = finished
    out = work / "sittings"
    assert sittings_mod.answered(out) == ([], ["ident-screen"])
    sittings_mod.build_sitting(plan, work, screen, out, references=references)
    assert sittings_mod.answered(out)[1] == ["ident-screen"]
    key = json.loads((out / "ident-screen.key.json").read_text(encoding="utf-8"))["key"]
    first = next(iter(key))
    answers = out / "ident-screen" / "answers" / "ident-screen.json"
    answers.write_text(
        json.dumps(
            {
                "answers": [
                    {
                        "item_id": first,
                        "values": {"same_person": "yes", "pose_setting": "partly", "keep": "no"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rows, waiting = sittings_mod.answered(out)
    assert (
        waiting == []
        and rows[0][0]["job_id"] == key[first]["job_id"]
        and rows[0][1]["keep"] == "no"
    )


# ------------------------------------------------------------------------------ verdict


def _tally(y: int, pose: int, keep: int, *, n: int = 12) -> verdict_mod.ArmTally:
    t = verdict_mod.ArmTally()
    t.same_person.update(yes=y, partly=0, no=n - y)
    t.pose_setting.update(yes=pose, partly=0, no=n - pose)
    t.keep.update(yes=keep, no=n - keep)
    t.answered = n
    return t


def _measures(chroma: float | None = 1.0, warm: float | None = 60.0) -> verdict_mod.ArmMeasures:
    return verdict_mod.ArmMeasures(chroma_change=chroma, warm_seconds=warm, pictures=12)


def _judge(plan, tallies, measured, arms=("Q1", "Q2", "K2"), **kw):
    return verdict_mod.stage_verdict(
        tallies,
        measured,
        plan["pass_rule"],
        arms=arms,
        baseline_arms=("A3", "A4"),
        per_arm=12,
        **kw,
    )


def _tallies(**arms: verdict_mod.ArmTally) -> dict[str, verdict_mod.ArmTally]:
    base = {"A3": _tally(6, 6, 5), "A4": _tally(5, 6, 4)}
    return {**base, **{name.upper(): t for name, t in arms.items()}}


def test_a_candidate_clears_every_line_and_the_pick_is_most_keep_then_most_same_person(
    plan,
) -> None:
    measured = {
        "A3": _measures(8.0),
        "Q1": _measures(2.0),
        "Q2": _measures(3.0),
        "K2": _measures(9.0),
    }
    tallies = _tallies(q1=_tally(9, 10, 7), q2=_tally(10, 11, 8), k2=_tally(12, 12, 12))
    result = _judge(plan, tallies, measured)
    assert result.candidates == ["Q1", "Q2"]  # K2's chroma change is above half of A3's (4.0)
    assert result.pick == "Q2" and result.outcome == verdict_mod.PICK
    assert result.lines["K2"]["chroma change vs A0"][0] is False


def test_ties_go_to_the_faster_arm(plan) -> None:
    measured = {
        "A3": _measures(8.0),
        "Q1": _measures(1.0, 120.0),
        "Q2": _measures(1.0, 90.0),
        "K2": _measures(1.0, 30.0),
    }
    tallies = _tallies(q1=_tally(9, 10, 7), q2=_tally(9, 10, 7), k2=_tally(8, 10, 6))
    result = _judge(plan, tallies, measured)
    assert result.pick == "Q2" and "faster arm Q2" in " ".join(result.reasons)


def test_exactly_one_answer_short_on_one_line_is_inconclusive_and_two_short_is_none(plan) -> None:
    measured = {
        "A3": _measures(8.0),
        "Q1": _measures(1.0),
        "Q2": _measures(1.0),
        "K2": _measures(1.0),
    }
    near = _tallies(q1=_tally(7, 10, 7), q2=_tally(3, 4, 1), k2=_tally(2, 3, 0))
    result = _judge(plan, near, measured)
    assert result.outcome == verdict_mod.INCONCLUSIVE and result.near == ["Q1"]
    far = _tallies(q1=_tally(6, 10, 7), q2=_tally(3, 4, 1), k2=_tally(2, 3, 0))
    assert _judge(plan, far, measured).outcome == verdict_mod.NONE


def test_the_yardstick_a3_is_a_line_and_a_slow_arm_is_not_a_candidate(plan) -> None:
    measured = {
        "A3": _measures(8.0),
        "Q1": _measures(1.0, 200.0),
        "Q2": _measures(1.0),
        "K2": _measures(1.0),
    }
    tallies = {
        **_tallies(q1=_tally(9, 10, 7), q2=_tally(8, 10, 7), k2=_tally(8, 10, 7)),
        "A3": _tally(9, 9, 5),
    }
    result = _judge(plan, tallies, measured)
    assert "Q1" not in result.candidates and result.lines["Q1"]["median warm seconds"][0] is False
    assert result.lines["Q2"]["at least A3"] == (False, 1)  # 8 against A3's 9: one short
    assert result.candidates == [] and result.near == ["Q2", "K2"]
    assert result.outcome == verdict_mod.INCONCLUSIVE


def test_an_unanswered_or_unmeasured_sitting_is_inconclusive_whatever_the_counts(plan) -> None:
    measured = {
        "A3": _measures(8.0),
        "Q1": _measures(1.0),
        "Q2": _measures(1.0),
        "K2": _measures(1.0),
    }
    tallies = _tallies(q1=_tally(12, 12, 12, n=11), q2=_tally(12, 12, 12), k2=_tally(12, 12, 12))
    result = _judge(plan, tallies, measured)
    assert (
        result.outcome == verdict_mod.INCONCLUSIVE
        and "not fully answered (Q1 11 of 12)" in result.reasons[0]
    )
    tallies = _tallies(q1=_tally(12, 12, 12), q2=_tally(12, 12, 12), k2=_tally(12, 12, 12))
    unmeasured = {**measured, "Q2": _measures(None, None)}
    result = _judge(plan, tallies, unmeasured)
    assert (
        result.outcome == verdict_mod.INCONCLUSIVE
        and "not measured: Q2 chroma, Q2 warm time" in result.reasons[0]
    )


def test_a_skipped_arm_is_reported_not_judged(plan) -> None:
    measured = {"A3": _measures(8.0), "Q1": _measures(1.0), "Q2": _measures(1.0)}
    tallies = _tallies(q1=_tally(9, 10, 7), q2=_tally(5, 5, 2))
    result = _judge(plan, tallies, measured, arms=("Q1", "Q2"), skipped={"K2": "not visible"})
    assert result.pick == "Q1" and result.reasons[0] == "K2 was not run: not visible"
    assert "K2" not in result.lines


def test_a_chroma_baseline_that_did_not_rise_allows_no_rise_at_all(plan) -> None:
    measured = {
        "A3": _measures(-1.0),
        "Q1": _measures(0.5),
        "Q2": _measures(-2.0),
        "K2": _measures(-1.0),
    }
    tallies = _tallies(q1=_tally(9, 10, 7), q2=_tally(9, 10, 7), k2=_tally(9, 10, 7))
    result = _judge(plan, tallies, measured)
    assert result.candidates == ["Q2", "K2"]


def test_measures_read_chroma_against_a0_and_the_warm_median(plan, finished) -> None:
    work, screen, _ = finished
    got = verdict_mod.measures(plan, work, screen, ["Q1", "A3"])
    assert got["Q1"].pictures == 12 and got["Q1"].warm_seconds == 20.0
    assert got["A3"].warm_seconds is None  # the screen's own rows carry no warm flag
    assert isinstance(got["Q1"].chroma_change, float)


# ------------------------------------------------------------------------------ report


def test_the_scale_check_finds_a_zoom_and_a_shift_and_reads_zero_for_the_same_picture(
    tmp_path: Path,
) -> None:
    base = Image.new("L", (192, 256), 20)
    for x in range(60, 130):
        for y in range(80, 200):
            base.putpixel((x, y), 200 if (x + y) % 9 else 120)
    reference = tmp_path / "ref.png"
    base.convert("RGB").save(reference)
    same = report_mod.scale_check(reference, reference)
    assert (same["best_zoom"], same["best_shift_x"], same["best_shift_y"]) == (1.0, 0, 0)
    moved = base.transform(
        base.size, Image.AFFINE, (1, 0, -10, 0, 1, 0)
    )  # the person sits 10 px to the right
    moved_path = tmp_path / "moved.png"
    moved.convert("RGB").save(moved_path)
    found = report_mod.scale_check(reference, moved_path)
    assert found["error_best"] < found["error_unmoved"] and found["best_shift_x"] != 0


def test_the_report_has_colour_scale_time_and_peaks_for_each_new_arm(
    plan, finished, tmp_path: Path
) -> None:
    work, screen, references = finished
    report = report_mod.build_report(plan, work, screen, references, ["Q1", "K2"])
    assert (
        report["summary"]["Q1"]["pictures"] == 12
        and report["summary"]["K2"]["median_warm_seconds"] == 20.0
    )
    scale = [p for p in report["pictures"] if "scale" in p]
    assert len(scale) == 12 and all(p["arm"] == "Q1" for p in scale)  # Klein is not scale-checked
    json_path, md_path = report_mod.write_report(report, work)
    assert (
        "Scale against the reference" in md_path.read_text(encoding="utf-8") and json_path.is_file()
    )


# ------------------------------------------------------------------------------ commands


def test_run_refuses_a_wrong_plan_digest_before_touching_anything(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["--run", "--plan-digest", "0" * 64]) == cli.EXIT_REFUSED
    assert PLAN_DIGEST in capsys.readouterr().out


def test_the_parser_needs_exactly_one_command() -> None:
    with pytest.raises(SystemExit):
        cli.main([])
    with pytest.raises(SystemExit):
        cli.main(["--run", "--dry-run"])


def test_the_dry_run_reports_ready_and_not_ready_arms_without_a_runtime(
    plan, tmp_path: Path, capsys, monkeypatch
) -> None:
    small = _small(plan)
    folders = _model_world(tmp_path / "models", small, skip=("klein_text_encoder",))
    monkeypatch.setattr(
        cli,
        "_workspace",
        lambda args, p, folder: run_mod.Workspace(folder, {"a": Path("x")}, folder),
    )
    args = cli._parser().parse_args(["--dry-run", "--workdir", str(tmp_path / "w")])
    assert cli.dry_run(args, small, folders=folders) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "arm Q1 (qwen, images: character) READY" in out
    assert "arm K2 (klein, images: character, pose) NOT READY" in out
    assert "NOT VISIBLE to the managed ComfyUI" in out and "ready arms: Q1, Q2" in out


def test_register_writes_to_the_folder_the_app_reads(
    plan, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse

    import src.app.review_gateway_ratings as ratings

    app_folder = tmp_path / "rating_tasks"
    monkeypatch.setattr(ratings, "default_rating_folder", lambda: app_folder)
    monkeypatch.setattr(cli, "_references", lambda *_a, **_k: {})
    spec = tmp_path / "rating_set.json"
    monkeypatch.setattr(
        sittings_mod,
        "build_sitting",
        lambda *_a, **_k: {"task_id": "t", "items": 1, "spec": str(spec)},
    )
    seen: list[tuple[Path, Path]] = []
    monkeypatch.setattr(
        sittings_mod, "register", lambda sp, folder: seen.append((sp, folder)) or folder / "t.json"
    )
    args = argparse.Namespace(
        workdir=str(tmp_path / "run"), screen_dir=str(tmp_path / "screen"), register=True
    )
    assert cli.build_sittings(args, plan) == cli.EXIT_OK
    assert seen == [(spec, app_folder)]
