"""BERNINI-TRIAL harness: the plan, both graphs, the file checks, the queue gate and resume, the sitting and the reading rule.

No GPU, no ComfyUI, no network: every probe, client and runtime is a fake.
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tools.qualification.bernini_trial import __main__ as cli
from tools.qualification.bernini_trial import files as files_mod
from tools.qualification.bernini_trial import graphs as graphs_mod
from tools.qualification.bernini_trial import plan as plan_mod
from tools.qualification.bernini_trial import run as run_mod
from tools.qualification.bernini_trial import sittings as sittings_mod
from tools.qualification.ident_screen.run import Sampler

pytestmark = pytest.mark.tool_nightly

CASES = ("kaladin_full", "jasnah_portrait", "adolin_half", "staff_bearer")


@pytest.fixture(scope="module")
def plan() -> dict[str, Any]:
    return plan_mod.load_plan()


# ------------------------------------------------------------------ the plan


def test_plan_has_the_eight_clips_in_order(plan):
    clips = plan_mod.clips_of(plan)
    assert [c.clip_id for c in clips] == plan["order"]
    assert len(clips) == 8
    assert sorted({c.case for c in clips}) == sorted(CASES)
    assert [c.task for c in clips].count("rv2v") == 4
    assert [c.task for c in clips].count("r2v") == 4
    assert {c.frames for c in clips} == {81}
    assert plan["size"] == [480, 832] and plan["fps"] == 16
    assert not any(name in json.dumps(plan) for name in ("subject_a", "subject_b"))
    assert plan_mod.smoke_clip(plan).frames == 17


def test_plan_digest_is_stable_and_changes_with_any_setting(plan):
    digest = plan_mod.plan_digest(plan)
    assert digest == plan_mod.plan_digest(json.loads(json.dumps(plan)))
    changed = json.loads(json.dumps(plan))
    changed["recipe"]["steps"] = 7
    assert plan_mod.plan_digest(changed) != digest


def test_seeds_are_the_cont3_hop2_seeds(plan):
    seeds = {c["case"]: c["seed"] for c in plan["cases"]}
    assert seeds == {
        "kaladin_full": 3303,
        "jasnah_portrait": 3305,
        "adolin_half": 3306,
        "staff_bearer": 3308,
    }


def test_prompts_use_the_task_system_line_and_the_hop2_motion(plan):
    repair, new = (plan_mod.Clip("x", "kaladin_full", t, 1, 81) for t in ("rv2v", "r2v"))
    text_repair, text_new = plan_mod.prompt_for(plan, repair), plan_mod.prompt_for(plan, new)
    assert text_repair.startswith(
        "You are a helpful assistant specialized in video editing with reference.Replace"
    )
    assert text_new.startswith(
        "You are a helpful assistant specialized in subject-to-video generation.Create"
    )
    for text in (text_repair, text_new):
        assert "The person turns around to face the camera again and steps closer." in text
        assert plan_mod.case_of(plan, "kaladin_full")["scene"] in text


def _inputs(tmp_path: Path, plan: dict[str, Any]) -> Path:
    root = tmp_path / "cont3"
    for case in plan["cases"]:
        for key in ("picture", "drifted"):
            path = root / case[key]["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"{case['case']}-{key}".encode())
            case[key]["sha256"] = plan_mod.file_sha256(path)
    return root


def test_inputs_pass_when_unchanged_and_refuse_a_changed_file(tmp_path, plan):
    plan = json.loads(json.dumps(plan))
    root = _inputs(tmp_path, plan)
    assert len(plan_mod.check_inputs(plan, root)) == 8
    victim = root / plan["cases"][1]["drifted"]["path"]
    victim.write_bytes(b"something else")
    with pytest.raises(plan_mod.SourceRefused) as caught:
        plan_mod.check_inputs(plan, root)
    assert any("jasnah_portrait/drifted" in p and "changed" in p for p in caught.value.problems)
    victim.unlink()
    with pytest.raises(plan_mod.SourceRefused) as missing:
        plan_mod.check_inputs(plan, root)
    assert any("missing" in p for p in missing.value.problems)


# ------------------------------------------------------------------ the graphs


def _clip(plan, task, case="kaladin_full", frames=81):
    return plan_mod.Clip(
        f"{case}__{task}", case, task, plan_mod.case_of(plan, case)["seed"], frames
    )


def _by_class(graph, cls):
    return {k: v["inputs"] for k, v in graph.items() if v["class_type"] == cls}


def test_repair_graph_connects_the_source_video_and_one_reference(plan):
    graph = graphs_mod.build_graph(plan, _clip(plan, "rv2v"))
    cond = next(iter(_by_class(graph, "BerniniConditioning").values()))
    assert cond["source_video"] == ["11", 0]
    assert graph["11"]["class_type"] == "GetVideoComponents" and graph["11"]["inputs"]["video"] == [
        "10",
        0,
    ]
    assert graph["10"]["inputs"]["file"] == "bernini_trial_kaladin_full_drafted.mp4".replace(
        "drafted", "drifted"
    )
    assert cond[graphs_mod.REFERENCE_SLOT] == ["9", 0]
    assert graph["9"]["inputs"]["image"] == "bernini_trial_kaladin_full_picture.png"
    assert [k for k in cond if k.startswith("reference_images")] == [graphs_mod.REFERENCE_SLOT]


def test_new_clip_graph_has_no_source_video(plan):
    graph = graphs_mod.build_graph(plan, _clip(plan, "r2v"))
    cond = next(iter(_by_class(graph, "BerniniConditioning").values()))
    assert "source_video" not in cond
    assert not _by_class(graph, "LoadVideo") and not _by_class(graph, "GetVideoComponents")
    assert cond[graphs_mod.REFERENCE_SLOT] == ["9", 0]


@pytest.mark.parametrize("task", ["rv2v", "r2v"])
def test_both_graphs_carry_the_templates_settings(plan, task):
    clip = _clip(plan, task, "adolin_half")
    graph = graphs_mod.build_graph(plan, clip)
    cond = next(iter(_by_class(graph, "BerniniConditioning").values()))
    assert (cond["width"], cond["height"], cond["length"]) == (480, 832, 81)
    assert cond["ref_max_size"] == 848 and cond["batch_size"] == 1
    assert sorted(
        i["strength_model"] for i in _by_class(graph, "LoraLoaderModelOnly").values()
    ) == [1.5, 3.0]
    high, low = graph["16"]["inputs"], graph["17"]["inputs"]
    assert (high["add_noise"], high["noise_seed"], high["cfg"]) == (True, 3306, 1.0)
    assert (low["add_noise"], low["noise_seed"], low["cfg"]) == (False, 0, 1.0)
    assert graph["13"]["inputs"] | {"model": None} == {
        "model": None,
        "scheduler": "simple",
        "steps": 6,
        "denoise": 1.0,
    }
    assert graph["14"]["inputs"]["step"] == 3
    assert graph["15"]["inputs"]["sampler_name"] == "res_multistep"
    assert graph["19"]["inputs"]["fps"] == 16.0
    assert graph["7"]["inputs"]["text"] == plan_mod.prompt_for(plan, clip)
    assert graph["8"]["inputs"]["text"] == plan["recipe"]["negative"]
    assert not _by_class(graph, "ModelSamplingSD3")  # the template has no shift node


def test_graph_digest_is_stable_and_differs_between_tasks_and_seeds(plan):
    a = graphs_mod.graph_digest(graphs_mod.build_graph(plan, _clip(plan, "rv2v")))
    assert a == graphs_mod.graph_digest(graphs_mod.build_graph(plan, _clip(plan, "rv2v")))
    assert a != graphs_mod.graph_digest(graphs_mod.build_graph(plan, _clip(plan, "r2v")))
    other = plan_mod.Clip("x", "kaladin_full", "rv2v", 1, 81)
    assert a != graphs_mod.graph_digest(graphs_mod.build_graph(plan, other))


def _info(graph, *, listed=()):
    """A permissive ``/object_info`` for the graph's classes; ``listed`` pins combo options by input name."""

    info: dict[str, Any] = {}
    for node in graph.values():
        spec = info.setdefault(node["class_type"], {"input": {"required": {}}})["input"]["required"]
        for name in node["inputs"]:
            if name not in listed:
                spec[name] = ["INT", {}]
    for name, options in dict(listed).items():
        for node in graph.values():
            if name in node["inputs"]:
                info[node["class_type"]]["input"]["required"][name] = options
    return info


