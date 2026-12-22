"""CONT-6: the frozen plan, the chained runner, the part B switch, the two sittings and the verdict rule.

No GPU, no ComfyUI, no detector and no ffmpeg: every client, runtime, probe, frame reader and face finder is a fake, and the
earlier tests' folders are built in ``tmp_path``.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from tests.tools.test_cont5_identity import _Client, _Runtime, _Sampler
from tools.qualification.cont5_identity import graphs as cont5_graphs
from tools.qualification.cont5_identity import plan as cont5_plan
from tools.qualification.cont5_identity import redraw as redraw_mod
from tools.qualification.cont5_identity import run as cont5
from tools.qualification.cont6_three_in_a_row import __main__ as cli
from tools.qualification.cont6_three_in_a_row import face as face_mod
from tools.qualification.cont6_three_in_a_row import plan as plan_mod
from tools.qualification.cont6_three_in_a_row import run as run_mod
from tools.qualification.cont6_three_in_a_row import sittings as sittings_mod

pytestmark = pytest.mark.tool_nightly

PICTURES = ["kaladin_full", "jasnah_portrait", "adolin_half", "staff_bearer"]
CONT5_DIGEST = "b82f78bcd09eb95b5873fb22cd49a00cbdec167436fb351e78775e056ed3d15e"
#: the runner tests' clips are small: Windows takes most of their time deleting frame files
SIZE, FRAMES, MOTION_FRAMES, READABLE = (48, 80), 9, 13, 10


@pytest.fixture(scope="module")
def plan() -> dict[str, Any]:
    return plan_mod.load_plan()


# ------------------------------------------------------------------ the plan


def test_the_plan_is_fourteen_rated_clips_on_the_four_pictures(plan):
    assert plan_mod.pictures(plan) == PICTURES
    assert plan_mod.METHODS == ("today", "redraw", "bernini_hold")
    jobs = run_mod.steps_of(plan)
    finals = [j for j in jobs if j.kind == "clip" and j.method != "motion" and j.hop == 3]
    motion = run_mod.expected_clips(plan, {"rows": []})
    assert len(finals) == 12
    assert len([j for j in motion if j.method == "motion"]) == 2
    assert len([j for j in motion if j.method != "motion"]) == 36  # three hops each
    assert plan["arms"]["bernini_hold"]["setting"] == "B"


def test_the_three_methods_share_each_hops_prompt_and_seed(plan):
    view = plan_mod.view(plan)
    for case in plan["cases"]:
        for number, hop in enumerate(case["hops"], start=1):
            for method in plan_mod.METHODS:
                found = plan_mod.case_of(view, plan_mod.hop_key(case["case"], method, number))
                assert (found["seed"], found["prompt"]) == (hop["seed"], hop["prompt"])
    seeds = [hop["seed"] for case in plan["cases"] for hop in case["hops"]]
    assert len(set(seeds)) == 12


def test_every_prompt_ends_facing_the_camera_and_never_asks_to_go_back(plan):
    for case in plan["cases"]:
        for hop in case["hops"]:
            text = hop["prompt"].lower()
            assert "facing the camera, seen from the waist up with the face clear" in text
            for word in ("return", "back to", "again", "first pose", "as before"):
                assert word not in text


def test_the_run_order_keeps_model_swaps_few_and_parents_first(plan):
    jobs = run_mod.steps_of(plan)
    launches = [j.profile for j in jobs]
    changes = 1 + sum(1 for a, b in zip(launches, launches[1:], strict=False) if a != b)
    assert changes <= 8
    order = [j.step_id for j in jobs]
    for job in jobs:
        if job.kind == "clip" and job.method != "motion" and job.hop > 1:
            before = plan_mod.hop_key(job.picture, job.method, job.hop - 1)
            assert order.index(before) < order.index(job.step_id)
        if job.method == "redraw" and job.kind == "clip":
            assert order.index(f"{job.key}__edit2") < order.index(job.step_id)


def test_the_digest_changes_with_the_plan(plan):
    changed = copy.deepcopy(plan)
    changed["cases"][0]["hops"][2]["prompt"] += " x"
    assert plan_mod.plan_digest(changed) != plan_mod.plan_digest(plan)


def test_cont5_is_unchanged_by_what_cont6_added_to_it():
    old = cont5_plan.load_plan()
    assert cont5_plan.plan_digest(old) == CONT5_DIGEST
    case = old["cases"][0]["case"]
    for clip in cont5_plan.clips_of(old):
        if clip.case != case:
            continue
        if clip.arm == "redraw":
            graph = cont5_graphs.continue_graph(old, clip)
            assert cont5_graphs.name_of(case, "redrawn") in json.dumps(graph)
        if clip.arm == "motion":
            graph = cont5_graphs.motion_graph(old, clip)
            assert cont5_graphs.name_of(case, "picture") in json.dumps(graph)
    assert "scales" not in old["arms"]["redraw"]["paste"]
    assert cont5.PROFILE_OF == {
        "bernini_hold": "baseline",
        "edit": "baseline",
        "redraw": "ck",
        "motion": "ck",
    }


# ------------------------------------------------------------------ graphs


def test_held_frames_are_saved_as_frames_under_setting_b(plan):
    view = plan_mod.view(plan)
    job = run_mod.steps_of(plan)[0]
    graph = run_mod.build(view, job)
    kinds = [node["class_type"] for node in graph.values()]
    assert kinds.count("SaveImage") == 1
    assert "SaveVideo" not in kinds and "CreateVideo" not in kinds
    assert "source_video" in graph["12"]["inputs"]
    for name in run_mod.names(view, job).values():
        assert name in json.dumps(graph)


def test_the_corrected_motion_clip_takes_the_redrawn_frame_as_its_reference(plan):
    view = plan_mod.view(plan)
    jobs = {j.step_id: j for j in run_mod.steps_of(plan)}
    plain, corrected = jobs["adolin_half__b1"], jobs["adolin_half__b2c"]
    assert run_mod.names(view, plain)["picture"].endswith("_picture.png")
    uploaded = run_mod.names(view, corrected)
    assert "picture" not in uploaded
    graph = json.dumps(run_mod.build(view, corrected))
    assert uploaded["redrawn"] in graph
    assert cont5_graphs.name_of("adolin_half__b2c", "picture") not in graph
    assert plain.clip.seed == corrected.clip.seed


# ------------------------------------------------------------------ the face finder's rule


def test_the_head_is_the_largest_sure_face_grown_by_the_plans_factor(plan):
    rule = plan["arms"]["redraw"]["face"]
    boxes = [[0, 0, 40, 40, 0.9], [100, 100, 200, 220, 0.6], [0, 0, 480, 832, 0.3]]
    assert face_mod.head_of(boxes, rule) == [150, 160, 60, 72]
    assert face_mod.head_of([[0, 0, 40, 40, 0.4]], rule) is None


# ------------------------------------------------------------------ the runner


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _picture(path: Path, value: int) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", SIZE, (value % 256, 40, 40)).save(path)
    return _sha(path)


def _file(path: Path, data: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode())
    return _sha(path)


class _LightClient(_Client):
    """CONT-5's fake, with small clips and without real pictures: nothing here reads a downloaded one."""

    def get_history(self, prompt_id):
        history = super().get_history(prompt_id)
        for output in history[prompt_id]["outputs"].values():
            if len(output["images"]) > 1:
                del output["images"][FRAMES:]
        return history

    def download_view(self, filename, target, **_kwargs):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(filename.encode())


