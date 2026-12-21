"""VIDEO-06B is hermetic: synthetic pictures, injected host/GPU/runtime/media probes."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from tools.qualification.long_clip import __main__ as cli
from tools.qualification.long_clip import plan as plan_mod
from tools.qualification.long_clip import run as run_mod
from tools.qualification.long_clip import sitting
from tools.qualification.long_clip.telemetry import LongClipSampler


def inputs_file(folder: Path) -> Path:
    for i in range(6):
        Image.new("RGB", (64, 64), (i * 30, 50, 60)).save(folder / f"p{i}.png")
    target = folder / "inputs.json"
    target.write_text(
        json.dumps(
            {
                "seed": 1217,
                "riflex_k": 6,
                "pictures": [
                    {"id": f"p{i}", "image": f"p{i}.png", "prompt": "walk forward"}
                    for i in range(6)
                ],
            }
        ),
        encoding="utf-8",
    )
    return target


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    return plan_mod.make_plan(inputs_file(tmp_path_factory.mktemp("long-clip-inputs")))


def test_matrix_is_frozen_and_compiles_the_owner_k_only_on_the_on_arm(plan):
    assert len(plan["clips"]) == 30
    assert {c["seed"] for c in plan["clips"]} == {1217}
    assert len(plan["models"]) == 6
    assert len(plan["owned_node_sha256"]) == 64
    plan_mod.check_inputs(plan)
    for clip in plan["clips"]:
        graph = plan_mod.build_graph(plan, clip)
        nodes = list(graph.values())
        patches = [n["inputs"] for n in nodes if n["class_type"] == "StableNewRiflexPatch"]
        windows = [n["inputs"] for n in nodes if n["class_type"] == "WanContextWindowsManual"]
        if clip["arm"] == "today":
            assert (clip["workflow_id"], clip["workflow_version"]) == plan_mod.BASELINE
            assert clip["frames"] == 81 and not windows
        else:
            assert clip["frames"] in (161, 241)
            assert len(windows) == 2 and all(w["retain_first_frame"] for w in windows)
        if clip["arm"] == "on":
            assert len(patches) == 2 and {p["k"] for p in patches} == {6}
        else:
            assert not patches
        assert "{{" not in json.dumps(graph)
    assert plan_mod.plan_digest(plan) == plan_mod.plan_digest(json.loads(json.dumps(plan)))


@pytest.mark.parametrize(
    "key,value",
    [
        ("riflex_k", None),
        ("riflex_k", 0),
        ("riflex_k", 23),
        ("riflex_k", 1.5),
        ("riflex_k", True),
        ("seed", "1217"),
    ],
)
def test_explicit_real_input_contract(tmp_path, key, value):
    path = inputs_file(tmp_path)
    raw = json.loads(path.read_text())
    raw[key] = value
    path.write_text(json.dumps(raw))
    with pytest.raises(plan_mod.SourceRefused):
        plan_mod.make_plan(path)


@pytest.mark.parametrize(
    "defect", ["missing", "duplicate", "prompt", "coverage", "graph", "picture"]
)
def test_changed_or_incomplete_inputs_cannot_be_used(tmp_path, defect):
    path = inputs_file(tmp_path)
    raw = json.loads(path.read_text())
    if defect in ("missing", "duplicate", "prompt"):
        raw["pictures"][0][
            {"missing": "image", "duplicate": "image", "prompt": "prompt"}[defect]
        ] = {
            "missing": "absent.png",
            "duplicate": "p1.png",
            "prompt": "",
        }[defect]
        path.write_text(json.dumps(raw))
        with pytest.raises(plan_mod.SourceRefused):
            plan_mod.make_plan(path)
    else:
        made = plan_mod.make_plan(path)
        if defect == "coverage":
            made["clips"].pop()
        elif defect == "graph":
            made["clips"][0]["graph_sha256"] = "0" * 64
        else:
            Image.new("RGB", (64, 64), "white").save(tmp_path / "p0.png")
        with pytest.raises(plan_mod.SourceRefused):
            plan_mod.check_inputs(made)


def memory(percent=50):
    return SimpleNamespace(commit_total_gb=percent, commit_limit_gb=100, physical_available_gb=8)


def sampler_for(reader):
    return LongClipSampler(
        memory=reader, vram=lambda: 9000, ram=lambda: 8, tree=lambda pid: 1, interval=100
    )


@pytest.mark.parametrize("percent", [90, 90.1, 100])
def test_guard_latches_at_90_without_recovery(percent):
    values = iter([memory(percent), memory(50)])
    sampler = sampler_for(lambda: next(values))
    sampler.sample()
    sampler.sample()
    assert sampler.as_dict()["host_commit_peak_percent"] == percent
    with pytest.raises(run_mod.RunStopped, match="90%"):
        sampler.check()


def test_missing_native_telemetry_is_a_stop_and_good_samples_report_ram_and_near_max():
    sampler = sampler_for(lambda: memory(89.9))
    sampler.sample()
    sampler.sample()
    sampler.check()
    assert sampler.as_dict()["host_ram_available_min_gib"] == 8
    assert sampler.as_dict()["seconds_commit_at_least_85"] > 0
    broken = sampler_for(lambda: memory(float("nan")))
    broken.sample()
    with pytest.raises(run_mod.RunStopped, match="telemetry unavailable"):
        broken.check()


class Comfy:
    def __init__(self, fault=""):
        self.graphs = []
        self.fault = fault

    def get_object_info(self):
        return {}

    def upload_image(self, path, **kwargs):
        assert path.is_file()

    def queue_prompt(self, payload):
        self.graphs.append(payload["prompt"])
        if self.fault == "ambiguous":
            raise RuntimeError("dispatch outcome unknown")
        return {"prompt_id": str(len(self.graphs))}

    def get_history(self, prompt_id):
        if self.fault:
            return {
                prompt_id: {
                    "status": {
                        "status_str": "error",
                        "messages": [["execution_error", {"exception_message": self.fault}]],
                    }
                }
            }
        graph = self.graphs[int(prompt_id) - 1]
        length = next(
            n["inputs"]["length"] for n in graph.values() if n["class_type"] == "WanImageToVideo"
        )
        save = next(k for k, n in graph.items() if n["class_type"] == "SaveImage")
        return {
            prompt_id: {
                "status": {"completed": True},
                "outputs": {save: {"images": [{"filename": f"{n}.png"} for n in range(length)]}},
            }
        }

    def download_view(self, filename, target, **kwargs):
        target.write_bytes(filename.encode())


def encode(*, frame_paths, output_dir, stem, **kwargs):
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{stem}.mp4"
    path.write_text(str(len(frame_paths)))
    return SimpleNamespace(video_path=path)


def trial(
    plan,
    tmp_path,
    monkeypatch,
    *,
    comfy=None,
    reader=lambda: memory(50),
    queue=lambda: 0,
    sampler=None,
    **options,
):
    events = []
    runtime = SimpleNamespace(
        pid=None,
        start=lambda: events.append("start") or "fake",
        stop=lambda: events.append("stop"),
        verify_nodes=lambda info: None,
    )
    monkeypatch.setattr(run_mod, "graph_problems", lambda graph, info: [])
    comfy = comfy or Comfy()
    size = plan["pictures"][0]["size"]
    result = run_mod.run_trial(
        plan,
        run_mod.Layout(tmp_path / "run"),
        runtime,
        queue_count=queue,
        sampler_factory=lambda pid: sampler or sampler_for(reader),
        client_factory=lambda url: comfy,
        encode=encode,
        probe=lambda p: {"width": size[0], "height": size[1], "frames": int(p.read_text())},
        **options,
    )
    return result, events, comfy


@pytest.fixture(scope="module")
def completed(plan, tmp_path_factory):
    folder = tmp_path_factory.mktemp("long-clip-run")
    with pytest.MonkeyPatch.context() as patch:
        result, events, comfy = trial(plan, folder, patch)
    assert events == ["start", "stop"] and len(comfy.graphs) == 30
    return result


def test_all_trials_produce_a_report_and_one_neutral_sitting(plan, completed, tmp_path):
    assert sitting.precheck(plan, completed) == []
    report = sitting.write_report(plan, completed, tmp_path / "report")
    assert "Pre-rating checks PASS" in report.read_text()
    assert "HOLD for the owner's" in report.read_text()
    spec_path = sitting.build_sitting(
        plan,
        completed,
        tmp_path / "sitting",
        tmp_path / "keys",
        encode=lambda s, t: t.write_bytes(s.read_bytes()),
    )
    spec = json.loads(spec_path.read_text())
    assert len(spec["items"]) == 30
    assert {c["criterion_id"] for c in spec["criteria"]} == set(sitting.QUESTIONS)
    assert all(
        i["clips"][0]["path"] == f"clips/s{n:02d}.mp4" for n, i in enumerate(spec["items"], 1)
    )
    # Only the text a rater can see: the whole file also holds ids and paths that may contain "241" by chance.
    spec_text = json.dumps(
        [spec.get(key) for key in ("title", "instructions", "criteria", "items")], default=str
    )
    assert not any(text in spec_text for text in ("riflex", "1.11.0", "241", "p0-"))
    # Registration is intercepted, never writes to a real rating folder or app.
    with pytest.MonkeyPatch.context() as patch:
        calls = []
        patch.setattr(
            sitting, "register_rating_task", lambda data, folder: calls.append(data) or folder
        )
        sitting.register_sitting(
            plan, completed, tmp_path / "sitting", tmp_path / "keys", tmp_path / "fake"
        )
        assert len(calls) == 1
        spec["items"].pop()
        spec_path.write_text(json.dumps(spec))
        with pytest.raises(ValueError, match="changed"):
            sitting.register_sitting(
                plan, completed, tmp_path / "sitting", tmp_path / "keys", tmp_path / "fake"
            )
        assert len(calls) == 1


@pytest.mark.parametrize(
    "defect",
    [
        "coverage",
        "duplicate",
        "digest",
        "seed",
        "fault",
        "vram",
        "ram",
        "commit",
        "nan",
        "samples",
        "shape",
        "file",
        "stop",
    ],
)
def test_invalid_sittings_refused_even_with_an_existing_spec(
    plan, completed, tmp_path, monkeypatch, defect
):
    results = copy.deepcopy(completed)
    row = results["rows"][0]
    if defect == "coverage":
        results["rows"].pop()
    elif defect == "duplicate":
        results["rows"][-1] = copy.deepcopy(row)
    elif defect == "digest":
        results["plan_digest"] = "bad"
    elif defect == "seed":
        row["seed"] += 1
    elif defect == "fault":
        row["error_class"] = "device_lost"
    elif defect == "vram":
        row["peaks"]["vram_used_mib"] = 0
    elif defect == "ram":
        row["peaks"]["host_ram_available_min_gib"] = None
    elif defect == "commit":
        row["peaks"]["host_commit_peak_percent"] = 90
    elif defect == "nan":
        row["peaks"]["host_commit_peak_percent"] = float("nan")
    elif defect == "samples":
        row["peaks"]["host_samples"] = []
    elif defect == "shape":
        row["shape"]["frames"] = 17
    elif defect == "file":
        row["path"] = str(tmp_path / "missing.mp4")
    else:
        results["stop_reason"] = "host commit"
    assert sitting.precheck(plan, results)
    with pytest.raises(ValueError):
        sitting.build_sitting(plan, results, tmp_path / "unbuilt", tmp_path / "unused-keys")
    sitting_dir, keys = tmp_path / "run" / "sitting", tmp_path / "run" / "keys"
    sitting_dir.mkdir(parents=True)
    (sitting_dir / "rating_set.json").write_text("captured spec")
    (sitting_dir / "answers.json").write_text("captured answers")
    keys.mkdir()
    (keys / "key.json").write_text("captured key")

    def forbidden(*args, **kwargs):
        pytest.fail("invalid sitting must never build or register")

    monkeypatch.setattr(sitting, "build_sitting", forbidden)
    monkeypatch.setattr(sitting, "register_rating_task", forbidden)
    with pytest.raises(ValueError):
        sitting.register_sitting(plan, results, sitting_dir, keys, tmp_path / "fake")
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    (tmp_path / "run" / "results.json").write_text(json.dumps(results))
    assert cli.main(["sitting", "--root", str(tmp_path), "--register"]) == 1
    assert (sitting_dir / "answers.json").read_text() == "captured answers"
    assert (keys / "key.json").read_text() == "captured key"
    assert "HOLD" in (tmp_path / "run" / "precheck" / "report.md").read_text()


@pytest.mark.parametrize("fault", ["CUDA device lost", "out of memory", "ambiguous"])
def test_faults_never_retry_and_keep_evidence(plan, tmp_path, monkeypatch, fault):
    comfy = Comfy(fault)
    with pytest.raises(run_mod.RunStopped):
        trial(plan, tmp_path, monkeypatch, comfy=comfy)
    assert len(comfy.graphs) == 1
    captured = json.loads((tmp_path / "run" / "results.json").read_text())
    assert captured["stop_reason"] and captured["rows"][0]["status"] == "stopped"
    assert len(json.loads((tmp_path / "run" / "submitted.json").read_text())["attempts"]) == 1
    with pytest.raises(run_mod.TrialRefused, match="pass --resume"):
        trial(plan, tmp_path, monkeypatch, comfy=comfy)
    assert len(comfy.graphs) == 1


def test_high_commit_before_start_and_mid_poll_stop_without_a_second_post(
    plan, tmp_path, monkeypatch
):
    comfy = Comfy()
    with pytest.raises(run_mod.RunStopped, match="90%"):
        trial(plan, tmp_path, monkeypatch, comfy=comfy, reader=lambda: memory(90.1))
    assert not comfy.graphs
    assert not (tmp_path / "run" / "submitted.json").exists()
    reader_state = {"percent": 50}
    sampler = sampler_for(lambda: memory(reader_state["percent"]))

    def pending(prompt_id):
        reader_state["percent"] = 91
        sampler.sample()  # deterministic stand-in for the background sample while polling
        return {}

    comfy.get_history = pending
    with pytest.raises(run_mod.RunStopped, match="90%"):
        trial(plan, tmp_path / "mid-poll", monkeypatch, comfy=comfy, sampler=sampler)
    assert len(comfy.graphs) == 1
    captured = json.loads((tmp_path / "mid-poll" / "run" / "results.json").read_text())
    assert captured["rows"][0]["peaks"]["host_commit_peak_percent"] == 91
    assert captured["stop_reason"]


def test_phone_queue_has_priority_and_offline_commands_never_touch_runtime(
    plan, tmp_path, monkeypatch
):
    with pytest.raises(run_mod.RunStopped, match="phone submissions"):
        trial(plan, tmp_path, monkeypatch, queue=lambda: 1)
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    (fresh / "plan.json").write_text(json.dumps(plan))

    def forbidden(*args, **kwargs):
        pytest.fail("offline/unauthorized command accessed runtime or app database")

    monkeypatch.setattr(cli, "Runtime", forbidden)
    monkeypatch.setattr(cli, "active_jobs", forbidden)
    assert cli.main(["run", "--root", str(fresh)]) == 1
    assert cli.main(["run", "--root", str(fresh), "--run", "--plan-digest", "wrong"]) == 1
    assert cli.main(["check", "--root", str(fresh)]) == 0
    assert cli.main(["report", "--root", str(fresh), "--report", str(tmp_path / "report")]) == 0


def stop_after(clips):
    """A queue reader that reports a phone job once ``clips`` clips have been dispatched (two reads per clip)."""

    calls = {"n": 0}

    def queue():
        calls["n"] += 1
        return 1 if calls["n"] > 2 * clips else 0

    return queue


def test_resume_skips_valid_clips_and_redoes_partial_or_invalid_ones(plan, tmp_path, monkeypatch):
    comfy = Comfy()
    with pytest.raises(run_mod.RunStopped, match="phone"):
        trial(plan, tmp_path, monkeypatch, comfy=comfy, queue=stop_after(3))
    assert len(comfy.graphs) == 3
    done = json.loads((tmp_path / "run" / "results.json").read_text())["rows"]
    assert [r["status"] for r in done] == ["completed"] * 3
    clips = tmp_path / "run" / "clips"
    second = plan["clips"][1]["clip_id"]
    (clips / f"{second}.mp4").write_text("999")  # wrong frames and wrong sha: invalid evidence
    kept = {r["clip_id"]: r["video_sha256"] for r in done if r["clip_id"] != second}
    result, events, comfy2 = trial(plan, tmp_path, monkeypatch, resume=True)
    assert events == ["start", "stop"]
    assert len(comfy2.graphs) == 27 + 1  # the 27 unfinished clips and the invalid one
    assert [r["clip_id"] for r in result["rows"]] == [c["clip_id"] for c in plan["clips"]]
    assert all(r["status"] == "completed" for r in result["rows"])
    assert result["stop_reason"] == "" and result["earlier_stops"]
    for row in result["rows"]:
        if row["clip_id"] in kept:
            assert row["video_sha256"] == kept[row["clip_id"]]
    assert not sitting.precheck(plan, result)


def test_resume_refuses_another_plan_digest_and_a_third_submission(plan, tmp_path, monkeypatch):
    with pytest.raises(run_mod.RunStopped):
        trial(plan, tmp_path, monkeypatch, queue=stop_after(1))
    results = tmp_path / "run" / "results.json"
    data = json.loads(results.read_text())
    results.write_text(json.dumps({**data, "plan_digest": "other"}))
    with pytest.raises(run_mod.TrialRefused, match="different plan digest"):
        trial(plan, tmp_path, monkeypatch, resume=True)
    results.write_text(json.dumps(data))
    submitted = tmp_path / "run" / "submitted.json"
    state = json.loads(submitted.read_text())
    clip_id = plan["clips"][1]["clip_id"]
    state["attempts"][clip_id] = [{"graph_digest": "a"}, {"graph_digest": "b"}]
    submitted.write_text(json.dumps(state))
    comfy = Comfy()
    with pytest.raises(run_mod.TrialRefused, match="already submitted 2 times"):
        trial(plan, tmp_path, monkeypatch, comfy=comfy, resume=True)
    assert not comfy.graphs and not (tmp_path / "run" / "frames" / clip_id).exists()


def test_session_limit_finishes_the_clip_in_progress_then_pauses_and_resumes(
    plan, tmp_path, monkeypatch
):
    ticks = iter(range(0, 10_000_000, 100))
    comfy = Comfy()
    result, events, _ = trial(
        plan,
        tmp_path,
        monkeypatch,
        comfy=comfy,
        resume=True,
        session_seconds=250,
        clock=lambda: next(ticks),
    )
    assert len(comfy.graphs) == 1 and "session limit" in result["paused"]
    assert result["stop_reason"] == "" and result["rows"][0]["status"] == "completed"
    assert events == ["start", "stop"]
    final, _, comfy2 = trial(plan, tmp_path, monkeypatch, resume=True)
    assert len(comfy2.graphs) == 29 and "paused" not in final and len(final["rows"]) == 30


def test_resume_with_everything_finished_starts_nothing(plan, tmp_path, monkeypatch):
    trial(plan, tmp_path, monkeypatch)
    result, events, comfy = trial(plan, tmp_path, monkeypatch, resume=True)
    assert events == ["stop"] and not comfy.graphs and len(result["rows"]) == 30


def test_runtime_install_root_port_and_release_are_options():
    runtime = cli.Runtime(
        run_mod.Layout(Path("x")),
        Path("m"),
        port=8191,
        install_root=Path("kept"),
        release="0.38.0",
    )
    contract = runtime._contract()
    assert (contract.release, contract.version) == ("v0.38.0", "0.38.0")
    assert contract.install_dir_name == "v0.38.0-py313" and runtime.base_url.endswith(":8191")
    assert cli.Runtime(run_mod.Layout(Path("x")), Path("m"))._contract().version == "0.48.2"


def test_default_vram_probe_is_the_single_field_reader():
    from tools.qualification.bernini_trial.run import vram_used_mib

    assert LongClipSampler()._vram is vram_used_mib