def test_graph_problems_checks_classes_and_both_combo_formats(plan):
    graph = graphs_mod.build_graph(plan, _clip(plan, "rv2v"))
    files = graphs_mod.loaded_files(graph)
    ok = _info(
        graph,
        listed={
            "unet_name": [files["diffusion_models"], {}],
            "lora_name": ["COMBO", {"options": files["loras"]}],
        },
    )
    assert graphs_mod.graph_problems(graph, ok) == []
    missing = dict(ok)
    del missing["LoadVideo"]
    assert any("LoadVideo" in p for p in graphs_mod.graph_problems(graph, missing))
    bad = _info(graph, listed={"unet_name": [["something_else.safetensors"], {}]})
    assert any("unet_name" in p for p in graphs_mod.graph_problems(graph, bad))
    bad_new = _info(graph, listed={"lora_name": ["COMBO", {"options": ["nope.safetensors"]}]})
    assert any("lora_name" in p for p in graphs_mod.graph_problems(graph, bad_new))


def test_uploaded_inputs_are_not_checked_against_the_servers_lists(plan):
    graph = graphs_mod.build_graph(plan, _clip(plan, "rv2v"))
    info = _info(graph, listed={"image": [["other.png"], {}], "file": [["other.mp4"], {}]})
    assert graphs_mod.graph_problems(graph, info) == []


# ------------------------------------------------------------------ files


def _models(tmp_path: Path, plan: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Path]]:
    plan = json.loads(json.dumps(plan))
    folders: dict[str, list[Path]] = {}
    for key, pin in plan["models"].items():
        folder = tmp_path / "models" / pin["role"]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / pin["filename"]
        path.write_bytes(key.encode())
        pin["size"] = path.stat().st_size
        pin["sha256"] = plan_mod.file_sha256(path)
        folders.setdefault(pin["role"], []).append(folder)
    return plan, folders


def test_models_are_found_and_a_different_file_is_refused(tmp_path, plan):
    plan, folders = _models(tmp_path, plan)
    found = files_mod.check_models(plan, folders, cache_file=tmp_path / "hashes.json")
    assert set(found) == set(plan["models"])
    path = found["low_noise"]
    path.write_bytes(b"x" * path.stat().st_size)  # same size, different bytes
    with pytest.raises(plan_mod.SourceRefused) as caught:
        files_mod.check_models(plan, folders)
    assert any("low_noise" in p and "SHA-256" in p for p in caught.value.problems)
    path.write_bytes(b"short")
    with pytest.raises(plan_mod.SourceRefused) as size:
        files_mod.check_models(plan, folders)
    assert any("size" in p for p in size.value.problems)
    path.unlink()
    with pytest.raises(plan_mod.SourceRefused) as gone:
        files_mod.check_models(plan, folders)
    assert any("not visible" in p for p in gone.value.problems)


