"""MOVE-B pilot harness, with fakes only: no ComfyUI, no GPU, no job database."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from tools.qualification.wan_move import __main__ as cli
from tools.qualification.wan_move import plan as plan_mod
from tools.qualification.wan_move import run as run_mod
from tools.qualification.wan_move import sitting as sitting_mod

pytestmark = pytest.mark.tool_nightly


def _paths_file(folder: Path) -> Path:
    def document(x: float) -> dict:
        line = [{"x": x, "y": 0.6}, {"x": x + 0.3, "y": 0.6}]
        move = {"kind": "move", "spot": {"x": x, "y": 0.6}, "line": line}
        return {"version": 1, "paths": [move]}

    pictures = []
    for number in range(6):
        name = f"p{number}.png"
        Image.new("RGB", (600, 900), (number * 20, 80, 80)).save(folder / name)
        pictures.append(
            {
                "id": f"p{number}",
                "image": name,
                "paths": [
                    {"id": "drag", "prompt": "it slides right", "document": document(0.2)},
                    {"id": "part", "prompt": "the arm lifts", "document": document(0.4)},
                ],
            }
        )
    target = folder / "pictures.json"
    target.write_text(json.dumps({"pictures": pictures}), encoding="utf-8")
    return target


@pytest.fixture(scope="module")
def plan(tmp_path_factory: pytest.TempPathFactory) -> dict:
    return plan_mod.make_plan(_paths_file(tmp_path_factory.mktemp("inputs")))


def _nodes(graph: dict, kind: str) -> list[dict]:
    return [n["inputs"] for n in graph.values() if n["class_type"] == kind]


def test_plan_holds_the_fit_clips_three_arms_and_two_controls(plan: dict) -> None:
    clips = plan_mod.clips_of(plan)
    assert [c.frames for c in clips[:2]] == [17, 81]
    for arm in plan_mod.COMPARED_ARMS:
        assert sum(c.arm == arm for c in clips) == 12
    assert len(clips) == 2 + 36 + 2
    seeds = {(c.picture, c.path): c.seed for c in clips if c.arm == "grid"}
    assert all(c.seed == seeds[c.picture, c.path] for c in clips if c.arm in ("single", "a14b"))
    assert plan["workflows"]["wan22_i2v_a14b_4step_full_picture_v1"] == "1.2.0"
    assert plan["acceptance"]["peak_vram_below_mib"] == 11776
    assert plan_mod.plan_digest(plan) == plan_mod.plan_digest(json.loads(json.dumps(plan)))


def test_each_arm_gets_its_own_graph(plan: dict) -> None:
    by_id = {c.clip_id: c for c in plan_mod.clips_of(plan)}
    grid, grid_tracks = plan_mod.build_graph(plan, by_id["p0-drag-grid"])
    _, single_tracks = plan_mod.build_graph(plan, by_id["p0-drag-single"])
    a14b, a14b_tracks = plan_mod.build_graph(plan, by_id["p0-drag-a14b"])
    still, _ = plan_mod.build_graph(plan, by_id["control-still"])
    assert len(json.loads(single_tracks)) == 1 < len(json.loads(grid_tracks))
    assert a14b_tracks is None and not _nodes(a14b, "WanMoveTrackToVideo")
    assert _nodes(grid, "WanMoveTrackToVideo")[0]["strength"] == 1.0
    assert _nodes(still, "WanMoveTrackToVideo")[0]["strength"] == 0.0
    assert plan_mod.build_graph(plan, by_id["control-repeat"])[0] == grid
    assert _nodes(grid, "LoadImage")[0]["image"] == _nodes(a14b, "LoadImage")[0]["image"]
    assert "{{" not in json.dumps([grid, a14b])


def test_a_document_drawn_on_another_frame_and_a_changed_picture_are_refused(
    tmp_path: Path,
) -> None:
    inputs = _paths_file(tmp_path)
    made = plan_mod.make_plan(inputs)
    Image.new("RGB", (600, 900), (1, 2, 3)).save(tmp_path / "p0.png")
    with pytest.raises(plan_mod.SourceRefused, match="p0"):
        plan_mod.check_inputs(made)

    raw = json.loads(inputs.read_text(encoding="utf-8"))
    crop = {"x": 0, "y": 0, "width": 1, "height": 1}
    frame = {"width": 832, "height": 480, "crop": crop}
    raw["pictures"][0]["paths"][0]["document"]["frame"] = frame
    inputs.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(plan_mod.SourceRefused, match="frame"):
        plan_mod.make_plan(inputs)


def test_models_are_checked_against_the_pins_without_downloading(
    plan: dict, tmp_path: Path
) -> None:
    pins = {pin["filename"]: pin["sha256"] for pin in plan["models"]}
    folders = {role: [tmp_path] for role in run_mod.ROLES.values()}
    for name in pins:
        (tmp_path / name).write_bytes(b"x")
    assert len(run_mod.check_models(plan, folders, hasher=lambda p: pins[p.name])) == 5
    first = plan["models"][0]["filename"]
    (tmp_path / first).unlink()
    with pytest.raises(plan_mod.SourceRefused) as refused:
        run_mod.check_models(plan, folders, hasher=lambda p: "0" * 64)
    assert len(refused.value.problems) == 5


def test_run_needs_the_run_flag_and_the_digest(plan: dict, tmp_path: Path, capsys) -> None:
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    base = ["run", "--root", str(tmp_path), "--report", str(tmp_path / "report")]
    assert cli.main([*base, "--plan-digest", plan_mod.plan_digest(plan)]) == cli.EXIT_REFUSED
    assert cli.main([*base, "--run", "--plan-digest", "wrong"]) == cli.EXIT_REFUSED
    assert plan_mod.plan_digest(plan) in capsys.readouterr().out


class _Comfy:
    """Answers each prompt at once with as many saved frames as its graph asks for."""

    def __init__(self) -> None:
        self.graphs: list[dict] = []
        self.freed = 0

    def get_object_info(self) -> dict:
        return {}

    def upload_image(self, path: Path, **_: object) -> None:
        assert path.is_file()

    def queue_prompt(self, payload: dict) -> dict:
        self.graphs.append(payload["prompt"])
        return {"prompt_id": str(len(self.graphs) - 1)}

    def get_history(self, prompt_id: str) -> dict:
        graph = self.graphs[int(prompt_id)]
        length = next(n["inputs"]["length"] for n in graph.values() if "length" in n["inputs"])
        save = next(k for k, n in graph.items() if n["class_type"] == "SaveImage")
        images = [{"filename": f"f_{i}.png", "type": "output"} for i in range(length)]
        return {prompt_id: {"status": {"completed": True}, "outputs": {save: {"images": images}}}}

    def download_view(self, filename: str, target: Path, **_: object) -> None:
        target.write_bytes(filename.encode())

    def free_memory(self) -> None:
        self.freed += 1


class _Sampler:
    vram_used_mib = 9000

    def __enter__(self):
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def as_dict(self) -> dict:
        return {"vram_used_mib": 9000, "ram_available_min_gb": 6.0, "samples": 5}


def _encode(*, frame_paths, output_dir, stem, **_: object) -> SimpleNamespace:
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"{stem}.mp4"
    target.write_text(str(len(frame_paths)), encoding="utf-8")
    return SimpleNamespace(video_path=str(target))


def _run(plan: dict, layout: run_mod.Layout, comfy: _Comfy, monkeypatch) -> tuple[dict, list]:
    monkeypatch.setattr(run_mod, "graph_problems", lambda graph, info: [])
    events: list[str] = []
    runtime = SimpleNamespace(
        pid=None,
        start=lambda: events.append("start") or "http://fake",
        stop=lambda: events.append("stop"),
    )

    def probe(path: Path) -> dict:
        frames = int(path.read_text(encoding="utf-8"))
        return {"width": 480, "height": 832, "frames": frames}

    run_mod.prepare_inputs(plan, layout)
    results = run_mod.run_pilot(
        plan,
        layout,
        runtime,
        queue_count=lambda: 0,
        client_factory=lambda url: comfy,
        sampler_factory=lambda pid: _Sampler(),
        vram_probe=lambda: 500,
        probe=probe,
        encode=_encode,
        log=lambda line: None,
    )
    return results, events


def test_a_whole_run_then_the_blind_sitting_and_the_report(
    plan: dict, tmp_path: Path, monkeypatch
) -> None:
    layout, comfy = run_mod.Layout(tmp_path / "run"), _Comfy()
    results, events = _run(plan, layout, comfy, monkeypatch)
    assert [r["status"] for r in results["rows"]] == ["completed"] * 40
    assert events.count("start") == 2  # the repeat runs in a new ComfyUI
    assert comfy.freed == 1  # once, between Wan-Move and A14B

    sitting, keys = tmp_path / "sitting", tmp_path / "keys"
    built = sitting_mod.build_sitting(
        plan, layout, results, sitting, keys, encode=lambda s, t: t.write_bytes(s.read_bytes())
    )
    assert (built["items"], built["missing"]) == (37, 0)
    registered = sitting_mod.register_sitting(Path(built["spec"]), tmp_path / "rating")
    assert registered.is_file()

    assert sitting_mod.tallies(sitting, keys) == {}
    key = json.loads((keys / "singles_key.json").read_text(encoding="utf-8"))["key"]
    followed = {"grid": "yes", "single": "partly", "a14b": "no", "strength0": "no"}
    answers = [
        {"item_id": item, "values": {"followed": followed[v["arm"]], "looks_right": "yes"}}
        for item, v in key.items()
    ]
    (sitting / "answers").mkdir()
    (sitting / "answers" / f"{sitting_mod.TASK_ID}.json").write_text(
        json.dumps({"answers": answers}), encoding="utf-8"
    )
    counted = sitting_mod.tallies(sitting, keys)
    found = sitting_mod.verdict(plan, results, counted)
    assert found["grid_follows_the_path"] is True and found["looks_right_near_a14b"] is True
    assert found["no_gpu_fault"] is True and found["peak_vram_ok"] is True
    assert found["same_seed_repeats"] is True
    assert sitting_mod.precheck(plan, results) == []  # human-rating criteria are still pending
    report = sitting_mod.write_report(plan, results, counted, tmp_path / "report")
    assert "grid_follows_the_path: true" in report.read_text(encoding="utf-8")


@pytest.mark.parametrize("existing", [False, True])
def test_failed_acceptance_refuses_registration_and_preserves_evidence(
    plan: dict, tmp_path: Path, monkeypatch, capsys, existing: bool
) -> None:
    layout = run_mod.Layout(tmp_path / "run")
    layout.root.mkdir()
    results = {
        "plan_digest": plan_mod.plan_digest(plan),
        "rows": [
            {
                "clip_id": c["clip_id"],
                "status": "completed",
                "peaks": {"vram_used_mib": 9000},
                "frames_sha256": "a" * 64,
            }
            for c in plan["clips"]
        ],
    }
    results["rows"][0]["peaks"]["vram_used_mib"] = 11931
    results["rows"][-1]["frames_sha256"] = "b" * 64
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    layout.results.write_text(json.dumps(results), encoding="utf-8")
    if existing:
        (layout.root / "sitting" / "answers").mkdir(parents=True)
        for name in ("sitting/rating_set.json", "sitting/answers/answers.json", "keys/key.json"):
            target = layout.root / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(b"existing evidence")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    def forbidden(*_args, **_kwargs):
        pytest.fail("refused runs must not build, clear or register a sitting")

    monkeypatch.setattr(sitting_mod, "build_sitting", forbidden)
    monkeypatch.setattr(sitting_mod, "clear_copy", forbidden)
    monkeypatch.setattr(sitting_mod, "register_sitting", forbidden)
    assert cli.main(["sitting", "--root", str(tmp_path), "--register"]) == cli.EXIT_REFUSED
    output = capsys.readouterr().out
    report = (layout.root / "precheck" / "report.md").read_text(encoding="utf-8")
    for reason in ("11931 MiB must be below 11776 MiB", "frame hashes differ"):
        assert reason in output and reason in report
    assert all(p.read_bytes() == data for p, data in before.items())
    assert (layout.root / "sitting").exists() == existing


@pytest.mark.parametrize(
    "problem",
    [
        "limit",
        "missing_peak",
        "nan_peak",
        "missing_hash",
        "missing_clip",
        "fault",
        "seed",
        "digest",
    ],
)
def test_precheck_refuses_failed_or_unknown_prerequisites(
    plan: dict, tmp_path: Path, problem: str
) -> None:
    plan = json.loads(json.dumps(plan))
    results = {
        "rows": [
            {
                "clip_id": c["clip_id"],
                "status": "completed",
                "peaks": {"vram_used_mib": 9000},
                "frames_sha256": "a" * 64,
            }
            for c in plan["clips"]
        ],
    }
    if problem == "limit":
        results["rows"][0]["peaks"]["vram_used_mib"] = 11776
    elif problem in ("missing_peak", "nan_peak"):
        results["rows"][0]["peaks"]["vram_used_mib"] = (
            None if problem == "missing_peak" else float("nan")
        )
    elif problem == "missing_hash":
        del results["rows"][-1]["frames_sha256"]
    elif problem == "missing_clip":
        results["rows"].pop()
    elif problem == "fault":
        results["rows"][0]["error_class"] = "device_lost"
    elif problem == "seed":
        next(c for c in plan["clips"] if c["arm"] == "a14b")["seed"] += 1
    results["plan_digest"] = "wrong" if problem == "digest" else plan_mod.plan_digest(plan)
    assert sitting_mod.precheck(plan, results)
    with pytest.raises(sitting_mod.SittingRefused):
        sitting_mod.build_sitting(
            plan, run_mod.Layout(tmp_path / "run"), results, tmp_path / "s", tmp_path / "k"
        )
    assert not (tmp_path / "s").exists() and not (tmp_path / "k").exists()
    report = sitting_mod.write_report(plan, results, {}, tmp_path / "report").read_text(
        encoding="utf-8"
    )
    assert "HOLD: sitting must not be registered" in report


def test_a_failed_fit_clip_stops_the_run(plan: dict, tmp_path: Path, monkeypatch) -> None:
    comfy = _Comfy()
    comfy.queue_prompt = lambda payload: {"error": "nope"}
    with pytest.raises(run_mod.RunStopped, match="fit clips"):
        _run(plan, run_mod.Layout(tmp_path / "run"), comfy, monkeypatch)


def test_pilot_1s_plan_digest_is_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pilot 2 shares ``plan.py``; pilot 1's plan must stay the one that was run."""

    monkeypatch.setattr(plan_mod, "file_sha256", lambda _path: "0" * 64)
    made = plan_mod.make_plan(_paths_file(tmp_path))
    for entry in made["pictures"]:
        entry["image"] = Path(entry["image"]).name  # where the files are is not part of the pin
    assert (
        plan_mod.plan_digest(made)
        == "722fc7ff5e672bb928b722bfdce718490b6f3f2b965ebec228a94b7b90ad944b"
    )
