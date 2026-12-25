"""VIDEO-11 camera-control harness, with fakes only: no ComfyUI, no GPU, no model, no job database."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from tools.qualification.camera_control import __main__ as cli
from tools.qualification.camera_control import graphs as graphs_mod
from tools.qualification.camera_control import guide as guide_mod
from tools.qualification.camera_control import plan as plan_mod
from tools.qualification.camera_control import run as run_mod
from tools.qualification.camera_control import sitting as sitting_mod

pytestmark = pytest.mark.tool_nightly


def _inputs(folder: Path) -> Path:
    pictures = []
    for number, ident in enumerate(("one", "two")):
        image = folder / f"{ident}.png"
        Image.new("RGB", (600, 900), (60 + number, 90, 120)).save(image)
        pictures.append({"id": ident, "image": str(image)})
    target = folder / "pictures.json"
    target.write_text(json.dumps({"pictures": pictures}), encoding="utf-8")
    return target


@pytest.fixture(scope="module")
def plan(tmp_path_factory: pytest.TempPathFactory) -> dict:
    inputs = _inputs(tmp_path_factory.mktemp("inputs"))
    return plan_mod.build_plan(plan_mod.read_inputs(inputs), 1100)


def _clip(plan: dict, clip_id: str) -> plan_mod.Clip:
    return next(c for c in plan_mod.clips_of(plan) if c.clip_id == clip_id)


def _nodes(graph: dict, kind: str) -> list[dict]:
    return [n["inputs"] for n in graph.values() if n["class_type"] == kind]


def test_the_screen_is_thirty_seven_clips_with_shared_seeds(plan: dict) -> None:
    clips = plan_mod.clips_of(plan)
    assert len(clips) == 37
    assert [c.arm for c in clips[:3]] == list(plan_mod.ARMS)
    assert len({c.seed for c in clips[:3]}) == 1
    for move in plan_mod.MOVES:
        assert sum(c.move == move and c.speed == 1.0 for c in clips) == 6
    for move in plan_mod.WORDINGS:
        asked = [c for c in clips if c.move == move and c.arm == plan_mod.ARM_WORDS]
        assert [c.wording for c in asked] == [1, 2, 3]
        assert len({plan_mod.prompt_for(plan, c) for c in asked}) == 3
    assert [c.arm for c in plan_mod.canaries(clips)] == list(plan_mod.ARMS)


def test_only_the_words_arm_writes_the_camera_into_the_prompt(plan: dict) -> None:
    for clip in plan_mod.clips_of(plan):
        prompt = plan_mod.prompt_for(plan, clip)
        assert (prompt == plan_mod.DEFAULT_PROMPT) == (clip.arm != plan_mod.ARM_WORDS)


def test_the_uni3c_graph_is_the_plain_graph_plus_the_patch(plan: dict) -> None:
    clip = _clip(plan, "uni3c-one-truck_left")
    plain = graphs_mod.plain_graph(plan, clip)
    graph = graphs_mod.build_graph(plan, clip)
    added = set(graph) - set(plain)
    assert added == {"u_video", "u_frames", "u_patch", "u_apply_high_noise"}
    changed = [k for k in plain if plain[k] != graph[k]]
    assert len(changed) == 1
    assert graph[changed[0]]["inputs"]["add_noise"] == "enable"
    assert graph[changed[0]]["inputs"]["model"] == ["u_apply_high_noise", 0]
    apply = graph["u_apply_high_noise"]["inputs"]
    assert apply["model"] == plain[changed[0]]["inputs"]["model"]
    assert graph["u_video"]["inputs"]["file"].endswith("_truck_left.mp4")


def test_the_fun_graph_swaps_in_the_camera_model_and_nodes(plan: dict) -> None:
    graph = graphs_mod.build_graph(plan, _clip(plan, "fun-one-dolly_in-speed0_5"))
    assert all("fun_camera" in n["unet_name"] for n in _nodes(graph, "UNETLoader"))
    assert all("4steps_lora_v1" in n["lora_name"] for n in _nodes(graph, "LoraLoaderModelOnly"))
    (camera,) = _nodes(graph, "WanCameraEmbedding")
    assert (camera["camera_pose"], camera["speed"]) == ("Zoom In", 0.5)
    (video,) = _nodes(graph, "WanCameraImageToVideo")
    assert video["camera_conditions"] == ["c_camera", 0]
    assert not _nodes(graph, "WanImageToVideo")


def test_model_files_are_checked_by_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_mod, "MODELS", {"a": ("loras", 3), "b": ("loras", 3)})
    (tmp_path / "loras").mkdir()
    (tmp_path / "loras" / "a").write_bytes(b"12")
    assert plan_mod.check_model_files(tmp_path) == [
        "loras/a has 2 bytes, not 3",
        "missing: loras/b",
    ]


def _picture_and_depth() -> tuple[np.ndarray, np.ndarray]:
    colours = np.zeros((64, 48, 3), np.uint8)
    colours[20:44, 14:34] = 200  # a near square on a dark background
    colours[..., 0] += 20
    disparity = np.where(colours[..., 1] > 100, 1.0, 0.0).astype(np.float32)
    return colours, disparity


def test_the_first_camera_shows_the_picture_and_a_dolly_in_enlarges_it() -> None:
    colours, disparity = _picture_and_depth()
    depth = guide_mod.depth_from_disparity(disparity)
    pivot = guide_mod.pivot_of(depth)
    path = guide_mod.camera_path("dolly_in", 5, pivot)
    flat = np.full_like(depth, 2.0)
    assert np.array_equal(guide_mod.render(colours, flat, *path[0]), colours)
    last = guide_mod.render(colours, depth, *path[-1])
    assert (last[..., 1] > 100).sum() > (colours[..., 1] > 100).sum()


@pytest.mark.parametrize(
    ("move", "axis", "sign"),
    [("truck_left", 0, -1), ("truck_right", 0, 1), ("low_angle", 1, 1), ("orbit_left", 0, -1)],
)
def test_the_camera_goes_the_way_the_move_says(move: str, axis: int, sign: int) -> None:
    rotation, centre = guide_mod.camera_path(move, 5, 2.0)[-1]
    assert np.sign(centre[axis]) == sign
    assert np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-9)


def test_an_unknown_move_has_no_path() -> None:
    with pytest.raises(ValueError):
        guide_mod.camera_path("new_place", 3, 1.0)


def test_prepare_writes_prepared_pictures_and_one_guide_per_uni3c_move(
    plan: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the render has its own tests; full-size frames for ten guides take minutes
    monkeypatch.setattr(guide_mod, "write_guide_frames", lambda *_, **__: ["f"] * plan_mod.FRAMES)
    layout = run_mod.Layout(tmp_path / "run")

    def encode(*, frame_paths, output_dir, stem, **_):
        assert len(frame_paths) == plan_mod.FRAMES
        output_dir.mkdir(parents=True, exist_ok=True)
        target = output_dir / f"{stem}.mp4"
        target.write_bytes(b"video")
        return type("Record", (), {"video_path": target})

    run_mod.prepare_inputs(
        plan,
        layout,
        encode=encode,
        log=lambda _: None,
    )
    guides = list(layout.inputs.glob("*.mp4"))
    assert len(guides) == 4 * 2 + 2
    for clip in plan_mod.clips_of(plan):
        assert all(path.is_file() for path in run_mod.inputs_of(plan, layout, clip))


class _Client:
    """A ComfyUI that accepts every graph and saves the right number of frames."""

    def __init__(self, frames: int) -> None:
        self.frames, self.queued, self.freed = frames, [], 0

    def get_object_info(self):
        return {}

    def upload_image(self, *_, **__):
        return {}

    def free_memory(self):
        self.freed += 1

    def queue_prompt(self, body):
        self.queued.append(body["prompt"])
        return {"prompt_id": str(len(self.queued))}


class _Sampler:
    vram_used_mib = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def as_dict(self):
        return {}


def test_the_canary_runs_a_warm_up_and_one_clip_per_arm(
    plan: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = run_mod.Layout(tmp_path / "run")
    for folder in (layout.graphs, layout.inputs):
        folder.mkdir(parents=True)
    client = _Client(plan["frames"])
    monkeypatch.setattr(run_mod, "graph_issues", lambda *_: [])
    monkeypatch.setattr(run_mod, "inputs_of", lambda *_: [])
    monkeypatch.setattr(
        run_mod,
        "_history_entry",
        lambda *_: {"status": {"status_str": "success"}},
    )
    monkeypatch.setattr(
        run_mod, "saved_frames", lambda *_: [{"filename": str(n)} for n in range(plan["frames"])]
    )
    client.download_view = lambda name, target, **_: target.write_bytes(b"f")

    def encode(*, output_dir, stem, **_):
        return type("Record", (), {"video_path": output_dir / f"{stem}.mp4"})

    width, height = plan["pictures"][0]["size"]
    stopped = []
    runtime = type(
        "Runtime",
        (),
        {"pid": 1, "start": lambda self: "url", "stop": lambda self: stopped.append(True)},
    )()
    results = run_mod.run_screen(
        plan,
        layout,
        runtime,
        canary=True,
        client_factory=lambda _: client,
        sampler_factory=lambda _: _Sampler(),
        probe=lambda _: {"width": width, "height": height, "frames": plan["frames"]},
        encode=encode,
        log=lambda _: None,
    )
    assert len(client.queued) == 4 and stopped
    assert [r["clip_id"] for r in results["rows"]] == [
        c.clip_id for c in plan_mod.canaries(plan_mod.clips_of(plan))
    ]
    assert {r["status"] for r in results["rows"]} == {"completed"}
    left = plan_mod.clips_of(plan)[3:]
    assert run_mod.estimate_minutes(results, left) is not None


def _results(plan: dict, folder: Path) -> dict:
    rows = []
    for clip in plan_mod.clips_of(plan):
        path = folder / f"{clip.clip_id}.mp4"
        path.write_bytes(b"video")
        rows.append({"clip_id": clip.clip_id, "status": "completed", "path": str(path)})
    return {"rows": rows}


def test_the_sitting_is_blind_and_scores_each_tool_against_words(
    plan: dict, tmp_path: Path
) -> None:
    layout = run_mod.Layout(tmp_path / "run")
    layout.inputs.mkdir(parents=True)
    for entry in plan["pictures"]:
        Image.new("RGB", (8, 8)).save(layout.inputs / plan_mod.prepared_name(entry))
    sitting_dir, keys_dir = tmp_path / "sitting", tmp_path / "keys"
    built = sitting_mod.build_sitting(
        plan,
        layout,
        _results(plan, tmp_path),
        sitting_dir,
        keys_dir,
        encode=lambda source, target: target.write_bytes(b"video"),
    )
    assert built["items"] == 37 and built["missing"] == 0
    spec = (sitting_dir / "rating_set.json").read_text(encoding="utf-8")
    assert "uni3c" not in json.dumps(json.loads(spec)["items"])
    assert sitting_mod.score(sitting_dir, keys_dir)["tools"]["fun"]["passes"] is None

    key = json.loads((keys_dir / "key.json").read_text(encoding="utf-8"))["key"]
    answers = []
    for item, entry in key.items():
        yes = "no" if entry["arm"] == "words" else "yes"
        answers.append({"item_id": item, "values": {"asked": yes, "person": "yes", "overall": "4"}})
    (sitting_dir / "answers").mkdir()
    (sitting_dir / "answers" / f"{sitting_mod.TASK_ID}.json").write_text(
        json.dumps({"answers": answers}), encoding="utf-8"
    )
    found = sitting_mod.score(sitting_dir, keys_dir)
    assert found["cells"]["fun:dolly_in"]["answered"] == 2
    assert found["tools"]["fun"]["passes"] and found["tools"]["uni3c"]["passes"]
    # The three wordings of one move are read each on its own, and together as before.
    assert found["cells"]["words:low_angle"]["answered"] == 3
    split = {name: cell for name, cell in found["wordings"].items() if ":low_angle:" in name}
    assert sorted(split) == [f"words:low_angle:{n}" for n in (1, 2, 3)]
    assert [split[name]["answered"] for name in sorted(split)] == [1, 1, 1]
    assert split["words:low_angle:2"]["text"] == plan_mod.WORDINGS["low_angle"][1]
    assert len(found["wordings"]) == 9
    with pytest.raises(sitting_mod.SittingRefused):
        sitting_mod.build_sitting(plan, layout, {"rows": []}, sitting_dir, keys_dir)


def test_run_needs_the_flag_and_the_digest(tmp_path: Path) -> None:
    root = tmp_path / "root"
    arguments = ["--inputs", str(_inputs(tmp_path)), "--root", str(root)]
    assert cli.main(["plan", *arguments]) == 0
    assert cli.main(["plan", *arguments]) == 1  # a plan is frozen
    assert cli.main(["run", "--root", str(root)]) == 1
    assert cli.main(["run", "--root", str(root), "--run", "--plan-digest", "x"]) == 1
    assert cli.main(["run"]) == 1
