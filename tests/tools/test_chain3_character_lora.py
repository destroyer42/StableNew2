"""CHAIN-3: the people file, the two arms' graphs, the turn order, the canary, resuming, the sitting and the verdict.

No GPU, no ComfyUI and no ffmpeg; every person, picture, model and LoRA file is made up in ``tmp_path``.
"""

from __future__ import annotations

import copy
import functools
import io
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from tests.tools.test_cont5_identity import _Client, _Runtime, _Sampler
from tools.qualification.chain3_character_lora import __main__ as cli
from tools.qualification.chain3_character_lora import plan as plan_mod
from tools.qualification.chain3_character_lora import run as run_mod
from tools.qualification.chain3_character_lora import sittings as sittings_mod
from tools.qualification.cont5_identity import run as cont5
from tools.qualification.cont6_three_in_a_row import plan as cont6_plan

pytestmark = pytest.mark.tool_nightly

SIZE, FRAMES = (48, 80), 9
ROLES = ("diffusion_models", "loras", "text_encoders", "vae")


def _png(value: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", SIZE, (value, value, value)).save(buffer, format="PNG")
    return buffer.getvalue()


class _FakeClient(_Client):
    """Saves small frames; a clip with a character LoRA is ``world.shift`` grey levels brighter."""

    def get_history(self, prompt_id):
        history = super().get_history(prompt_id)
        for output in history[prompt_id]["outputs"].values():
            del output["images"][FRAMES:]
        return history

    def download_view(self, filename, target, **_kwargs):
        graph = self.world.graphs[filename.split("_")[1]]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_png(100 + (self.world.shift if set(graph) & {"100", "200"} else 0)))


class _FakeRuntime(_Runtime):
    folders: dict[str, list[Path]] = {}

    def __init__(self, layout, models_root, *, port):
        super().__init__()
        self.models_root = models_root

    def prepare(self):
        own = {role: [self.models_root / role] for role in ("loras", "diffusion_models")}
        return {role: self.folders[role] + own.get(role, []) for role in self.folders}

    def command(self, profile):
        return ["comfy", profile]