class _World:
    """The earlier tests' folders with their hashes written into a copy of the plan, and a study over fakes."""

    def __init__(self, plan: dict[str, Any], tmp_path: Path, monkeypatch) -> None:
        self.plan = copy.deepcopy(plan)
        self.plan["size"] = list(SIZE)
        for method, arm in self.plan["arms"].items():
            arm["frames"] = MOTION_FRAMES if method == "motion" else FRAMES
        self.plan["arms"]["redraw"]["edit"].update(width=64, height=112)
        self.tmp = tmp_path
        self.graphs: dict[str, Any] = {}
        self.layout = cont5.Layout(tmp_path / "run")
        self.runtime = _Runtime()
        self.faces: list[list[float]] = [[100, 100, 200, 220, 0.9]]
        #: ``aligned`` of each edit, by job id; "full" when not named
        self.aligned: dict[str, str] = {}
        self.bad: set[str] = set()
        cont3, cont5_run, drivers = tmp_path / "cont3", tmp_path / "cont5", tmp_path / "drivers"
        leads = self.plan["arms"]["bernini_hold"]["held_lead"]
        index = {}
        for n, case in enumerate(self.plan["cases"]):
            name = case["case"]
            case["picture_sha256"] = _picture(cont3 / "sources" / f"{name}.png", 10 + n)
            folder = cont3 / "handoff" / name
            case["handoff"]["sha256"] = _picture(folder / "handoff.png", 60 + n)
            case["lead_sha256"] = [
                _picture(folder / "lead" / f"{i:02d}.png", 100 + n + i) for i in leads
            ]
            case["parent"] = {
                "path": f"parents/{name}.mp4",
                "sha256": _file(cont3 / "parents" / f"{name}.mp4", f"parent {name}"),
            }
            index[name] = {"index": case["handoff"]["index"]}
        (cont3 / "handoff" / "handoff.json").write_text(json.dumps({"handoffs": index}))
        for name, driver in self.plan["drivers"].items():
            driver["sha256"] = _file(drivers / driver["file"], name)
        for parent in self.plan["part_b"]["parents"]:
            parent["sha256"] = _file(cont5_run / parent["run_file"], parent["case"])
        model = tmp_path / "face.pt"
        self.plan["arms"]["redraw"]["face"]["sha256"] = _file(model, "faces")
        self.cont3, self.cont5_run, self.drivers, self.face_model = cont3, cont5_run, drivers, model

        def redraw_frame(handoff, edited, target, head, paste):
            job = Path(target).name.removeprefix("cont5_").removesuffix("_redrawn.png")
            step = f"{job[:-3]}__edit2" if job.endswith("_e2") else f"{job}__edit"
            aligned = self.aligned.get(step, "full")
            if aligned == "not_applied":
                Path(target).write_bytes(Path(handoff).read_bytes())
            else:
                _picture(Path(target), len(step))
            return {"aligned": aligned}

        monkeypatch.setattr(redraw_mod, "redraw_frame", redraw_frame)
        monkeypatch.setattr(cont5_graphs, "graph_problems", lambda graph, info: [])
        self.study = self.new_study()

    def frames(self, path: Path, _size) -> np.ndarray:
        value = hashlib.sha256(Path(path).read_bytes()).digest()[0]
        return np.full((READABLE, SIZE[1], SIZE[0], 3), value, dtype=np.uint8)

    def new_study(self) -> run_mod.Study:
        study = run_mod.Study(
            self.plan,
            self.layout,
            cont3_run=self.cont3,
            cont5_run=self.cont5_run,
            drivers=self.drivers,
            detector=lambda pictures: [self.faces for _ in pictures],
            frames=self.frames,
        )

        def driver_step(_plan, case, source, _picture_path, work):
            target = work / f"{case['driver']}.mp4"
            _file(target, f"prepared {source.name}")
            return target

        study.prepare(driver_step=driver_step)
        return study

    def probe(self, path: Path) -> dict[str, int]:
        frames = MOTION_FRAMES if path.stem.endswith(("__b1", "__b2", "__b2c")) else FRAMES
        if path.stem in self.bad:
            frames = 3
        return {"width": SIZE[0], "height": SIZE[1], "frames": frames, "fps": 16}

    def run(self) -> dict[str, Any]:
        def encode(folder, _fps, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(target.name.encode())
            return target

        run_mod.verify_chain(self.plan, cont5.load_results(self.layout, self.study.digest))
        return cont5.run_study(
            self.study.view,
            self.layout,
            self.runtime,
            parents={},
            steps=run_mod.steps_of(self.plan),
            before_step=self.study.before_step,
            build=run_mod.build,
            names=run_mod.names,
            collect=self.study.collect,
            digest=self.study.digest,
            queue_count=lambda: 0,
            client_factory=lambda _url: _LightClient(self),
            sampler_factory=lambda _pid: _Sampler(),
            probe=self.probe,
            encode=encode,
            log=lambda _line: None,
            sleep=lambda _seconds: None,
            vram_probe=lambda: 100,
        )

    def look(self, decision: str) -> None:
        run_mod.record_look(self.layout, self.study.digest, decision, "seen")

    def finish(self, decision: str = run_mod.STAYS) -> dict[str, Any]:
        with pytest.raises(cont5.JoinLook):
            self.run()
        self.look(decision)
        return self.run()

    def results(self) -> dict[str, Any]:
        return cont5.load_results(self.layout, self.study.digest)

    def made(self) -> set[str]:
        return {r["step_id"] for r in self.results()["rows"] if r["status"] == "completed"}


@pytest.fixture
def world(plan, tmp_path, monkeypatch) -> _World:
    return _World(plan, tmp_path, monkeypatch)


def test_each_hop_starts_from_the_same_methods_hop_before_it(world):
    results = world.finish()
    assert run_mod.summary(world.plan, world.layout)["missing"] == []
    for case in world.plan["cases"]:
        for method in plan_mod.METHODS:
            first = cont5.completed_row(results, plan_mod.hop_key(case["case"], method, 1))
            assert first["parent"]["parent_sha256"] == case["parent"]["sha256"]
            assert first["parent"]["handoff_index"] == case["handoff"]["index"]
            for number in (2, 3):
                row = cont5.completed_row(results, plan_mod.hop_key(case["case"], method, number))
                before = cont5.completed_row(
                    results, plan_mod.hop_key(case["case"], method, number - 1)
                )
                assert row["parent"]["parent_sha256"] == before["output_sha256"]
                assert row["parent"]["parent"] == before["path"]


def test_a_changed_clip_stops_the_next_run_before_anything_is_made(world):
    results = world.finish()
    row = cont5.completed_row(results, "kaladin_full__today__h1")
    Path(row["path"]).write_bytes(b"something else")
    queued = len(world.graphs)
    with pytest.raises(cont5.Refused, match="has changed"):
        world.run()
    assert len(world.graphs) == queued


def test_a_failed_hop_keeps_the_others_and_its_own_chain_stops_there(world):
    world.bad.add("jasnah_portrait__today__h2")
    with pytest.raises(cont5.RunStopped):
        world.run()
    kept = world.made()
    assert "jasnah_portrait__today__h1" in kept
    with pytest.raises(cont5.JoinLook):
        world.run()
    world.look(run_mod.STAYS)
    world.run()
    made = world.made()
    assert kept <= made
    assert "jasnah_portrait__today__h3" not in made
    assert {"kaladin_full__today__h3", "staff_bearer__redraw__h3"} <= made
    assert run_mod.summary(world.plan, world.layout)["missing"] == [
        "jasnah_portrait__today__h2",
        "jasnah_portrait__today__h3",
    ]


def test_a_second_run_makes_nothing_again(world):
    world.finish()
    queued = len(world.graphs)
    world.study = world.new_study()
    world.run()
    assert len(world.graphs) == queued


@pytest.mark.parametrize(
    "aligned, used, source, edits",
    [
        ({}, True, "edit", 1),
        ({"kaladin_full__redraw__h1__edit": "not_applied"}, True, "edit2", 2),
        (
            {
                "kaladin_full__redraw__h1__edit": "not_applied",
                "kaladin_full__redraw__h1__edit2": "not_applied",
            },
            False,
            "",
            2,
        ),
    ],
)
def test_the_face_edit_is_retried_once_and_then_the_frame_stays(
    world, aligned, used, source, edits
):
    world.aligned = aligned
    results = world.finish()
    row = cont5.completed_row(results, "kaladin_full__redraw__h1")
    assert (row["correction"]["used"], row["correction"]["from"]) == (used, source)
    made = [s for s in world.made() if s.startswith("kaladin_full__redraw__h1__edit")]
    assert len(made) == edits
    if not used:
        inputs = world.layout.inputs
        name = run_mod.name_of
        assert (inputs / name(row["step_id"], "redrawn")).read_bytes() == (
            inputs / name(row["step_id"], "handoff")
        ).read_bytes()


def test_with_no_face_found_the_hops_run_uncorrected_and_say_so(world):
    world.faces = []
    for path in (world.layout.root / "handoffs").glob("*__redraw__*.json"):
        path.unlink()
    world.study = world.new_study()
    results = world.finish()
    assert not [s for s in world.made() if "__redraw__" in s and "__edit" in s]
    row = cont5.completed_row(results, "adolin_half__redraw__h3")
    assert row["correction"]["used"] is False and "no face" in row["correction"]["reason"]


# ------------------------------------------------------------------ part B


def test_the_second_motion_clip_waits_for_the_look(world):
    with pytest.raises(cont5.JoinLook):
        world.run()
    assert "adolin_half__b1" in world.made()
    assert not {"jasnah_portrait__b2", "adolin_half__b2c"} & world.made()
    assert (world.layout.look / "first_motion_clip.png").is_file()


@pytest.mark.parametrize(
    "decision, made, not_made",
    [
        (run_mod.STAYS, "jasnah_portrait__b2", "adolin_half__b2c"),
        (run_mod.RETURNS, "adolin_half__b2c", "jasnah_portrait__b2"),
    ],
)
def test_the_look_chooses_the_second_motion_clip(world, decision, made, not_made):
    world.finish(decision)
    assert made in world.made() and not_made not in world.made()
    assert (
        len(
            [
                s
                for s in world.made()
                if s.startswith(made.split("__")[0]) and s.endswith(("__b1", "__b2", "__b2c"))
            ]
        )
        >= 1
    )
    assert run_mod.summary(world.plan, world.layout)["missing"] == []
    with pytest.raises(cont5.Refused, match="already recorded"):
        world.look(run_mod.STAYS)


# ------------------------------------------------------------------ sittings


def _encode(segments, target, _fps):
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(json.dumps([[str(p), a, b] for p, a, b in segments]).encode())


def _build(world: _World, part: str) -> tuple[dict, dict]:
    sittings_mod.build_part(world.plan, world.layout, part, world.results(), encode=_encode)
    root = world.layout.root
    spec = json.loads((root / f"sitting_{part}" / "rating_set.json").read_text(encoding="utf-8"))
    key = json.loads((root / f"keys_{part}" / "key.json").read_text(encoding="utf-8"))["key"]
    return spec, key


def test_part_a_is_one_item_a_picture_with_the_three_methods_shuffled(world):
    world.finish()
    spec, key = _build(world, "a")
    assert len(spec["items"]) == 4
    assert [len(item["clips"]) for item in spec["items"]] == [3, 3, 3, 3]
    assert {item["case_id"] for item in key.values()} == set(PICTURES)
    orders = [tuple(c["method"] for c in item["clips"].values()) for item in key.values()]
    assert all(sorted(order) == sorted(plan_mod.METHODS) for order in orders)
    assert len(set(orders)) > 1
    assert sittings_mod.leak_problems(world.layout.root / "sitting_a") == []
    assert [c["criterion_id"] for c in spec["criteria"]] == ["identity", "joins", "movement"]


def test_a_part_a_clip_is_the_parents_end_and_each_hop_up_to_the_next_start(world):
    results = world.finish()
    method = "bernini_hold"
    segments = sittings_mod.part_a_segments(world.plan, results, "adolin_half", method)
    case = plan_mod.case_of(world.plan, "adolin_half")
    end = case["handoff"]["index"] + 1
    assert segments[0][1:] == (end - 16, end)
    # the fake clips have 10 readable frames, so the next hop starts at index 9
    assert [s[1:] for s in segments[1:]] == [(5, READABLE), (5, READABLE), (5, None)]
    assert segments[3][0].stem == plan_mod.hop_key("adolin_half", method, 3)
    cuts = sittings_mod.chain_filter([(61, 77), (5, None)], 48)
    assert "[0:v]trim=start_frame=61:end_frame=77," in cuts
    assert "[1:v]trim=start_frame=5,setpts" in cuts
    assert cuts.endswith("[s0][s1]concat=n=2:v=1:a=0[out]")


@pytest.mark.parametrize("decision, items", [(run_mod.STAYS, [1, 1]), (run_mod.RETURNS, [2])])
def test_part_b_is_its_own_sitting(world, decision, items):
    world.finish(decision)
    spec, _key = _build(world, "b")
    assert [len(item["clips"]) for item in spec["items"]] == items
    assert [c["criterion_id"] for c in spec["criteria"]] == ["identity", "joins", "place"]
    assert sittings_mod.leak_problems(world.layout.root / "sitting_b") == []


def test_a_leaking_word_is_found(world):
    world.finish()
    spec, _key = _build(world, "a")
    spec["instructions"] = "Clip A is today's."
    (world.layout.root / "sitting_a" / "rating_set.json").write_text(json.dumps(spec))
    assert sittings_mod.leak_problems(world.layout.root / "sitting_a") == ["the spec says 'today'"]


def test_the_key_stays_shut_until_every_answer_is_in(world):
    world.finish()
    spec, _key = _build(world, "a")
    (world.layout.root / "keys_a" / "key.json").unlink()
    found = sittings_mod.read_part(world.layout, world.plan, "a")
    assert len(found["unanswered"]) == 36 and found["rated"] == []
    result = sittings_mod.verdict(world.plan, found, None)
    assert result["result"] == "incomplete" and "methods" not in result
    assert sittings_mod.read_part(world.layout, world.plan, "b") is None
    with pytest.raises(sittings_mod.SittingRefused, match="never rebuilt"):
        sittings_mod.build_part(world.plan, world.layout, "a", world.results(), encode=_encode)


def test_answers_are_joined_to_the_key_by_item_and_clip(world):
    world.finish()
    spec, key = _build(world, "a")
    answers = []
    for item in spec["items"]:
        for clip in item["clips"]:
            method = key[item["item_id"]]["clips"][clip["clip_id"]]["method"]
            identity = "95_or_more" if method == "bernini_hold" else "85_to_94"
            values = {"identity": identity, "joins": "yes", "movement": "partly"}
            answers.append(
                {"item_id": item["item_id"], "clip_id": clip["clip_id"], "values": values}
            )
    path = world.layout.root / "sitting_a" / spec["result"]["path"]
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"task_id": spec["task_id"], "answers": answers}))
    result = sittings_mod.verdict(
        world.plan, sittings_mod.read_part(world.layout, world.plan, "a"), None
    )
    assert result["methods"]["bernini_hold"]["result"] == "passes"
    assert result["methods"]["bernini_hold"]["against_today"]["better"] is True
    assert result["statements"] == ["bernini_hold is better than today's Continue"]
    assert result["qualified"] is False