def test_hash_cache_avoids_rehashing(tmp_path, plan):
    plan, folders = _models(tmp_path, plan)
    cache = tmp_path / "hashes.json"
    files_mod.check_models(plan, folders, cache_file=cache)

    def boom(path):  # a cached file is never read again
        raise AssertionError("hashed twice")

    files_mod.check_models(plan, folders, cache_file=cache, hasher=boom)


def test_private_yaml_keeps_the_live_text_and_adds_the_trial_folder():
    text = files_mod.with_trial_models(
        "comfy:\n  base_path: D:/x\n", Path("C:\\Users\\rob\\qual\\bernini\\models")
    )
    assert text.startswith("comfy:\n  base_path: D:/x\n")
    assert "base_path: C:/Users/rob/qual/bernini/models" in text
    assert "diffusion_models: diffusion_models" in text and "loras: loras" in text


# ------------------------------------------------------------------ probes


def test_vram_probe_asks_only_for_memory_used(monkeypatch, _idle_card):
    seen = []

    def fake(cmd, **kwargs):
        seen.append(cmd)
        return "1289\n"

    monkeypatch.setattr(subprocess, "check_output", fake)
    assert _idle_card() == 1289
    assert seen == [["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"]]
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: "36.45\n")
    assert _idle_card() is None  # not a number of MiB: unknown, never 0