class _World:
    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.tmp, self.root = tmp_path, tmp_path / "run"
        self.graphs: dict[str, Any] = {}
        self.shift, self.stop_at, self.bad = 5, "", set()
        self.plan = plan_mod.load_plan()
        self.plan["sizes"] = [list(SIZE)]
        self.plan["run"]["min_free_gb"] = 0
        for arm in self.plan["arms"].values():
            arm["frames"] = FRAMES
        for pin in self.plan["models"].values():
            path = tmp_path / "models" / pin["role"] / pin["filename"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(pin["filename"], encoding="utf-8")
            pin.update(size=path.stat().st_size, sha256=plan_mod.file_sha256(path))
        self.plan_file = tmp_path / "plan.json"
        self.plan_file.write_text(json.dumps(self.plan), encoding="utf-8")
        self.people_file = tmp_path / "people.json"
        monkeypatch.setattr(
            _FakeRuntime, "folders", {role: [tmp_path / "models" / role] for role in ROLES}
        )
        monkeypatch.setattr(cont5, "Runtime", _FakeRuntime)
        monkeypatch.setattr(cont5.graphs_mod, "graph_problems", lambda *_a: [])  # no real ComfyUI
        monkeypatch.setattr(cli, "active_jobs", lambda _db: 0)

        def frames(_path, _size):
            return np.zeros((FRAMES, SIZE[1], SIZE[0], 3), dtype=np.uint8)

        monkeypatch.setattr(run_mod, "Study", functools.partial(run_mod.Study, frames=frames))

        def encode(folder, _fps, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(target.name.encode())
            return target

        def log(line):
            if self.stop_at and line.startswith(f"{self.stop_at}: attempt"):
                raise cont5.RunStopped("stopped by the test")

        def study(*args, **kwargs):
            kwargs["log"] = log
            return real(
                *args,
                **kwargs,
                client_factory=lambda _url: _FakeClient(self),
                sampler_factory=lambda _pid: _Sampler(),
                probe=lambda path: {
                    "width": SIZE[0],
                    "height": SIZE[1],
                    "frames": 3 if path.stem in self.bad else FRAMES,
                },
                encode=encode,
                sleep=lambda _seconds: None,
                vram_probe=lambda: 100,
            )

        real = cont5.run_study
        monkeypatch.setattr(cont5, "run_study", study)

    def file(self, name: str, data: bytes) -> dict[str, str]:
        path = self.tmp / "people" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        return {"path": f"people/{name}", "sha256": plan_mod.file_sha256(path)}

    def person(self, n: int, *halves: str) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "id": f"p{n}",
            "trigger": f"word{n}",
            "start_picture": self.file(f"start{n}.png", _png(10 + n)),
            "original_picture": self.file(f"original{n}.png", _png(40 + n)),
        }
        if halves:
            entry["loras"] = {
                half: {
                    **self.file(f"{half}{n}.safetensors", f"{half} {n}".encode()),
                    "strength": 1.0,
                }
                for half in halves
            }
        return entry

    def write(self, *people: dict[str, Any]) -> None:
        data = {"schema": plan_mod.PEOPLE_SCHEMA, "people": list(people)}
        self.people_file.write_text(json.dumps(data), encoding="utf-8")

    def people(self) -> list[dict[str, Any]]:
        return plan_mod.load_people(self.people_file, self.plan)

    def cli(self, *words: str) -> int:
        if words[0] == "run":
            words = (*words, "--plan-digest", plan_mod.run_digest(self.plan, self.people()))
        base = ["--plan", str(self.plan_file), "--people", str(self.people_file)]
        return cli.main([*words, *base, "--root", str(self.root)])

    def results(self) -> dict[str, Any]:
        layout = cont5.Layout(self.root)
        return cont5.load_results(layout, plan_mod.run_digest(self.plan, self.people()))

    def made(self) -> list[str]:
        return [r["step_id"] for r in self.results()["rows"] if r["status"] == "completed"]


@pytest.fixture
def world(tmp_path, monkeypatch) -> _World:
    return _World(tmp_path, monkeypatch)


# ------------------------------------------------------------------ the plan and the people file


def test_the_plan_is_forty_eight_clips_with_its_own_seeds(world):
    world.write(*(world.person(n, "low") for n in range(1, 9)))
    jobs = run_mod.clips_of(world.plan, world.people())
    assert len(jobs) == len({j.step_id for j in jobs}) == 48
    plan = plan_mod.load_plan()
    seeds = [seed for row in plan["seeds"] for seed in row]
    assert len(set(seeds)) == 24 and plan["warm_up_seed"] not in seeds
    assert run_mod.moved_on(plan) == ""


def test_the_marks_are_cont6s_shares_of_eight():
    old, new = cont6_plan.load_plan()["verdict"], plan_mod.load_plan()["verdict"]
    for mark in ("identity_top_min", "join_yes_min", "better_min_higher"):
        assert new[mark] / 8 == old[mark] / 4
    assert new["identity_forbidden"] == old["identity_forbidden"]


def test_the_sizes_are_the_products():
    from src.video.workflow_catalog_wan_a14b import WAN_A14B_ASPECT_TARGETS

    assert plan_mod.load_plan()["sizes"] == [list(size) for size in WAN_A14B_ASPECT_TARGETS]


def test_a_person_without_a_lora_is_reported_and_only_in_the_today_arm(world, capsys):
    world.write(world.person(1, "low"), world.person(2))
    assert world.cli("check") == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "p2: today arm only" in out and "NOTE: the lora arm has 1 people" in out
    jobs = run_mod.clips_of(world.plan, world.people())
    assert {j.method for j in jobs if j.picture == "p2"} == {"today"}
    assert len(jobs) == 9
    for person in world.people():
        for lora in person["loras"].values():
            assert lora["sha256"] in out


def test_a_problem_in_the_people_file_is_refused_by_name(world, capsys):
    one, two, three = world.person(1, "low"), world.person(2, "low"), world.person(3, "low")
    two["loras"] = copy.deepcopy(one["loras"])
    three["loras"]["low"]["path"] = "people/gone.safetensors"
    three["start_picture"]["sha256"] = "0" * 64
    world.write(one, two, three)
    assert world.cli("check") == cli.EXIT_REFUSED
    out = capsys.readouterr().out
    assert "p2: its LoRA is the file of p1" in out
    assert "p3: low-noise LoRA" in out and "is missing" in out
    assert "p3: start picture" in out and "has changed" in out


def test_a_missing_sha_is_shown_and_a_strength_outside_the_apps_range_refused(world, capsys):
    one = world.person(1, "low")
    sha = one["start_picture"].pop("sha256")
    one["loras"]["low"]["strength"] = 1.5
    world.write(one)
    assert world.cli("plan") == cli.EXIT_REFUSED
    out = capsys.readouterr().out
    assert sha in out and "strength must be" in out


def test_a_people_file_inside_the_repository_is_refused():
    with pytest.raises(plan_mod.SourceRefused):
        plan_mod.load_people(plan_mod.PLAN_FILE, plan_mod.load_plan())


def test_the_digest_covers_the_people_but_not_where_their_files_lie(world):
    world.write(world.person(1, "low"))
    people = world.people()
    before = plan_mod.run_digest(world.plan, people)
    people[0]["start_picture"]["path"] = "elsewhere.png"
    assert plan_mod.run_digest(world.plan, people) == before
    people[0]["loras"]["low"]["strength"] = 0.8
    assert plan_mod.run_digest(world.plan, people) != before


def test_the_expected_time_counts_the_arm_changes():
    plan = plan_mod.load_plan()
    times = plan["times"]
    start = times["start_seconds"] + times["warm_up_seconds"]
    found = plan_mod.expected_seconds(plan, ["today", "lora", "lora"])
    assert found == start + 2 * times["same_arm_seconds"] + times["arm_change_seconds"]


# ------------------------------------------------------------------ the graphs and the order


@pytest.mark.parametrize("halves", [("low",), ("high", "low")])
def test_the_two_arms_differ_only_in_the_lora_node_by_node(world, halves):
    world.write(world.person(1, *halves))
    people = world.people()
    study = run_mod.Study(world.plan, people, cont5.Layout(world.root))
    jobs = {j.step_id: j for j in run_mod.clips_of(world.plan, people)}
    for hop in plan_mod.HOPS:
        today_key, lora_key = (plan_mod.hop_key("p1", arm, hop) for arm in plan_mod.ARMS)
        today = study.build(study.view, jobs[today_key])
        lora = study.build(study.view, jobs[lora_key])
        added = {run_mod.LORA_NODE[half] for half in halves}
        assert set(lora) - set(today) == added and set(today) <= set(lora)
        for half in halves:
            node = lora[run_mod.LORA_NODE[half]]["inputs"]
            assert node["lora_name"] == plan_mod.lora_name(people[0], half)
            assert node["strength_model"] == 1.0
            speed = today[node["model"][0]]["inputs"]["lora_name"]
            assert speed == world.plan["models"][run_mod.SPEED_LORA[half]]["filename"]
        # take the LoRA out again: what is left is the today arm but for its own file names
        for node in lora.values():
            for name, value in node["inputs"].items():
                if isinstance(value, list) and value[0] in added:
                    node["inputs"][name] = lora[value[0]]["inputs"]["model"]
        rest = {key: node for key, node in lora.items() if key not in added}
        assert json.loads(json.dumps(rest).replace(lora_key, today_key)) == today
        assert "word1, The person" in json.dumps(today)


def test_the_arms_take_turns_after_one_warm_up(world):
    world.write(world.person(1), world.person(2, "low"), world.person(3, "low"))
    steps = run_mod.steps_of(world.plan, world.people())
    assert steps[0].step_id == plan_mod.WARM_UP
    assert [s.step_id for s in steps].count(plan_mod.WARM_UP) == 1
    pairs = [(steps[i].method, steps[i + 1].method) for i in range(1, 13, 2)]
    assert pairs == [("today", "lora"), ("lora", "today")] * 3
    assert {s.picture for s in steps[13:]} == {"p1"}


# ------------------------------------------------------------------ the run


def test_the_canary_comes_first_and_its_clips_are_kept(world, capsys):
    world.write(world.person(1, "low"), world.person(2))
    assert world.cli("run") == cli.EXIT_REFUSED
    assert "run --canary first" in capsys.readouterr().out
    assert world.cli("run", "--canary") == cli.EXIT_OK
    pair = ["warmup", "p1__today__h1", "p1__lora__h1"]
    assert world.made() == pair
    assert f'"percent": {round(5 / 255 * 100, 3)}' in capsys.readouterr().out
    assert world.cli("run") == cli.EXIT_OK
    assert world.made()[:3] == pair and len(world.made()) == 10
    assert len(world.graphs) == 10


def test_a_lora_that_changes_nothing_stops_at_the_canary(world, capsys):
    world.shift = 0
    world.write(world.person(1, "low"))
    assert world.cli("run", "--canary") == cli.EXIT_NO_CHANGE
    assert world.cli("run") == cli.EXIT_REFUSED
    assert "changed nothing" in capsys.readouterr().out
    assert len(world.made()) == 3


def test_a_later_persons_idle_lora_ends_only_that_chain(world):
    world.write(world.person(1, "low"), world.person(2, "low"))
    assert world.cli("run", "--canary") == cli.EXIT_OK
    world.shift = 0
    assert world.cli("run") == cli.EXIT_INCOMPLETE
    people = world.people()
    found = run_mod.summary(world.plan, people, cont5.Layout(world.root))
    assert found["missing"] == ["p2__lora__h2", "p2__lora__h3"]
    assert [p["changes_the_clip"] for p in found["first_clip_differences"]] == [True, False]


def test_nobody_with_a_lora_has_no_canary_and_still_runs(world):
    world.write(world.person(1))
    assert world.cli("run", "--canary") == cli.EXIT_REFUSED
    assert world.cli("run") == cli.EXIT_OK


def test_a_stopped_run_goes_on_where_it_stopped(world):
    world.write(world.person(1, "low"))
    assert world.cli("run", "--canary") == cli.EXIT_OK
    world.stop_at = "p1__today__h2"
    assert world.cli("run") == cli.EXIT_STOPPED
    before = world.made()
    assert before[-1] == "p1__lora__h2"
    world.stop_at = ""
    assert world.cli("run") == cli.EXIT_OK
    assert world.made()[: len(before)] == before
    assert sorted(world.made()) == sorted(set(world.made())) and len(world.made()) == 7
    rows = {r["step_id"]: r for r in world.results()["rows"]}
    assert rows["p1__today__h2"]["cold"] and not rows["p1__today__h3"]["cold"]
    for arm in plan_mod.ARMS:
        for hop in (2, 3):
            parent = rows[plan_mod.hop_key("p1", arm, hop)]["parent"]["parent_sha256"]
            assert parent == rows[plan_mod.hop_key("p1", arm, hop - 1)]["output_sha256"]


def test_a_changed_parent_stops_the_next_run(world, capsys):
    world.write(world.person(1, "low"))
    assert world.cli("run", "--canary") == cli.EXIT_OK
    Path(world.results()["rows"][1]["path"]).write_bytes(b"other")
    assert world.cli("run") == cli.EXIT_REFUSED
    assert "has changed since it was made" in capsys.readouterr().out


def test_a_wrong_digest_is_refused(world):
    world.write(world.person(1))
    base = ["--plan", str(world.plan_file), "--people", str(world.people_file)]
    root = ["--root", str(world.root), "--plan-digest", "0"]
    assert cli.main(["run", *base, *root]) == cli.EXIT_REFUSED
    assert not world.graphs


def test_a_changed_default_is_refused_only_before_the_first_clip(world, monkeypatch, capsys):
    world.write(world.person(1, "low"))
    monkeypatch.setattr(run_mod, "moved_on", lambda _plan: "moved")
    assert world.cli("check") == cli.EXIT_REFUSED
    monkeypatch.setattr(run_mod, "moved_on", lambda _plan: "")
    assert world.cli("run", "--canary") == cli.EXIT_OK
    monkeypatch.setattr(run_mod, "moved_on", lambda _plan: "moved")
    assert world.cli("run") == cli.EXIT_OK
    assert "goes on as it began" in capsys.readouterr().out


# ------------------------------------------------------------------ the sitting and the verdict


def test_the_sitting_is_blind_and_its_key_opens_only_when_all_is_answered(world, capsys):
    world.write(world.person(1, "low"), world.person(2))
    world.cli("run", "--canary")
    assert world.cli("sitting") == cli.EXIT_REFUSED  # clips are missing
    world.cli("run")
    people, results, cuts = world.people(), world.results(), []

    def encode(segments, target, _fps):
        cuts.append(segments)
        target.write_bytes(b"clip")

    layout = cont5.Layout(world.root)
    built = sittings_mod.build(world.plan, people, layout, results, encode=encode)
    assert (built["items"], built["clips"]) == (2, 3)
    sitting = world.root / "sitting_a"
    assert sittings_mod.leak_problems(sitting, people) == []
    for segments in cuts:
        assert [first for _path, first, _end in segments] == [0, 1, 1]
        assert segments[0][2] is not None and segments[-1][2] is None
    capsys.readouterr()
    assert world.cli("read") == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["result"] == "incomplete"

    spec = json.loads((sitting / "rating_set.json").read_text(encoding="utf-8"))
    values = {"identity": "95_or_more", "joins": "yes", "movement": "yes"}
    answers = [
        {"item_id": item["item_id"], "clip_id": clip["clip_id"], "values": values}
        for item in spec["items"]
        for clip in item["clips"]
    ]
    target = sitting / spec["result"]["path"]
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps({"answers": answers}), encoding="utf-8")
    assert world.cli("read") == cli.EXIT_OK
    arms = json.loads(capsys.readouterr().out)["arms"]
    assert (arms["today"]["people"], arms["lora"]["people"]) == (2, 1)

    (sitting / "clips" / "p1_lora.mp4").write_bytes(b"x")
    assert len(sittings_mod.leak_problems(sitting, people)) == 2