# ------------------------------------------------------------------ the verdict rule


def _rated(identity: dict[str, list[str]], **changes) -> dict[str, Any]:
    rated = []
    for method, answers in identity.items():
        for picture, answer in zip(PICTURES, answers, strict=True):
            entry = {
                "case_id": picture,
                "method": method,
                "corrected_hops": changes.get("corrected", {}).get(picture, 3),
                "values": {
                    "identity": answer,
                    "joins": changes.get("joins", "yes"),
                    "movement": changes.get("movement", {}).get((method, picture), "yes"),
                },
            }
            rated.append(entry)
    return {"unanswered": [], "rated": rated}


TOP, HIGH, LOW = "95_or_more", "85_to_94", "70_to_84"


def test_top_answers_on_both_sides_are_a_tie_not_a_win(plan):
    part = _rated({m: [TOP] * 4 for m in plan_mod.METHODS})
    result = sittings_mod.verdict(plan, part, None)
    assert result["methods"]["redraw"]["against_today"]["better"] is False
    assert result["statements"] == [
        "today's Continue passes: nothing needs building for identity",
        "redraw passes but is not shown to be better",
        "bernini_hold passes but is not shown to be better",
    ]


def test_better_needs_three_pictures_higher_and_none_lower(plan):
    today = [LOW] * 4
    part = _rated({"today": today, "redraw": [TOP, TOP, TOP, LOW], "bernini_hold": [TOP] * 4})
    methods = sittings_mod.verdict(plan, part, None)["methods"]
    assert methods["redraw"]["against_today"]["better"] is True
    assert methods["redraw"]["result"] == "does not pass"  # one is under 85%
    part = _rated(
        {"today": [LOW, LOW, LOW, TOP], "redraw": [TOP, TOP, TOP, HIGH], "bernini_hold": today}
    )
    methods = sittings_mod.verdict(plan, part, None)["methods"]
    assert methods["redraw"]["against_today"] == {
        "higher_on": 3,
        "lower_on": 1,
        "compared": 4,
        "better": False,
    }