def test_active_jobs_counts_only_unfinished_jobs(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute("create table jobs (id integer, status text)")
        connection.executemany(
            "insert into jobs values (?, ?)",
            [(1, "completed"), (2, "failed"), (3, "cancelled"), (4, "running"), (5, "queued")],
        )
    assert run_mod.active_jobs(db) == 2


def _queue_db(tmp_path: Path, statuses, paused=None) -> Path:
    db = tmp_path / "jobs.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute("create table jobs (id integer, status text)")
        connection.executemany("insert into jobs values (?, ?)", list(enumerate(statuses)))
        connection.execute(
            "create table repository_metadata (key text primary key, value text not null)"
        )
        if paused is not None:
            connection.execute(
                "insert into repository_metadata values ('queue_paused', ?)", (paused,)
            )
    connection.close()
    return db


@pytest.mark.parametrize(
    ("statuses", "paused", "busy"),
    [
        (["completed", "queued", "queued"], "true", 0),  # paused with queued jobs: idle
        (["queued", "running"], "true", 1),  # paused but a job is still running: wait
        (["queued", "dispatched"], "true", 1),
        (["queued", "queued"], "false", 2),  # not paused: wait
        (["queued"], None, 1),  # setting missing: wait
        (["queued"], "not json", 1),  # setting unreadable: wait
        (["completed", "cancelled"], "false", 0),
    ],
)
def test_a_paused_queue_counts_as_idle_only_when_nothing_runs(tmp_path, statuses, paused, busy):
    assert run_mod.active_jobs(_queue_db(tmp_path, statuses, paused)) == busy


def test_a_database_without_the_settings_table_is_not_paused(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute("create table jobs (id integer, status text)")
        connection.execute("insert into jobs values (1, 'queued')")
    connection.close()
    assert run_mod.active_jobs(db) == 1


@pytest.mark.parametrize(("readings", "waits"), [([9000, 9000, 1300], 2), ([9000] * 40, 18)])
def test_comfy_starts_only_after_the_card_settles_or_after_three_minutes(
    tmp_path, plan, readings, waits
):
    layout = _setup(tmp_path, plan)
    events: list[str] = []
    values = iter(readings)

    def pause(seconds: float) -> None:
        if seconds == run_mod.SETTLE_POLL_SECONDS:
            events.append("settle")

    run_mod.run_trial(
        plan,
        layout,
        FakeRuntime(events),
        clips=[plan_mod.smoke_clip(plan)],
        queue_count=lambda: 0,
        client_factory=lambda url: FakeClient(events, plan),
        sampler_factory=_sampler(),
        probe=_shape(),
        log=lambda m: None,
        sleep=pause,
        vram_probe=lambda: next(values),
    )
    assert events[: events.index("start")].count("settle") == waits


# ------------------------------------------------------------------ the run: queue gate, resume, failures


class FakeRuntime:
    def __init__(self, events):
        self.events, self.pid, self.starts = events, 4242, 0

    def start(self):
        self.starts += 1
        self.events.append("start")
        return "http://127.0.0.1:8188"

    def stop(self):
        self.events.append("stop")


class FakeClient:
    def __init__(self, events, plan, *, errors=None):
        self.events, self.plan, self.errors = events, plan, dict(errors or {})
        self.uploads: list[str] = []
        self.freed = 0

    def get_object_info(self):
        info: dict[str, Any] = {}
        for clip in plan_mod.clips_of(self.plan):
            info.update(_info(graphs_mod.build_graph(self.plan, clip)))
        return info

    def upload_image(self, path, *, overwrite=True, expected_sha256=None):
        self.uploads.append(Path(path).name)

    def saved(self):
        return b"fake mp4 " + self.prefix.encode()

    def queue_prompt(self, payload, **_):
        self.events.append("submit")
        self.graph = payload["prompt"]
        self.prefix = payload["prompt"]["20"]["inputs"]["filename_prefix"]
        return {"prompt_id": "pid-" + self.prefix}

    def get_history(self, prompt_id):
        key = next((k for k in self.errors if k in prompt_id), None)
        if key is not None:
            message = self.errors[key]
            return {
                prompt_id: {
                    "status": {
                        "status_str": "error",
                        "messages": [
                            [
                                "execution_error",
                                {"exception_type": "RuntimeError", "exception_message": message},
                            ]
                        ],
                    }
                }
            }
        video = {"filename": "clip.mp4", "subfolder": "video", "type": "output", "animated": [True]}
        outputs = {"20": {"images": [video]}}
        if "10" in self.graph:  # ComfyUI lists LoadVideo's own source clip too, before the result
            source = {"filename": self.graph["10"]["inputs"]["file"], "type": "input"}
            outputs = {
                "10": {"images": [{**source, "subfolder": "", "animated": [True]}]},
                **outputs,
            }
        return {
            prompt_id: {
                "status": {"status_str": "success", "completed": True},
                "outputs": outputs,
            }
        }

    def download_view(self, filename, target, *, subfolder="", file_type="output"):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        assert file_type == "output", f"{filename} is an input, not a result"
        Path(target).write_bytes(self.saved())
        return Path(target)

    def free_memory(self):
        self.freed += 1

    def interrupt(self, prompt_id=None):
        self.events.append("interrupt")


def _shape(frames=81):
    return lambda path: {
        "width": 480,
        "height": 832,
        "frames": 17 if "smoke" in Path(path).name else frames,
        "fps": 16.0,
    }


def _sampler(vram=5000):
    return lambda pid: Sampler(
        pid, vram=lambda: vram, ram=lambda: 20.5, tree=lambda p: 100.0, interval=0.01
    )


def _setup(tmp_path, plan):
    layout = run_mod.Layout(tmp_path / "run")
    layout.inputs.mkdir(parents=True)
    for case in CASES:
        (layout.inputs / f"bernini_trial_{case}_picture.png").write_bytes(case.encode())
        (layout.inputs / f"bernini_trial_{case}_drifted.mp4").write_bytes(case.encode() + b"d")
    return layout


@pytest.fixture(autouse=True)
def _idle_card(monkeypatch):
    real = run_mod.vram_used_mib
    monkeypatch.setattr(run_mod, "vram_used_mib", lambda: 1300)
    return real


def _run(tmp_path, plan, clips, *, queue=None, events=None, client=None, sampler=None, layout=None):
    events = events if events is not None else []
    layout = layout or _setup(tmp_path, plan)
    runtime = FakeRuntime(events)
    client = client or FakeClient(events, plan)

    def queue_count():
        events.append("queue")
        return queue() if queue else 0

    results = run_mod.run_trial(
        plan,
        layout,
        runtime,
        clips=clips,
        queue_count=queue_count,
        client_factory=lambda url: client,
        sampler_factory=sampler or _sampler(),
        probe=_shape(),
        log=lambda m: None,
        sleep=lambda s: None,
    )
    return results, events, runtime, client, layout


def test_smoke_then_all_eight_run_cold_then_warm_with_real_figures(tmp_path, plan):
    smoke = plan_mod.smoke_clip(plan)
    layout = _setup(tmp_path, plan)
    results, events, runtime, client, _ = _run(tmp_path, plan, [smoke], layout=layout)
    assert runtime.starts == 1
    full = plan_mod.clips_of(plan)
    # the smoke clip has 17 frames in its graph, so give the probe the right shape for it
    assert results["rows"][0]["warm"] is False and results["rows"][0]["process_job_index"] == 0
    run_mod_probe = _shape()
    events2: list[str] = []
    runtime2 = FakeRuntime(events2)
    results = run_mod.run_trial(
        plan,
        layout,
        runtime2,
        clips=full,
        queue_count=lambda: events2.append("queue") or 0,
        client_factory=lambda url: FakeClient(events2, plan),
        sampler_factory=_sampler(),
        probe=run_mod_probe,
        log=lambda m: None,
        sleep=lambda s: None,
    )
    rows = [r for r in results["rows"] if not r["smoke"]]
    assert [r["clip_id"] for r in rows] == plan["order"] and all(
        r["status"] == "completed" for r in rows
    )
    assert rows[0]["warm"] is False and all(r["warm"] for r in rows[1:])
    for row in rows:
        assert (
            row["peaks"]["vram_used_mib"] == 5000 and row["peaks"]["ram_available_min_gb"] == 20.5
        )
        assert row["graph_digest"] == graphs_mod.graph_digest(
            graphs_mod.build_graph(
                plan, plan_mod.Clip(row["clip_id"], row["case"], row["task"], row["seed"], 81)
            )
        )
        assert row["plan_digest"] == plan_mod.plan_digest(plan) and row["wall_seconds"] is not None
    # the queue was looked at before every clip, never between a check and its submit
    for index, event in enumerate(events2):
        if event == "submit":
            assert "queue" in events2[:index][-3:]
    assert events2.count("queue") == 8


def test_a_full_clip_is_refused_until_the_smoke_clip_is_done(tmp_path, plan):
    with pytest.raises(run_mod.TrialRefused):
        _run(tmp_path, plan, plan_mod.clips_of(plan)[:1])


def test_smoke_with_no_vram_figure_stops_the_run(tmp_path, plan):
    with pytest.raises(run_mod.RunStopped, match="VRAM"):
        _run(tmp_path, plan, [plan_mod.smoke_clip(plan)], sampler=_sampler(vram=None))


def test_busy_queue_stops_comfy_waits_and_restarts(tmp_path, plan):
    smoke = plan_mod.smoke_clip(plan)
    layout = _setup(tmp_path, plan)
    _run(tmp_path, plan, [smoke], layout=layout)
    answers = iter([3, 2, 1, 0, 0])
    events: list[str] = []
    runtime = FakeRuntime(events)
    client = FakeClient(events, plan)
    run_mod.run_trial(
        plan,
        layout,
        runtime,
        clips=plan_mod.clips_of(plan)[:1],
        queue_count=lambda: events.append("queue") or next(answers, 0),
        client_factory=lambda url: client,
        sampler_factory=_sampler(),
        probe=_shape(),
        log=lambda m: None,
        sleep=lambda s: events.append("wait"),
    )
    first_stop, submit = events.index("stop"), events.index("submit")
    assert first_stop < events.index("wait") < events.index("start") < submit
    assert events.count("wait") == 2  # waits while the count reads 2 and then 1
    rows = run_mod.load_results(layout, plan_mod.plan_digest(plan))["rows"]
    assert (
        rows[-1]["queue_waited_seconds"] >= 0 and rows[-1]["warm"] is False
    )  # a fresh process is cold again


def test_resume_skips_finished_clips_and_counts_submitted_attempts(tmp_path, plan):
    smoke = plan_mod.smoke_clip(plan)
    layout = _setup(tmp_path, plan)
    _run(tmp_path, plan, [smoke], layout=layout)
    first = plan_mod.clips_of(plan)[:2]
    _run(tmp_path, plan, first, layout=layout)
    results = run_mod.load_results(layout, plan_mod.plan_digest(plan))
    submitted = run_mod.load_submitted(layout)
    todo = run_mod.pending(plan, results, submitted)
    assert [c.clip_id for c in todo] == plan["order"][2:]
    # a clip that was submitted twice without finishing is not tried a third time
    submitted["attempts"][plan["order"][2]] = [{"at": "x"}, {"at": "y"}]
    assert plan["order"][2] not in [c.clip_id for c in run_mod.pending(plan, results, submitted)]
    # and a resume that runs a finished clip again sends nothing
    events: list[str] = []
    _run(tmp_path, plan, first, layout=layout, events=events)
    assert "submit" not in events


def test_results_of_another_plan_are_not_reused(tmp_path, plan):
    layout = _setup(tmp_path, plan)
    _run(tmp_path, plan, [plan_mod.smoke_clip(plan)], layout=layout)
    changed = json.loads(json.dumps(plan))
    changed["recipe"]["steps"] = 7
    with pytest.raises(run_mod.TrialRefused):
        run_mod.load_results(layout, plan_mod.plan_digest(changed))


def test_out_of_memory_is_retried_once_after_freeing_memory(tmp_path, plan):
    layout = _setup(tmp_path, plan)
    _run(tmp_path, plan, [plan_mod.smoke_clip(plan)], layout=layout)
    events: list[str] = []
    clip = plan_mod.clips_of(plan)[0]
    client = FakeClient(events, plan, errors={clip.clip_id: "CUDA out of memory"})
    results, *_ = _run(tmp_path, plan, [clip], layout=layout, events=events, client=client)
    rows = [r for r in results["rows"] if r["clip_id"] == clip.clip_id]
    assert [r["attempt"] for r in rows] == [1, 2] and all(r["status"] == "failed" for r in rows)
    assert all(r["error_class"] == "oom" for r in rows) and client.freed == 1
    assert events.count("submit") == 2


def test_device_loss_stops_the_run_and_stops_comfy(tmp_path, plan):
    layout = _setup(tmp_path, plan)
    _run(tmp_path, plan, [plan_mod.smoke_clip(plan)], layout=layout)
    events: list[str] = []
    clips = plan_mod.clips_of(plan)[:2]
    client = FakeClient(
        events, plan, errors={clips[0].clip_id: "CUDA error: the GPU has fallen off the bus"}
    )
    with pytest.raises(run_mod.RunStopped):
        _run(tmp_path, plan, clips, layout=layout, events=events, client=client)
    assert events.count("submit") == 1 and events[-1] == "stop"


def test_a_clip_of_the_wrong_shape_is_recorded_not_accepted(tmp_path, plan):
    layout = _setup(tmp_path, plan)
    _run(tmp_path, plan, [plan_mod.smoke_clip(plan)], layout=layout)
    events: list[str] = []
    runtime = FakeRuntime(events)
    results = run_mod.run_trial(
        plan,
        layout,
        runtime,
        clips=plan_mod.clips_of(plan)[:1],
        queue_count=lambda: 0,
        client_factory=lambda url: FakeClient(events, plan),
        sampler_factory=_sampler(),
        probe=_shape(frames=80),
        log=lambda m: None,
        sleep=lambda s: None,
    )
    assert results["rows"][-1]["status"] == "wrong_shape"


def test_a_smoke_clip_as_long_as_its_source_is_refused(tmp_path, plan):
    layout = _setup(tmp_path, plan)
    results = run_mod.run_trial(
        plan,
        layout,
        FakeRuntime([]),
        clips=[plan_mod.smoke_clip(plan)],
        queue_count=lambda: 0,
        client_factory=lambda u: FakeClient([], plan),
        sampler_factory=_sampler(),
        probe=lambda p: {"width": 480, "height": 832, "frames": 81, "fps": 16.0},
        log=lambda m: None,
        sleep=lambda s: None,
    )
    assert results["rows"][-1]["status"] == "wrong_shape"


def test_a_repair_keeps_the_saved_clip_never_the_source_it_loaded(tmp_path, plan):
    layout = _setup(tmp_path, plan)
    _run(tmp_path, plan, [plan_mod.smoke_clip(plan)], layout=layout)
    repair = next(c for c in plan_mod.clips_of(plan) if c.task == "rv2v")
    results, *_ = _run(tmp_path, plan, [repair], layout=layout)
    assert results["rows"][-1]["status"] == "completed"
    assert layout.clip_path(repair.clip_id).read_bytes().startswith(b"fake mp4 ")
    graph = graphs_mod.build_graph(plan, repair)
    only_source = {"outputs": {"10": {"images": [{"filename": "a.mp4", "type": "input"}]}}}
    assert run_mod.find_video(only_source, graph) is None


def test_a_saved_clip_identical_to_its_source_is_not_a_result(tmp_path, plan):
    layout = _setup(tmp_path, plan)
    smoke = plan_mod.smoke_clip(plan)
    client = FakeClient([], plan)
    client.saved = (layout.inputs / f"bernini_trial_{smoke.case}_drifted.mp4").read_bytes
    results, *_ = _run(tmp_path, plan, [smoke], layout=layout, client=client)
    row = results["rows"][-1]
    assert row["status"] == "failed" and "its own inputs" in row["error"]


def test_a_first_clip_over_the_stop_limit_stops_for_a_report(tmp_path, plan):
    layout = _setup(tmp_path, plan)
    _run(tmp_path, plan, [plan_mod.smoke_clip(plan)], layout=layout)
    ticks = iter(
        range(0, 10_000_000, 4000)
    )  # every clock reading is 4000 s later: over 60 minutes a clip
    events: list[str] = []
    with pytest.raises(run_mod.RunStopped, match="took"):
        run_mod.run_trial(
            plan,
            layout,
            FakeRuntime(events),
            clips=plan_mod.clips_of(plan)[:2],
            queue_count=lambda: 0,
            client_factory=lambda url: FakeClient(events, plan),
            sampler_factory=_sampler(),
            probe=_shape(),
            log=lambda m: None,
            sleep=lambda s: None,
            clock=lambda: float(next(ticks)),
        )
    assert events.count("submit") == 1


# ------------------------------------------------------------------ the sitting


def _finished(tmp_path, plan, *, skip=()):
    layout = _setup(tmp_path, plan)
    rows = []
    for clip in plan_mod.clips_of(plan):
        path = layout.clip_path(clip.clip_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(clip.clip_id.encode())
        status = "failed" if clip.clip_id in skip else "completed"
        rows.append({"clip_id": clip.clip_id, "status": status, "smoke": False, "path": str(path)})
    return layout, {"rows": rows}


def _fake_encode(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"neutral:" + source.read_bytes())


def test_sitting_has_four_pairs_and_eight_clips_and_nothing_leaks(tmp_path, plan):
    layout, results = _finished(tmp_path, plan)
    root = tmp_path / "sitting"
    pairs = sittings_mod.build_pairs(plan, layout, results, root, encode=_fake_encode)
    singles = sittings_mod.build_singles(
        plan, layout, results, root, tmp_path / "keys", encode=_fake_encode
    )
    assert pairs["pairs"] == 4 and pairs["skipped"] == [] and singles["items"] == 8
    assert sittings_mod.leak_problems(root) == []
    spec = json.loads((root / "pairs" / "rating_set.json").read_text(encoding="utf-8"))
    assert spec["kind"] == "pairs" and [c["label"] for c in spec["criteria"]] == list(
        plan["sitting"]["pairs"]["questions"].values()
    )
    assert all(item["reference"].endswith(f"{item['item_id']}.png") for item in spec["items"])
    names = sorted(p.name for p in (root / "pairs" / "pairwise_blind").iterdir())
    assert names == [f"p{n:02d}_{s}.mp4" for n in range(1, 5) for s in "AB"]
    single = json.loads((root / "singles" / "rating_set.json").read_text(encoding="utf-8"))
    assert [c["criterion_id"] for c in single["criteria"]] == ["same_person", "natural"]
    assert [i["item_id"] for i in single["items"]] == [f"s{n:02d}" for n in range(1, 9)]
    assert not list(
        (root / "singles").rglob("*key*")
    )  # the singles key is outside the sitting folder
    key = json.loads((tmp_path / "keys" / "singles_key.json").read_text(encoding="utf-8"))["key"]
    assert sorted(v["arm"] for v in key.values()) == ["new"] * 4 + ["repair"] * 4


def test_the_frozen_sitting_seed_puts_originals_on_both_sides(plan):
    swapped = {sittings_mod.arm_order_is_swapped(plan["sitting"]["seed"], c) for c in CASES}
    assert swapped == {True, False}  # a recorded property of the frozen seed, not a pick


def test_a_repair_that_did_not_finish_gives_no_pair_and_no_single(tmp_path, plan):
    layout, results = _finished(tmp_path, plan, skip={"adolin_half__rv2v"})
    root = tmp_path / "sitting"
    pairs = sittings_mod.build_pairs(plan, layout, results, root, encode=_fake_encode)
    singles = sittings_mod.build_singles(
        plan, layout, results, root, tmp_path / "keys", encode=_fake_encode
    )
    assert pairs["pairs"] == 3 and singles["items"] == 7


def test_a_pair_of_the_same_file_is_refused(tmp_path, plan):
    layout, results = _finished(tmp_path, plan)
    drifted = layout.inputs / f"bernini_trial_{CASES[0]}_drifted.mp4"
    layout.clip_path(f"{CASES[0]}__rv2v").write_bytes(drifted.read_bytes())
    with pytest.raises(sittings_mod.SittingRefused, match="same file"):
        sittings_mod.build_pairs(plan, layout, results, tmp_path / "s", encode=_fake_encode)


def test_round_two_mixes_both_kinds_of_clip_under_its_own_ids(tmp_path, plan):
    layout, results = _finished(tmp_path, plan)
    root, keys = tmp_path / "sitting-round-2", tmp_path / "keys-round-2"
    args = (plan, layout, results, root)
    pairs = sittings_mod.build_pairs(*args, encode=_fake_encode, repeat=True)
    singles = sittings_mod.build_singles(*args, keys, encode=_fake_encode, repeat=True)
    assert sittings_mod.leak_problems(root) == []
    for built, part in ((pairs, "pairs"), (singles, "singles")):
        assert built["task_id"] == plan["sitting"][part]["task_id"] + "-round-2"
    key = json.loads((keys / "singles_key.json").read_text(encoding="utf-8"))["key"]
    assert sorted(v["arm"] for v in key.values()) == ["original"] * 4 + ["repair"] * 4
    for item_id, entry in key.items():
        shown = (root / "singles" / "clips" / f"{item_id}.mp4").read_bytes()
        source = (
            layout.clip_path(f"{entry['case_id']}__rv2v")
            if entry["arm"] == "repair"
            else layout.inputs / f"bernini_trial_{entry['case_id']}_drifted.mp4"
        )
        assert shown == b"neutral:" + source.read_bytes()


def test_leak_check_catches_a_revealing_name_and_text(tmp_path, plan):
    layout, results = _finished(tmp_path, plan)
    root = tmp_path / "sitting"
    sittings_mod.build_pairs(plan, layout, results, root, encode=_fake_encode)
    sittings_mod.build_singles(plan, layout, results, root, tmp_path / "keys", encode=_fake_encode)
    (root / "singles" / "clips" / "s01_repair.mp4").write_bytes(b"x")
    assert any("repair" in p for p in sittings_mod.leak_problems(root))
    (root / "singles" / "clips" / "s01_repair.mp4").unlink()
    spec_path = root / "singles" / "rating_set.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    spec["instructions"] += " The original is the first one."
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    assert any("original" in p for p in sittings_mod.leak_problems(root))


def test_the_plans_own_phone_text_never_names_an_arm(plan):
    text = json.dumps(plan["sitting"]["pairs"]["questions"]) + json.dumps(
        plan["sitting"]["singles"]
    )
    text += plan["sitting"]["pairs"]["instructions"] + plan["sitting"]["pairs"]["title"]
    assert not sittings_mod.FORBIDDEN.search(text)


def test_sitting_command_registers_in_the_folder_the_phone_reads(
    tmp_path, plan, monkeypatch, capsys
):
    layout, results = _finished(tmp_path, plan)
    run_mod.atomic_write_json(
        layout.results, {"plan_digest": plan_mod.plan_digest(plan), "rows": results["rows"]}
    )
    phone = tmp_path / "phone_rating_tasks"
    monkeypatch.setattr("src.app.review_gateway_ratings.default_rating_folder", lambda: phone)
    monkeypatch.setattr(sittings_mod, "neutral_encode", _fake_encode)
    args = argparse.Namespace(root=str(tmp_path), register=True, repeat=False)
    assert cli.cmd_sitting(plan, args) == 0
    registered = sorted(p.name for p in phone.glob("*.json"))
    assert registered == [
        f"{plan['sitting']['pairs']['task_id']}.json",
        f"{plan['sitting']['singles']['task_id']}.json",
    ]
    assert "LEAK" not in capsys.readouterr().out


# ------------------------------------------------------------------ the reading rule


def _tallies(plan, *, repair_yes, wins, motion_losses, new_yes, new_no_natural=0, pairs=4):
    """Answers shaped to hit exact counts. ``repair_yes`` of the 4 repairs yes, ``wins`` repair wins, etc."""

    singles: dict[str, dict[str, Any]] = {}
    for n in range(4):
        singles[f"r{n}"] = {
            "case_id": CASES[n],
            "arm": "repair",
            "values": {"same_person": "yes" if n < repair_yes else "no", "natural": "yes"},
        }
        singles[f"n{n}"] = {
            "case_id": CASES[n],
            "arm": "new",
            "values": {
                "same_person": "yes" if n < new_yes else "partly",
                "natural": "no" if n < new_no_natural else "yes",
            },
        }
    picks = {}
    for n in range(pairs):
        picks[CASES[n]] = {
            "same_person": "repair" if n < wins else "tie",
            "motion": "original" if n < motion_losses else "repair",
            "artifacts": "tie",
            "keep": "repair",
        }
    return {"pairs": picks, "singles": singles, "single_items": sorted(singles)}


def _verdict(plan, **kwargs):
    return sittings_mod.reading_verdict(plan, _tallies(plan, **kwargs))


def test_repair_rule_at_its_boundaries(plan):
    base = {"repair_yes": 3, "wins": 3, "motion_losses": 2, "new_yes": 0}
    assert _verdict(plan, **base)["repairs"] == "promising"
    assert _verdict(plan, **{**base, "repair_yes": 2})["repairs"] == "not shown"
    assert _verdict(plan, **{**base, "wins": 2})["repairs"] == "not shown"
    assert _verdict(plan, **{**base, "motion_losses": 3})["repairs"] == "not shown"
    assert (
        _verdict(plan, **{**base, "repair_yes": 4, "wins": 4, "motion_losses": 0})["repairs"]
        == "promising"
    )


def test_same_does_not_count_as_a_repair_win(plan):
    verdict = _verdict(
        plan, repair_yes=4, wins=2, motion_losses=0, new_yes=0
    )  # the other two pairs are ties
    assert verdict["counts"]["repair_wins_same_person"] == 2 and verdict["repairs"] == "not shown"


def test_new_clip_rule_at_its_boundaries(plan):
    base = {"repair_yes": 0, "wins": 0, "motion_losses": 0}
    assert _verdict(plan, **base, new_yes=3)["new_clips"] == "promising"
    assert _verdict(plan, **base, new_yes=2)["new_clips"] == "not shown"
    assert _verdict(plan, **base, new_yes=4, new_no_natural=1)["new_clips"] == "not shown"
    assert _verdict(plan, **base, new_yes=4)["qualified"] is False


def test_missing_answers_read_as_incomplete(plan):
    tallies = _tallies(plan, repair_yes=4, wins=4, motion_losses=0, new_yes=4)
    del tallies["singles"]["r0"]
    verdict = sittings_mod.reading_verdict(plan, tallies)
    assert verdict["repairs"] == "incomplete" and "r0" in verdict["unanswered"]
    tallies = _tallies(plan, repair_yes=4, wins=4, motion_losses=0, new_yes=4)
    tallies["pairs"][CASES[0]]["keep"] = None
    assert sittings_mod.reading_verdict(plan, tallies)["new_clips"] == "incomplete"


def test_a_repair_that_never_finished_cannot_be_yes_or_win(plan):
    tallies = _tallies(plan, repair_yes=4, wins=4, motion_losses=0, new_yes=0, pairs=3)
    del tallies["singles"]["r3"]
    tallies["single_items"].remove("r3")
    verdict = sittings_mod.reading_verdict(plan, tallies)
    assert (
        verdict["counts"]["repairs_yes_same_person"] == 3
        and verdict["counts"]["repair_wins_same_person"] == 3
    )
    assert (
        verdict["repairs"] == "promising"
    )  # 3 yes and 3 wins still meet the rule; the missing fourth is not a no, not a yes


def test_round_two_reads_its_repairs_with_the_first_rounds_new_clips(plan):
    first = _tallies(plan, repair_yes=0, wins=0, motion_losses=4, new_yes=4)
    second = _tallies(plan, repair_yes=3, wins=3, motion_losses=0, new_yes=0)
    for name in [n for n, v in second["singles"].items() if v["arm"] == "new"]:
        second["singles"][name]["arm"] = "original"
    verdict = sittings_mod.reading_verdict(plan, sittings_mod.repeat_tallies(first, second))
    assert verdict["repairs"] == "promising" and verdict["new_clips"] == "promising"
    assert verdict["counts"]["repairs_yes_same_person"] == 3 and verdict["unanswered"] == []
    del second["singles"]["r0"]
    verdict = sittings_mod.reading_verdict(plan, sittings_mod.repeat_tallies(first, second))
    assert verdict["repairs"] == "incomplete" and "r0" in verdict["unanswered"]


def test_read_answers_maps_sides_back_through_the_key(tmp_path, plan):
    pairs = tmp_path / "pairs"
    pairs.mkdir()
    (pairs / "pairwise_key.json").write_text(
        json.dumps(
            {
                "key": {
                    "kaladin_full": {"A": "repair", "B": "original"},
                    "jasnah_portrait": {"A": "original", "B": "repair"},
                }
            }
        ),
        encoding="utf-8",
    )
    with (pairs / "pairwise.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=["pair", "case_id", "same_person_better", "motion_better"]
        )
        writer.writeheader()
        writer.writerow(
            {
                "pair": "p01",
                "case_id": "kaladin_full",
                "same_person_better": "A",
                "motion_better": "B",
            }
        )
        writer.writerow(
            {
                "pair": "p02",
                "case_id": "jasnah_portrait",
                "same_person_better": "A",
                "motion_better": "Same",
            }
        )
    answers = tmp_path / "answers.json"
    answers.write_text(
        json.dumps(
            {"answers": [{"item_id": "s01", "values": {"same_person": "yes", "natural": "partly"}}]}
        ),
        encoding="utf-8",
    )
    key = tmp_path / "key.json"
    key.write_text(
        json.dumps(
            {
                "key": {
                    "s01": {"case_id": "kaladin_full", "arm": "repair"},
                    "s02": {"case_id": "x", "arm": "new"},
                }
            }
        ),
        encoding="utf-8",
    )
    tallies = sittings_mod.read_answers(pairs, answers, key)
    assert tallies["pairs"]["kaladin_full"] == {"same_person": "repair", "motion": "original"}
    assert tallies["pairs"]["jasnah_portrait"] == {"same_person": "original", "motion": "tie"}
    assert tallies["singles"]["s01"]["arm"] == "repair" and tallies["single_items"] == [
        "s01",
        "s02",
    ]
