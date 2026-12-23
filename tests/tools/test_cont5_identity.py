"""CONT-5: our hold-frames node, the plan, the graphs, paste-back, join check, runner, sitting and pass marks.

No GPU, no ComfyUI, no network: the node is loaded from its file and driven with a fake model through the sampler maths of
ComfyUI 0.38.0 (copied here, because CI has neither ComfyUI nor torch); every client, runtime and probe is a fake.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

from tools.qualification.cont5_identity import __main__ as cli
from tools.qualification.cont5_identity import graphs as graphs_mod
from tools.qualification.cont5_identity import join as join_mod
from tools.qualification.cont5_identity import plan as plan_mod
from tools.qualification.cont5_identity import redraw as redraw_mod
from tools.qualification.cont5_identity import run as run_mod
from tools.qualification.cont5_identity import sittings as sittings_mod

pytestmark = pytest.mark.tool_nightly

CASES = ("kaladin_full", "jasnah_portrait", "adolin_half", "staff_bearer")


@pytest.fixture(scope="module")
def plan() -> dict[str, Any]:
    return plan_mod.load_plan()


@pytest.fixture(scope="module")
def node_module():
    spec = importlib.util.spec_from_file_location("cont5_hold_node_under_test", plan_mod.NODE_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------ the node


class _Inner:
    """The model's latent scale, affine like Wan's: ``in = (z - mean) * scale``."""

    mean, scale = 0.3, 1.7

    def process_latent_in(self, latent):
        return (latent - self.mean) * self.scale

    def process_latent_out(self, latent):
        return latent / self.scale + self.mean


class _Patcher:
    def __init__(self, functions=()):
        self.functions = list(functions)

    def clone(self):
        return _Patcher(self.functions)

    def set_model_sampler_post_cfg_function(self, function):
        self.functions.append(function)


def _predict(x, sigma, weight):
    """A fake model: a prediction that depends on the running latent and the noise level, element by element."""

    return 0.4 * x + weight * (1.0 - sigma) + 0.1


def _res_multistep(model, x, sigmas, seen):
    """ComfyUI 0.38.0 ``res_multistep`` with ``eta=0`` (``comfy/k_diffusion/sampling.py``)."""

    old_sigma_down, old_denoised = None, None
    for i in range(len(sigmas) - 1):
        seen.append((float(sigmas[i]), x.copy()))
        denoised = model(x, sigmas[i])
        down = sigmas[i + 1]
        if down == 0 or old_denoised is None:
            x = x + (x - denoised) / sigmas[i] * (down - sigmas[i])
        else:
            t, t_old = -math.log(sigmas[i]), -math.log(old_sigma_down)
            t_next, t_prev = -math.log(down), -math.log(sigmas[i - 1])
            h = t_next - t
            c2 = (t_prev - t_old) / h
            phi1 = math.expm1(-h) / -h
            phi2 = (phi1 - 1.0) / -h
            x = math.exp(-h) * x + h * ((phi1 - phi2 / c2) * denoised + (phi2 / c2) * old_denoised)
        old_sigma_down, old_denoised = down, denoised
    return x


SIGMAS = [1.0, 0.94, 0.86, 0.75, 0.6, 0.38, 0.0]
SPLIT = 3


def _two_halves(node_module, held, patched: bool):
    """Both ``SamplerCustom`` calls of the Bernini graph, with the flow noise scaling between them."""

    inner = _Inner()
    noise = np.random.default_rng(7).standard_normal((1, 4, 6, 3, 2))
    seen: list[tuple[float, np.ndarray]] = []
    models = []
    for weight in (0.5, -0.8):  # the high-noise and the low-noise model
        patcher = _Patcher()
        if patched:
            (patcher,) = node_module.StableNewHoldStartFrames().apply(patcher, {"samples": held})

        def model(x, sigma, weight=weight, functions=tuple(patcher.functions)):
            denoised = _predict(x, sigma, weight)
            for function in functions:
                denoised = function({"denoised": denoised, "model": inner})
            return denoised

        models.append(model)
    high, low = SIGMAS[: SPLIT + 1], SIGMAS[SPLIT:]
    # first half: noise added at sigma 1 over the empty latent, then ComfyUI's inverse scaling and latent-out
    x = _res_multistep(models[0], noise * high[0], high, seen)
    between = inner.process_latent_out(x / (1.0 - high[-1]))
    # second half: add_noise is off, so the noise is zero
    x = (1.0 - low[0]) * inner.process_latent_in(between)
    x = _res_multistep(models[1], x, low, seen)
    return inner.process_latent_out(x), seen, noise, inner


def test_held_frames_end_clean_and_carry_the_right_noise_at_every_step(node_module):
    held = np.random.default_rng(3).standard_normal((1, 4, 2, 3, 2))
    out, seen, noise, inner = _two_halves(node_module, held, patched=True)
    np.testing.assert_allclose(out[:, :, :2], held, atol=1e-9)
    clean = inner.process_latent_in(held)
    assert [round(s, 2) for s, _x in seen] == SIGMAS[:-1]
    for sigma, x in seen:  # includes sigma 0.75, the first step of the second half
        expected = (1.0 - sigma) * clean + sigma * noise[:, :, :2]
        np.testing.assert_allclose(x[:, :, :2], expected, atol=1e-9)


def test_the_patch_leaves_the_other_frames_alone(node_module):
    held = np.random.default_rng(3).standard_normal((1, 4, 2, 3, 2))
    patched, *_ = _two_halves(node_module, held, patched=True)
    plain, *_ = _two_halves(node_module, held, patched=False)
    np.testing.assert_allclose(patched[:, :, 2:], plain[:, :, 2:], atol=1e-12)
    assert np.abs(patched[:, :, :2] - plain[:, :, :2]).max() > 0.1


def test_the_node_patches_a_clone_and_never_the_given_model(node_module):
    model = _Patcher()
    (patched,) = node_module.StableNewHoldStartFrames().apply(
        model, {"samples": np.zeros((1, 4, 1, 3, 2))}
    )
    assert model.functions == [] and len(patched.functions) == 1


def test_the_hook_does_not_change_the_prediction_it_was_given(node_module):
    denoised = np.ones((1, 4, 5, 3, 2))
    out = node_module.hold(denoised, np.zeros((1, 4, 2, 3, 2)))
    assert denoised.min() == 1.0 and out[:, :, :2].max() == 0.0 and out[:, :, 2:].min() == 1.0


@pytest.mark.parametrize(
    ("held_shape", "message"),
    [
        ((1, 4, 3, 2), "5 dimensions"),
        ((1, 4, 0, 3, 2), "no frames"),
        ((1, 8, 2, 3, 2), "8 channels and the clip has 4"),
        ((1, 4, 2, 6, 2), "held latent is 6x2 and the clip is 3x2"),
        ((1, 4, 6, 3, 2), "leave nothing to generate"),
        ((3, 4, 2, 3, 2), "batch of 3"),
    ],
)
def test_wrong_shapes_are_refused_with_a_clear_message(node_module, held_shape, message):
    with pytest.raises(node_module.HeldFramesRefused, match=message):
        node_module.hold(np.zeros((1, 4, 6, 3, 2)), np.zeros(held_shape))


def test_a_held_input_that_is_not_a_latent_is_refused(node_module):
    with pytest.raises(node_module.HeldFramesRefused, match="not a latent"):
        node_module.StableNewHoldStartFrames().apply(_Patcher(), np.zeros((1, 4, 1, 3, 2)))


def test_the_node_works_on_torch_tensors(node_module):
    torch = pytest.importorskip("torch")
    denoised = torch.ones((1, 4, 5, 3, 2), dtype=torch.float32)
    held = torch.zeros((1, 4, 2, 3, 2), dtype=torch.float16)
    out = node_module.hold(denoised, held)
    assert out.dtype == torch.float32 and float(out[:, :, :2].max()) == 0.0
    assert float(denoised.min()) == 1.0


def test_the_node_folder_holds_only_listed_owned_nodes_and_the_cont5_node():
    from src.video.owned_comfy_nodes import load_owned_nodes

    folder = plan_mod.NODE_FILE.parent
    held = sorted(p.name for p in folder.iterdir() if p.name != "__pycache__")
    assert held == sorted(load_owned_nodes())
    assert plan_mod.NODE_FILE.name in held


# ------------------------------------------------------------------ the plan


def test_plan_has_twelve_clips_in_the_stated_order(plan):
    clips = plan_mod.clips_of(plan)
    assert [c.clip_id for c in clips] == plan["order"] and len(clips) == 12
    assert [c.arm for c in clips] == [a for a in plan_mod.ARMS for _ in CASES]
    assert {c.case: c.seed for c in clips} == {
        "kaladin_full": 3303,
        "jasnah_portrait": 3305,
        "adolin_half": 3306,
        "staff_bearer": 3308,
    }
    assert {c.case: plan_mod.case_of(plan, c.case)["handoff"]["index"] for c in clips} == {
        "kaladin_full": 77,
        "jasnah_portrait": 74,
        "adolin_half": 73,
        "staff_bearer": 73,
    }
    assert not any(name in json.dumps(plan) for name in ("subject_a", "subject_b"))
    assert all(case["asks"] and case["prompt"] for case in plan["cases"])


def test_pass_marks_are_written_in_the_plan(plan):
    marks = plan["pass_marks"]
    assert marks["identity_top"] == "95_or_more" and marks["identity_top_min"] == 3
    assert marks["identity_forbidden"] == ["70_to_84", "under_70"] and marks["join_yes_min"] == 3


def test_plan_digest_covers_every_setting_and_the_node(plan, monkeypatch):
    digest = plan_mod.plan_digest(plan)
    changed = copy.deepcopy(plan)
    changed["pass_marks"]["join_yes_min"] = 2
    assert plan_mod.plan_digest(changed) != digest
    monkeypatch.setattr(plan_mod, "node_sha256", lambda: "another node")
    assert plan_mod.plan_digest(plan) != digest


def test_node_hash_ignores_line_endings(tmp_path):
    unix, windows = tmp_path / "a.py", tmp_path / "b.py"
    unix.write_bytes(b"a\nb\n")
    windows.write_bytes(b"a\r\nb\r\n")
    assert plan_mod.node_sha256(unix) == plan_mod.node_sha256(windows)


# ------------------------------------------------------------------ the graphs


def test_the_hold_node_sits_on_both_models_with_the_same_latent(plan):
    clip = plan_mod.clips_of(plan)[0]
    graph = graphs_mod.build_graph(plan, clip)
    holds = {n: v for n, v in graph.items() if v["class_type"] == graphs_mod.HOLD_CLASS}
    assert len(holds) == 2
    assert {tuple(v["inputs"]["held"]) for v in holds.values()} == {("60", 0)}
    samplers = [v for v in graph.values() if v["class_type"] == "SamplerCustom"]
    assert len(samplers) == 2
    assert {v["inputs"]["model"][0] for v in samplers} == set(holds)
    assert len({tuple(v["inputs"]["model"]) for v in holds.values()}) == 2
    loaded = [v["inputs"]["image"] for v in graph.values() if v["class_type"] == "LoadImage"]
    leads = plan["arms"]["bernini_hold"]["held_lead"]
    assert [name for name in loaded if "_lead" in name] == [
        graphs_mod.name_of(clip.case, f"lead{i:02d}") for i in leads
    ]
    assert leads[-1] == 15 and len(leads) == 5


def test_setting_b_is_setting_a_plus_the_held_pictures_as_one_source_video(plan):
    for step in run_mod.fallback_steps(plan):
        first = graphs_mod.build_graph(plan, step.clip)
        second = run_mod.graph_for(plan, step)
        video = second["12"]["inputs"].pop("source_video")
        assert second == first and "source_video" not in first["12"]["inputs"]
        # the same batch of 5 pictures, in order, that the hold node's latent is encoded from
        assert video == first["60"]["inputs"]["pixels"]
        batched, node = [], video[0]
        while first[node]["class_type"] == "ImageBatch":
            batched.insert(0, first[first[node]["inputs"]["image2"][0]]["inputs"]["image"])
            node = first[node]["inputs"]["image1"][0]
        batched.insert(0, first[node]["inputs"]["image"])
        assert batched == [
            graphs_mod.name_of(step.case, f"lead{i:02d}")
            for i in plan["arms"]["bernini_hold"]["held_lead"]
        ]
    assert [(s.case, s.setting) for s in run_mod.fallback_steps(plan)] == [
        ("adolin_half", "B"),
        ("staff_bearer", "B"),
    ]
    with pytest.raises(ValueError, match="settings A and B"):
        graphs_mod.build_graph(plan, plan_mod.clips_of(plan)[0], "C")


def test_every_step_has_one_save_node_and_only_our_uploads(plan):
    for step in [*run_mod.steps_of(plan), *run_mod.fallback_steps(plan)]:
        graph = run_mod.graph_for(plan, step)
        save = graphs_mod.SAVE_CLASS[step.graph_kind]
        assert sum(v["class_type"] == save for v in graph.values()) == 1, step.step_id
        wanted = set(run_mod.input_names(plan, step).values())
        loaded = {
            value
            for node in graph.values()
            if node["class_type"] in ("LoadImage", "LoadVideo")
            for key, value in node["inputs"].items()
            if key in ("image", "file")
        }
        assert loaded == wanted, step.step_id


def test_steps_run_hold_first_then_edits_then_the_ck_arms(plan):
    steps = run_mod.steps_of(plan)
    assert [s.arm for s in steps[:4]] == ["bernini_hold"] * 4
    assert [s.kind for s in steps[4:8]] == ["edit"] * 4
    assert [s.profile for s in steps] == ["baseline"] * 8 + ["ck"] * 8


@pytest.mark.parametrize("kind", ["bernini_hold", "motion", "redraw", "edit"])
def test_only_the_save_nodes_output_is_collected(plan, kind):
    step = next(s for s in run_mod.steps_of(plan) if s.graph_kind == kind)
    graph = run_mod.graph_for(plan, step)
    save = next(n for n, v in graph.items() if v["class_type"] == graphs_mod.SAVE_CLASS[kind])
    loader = next(n for n, v in graph.items() if v["class_type"].startswith("Load"))
    suffix = ".mp4" if graphs_mod.SAVE_CLASS[kind] == "SaveVideo" else ".png"
    other = next(n for n in graph if n not in (save, loader))
    entry = {
        "outputs": {
            loader: {"images": [{"filename": f"input{suffix}", "type": "input"}]},
            other: {"images": [{"filename": f"preview{suffix}", "type": "output"}]},
            save: {
                "images": [
                    {"filename": f"echo{suffix}", "type": "input"},
                    {"filename": f"made{suffix}", "type": "output"},
                ]
            },
        }
    }
    assert [i["filename"] for i in run_mod.saved_outputs(entry, graph, kind)] == [f"made{suffix}"]


# ------------------------------------------------------------------ the private runtime


def _fake_managed(monkeypatch, tmp_path):
    from src.video import managed_comfy_runtime as managed

    live = tmp_path / "live"
    live.mkdir()
    yaml = live / "extra.yaml"
    yaml.write_text("stablenew:\n  base_path: D:/models\n", encoding="utf-8")
    contract = SimpleNamespace(
        runtime_folders=("input", "output"), extra_model_paths_file="extra.yaml"
    )
    monkeypatch.setattr(managed, "load_managed_comfy_contract", lambda: contract)

    def detect(_contract, *, port, runtime_dir=None):
        return SimpleNamespace(
            runtime_dir=runtime_dir or live, command=["python", "main.py"], workdir=str(tmp_path)
        )

    monkeypatch.setattr(managed, "detect_managed_comfy", detect)
    return live, yaml


def test_the_live_paths_file_is_read_and_never_written(tmp_path, monkeypatch):
    live, yaml = _fake_managed(monkeypatch, tmp_path)
    before = yaml.read_bytes(), yaml.stat().st_mtime_ns
    layout = run_mod.Layout(tmp_path / "run")
    run_mod.Runtime(layout, tmp_path / "models", port=1).prepare()
    assert (yaml.read_bytes(), yaml.stat().st_mtime_ns) == before
    assert [p.name for p in live.iterdir()] == ["extra.yaml"]
    private = (layout.comfy_runtime / "extra.yaml").read_text(encoding="utf-8")
    assert private.startswith("stablenew:\n  base_path: D:/models\n")
    assert f"custom_nodes: {run_mod.NODE_FOLDER}" in private
    assert str(layout.comfy_runtime).replace("\\", "/") in private
    assert [p.name for p in layout.node_dir.iterdir()] == [plan_mod.NODE_FILE.name]


def test_a_run_folder_that_is_the_live_folder_is_refused(tmp_path, monkeypatch):
    live, yaml = _fake_managed(monkeypatch, tmp_path)

    class Live(run_mod.Layout):
        @property
        def comfy_runtime(self):
            return live

    before = yaml.read_bytes()
    with pytest.raises(run_mod.Refused, match="never written"):
        run_mod.Runtime(Live(tmp_path / "run"), tmp_path / "models", port=1).prepare()
    assert yaml.read_bytes() == before


def test_a_stray_file_beside_our_node_is_refused(tmp_path):
    layout = run_mod.Layout(tmp_path)
    run_mod.install_node(layout)
    (layout.node_dir / "third_party.py").write_text("", encoding="utf-8")
    with pytest.raises(run_mod.Refused, match="not ours"):
        run_mod.install_node(layout)


# ------------------------------------------------------------------ paste-back


def _scene(seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    small = rng.integers(40, 200, size=(30, 24, 3), dtype=np.uint8)
    return np.asarray(Image.fromarray(small).resize((192, 240), Image.BICUBIC))


PASTE = {
    "feather_inner": 0.8,
    "feather_outer": 1.1,
    "ring_inner": 1.1,
    "ring_outer": 1.5,
    "max_shift": 8,
    "max_ring_difference": 12.0,
    "max_colour_offset": 30.0,
    "inner_scale": 0.7,
}
HEAD = [96, 90, 26, 34]


def test_paste_changes_only_the_head_area_and_undoes_a_small_move(plan):
    base = _scene()
    edited = base.copy()
    edited[75:105, 84:108] = 250  # the "corrected face"
    moved = np.roll(edited, shift=(3, -2), axis=(0, 1))
    out, record = redraw_mod.paste_head(Image.fromarray(base), Image.fromarray(moved), HEAD, PASTE)
    result = np.asarray(out).astype(int)
    assert record["aligned"] == "full" and record["shift"] == [-2, 3]
    outside = redraw_mod.radius_map(240, 192, HEAD) >= PASTE["feather_outer"]
    assert np.array_equal(result[outside], base.astype(int)[outside])
    assert np.abs(result[90, 96] - 250).max() <= 3
    assert set(plan["arms"]["redraw"]["paste"]) == set(PASTE)


def test_paste_is_skipped_when_the_surroundings_do_not_match():
    base = _scene()
    out, record = redraw_mod.paste_head(
        Image.fromarray(base), Image.fromarray(_scene(seed=9)), HEAD, PASTE
    )
    assert record["aligned"] == "not_applied" and len(record["ring_difference"]) == 2
    assert np.array_equal(np.asarray(out), base)


# ------------------------------------------------------------------ the join check


def _frames(step: float, jump: float = 0.0, hold_off: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    handoff = np.full((4, 4, 3), 60, dtype=np.uint8)
    values = [60.0] * 4 + [60.0 + hold_off]
    values += [values[-1] + jump + step * i for i in range(1, 12)]
    return handoff, np.stack([np.full((4, 4, 3), round(v), dtype=np.uint8) for v in values])


def test_join_measure_and_rule(plan):
    limits = plan["join_check"]

    def measured(**kwargs):
        handoff, frames = _frames(**kwargs)
        return join_mod.measure(handoff, frames, 5, limits)

    smooth = measured(step=2.0)
    assert smooth["hold"] == 0.0 and smooth["step_limit"] == 5.0 and smooth["step_ok"]
    jumped = measured(step=2.0, jump=20.0)
    assert jumped["hold_ok"] and not jumped["step_ok"]
    lost = measured(step=2.0, hold_off=20.0)
    assert not lost["hold_ok"]
    assert join_mod.suggest([smooth, smooth], 2) == "keep"
    assert join_mod.suggest([smooth, jumped], 2) == "look"
    assert join_mod.suggest([jumped, jumped], 2) == "switch"
    assert join_mod.suggest([smooth, lost], 2) == "switch"
    assert join_mod.suggest([smooth], 2) == "look"


@pytest.mark.parametrize("place,caught", [(1, True), (2, True), (4, True), (5, False)])
def test_the_join_step_looks_at_the_first_four_steps_after_the_held_frames(plan, place, caught):
    handoff = np.full((4, 4, 3), 60, dtype=np.uint8)
    values = [60] * 5 + [60 + 2 * i + (20 if i >= place else 0) for i in range(1, 12)]
    frames = np.stack([np.full((4, 4, 3), v, dtype=np.uint8) for v in values])
    measured = join_mod.measure(handoff, frames, 5, plan["join_check"])
    assert measured["step_ok"] is not caught
    if caught:
        assert (measured["step"], measured["step_at"]) == (22.0, place)


# ------------------------------------------------------------------ the runner


class _Client:
    def __init__(self, world):
        self.world = world

    def get_object_info(self):
        return {}

    def upload_image(self, path, **_kwargs):
        assert Path(path).is_file()

    def queue_prompt(self, payload):
        self.world.graphs[str(len(self.world.graphs))] = payload["prompt"]
        return {"prompt_id": str(len(self.world.graphs) - 1)}

    def get_history(self, prompt_id):
        graph = self.world.graphs[prompt_id]
        saves = {"SaveVideo", "SaveImage"}
        node, value = next((n, v) for n, v in graph.items() if v["class_type"] in saves)
        if value["class_type"] == "SaveVideo":
            names = [f"made_{prompt_id}.mp4"]
        else:
            count = 1 if "cont5/edit_" in value["inputs"]["filename_prefix"] else 81
            names = [f"made_{prompt_id}_{i:03d}.png" for i in range(count)]
        items = [{"filename": n, "type": "output"} for n in names]
        return {prompt_id: {"outputs": {node: {"images": items}}, "status": {}}}

    def download_view(self, filename, target, **_kwargs):
        target.parent.mkdir(parents=True, exist_ok=True)
        if filename.endswith(".png"):
            target.write_bytes(_png((90, 90, 90)))
        else:
            target.write_bytes(filename.encode())

    def free_memory(self):
        pass


@functools.cache
def _png(colour: tuple[int, int, int]) -> bytes:  # every file is still its own copy on disk
    buffer = io.BytesIO()
    Image.new("RGB", (480, 832), colour).save(buffer, format="PNG")
    return buffer.getvalue()


_SHIFTS: dict[tuple, tuple] = {}


def _search_each_picture_once(monkeypatch) -> None:
    """The fake frames are a few flat pictures, so the shift search of the head paste sees the same input again and
    again. The real search answers each distinct input once."""

    search = redraw_mod.best_shift

    def remembered(base, edited, ring, **limits):
        arrays = tuple(
            (a.shape, a.dtype.str, hashlib.sha256(a.tobytes()).digest())
            for a in (base, edited, ring)
        )
        key = (search, arrays, tuple(sorted(limits.items())))
        if key not in _SHIFTS:
            _SHIFTS[key] = search(base, edited, ring, **limits)
        difference, shift, offset = _SHIFTS[key]
        return difference, shift, offset.copy()

    monkeypatch.setattr(redraw_mod, "best_shift", remembered)


class _Runtime:
    def __init__(self):
        self.profile, self.pid, self.events = None, None, []

    def start(self, profile):
        self.profile = profile
        self.events.append(f"start {profile}")
        return "http://fake"

    def stop(self):
        if self.profile:
            self.events.append("stop")
        self.profile = None


class _Sampler:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def as_dict(self):
        return {}


class _World:
    def __init__(self, plan, tmp_path, monkeypatch):
        self.plan, self.graphs, self.counts = plan, {}, []
        self.layout = run_mod.Layout(tmp_path / "run")
        self.runtime = _Runtime()
        self.layout.inputs.mkdir(parents=True)
        for step in run_mod.steps_of(plan):
            for name in run_mod.input_names(plan, step).values():
                if step.arm != "redraw" or step.kind == "edit":
                    self._input(name)
            self._input(graphs_mod.name_of(step.case, "handoff"))
        monkeypatch.setattr(graphs_mod, "graph_problems", lambda graph, info: [])
        _search_each_picture_once(monkeypatch)

    def _input(self, name):
        path = self.layout.inputs / name
        if name.endswith(".png"):
            path.write_bytes(_png((len(name), 0, 0)))
        else:
            path.write_bytes(name.encode())

    def probe(self, path):
        frames = 121 if path.stem.endswith("__motion") else 81
        return {"width": 480, "height": 832, "frames": frames, "fps": 16}

    def run(self, *, queue=lambda: 0, suggested="keep"):
        def join_check(*_args, **_kwargs):
            decision = "switch" if suggested == "switch" else None
            return {"arm": "bernini_hold", "decision": decision, "stills": ["a.png"]}

        def encode(_folder, _fps, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(target.name.encode())
            return target

        return run_mod.run_study(
            self.plan,
            self.layout,
            self.runtime,
            parents={},
            queue_count=queue,
            client_factory=lambda _url: _Client(self),
            sampler_factory=lambda _pid: _Sampler(),
            probe=self.probe,
            encode=encode,
            join_check=join_check,
            log=lambda _line: None,
            sleep=lambda _seconds: None,
            vram_probe=lambda: 100,
        )

    def done(self, results):
        return [r["step_id"] for r in results["rows"] if r["status"] == "completed"]


def test_the_run_stops_after_two_hold_clips_for_the_look_then_resumes(plan, tmp_path, monkeypatch):
    world = _World(plan, tmp_path, monkeypatch)
    with pytest.raises(run_mod.JoinLook):
        world.run()
    assert len(world.graphs) == 2 and world.runtime.profile is None
    with pytest.raises(run_mod.JoinLook):
        world.run()
    assert len(world.graphs) == 2
    digest = plan_mod.plan_digest(plan)
    run_mod.record_join(world.layout, digest, "keep", "no visible jump")
    with pytest.raises(run_mod.Refused, match="already decided"):
        run_mod.record_join(world.layout, digest, "switch", "second thoughts")
    results = world.run()
    assert world.done(results) == [s.step_id for s in run_mod.steps_of(plan)]
    assert len(world.graphs) == 16
    assert world.runtime.events[-4:] == ["start baseline", "stop", "start ck", "stop"]
    assert run_mod.summary(plan, world.layout)["missing"] == []
    world.run()
    assert len(world.graphs) == 16  # nothing is made twice


def _hold_graphs(world):
    """``(case, has a source video)`` of every hold-arm prompt that was queued, in order."""

    found = []
    for graph in world.graphs.values():
        if any(v["class_type"] == graphs_mod.HOLD_CLASS for v in graph.values()):
            case = graph["9"]["inputs"]["image"].removeprefix("cont5_").removesuffix("_picture.png")
            found.append((case, "source_video" in graph["12"]["inputs"]))
    return found


@pytest.mark.parametrize("how", ["keep", "measured", "looked"])
def test_the_hold_arm_runs_two_more_clips_as_a_or_as_b_and_never_a_fifth(
    plan, tmp_path, monkeypatch, how
):
    world = _World(plan, tmp_path, monkeypatch)
    suggested = "switch" if how == "measured" else "keep"
    if how != "measured":
        with pytest.raises(run_mod.JoinLook):
            world.run()
        decision = "keep" if how == "keep" else "switch"
        run_mod.record_join(world.layout, plan_mod.plan_digest(plan), decision, "looked")
    results = world.run(suggested=suggested)
    world.run(suggested=suggested)
    fallback = how != "keep"
    assert _hold_graphs(world) == [
        ("kaladin_full", False),
        ("jasnah_portrait", False),
        ("adolin_half", fallback),
        ("staff_bearer", fallback),
    ]
    assert len(world.graphs) == 16 and len(world.done(results)) == 16
    later = "B" if fallback else "A"
    summary = run_mod.summary(plan, world.layout)
    assert summary["missing"] == [] and summary["settings"] == {
        "kaladin_full__bernini_hold": "A",
        "jasnah_portrait__bernini_hold": "A",
        "adolin_half__bernini_hold": later,
        "staff_bearer__bernini_hold": later,
    }


def test_the_harness_stops_its_comfyui_while_the_app_has_jobs(plan, tmp_path, monkeypatch):
    world = _World(plan, tmp_path, monkeypatch)
    counts = iter([0, 3, 3, 0])

    with pytest.raises(run_mod.JoinLook):
        world.run(queue=lambda: next(counts, 0))
    assert world.runtime.events == ["start baseline", "stop", "start baseline", "stop"]


def test_a_job_that_fails_twice_stops_the_run(plan, tmp_path, monkeypatch):
    world = _World(plan, tmp_path, monkeypatch)
    monkeypatch.setattr(_Client, "queue_prompt", lambda self, payload: {"error": "no"})
    with pytest.raises(run_mod.RunStopped, match="failed 2 times"):
        world.run()
    assert world.runtime.profile is None


def test_a_run_folder_of_another_plan_is_refused(plan, tmp_path):
    layout = run_mod.Layout(tmp_path)
    run_mod.save_results(layout, {"plan_digest": "old", "rows": [], "join_check": None})
    with pytest.raises(run_mod.Refused, match="different plan digest"):
        run_mod.load_results(layout, plan_mod.plan_digest(plan))


def test_run_refuses_a_wrong_plan_digest(tmp_path, capsys):
    assert cli.main(["run", "--root", str(tmp_path), "--plan-digest", "nope"]) == 1
    assert "--plan-digest must be" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


# ------------------------------------------------------------------ the sitting and the pass marks


def _results(plan, clip_ids):
    return {
        "plan_digest": plan_mod.plan_digest(plan),
        "join_check": None,
        "rows": [{"step_id": c, "status": "completed"} for c in clip_ids],
    }


def _built(plan, tmp_path, clip_ids):
    layout = run_mod.Layout(tmp_path / "run")
    layout.inputs.mkdir(parents=True)
    for case in CASES:
        (layout.inputs / graphs_mod.name_of(case, "picture")).write_bytes(case.encode())
    calls = []

    def encode(parent, index, tail, clip, drop_first, target, fps):
        calls.append((parent.name, index, tail, clip.stem, drop_first, fps))
        target.write_bytes(f"clip {len(calls)}".encode())

    sitting, keys = tmp_path / "run" / "sitting", tmp_path / "run" / "keys"
    sittings_mod.build(
        plan,
        layout,
        _results(plan, clip_ids),
        {case: Path(f"{case}_parent.mp4") for case in CASES},
        sitting,
        keys,
        encode=encode,
    )
    return sitting, keys, calls


def test_the_sitting_is_blind_random_and_shows_the_join(plan, tmp_path):
    sitting, keys, calls = _built(plan, tmp_path, plan["order"])
    spec = json.loads((sitting / "rating_set.json").read_text(encoding="utf-8"))
    assert len(spec["items"]) == 12
    assert [c["label"] for c in spec["criteria"]] == [
        "How much is this still the person in the picture at the end?",
        "Is the join smooth?",
    ]
    assert [o["label"] for o in spec["criteria"][0]["options"]] == [
        "95% or more",
        "85 to 94%",
        "70 to 84%",
        "under 70%",
    ]
    assert [o["label"] for o in spec["criteria"][1]["options"]] == ["Yes", "Partly", "No"]
    assert sittings_mod.leak_problems(sitting) == []
    order = [call[3] for call in calls]
    assert sorted(order) == sorted(plan["order"]) and order != plan["order"]
    for parent, index, tail, clip_id, drop_first, fps in calls:
        case, arm = clip_id.split("__")
        assert parent == f"{case}_parent.mp4" and (tail, fps) == (32, 48)
        assert index == plan_mod.case_of(plan, case)["handoff"]["index"]
        assert drop_first == {"bernini_hold": 5, "redraw": 1, "motion": 1}[arm]
    key = json.loads((keys / "key.json").read_text(encoding="utf-8"))["key"]
    assert len(key) == 12 and keys not in sitting.parents


def test_the_setting_goes_into_the_key_and_never_into_the_sitting(plan, tmp_path):
    layout = run_mod.Layout(tmp_path / "run")
    layout.inputs.mkdir(parents=True)
    for case in CASES:
        (layout.inputs / graphs_mod.name_of(case, "picture")).write_bytes(case.encode())
    results = _results(plan, plan["order"][:4])
    results["join_check"] = {"decision": "switch"}
    for row, setting in zip(results["rows"], "AABB", strict=True):
        row["setting"] = setting

    def encode(*args):
        args[5].write_bytes(b"clip")

    sitting, keys = tmp_path / "run" / "sitting", tmp_path / "run" / "keys"
    parents = {case: Path(f"{case}_parent.mp4") for case in CASES}
    sittings_mod.build(plan, layout, results, parents, sitting, keys, encode=encode)
    opened = sittings_mod.read_answers(sitting / "none.json", keys / "key.json")
    assert opened["fallback_used"] is True
    key = json.loads((keys / "key.json").read_text(encoding="utf-8"))["key"]
    assert sorted(v["setting"] for v in key.values()) == ["A", "A", "B", "B"]
    spec = json.loads((sitting / "rating_set.json").read_text(encoding="utf-8"))
    spec.pop("root")  # the folder the sitting lives in; its name is not part of what is shown
    text = json.dumps(spec)
    assert "setting" not in text.lower() and "source_video" not in text
    assert sittings_mod.leak_problems(sitting) == []


def test_a_leaking_word_is_found(plan, tmp_path):
    sitting, _keys, _calls = _built(plan, tmp_path, plan["order"][:2])
    (sitting / "clips" / "motion.mp4").write_bytes(b"")
    assert sittings_mod.leak_problems(sitting) == [
        "the file name 'clips/motion.mp4' names a method"
    ]


def test_the_joined_filter_cuts_at_the_handoff_and_skips_held_frames():
    text = sittings_mod.joined_filter(index=77, tail=32, drop_first=5, fps=48)
    assert "trim=start_frame=46:end_frame=78" in text and "trim=start_frame=5," in text
    assert text.count("fps=48") == 2


def _tallies(plan, values_by_arm):
    rated, items = {}, []
    for number, clip in enumerate(plan_mod.clips_of(plan), start=1):
        item = f"s{number:02d}"
        identity, join = values_by_arm[clip.arm][CASES.index(clip.case)]
        items.append(item)
        rated[item] = {"arm": clip.arm, "values": {"identity": identity, "join": join}}
    return {"items": items, "rated": rated}


def test_pass_marks(plan):
    good = [("95_or_more", "yes")] * 3 + [("85_to_94", "no")]
    low = [("95_or_more", "yes")] * 3 + [("70_to_84", "yes")]
    rough = [("95_or_more", "yes")] * 2 + [("95_or_more", "partly")] * 2
    result = sittings_mod.verdict(
        plan, _tallies(plan, {"bernini_hold": good, "redraw": low, "motion": rough})
    )
    assert result["arms"]["bernini_hold"]["result"] == "passes the screen"
    assert result["arms"]["redraw"]["result"] == "does not pass"
    assert result["arms"]["motion"]["result"] == "does not pass"
    assert result["qualified"] is False


@pytest.mark.parametrize(
    "second_b,expected",
    [
        (("85_to_94", "yes"), "worth a follow-up test"),
        (("70_to_84", "yes"), "not shown"),
        (("95_or_more", "partly"), "not shown"),
    ],
)
def test_with_setting_b_the_hold_arm_cannot_pass_and_is_split(plan, second_b, expected):
    good = [("95_or_more", "yes")] * 4
    tallies = _tallies(
        plan,
        dict.fromkeys(plan_mod.ARMS, good) | {"bernini_hold": [*good[:3], second_b]},
    )
    for item, setting in zip(tallies["items"][:4], "AABB", strict=True):
        tallies["rated"][item]["setting"] = setting
    tallies["fallback_used"] = True
    result = sittings_mod.verdict(plan, tallies)
    hold = result["arms"]["bernini_hold"]
    assert hold["result"] == "does not pass"
    assert hold["settings"]["A"]["result"] == "does not pass"
    assert hold["settings"]["A"]["clips_rated"] == hold["settings"]["B"]["clips_rated"] == 2
    assert hold["settings"]["B"]["result"] == expected
    assert result["arms"]["motion"]["result"] == "passes the screen"


def test_a_missing_answer_makes_the_verdict_incomplete(plan):
    good = [("95_or_more", "yes")] * 4
    tallies = _tallies(plan, dict.fromkeys(plan_mod.ARMS, good))
    del tallies["rated"]["s03"]
    result = sittings_mod.verdict(plan, tallies)
    assert result["unanswered"] == ["s03"]
    assert {a["result"] for a in result["arms"].values()} == {"incomplete"}