def test_a_bad_movement_or_join_stops_a_pass(plan):
    top = {m: [TOP] * 4 for m in plan_mod.METHODS}
    part = _rated(top, movement={("bernini_hold", "adolin_half"): "no"})
    methods = sittings_mod.verdict(plan, part, None)["methods"]
    assert methods["bernini_hold"]["result"] == "does not pass"
    assert methods["today"]["result"] == "passes"
    methods = sittings_mod.verdict(plan, _rated(top, joins="partly"), None)["methods"]
    assert methods["today"]["result"] == "does not pass"


def test_a_redraw_clip_counts_only_when_two_of_its_hops_were_corrected(plan):
    top = {m: [TOP] * 4 for m in plan_mod.METHODS}
    part = _rated(top, corrected={"kaladin_full": 1})
    redraw = sittings_mod.verdict(plan, part, None)["methods"]["redraw"]
    assert redraw["not_counted"] == ["kaladin_full"] and redraw["result"] == "passes"
    part = _rated(top, corrected={"kaladin_full": 0, "adolin_half": 1})
    redraw = sittings_mod.verdict(plan, part, None)["methods"]["redraw"]
    assert redraw["result"].startswith("not tested")


def test_a_clip_that_was_never_made_counts_against_its_method(plan):
    part = _rated({m: [TOP] * 4 for m in plan_mod.METHODS})
    part["rated"] = [
        e
        for e in part["rated"]
        if not (e["method"] == "bernini_hold" and e["case_id"] in PICTURES[:2])
    ]
    methods = sittings_mod.verdict(plan, part, None)["methods"]
    assert methods["bernini_hold"]["result"] == "does not pass"


# ------------------------------------------------------------------ the command line


def test_run_needs_the_frozen_digest(capsys):
    assert cli.main(["run", "--plan-digest", "0" * 64]) == cli.EXIT_REFUSED
    assert "--plan-digest must be" in capsys.readouterr().out


def test_a_changed_source_is_refused(world):
    paths = plan_mod.check_sources(
        world.plan, world.cont3, world.cont5_run, world.drivers, world.face_model
    )
    assert "partb/adolin_half" in paths
    parent = world.plan["part_b"]["parents"][0]
    (world.cont5_run / parent["run_file"]).write_bytes(b"other")
    world.face_model.unlink()
    with pytest.raises(plan_mod.SourceRefused) as caught:
        plan_mod.check_sources(
            world.plan, world.cont3, world.cont5_run, world.drivers, world.face_model
        )
    assert len(caught.value.problems) == 2
