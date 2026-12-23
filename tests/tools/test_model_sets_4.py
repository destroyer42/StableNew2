"""MODEL-SETS-4 harness, with fakes only: no ComfyUI, no GPU, no model, no job database."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from tools.qualification.cnet_pose.library import INDEX_NAME, library_folder
from tools.qualification.model_sets_4 import __main__ as cli
from tools.qualification.model_sets_4 import graphs as graphs_mod
from tools.qualification.model_sets_4 import plan as plan_mod
from tools.qualification.model_sets_4 import run as run_mod
from tools.qualification.model_sets_4 import sitting as sitting_mod

pytestmark = pytest.mark.tool_nightly


def _webui(folder: Path) -> Path:
    poses = library_folder(folder / "OpenPose")
    poses.mkdir(parents=True)
    maps = []
    for number in range(9):
        image = poses / f"p{number}.png"
        Image.new("RGB", (832, 1216), (number, 0, 0)).save(image)
        maps.append(
            {
                "map_id": f"p{number}",
                "identity": f"x/{image.name}",
                "qual": number < 8,
                "sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
                "width": 832,
                "height": 1216,
                "keypoints": [[number, n, 1.0] for n in range(18)],
            }
        )
    (poses / INDEX_NAME).write_text(json.dumps({"maps": maps}), encoding="utf-8")
    return folder


def _pictures(folder: Path) -> Path:
    paths = []
    for number in range(4):
        image = folder / f"{number}.png"
        Image.new("RGB", (600, 900), (60 + number, 90, 120)).save(image)
        paths.append(str(image))
    target = folder / "pictures.json"
    target.write_text(json.dumps({"pictures": paths}), encoding="utf-8")
    return target


@pytest.fixture(scope="module")
def plans(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    webui = _webui(tmp_path_factory.mktemp("webui"))
    inputs = _pictures(tmp_path_factory.mktemp("inputs"))
    return {t: plan_mod.build_plan(t, webui_models=webui, inputs=inputs) for t in plan_mod.TESTS}


def _case_graphs(plan: dict) -> list[dict[str, dict]]:
    """For each case ``{arm: graph}``."""

    found: dict[str, dict[str, dict]] = {}
    for job in plan_mod.jobs_of(plan):
        found.setdefault(job.case, {})[job.arm] = graphs_mod.build_graph(plan, job)
    return list(found.values())


def _changes(old: dict, new: dict) -> tuple[set[str], dict[tuple[str, str], tuple]]:
    """``(classes of added nodes, {(class, input): (old, new)})``; a removed or replaced node fails."""

    assert set(old) <= set(new)
    changed = {}
    for key, node in old.items():
        assert node["class_type"] == new[key]["class_type"]
        assert set(node["inputs"]) == set(new[key]["inputs"])
        for name, value in node["inputs"].items():
            if value != new[key]["inputs"][name]:
                changed[(node["class_type"], name)] = (value, new[key]["inputs"][name])
    return {new[key]["class_type"] for key in set(new) - set(old)}, changed


def _only(graph: dict, kind: str) -> tuple[str, dict]:
    [(key, node)] = [(k, n) for k, n in graph.items() if n["class_type"] == kind]
    return key, node["inputs"]


# --------------------------------------------------------------------------- plan and graphs


@pytest.mark.parametrize(
    ("test", "jobs", "arms"),
    [("vae", 8, 1), ("lightning", 16, 2), ("control", 24, 3), ("orbit", 8, 2)],
)
def test_each_plan_has_its_jobs_its_rule_and_one_seed_per_case(plans, test, jobs, arms) -> None:
    plan = plans[test]
    listed = plan_mod.jobs_of(plan)
    assert len(listed) == jobs
    assert plan["rule"]["text"] and plan_mod.estimate(plan)["minutes"] > 1
    for case in plan["cases"]:
        mine = [j for j in listed if j.case == case["id"]]
        assert len({j.arm for j in mine}) == arms and len({j.seed for j in mine}) == 1
    firsts = [listed[n].arm for n in range(0, jobs, arms)]
    assert len(set(firsts)) == arms
    assert plan_mod.warmup_job(plan).seed not in {j.seed for j in listed}


def test_the_rule_is_part_of_the_digest(plans) -> None:
    changed = {**plans["vae"], "rule": {**plans["vae"]["rule"], "min_wins": 1}}
    assert plan_mod.plan_digest(changed) != plan_mod.plan_digest(plans["vae"])


def test_both_decodes_come_from_one_sampler_node(plans) -> None:
    for arms in _case_graphs(plans["vae"]):
        graph = arms["both"]
        sampler, _ = _only(graph, "KSampler")
        saves = graphs_mod.save_nodes(plans["vae"], graph)
        vaes = {}
        for arm, save in saves.items():
            decode = graph[graph[save]["inputs"]["images"][0]]
            assert decode["class_type"] == "VAEDecode"
            assert decode["inputs"]["samples"] == [sampler, 0]
            vaes[arm] = graph[decode["inputs"]["vae"][0]]["inputs"]["vae_name"]
        assert vaes["fixed"] == plan_mod.TEXTURE_VAE != vaes["stock"]


def test_the_lightning_arms_differ_in_the_lora_and_its_page_settings_only(plans) -> None:
    for arms in _case_graphs(plans["lightning"]):
        old, new = arms["steps20"], arms["light8"]
        added, changed = _changes(old, new)
        assert added == {"LoraLoaderModelOnly"}
        assert {name for _, name in changed} <= {"steps", "cfg", "shift", "model"}
        _, sampler = _only(new, "KSampler")
        assert (sampler["steps"], sampler["cfg"]) == (8, 1.0)
        assert _only(old, "KSampler")[1]["steps"] == 20
        assert _only(new, "ModelSamplingAuraFlow")[1]["shift"] == 3.0
        lora, inputs = _only(new, "LoraLoaderModelOnly")
        assert inputs["lora_name"] == plan_mod.LIGHTNING_LORA
        assert [k for k, n in new.items() if n["inputs"].get("model") == [lora, 0]]


def test_the_control_arms_differ_in_the_control_only(plans) -> None:
    for arms in _case_graphs(plans["control"]):
        for strength in (0.65, 1.0):
            new = arms[plan_mod.control_arm(strength)]
            added, changed = _changes(arms["none"], new)
            assert added == {"LoadImage", "ModelPatchLoader", "ZImageFunControlnet"}
            node, inputs = _only(new, "ZImageFunControlnet")
            assert inputs["strength"] == strength
            assert [name for _, name in changed] == ["model"]
            assert [new_value for _, new_value in changed.values()] == [[node, 0]]


def test_the_orbit_arms_differ_in_the_lora_pair_only(plans) -> None:
    for arms in _case_graphs(plans["orbit"]):
        old, new = arms["plain"], arms["orbit"]
        added, changed = _changes(old, new)
        assert added == {"LoraLoaderModelOnly"}
        assert {name for _, name in changed} == {"model"}
        for expert, name in plan_mod.ORBIT_LORAS.items():
            loader = new[f"orbit_{expert}"]["inputs"]
            assert loader["lora_name"] == name
            assert f"{expert}_noise" in new[loader["model"][0]]["inputs"]["unet_name"]
        assert sum(n["class_type"] == "KSamplerAdvanced" for n in new.values()) == 2
        assert plan_mod.ORBIT_PROMPT in {n["inputs"].get("text") for n in old.values()}
    assert "orbit 360" in plan_mod.ORBIT_PROMPT and "left" in plan_mod.ORBIT_PROMPT


def test_plans_refuse_wrong_inputs(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"pictures": ["a"]}), encoding="utf-8")
    for test, extra in (("orbit", {}), ("orbit", {"inputs": bad}), ("control", {}), ("x", {})):
        with pytest.raises(plan_mod.SourceRefused):
            plan_mod.build_plan(test, **extra)


def test_the_new_files_are_checked_by_size_and_hash(tmp_path: Path) -> None:
    path = tmp_path / "vae" / plan_mod.TEXTURE_VAE
    path.parent.mkdir()
    assert "missing" in plan_mod.file_problems("vae", tmp_path)[0]
    path.write_bytes(b"good")
    note = path.with_name(path.name + ".provenance.json")
    note.write_text(json.dumps({"size": 4, "sha256": hashlib.sha256(b"good").hexdigest()}))
    assert plan_mod.file_problems("vae", tmp_path) == []
    path.write_bytes(b"evil")
    assert "SHA-256" in plan_mod.file_problems("vae", tmp_path)[0]
    path.write_bytes(b"short!")
    assert "bytes" in plan_mod.file_problems("vae", tmp_path)[0]


# --------------------------------------------------------------------------- run


def _message(kind: str, node: str, **data) -> str:
    return json.dumps({"type": kind, "data": {"prompt_id": "p", "node": node, **data}})


def test_the_timer_splits_loading_from_sampling() -> None:
    timer = run_mod.StepTimer({"3": {"class_type": "KSampler"}, "9": {"class_type": "SaveImage"}})
    timer.feed(_message("executing", "3"), "p", 10.0)
    for step in range(1, 5):
        timer.feed(_message("progress", "3", value=step, max=4), "p", 28.0 + 2 * step)
    timer.feed(_message("progress", "3", value=4, max=4), "other", 99.0)
    timer.feed("not json", "p", 99.0)
    assert timer.as_dict() == {"sampling_seconds": 8.0, "loading_seconds": 18.0}


def test_the_timer_does_not_guess() -> None:
    timer = run_mod.StepTimer({"3": {"class_type": "KSampler"}})
    timer.feed(_message("executing", "3"), "p", 1.0)
    timer.feed(_message("progress", "3", value=4, max=4), "p", 2.0)
    assert timer.as_dict() == {"sampling_seconds": None, "loading_seconds": None}


class _Client:
    """A ComfyUI that saves what each graph asks for; ``stop_at`` cuts the run off at that prompt."""

    def __init__(self, plan: dict, stop_at: int = 0) -> None:
        self.plan, self.stop_at, self.queued = plan, stop_at, []

    def get_object_info(self):
        return {}

    def upload_image(self, *_, **__):
        return {}

    def free_memory(self):
        return {}

    def open_progress_socket(self, _):
        return None

    def queue_prompt(self, body):
        self.queued.append(body["prompt"])
        if len(self.queued) == self.stop_at:
            raise KeyboardInterrupt
        return {"prompt_id": str(len(self.queued))}

    def history(self):
        graph = self.queued[-1]
        count = self.plan.get("frames", 1)
        images = [{"filename": f"{n}.png"} for n in range(count)]
        nodes = graphs_mod.save_nodes(self.plan, graph).values()
        return {
            "status": {"status_str": "success"},
            "outputs": {n: {"images": images} for n in nodes},
        }

    def download_view(self, _name, target, **_):
        if "frames" in self.plan:
            target.write_bytes(b"f")
        else:
            Image.new("RGB", tuple(self.plan["cases"][0]["size"])).save(target)


class _Sampler:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def as_dict(self):
        return {}


class _Runtime:
    pid = 1
    stops = 0

    def start(self):
        return "url"

    def stop(self):
        self.stops += 1


def _run(plan: dict, layout, client: _Client, monkeypatch, *, canary: bool = False) -> tuple:
    monkeypatch.setattr(run_mod, "graph_problems", lambda *_: [])
    monkeypatch.setattr(run_mod, "_history_entry", lambda c, _: c.history())
    runtime = _Runtime()
    width, height = plan["cases"][0]["size"]

    def encode(*, output_dir, stem, **_):
        return type("Record", (), {"video_path": output_dir / f"{stem}.mp4"})

    results = error = None
    try:
        results = run_mod.run_test(
            plan,
            layout,
            runtime,
            canary=canary,
            client_factory=lambda _: client,
            sampler_factory=lambda _: _Sampler(),
            encode=encode,
            probe=lambda _: {"width": width, "height": height, "frames": plan["frames"]},
            log=lambda _: None,
            sleep=lambda _: None,
        )
    except KeyboardInterrupt as exc:
        error = exc
    assert runtime.stops == 1
    return results, error


def test_a_stopped_run_goes_on_where_it_stopped(plans, tmp_path: Path, monkeypatch) -> None:
    plan = plans["vae"]
    layout = run_mod.Layout(tmp_path / "run")
    _, error = _run(plan, layout, _Client(plan, stop_at=4), monkeypatch)  # warm-up, 2 jobs, cut off
    assert error is not None
    second = _Client(plan)
    results, _ = _run(plan, layout, second, monkeypatch)
    assert len(second.queued) == 1 + 6
    assert [r["clip_id"] for r in results["rows"]] == [j["job_id"] for j in plan["jobs"]]
    assert {r["status"] for r in results["rows"]} == {"completed"}
    assert set(results["rows"][0]["outputs"]) == {"stock", "fixed"}
    assert len(results["warmups"]) == 2
    assert run_mod.left_over(plan, results) == []


def test_the_canary_makes_the_first_case_only(plans, tmp_path: Path, monkeypatch) -> None:
    plan = plans["orbit"]
    layout = run_mod.Layout(tmp_path / "run")
    run_mod.prepare_inputs(plan, layout)
    results, _ = _run(plan, layout, _Client(plan), monkeypatch, canary=True)
    assert [r["arm"] for r in results["rows"]] == ["plain", "orbit"]
    assert run_mod.estimate_left(plan, results, run_mod.left_over(plan, results)) is not None


def test_changed_input_pictures_are_refused(plans, tmp_path: Path) -> None:
    cases = [{**plans["control"]["cases"][0], "sha256": "0" * 64}]
    with pytest.raises(run_mod.TrialRefused):
        run_mod.prepare_inputs(
            {**plans["control"], "cases": cases}, run_mod.Layout(tmp_path / "run")
        )


# --------------------------------------------------------------------------- sitting and score


def _results(plan: dict, folder: Path) -> dict:
    folder.mkdir(parents=True)
    rows = []
    for number, job in enumerate(plan_mod.jobs_of(plan)):
        outputs = {}
        for arm in plan_mod.outputs_of(plan, job):
            path = folder / f"{job.job_id}-{arm}.png"
            pixels = np.random.default_rng(number).integers(0, 200, (400, 400, 3), dtype=np.uint8)
            if arm == plan_mod.FIXED:
                pixels[70:390, 80:400] += 40
            Image.fromarray(pixels).save(path)
            outputs[arm] = str(path)
        fast = job.arm == plan_mod.LIGHT8
        rows.append(
            {
                "clip_id": job.job_id,
                "arm": job.arm,
                "status": "completed",
                "outputs": outputs,
                "wall_seconds": 40.0 if fast else 120.0,
                "sampling_seconds": 30.0 if fast else 110.0,
                "loading_seconds": 1.0,
            }
        )
    return {"rows": rows}


@pytest.mark.parametrize(
    ("test", "items"), [("vae", 8), ("lightning", 8), ("control", 24), ("orbit", 8)]
)
def test_the_sitting_is_blind_and_is_read_back(plans, tmp_path: Path, test, items) -> None:
    plan = plans[test]
    layout = run_mod.Layout(tmp_path / "run")
    run_mod.prepare_inputs(plan, layout)
    sitting, keys = tmp_path / "sitting", tmp_path / "keys"
    results = _results(plan, tmp_path / "made")
    made = sitting_mod.build_sitting(
        plan, layout, results, sitting, keys, encode=lambda _, target: target.write_bytes(b"clip")
    )
    assert (made["items"], made["missing"]) == (items, 0)
    spec = json.loads((sitting / "rating_set.json").read_text(encoding="utf-8"))
    names = [str(p.relative_to(sitting)) for p in sitting.rglob("*")]
    assert not [
        n for n in names if "key" in n or any(arm in n for arm in ("stock", "light8", "control0"))
    ]
    key = json.loads((keys / "key.json").read_text(encoding="utf-8"))["key"]
    if test in ("vae", "lightning"):
        assert len({arms["arms"]["A"] for arms in key.values()}) == 2
        assert sorted(a["arms"]["A"] for a in key.values()).count(key["s01"]["arms"]["A"]) == 4
    with pytest.raises(sitting_mod.SittingRefused):
        sitting_mod.build_sitting(plan, layout, results, sitting, keys)

    assert sitting_mod.read_answers(plan, sitting, keys) == []
    first = {c["criterion_id"]: c["options"][0]["value"] for c in spec["criteria"]}
    answers = [{"item_id": "s01", "values": first}, {"item_id": "s02", "values": {}}]
    target = sitting / spec["result"]["path"]
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps({"answers": answers}), encoding="utf-8")
    assert sitting_mod.read_answers(plan, sitting, keys) == [{**key["s01"], **first}]


def test_the_enlarged_part_is_where_the_decodes_differ() -> None:
    first = np.zeros((800, 800, 3), dtype=np.int16)
    second = first.copy()
    second[480:800, 400:720] = 50
    assert sitting_mod.crop_box(first, second) == (400, 480, 720, 800)
    assert sitting_mod.panel(first, (0, 0, 320, 320)).size == (800 + 960, 960)


def test_the_grid_measure_sees_a_grid(tmp_path: Path) -> None:
    pixels = np.random.default_rng(1).integers(90, 110, (320, 320, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(tmp_path / "plain.png")
    pixels[:, ::16] += 60
    Image.fromarray(pixels).save(tmp_path / "grid.png")
    assert sitting_mod.grid_measure(tmp_path / "plain.png") < 0.5
    assert sitting_mod.grid_measure(tmp_path / "grid.png") > 2


def _pairs(new: str, old: str, better: list[str], fault: str = "none") -> list[dict]:
    flip = {"new": "A", "old": "B", "same": "same"}
    return [{"arms": {"A": new, "B": old}, "better": flip[b], "fault": fault} for b in better]


def test_the_vae_rule(plans) -> None:
    def passes(better: list[str]):
        answers = _pairs("fixed", "stock", better)
        return sitting_mod.score_answers(plans["vae"], answers, {})["passes"]

    assert passes(["new"] * 5 + ["same"] * 2 + ["old"]) is True
    assert passes(["new"] * 5 + ["same"] + ["old"] * 2) is False
    assert passes(["new"] * 4 + ["same"] * 4) is False
    assert passes(["new"] * 7) is None


def test_the_lightning_rule(plans) -> None:
    def passes(better: list[str], fast: float | None = 50.0, fault: str = "none"):
        times = {"light8": {"sampling_seconds": fast}, "steps20": {"sampling_seconds": 100.0}}
        answers = _pairs("light8", "steps20", better, fault)
        return sitting_mod.score_answers(plans["lightning"], answers, {"times": times})["passes"]

    good = ["same"] * 4 + ["new"] + ["old"] * 3
    assert passes(good) is True
    assert passes(["same"] * 4 + ["old"] * 4) is False
    assert passes(good, fast=51.0) is False
    assert passes(good, fault="A") is False
    assert passes(good, fault="both") is True
    assert passes(good, fast=None) is None


def test_the_control_rule_and_the_one_more_strength(plans) -> None:
    def verdict(pose: tuple[float, float], look: tuple[int, int]):
        by_arm = {"none": 4, "control065": look[0], "control100": look[1]}
        answers = [
            {"arms": {"A": a}, "overall": str(v)} for a, v in by_arm.items() for _ in range(8)
        ]
        measured = {"pose": {"none": 0.2, "control065": pose[0], "control100": pose[1]}}
        return sitting_mod.score_answers(plans["control"], answers, measured)

    found = verdict((0.7, 0.8), (4, 4))
    assert found["passes"] is True and not found["one_more_strength"]
    assert [found["arms"][a]["passes"] for a in ("control065", "control100")] == [False, True]
    found = verdict((0.7, 0.9), (4, 3))
    assert found["passes"] is False and found["one_more_strength"] is True
    assert verdict((0.69, 0.9), (4, 3))["one_more_strength"] is False
    empty = {"pose": dict.fromkeys(("none", "control065", "control100"))}
    assert sitting_mod.score_answers(plans["control"], [], empty)["passes"] is None


def test_the_orbit_rule(plans) -> None:
    def passes(new: tuple[str, str, int], old: tuple[str, str, int]):
        answers = [
            {"arms": {"A": arm}, "asked": a, "person": p, "overall": str(o), "direction": "left"}
            for arm, (a, p, o) in (("orbit", new), ("plain", old))
            for _ in range(4)
        ]
        return sitting_mod.score_answers(plans["orbit"], answers, {})["passes"]

    assert passes(("yes", "yes", 4), ("no", "yes", 4)) is True
    assert passes(("yes", "yes", 3), ("no", "yes", 4)) is False
    assert passes(("yes", "partly", 4), ("no", "yes", 4)) is False
    assert passes(("partly", "yes", 4), ("no", "yes", 4)) is False
    assert passes(("yes", "yes", 4), ("yes", "yes", 4)) is True


def test_the_pose_is_measured_against_the_plan(plans, tmp_path: Path) -> None:
    seen = {}

    def score(pictures, references):
        seen.update(references)
        return {name: {"pck": None if name == "c1:none" else 1.0} for name in pictures}

    found = sitting_mod.measure(
        plans["control"], _results(plans["control"], tmp_path / "m"), score=score
    )
    assert found["pose"] == {"none": 0.875, "control065": 1.0, "control100": 1.0}
    assert seen["c3:none"][0][0][0] == 2


# --------------------------------------------------------------------------- commands


def test_the_commands_plan_refuse_and_score(tmp_path: Path, capsys, monkeypatch) -> None:
    root = tmp_path / "root"
    monkeypatch.setattr(run_mod, "run_test", lambda *_, **__: pytest.fail("it must not run"))
    base = ["--test", "lightning", "--root", str(root)]
    assert cli.main(["run", *base]) == cli.EXIT_REFUSED
    assert cli.main(["plan", *base]) == cli.EXIT_OK
    assert "16 jobs, about" in capsys.readouterr().out
    assert cli.main(["plan", *base]) == cli.EXIT_REFUSED
    digest = plan_mod.plan_digest(json.loads((root / "lightning" / "plan.json").read_text()))
    assert cli.main(["run", *base, "--run"]) == cli.EXIT_REFUSED
    assert cli.main(["run", *base, "--plan-digest", digest]) == cli.EXIT_REFUSED
    assert cli.main(["sitting", *base]) == cli.EXIT_REFUSED
    assert cli.main(["score", "--root", str(root)]) == cli.EXIT_REFUSED
    assert (
        cli.main(["check", "--models-root", str(tmp_path / "none"), "--test", "vae"])
        == cli.EXIT_REFUSED
    )