def _verdict(today: list[str], lora: list[str], **changes: str) -> dict[str, Any]:
    rated = [
        {
            "case_id": f"p{n}",
            "method": arm,
            "values": {"identity": identity, "joins": "yes", "movement": "yes", **changes},
        }
        for arm, answers in (("today", today), ("lora", lora))
        for n, identity in enumerate(answers)
    ]
    return sittings_mod.verdict(plan_mod.load_plan(), {"unanswered": [], "rated": rated})


TOP, NEXT, LOW = "95_or_more", "85_to_94", "70_to_84"


def test_six_of_eight_passes_and_five_does_not():
    found = _verdict([TOP] * 5 + [NEXT] * 3, [TOP] * 6 + [NEXT] * 2)
    assert found["arms"]["today"]["result"] == "does not pass"
    assert found["arms"]["lora"]["result"] == "passes"
    assert found["arms"]["lora"]["against_today"]["better"] is False
    assert _verdict([TOP] * 7 + [LOW], [])["arms"]["today"]["result"] == "does not pass"
    assert _verdict([TOP] * 8, [], movement="no")["arms"]["today"]["result"] == "does not pass"


def test_better_needs_six_higher_and_none_lower():
    found = _verdict([NEXT] * 6 + [TOP] * 2, [TOP] * 8)
    assert found["arms"]["lora"]["against_today"]["better"] is True
    assert "better than today's; rests on 8 people" in " ".join(found["statements"])
    found = _verdict([NEXT] * 6 + [TOP] * 2, [TOP] * 7 + [NEXT])
    assert found["arms"]["lora"]["against_today"]["better"] is False


def test_one_person_is_never_evidence_for_eight():
    found = _verdict([TOP] * 8, [TOP])
    assert found["arms"]["lora"]["result"] == "not tested: 1 of 8 people is too few"
    text = " ".join(found["statements"])
    assert "rests on 8 people" in text and "rests on 1 people" in text
    assert found["qualified"] is False
