"""CONT-3-HARNESS: the screen's plan and digest, staged suites, dry run, run driver, rating clips, sittings and verdict.

Hermetic and GPU-free: synthetic pictures stand in for the owner's, ``eval_suite_acceptance.main`` is replaced by a fake that
writes what a finished stage leaves, and the offline compile and the executor run through the real controller and runner with
the fake Comfy backend the sequence tests use. Nothing starts or contacts ComfyUI, Forge or the app.
"""

from __future__ import annotations

import copy
import io
import json
import re
import uuid
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from src.video.sequence_ledger import read_ledger
from src.video.video_eval_rating_task import apply_answers, load_rating_specs, validate_spec
from src.video.video_eval_suite import SUITE_SCHEMA_V3, load_eval_suite
from tests.pipeline.test_pr_vid_seq_330_runner import FakeComfy, _runner, needs_ffmpeg
from tools.acceptance import eval_suite_acceptance as headless
from tools.qualification.cont3_svi_ref import __main__ as cli
from tools.qualification.cont3_svi_ref import plan as plan_mod
from tools.qualification.cont3_svi_ref import sittings, stages, verdict

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "work_packages" / "CONT-3_svi_identity_reference_screen.md"
FULL_DIGEST = "161f873a798cb4d919f9ee32bc387f0f773dfc57e41788a40a027518539de719"


def _png(pixels: np.ndarray) -> bytes:
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="PNG")
    return out.getvalue()


# Noise is slow to encode, and the harness saves these pictures again (crops, lead frames). So only a patch is noise;
# the sizes stay the plan's. Every test uses the same pictures, so each is encoded once per test process.
_PATCH = 128


@cache
def _noise_png(seed: int, size: tuple[int, int]) -> bytes:
    pixels = np.full((size[1], size[0], 3), 128, dtype=np.uint8)
    top, left = (size[1] - _PATCH) // 2, (size[0] - _PATCH) // 2  # centred, so a crop keeps it
    pixels[top : top + _PATCH, left : left + _PATCH] = np.random.default_rng(seed).integers(
        0, 255, (_PATCH, _PATCH, 3), dtype=np.uint8
    )
    return _png(pixels)


@cache
def _frame_png(index: int, level: int) -> bytes:
    noise = np.random.default_rng(index).integers(-level, level + 1, (_PATCH, _PATCH, 3))
    frame = np.full((832, 480, 3), 128, dtype=np.uint8)
    frame[:_PATCH, :_PATCH] = np.clip(128 + noise, 0, 255)
    return _png(frame)


def _picture(path: Path, seed: int, size: tuple[int, int] = (600, 900)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_noise_png(seed, size))
    return path


class World:
    """A plan with synthetic originals whose hashes the plan names, so the real code paths run on files that exist."""

    def __init__(self, tmp_path: Path, cases: int = 3, frames: int | None = None) -> None:
        self.tmp = tmp_path
        self.plan = plan_mod.load_plan()
        self.plan["cases"] = self.plan["cases"][:cases]
        for number, case in enumerate(self.plan["cases"]):
            original = _picture(tmp_path / "originals" / f"o{number}.png", number)
            case["original_sha256"] = plan_mod.file_sha256(original)
            case["crop_480x832_sha256"] = plan_mod.crop_to_png(
                original, tmp_path / "expected" / f"{case['case']}.png", self.plan["size"]
            )
        if frames is not None:
            for arm in self.plan["arms"].values():
                arm["segments"] = [[name, frames, rule] for name, _count, rule in arm["segments"]]
        self.digest = plan_mod.plan_digest(self.plan)
        self.sources = {
            item.case_id: item
            for item in plan_mod.prepare_sources(
                self.plan, tmp_path / "sources", None, [tmp_path / "originals"]
            )
        }

    def parent_frames(self, count: int = 20) -> list[str]:
        """Frames whose last eight get steadily sharper, so the sharpest is the last one."""

        folder = self.tmp / "parent_frames"
        folder.mkdir(exist_ok=True)
        paths = []
        for index in range(count):
            level = 4 if index < count - 8 else 4 + 30 * (index - (count - 9))
            path = folder / f"f{index:03d}.png"
            path.write_bytes(_frame_png(index, level))
            paths.append(str(path))
        return paths


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _doc_block() -> dict[str, Any]:
    text = DOC.read_text(encoding="utf-8")
    block = text.split("<!-- cont3-plan:begin -->")[1].split("<!-- cont3-plan:end -->")[0]
    return json.loads(block.split("```json")[1].split("```")[0])


# ------------------------------------------------------------------ the plan and its digest


def test_the_plan_the_harness_holds_is_the_block_in_the_work_package_and_has_its_digest() -> None:
    plan = plan_mod.load_plan()
    text = DOC.read_text(encoding="utf-8")

    assert plan == _doc_block()  # the doc and the harness cannot drift apart
    assert plan_mod.plan_digest(plan) == FULL_DIGEST
    assert text.count(f"**Plan digest:** `{FULL_DIGEST}`") == 1
    assert f"-PlanDigest {FULL_DIGEST}" in text or f"--plan-digest {FULL_DIGEST}" in text


def test_the_digest_without_arm_c_is_its_own_and_drops_the_b_against_c_rule() -> None:
    plan = plan_mod.load_plan()
    trimmed = plan_mod.without_arm_c(plan)

    assert plan_mod.stages_of(plan) == ("parent", "A", "B", "C")
    assert plan_mod.stages_of(trimmed) == ("parent", "A", "B")
    assert "b_against_c" not in trimmed["pass_rule"]
    assert plan_mod.plan_digest(trimmed) != FULL_DIGEST
    assert f"`{plan_mod.plan_digest(trimmed)}`" in DOC.read_text(
        encoding="utf-8"
    )  # the doc states it
    assert plan_mod.plan_digest(plan) == FULL_DIGEST  # the original is not mutated
    assert (plan_mod.job_count(plan), plan_mod.job_count(trimmed)) == (32, 24)
    assert plan_mod.estimate_minutes(plan) == (
        179,
        208,
    )  # about 3 to 3.5 h, the work package's table


def test_one_changed_seed_or_prompt_changes_the_digest() -> None:
    plan = plan_mod.load_plan()
    seeded, worded = copy.deepcopy(plan), copy.deepcopy(plan)
    seeded["cases"][0]["seeds"]["hop1"] += 1
    worded["motions"]["hop1"] += "!"

    assert len({plan_mod.plan_digest(p) for p in (plan, seeded, worded)}) == 3


def test_the_arm_forms_come_from_the_plan() -> None:
    plan = plan_mod.load_plan()

    assert plan_mod.arm_form(plan, "A") == {
        "workflow_id": "wan22_i2v_a14b_4step_full_picture_v1",
        "workflow_version": "1.1.0",
        "frame_count": 81,
    }
    for stage in ("B", "C"):
        form = plan_mod.arm_form(plan, stage)
        assert (form["workflow_id"], form["workflow_version"]) == ("wan22_i2v_a14b_svi", "1.0.0")
        assert form["experimental_opt_in"] is True


# ------------------------------------------------------------------ sources


def test_a_source_is_found_by_its_hash_not_its_name_and_a_changed_one_is_refused(
    tmp_path: Path,
) -> None:
    world = World(tmp_path, cases=2)
    plan = world.plan
    labels = tmp_path / "labels.json"
    labels.write_text(
        json.dumps({"sources": [{"path": str(tmp_path / "originals" / "o0.png")}]}),
        encoding="utf-8",
    )
    found, missing = plan_mod.find_originals(plan, labels, [tmp_path / "originals"])
    assert set(found) == {c["case"] for c in plan["cases"]} and not missing

    (tmp_path / "originals" / "o1.png").write_bytes(b"not the picture")
    with pytest.raises(plan_mod.SourceRefused, match="no file with SHA-256"):
        plan_mod.prepare_sources(plan, tmp_path / "again", labels, [tmp_path / "originals"])

    wrong_crop = copy.deepcopy(plan)
    wrong_crop["cases"][0]["crop_480x832_sha256"] = "0" * 64
    _picture(tmp_path / "originals" / "o1.png", 1)  # restore
    with pytest.raises(plan_mod.SourceRefused, match="the plan names"):
        plan_mod.prepare_sources(wrong_crop, tmp_path / "wrong", labels, [tmp_path / "originals"])


def test_the_crop_is_480_by_832_and_repeatable(tmp_path: Path) -> None:
    original = _picture(tmp_path / "o.png", 5, (700, 700))

    first = plan_mod.crop_to_png(original, tmp_path / "a.png", (480, 832))
    second = plan_mod.crop_to_png(original, tmp_path / "b.png", (480, 832))

    assert first == second and Image.open(tmp_path / "a.png").size == (480, 832)


# ------------------------------------------------------------------ the suites


def test_every_stage_suite_follows_the_plans_segment_table(world: World, tmp_path: Path) -> None:
    plan = world.plan
    handoffs = stages.choose_handoffs(
        {
            "jobs": [
                {"case_id": c, "status": "completed", "frames": world.parent_frames()}
                for c in world.sources
            ]
        },
        tmp_path / "handoff",
    )[0]
    suites = {
        stage: load_eval_suite(
            stages.build_suite(plan, stage, world.sources, handoffs, tmp_path / "s")
        )
        for stage in plan_mod.stages_of(plan)
    }
    case = plan["cases"][0]["case"]
    seeds = plan["cases"][0]["seeds"]

    parent = suites["parent"].cases[0]
    assert suites["parent"].schema == SUITE_SCHEMA_V3 and not parent.is_sequence
    assert (parent.seed, parent.image_sha256) == (seeds["parent"], world.sources[case].crop_sha256)
    assert parent.prompt == f"{plan['cases'][0]['scene']} {plan['motions']['parent']}"

    for stage in ("A", "C"):  # hop 1 from the hand-off frame, hop 2 carries
        sequence = suites[stage].cases[0]
        assert sequence.image_sha256 == handoffs[case]["sha256"]
        assert [(s.frame_count, s.seed, s.anchor_image) for s in sequence.segments] == [
            (81, seeds["hop1"], None),
            (81, seeds["hop2"], None),
        ]
    b = suites["B"].cases[0]
    assert (
        b.image_sha256 == world.sources[case].crop_sha256
    )  # the reference pad is the original picture
    assert [(s.frame_count, s.seed) for s in b.segments] == [
        (17, seeds["throwaway"]),
        (81, seeds["hop1"]),
        (81, seeds["hop2"]),
    ]
    assert (
        b.segments[1].anchor_sha256 == handoffs[case]["sha256"]
        and b.segments[2].anchor_image is None
    )
    assert b.segments[0].prompt.endswith(plan["motions"]["throwaway"])
    assert [a.arm_id for a in suites["B"].arms] == ["b"] and suites["B"].arms[
        0
    ].requests_experimental
    assert not suites["A"].arms[0].requests_experimental


def test_a_case_whose_parent_failed_is_left_out_of_every_arm_stage(
    world: World, tmp_path: Path
) -> None:
    jobs = [
        {"case_id": c, "status": "completed", "frames": world.parent_frames()}
        for c in list(world.sources)[:-1]
    ] + [{"case_id": list(world.sources)[-1], "status": "failed", "frames": []}]

    handoffs, excluded = stages.choose_handoffs({"jobs": jobs}, tmp_path / "h")
    suite = load_eval_suite(
        stages.build_suite(world.plan, "A", world.sources, handoffs, tmp_path / "s")
    )

    assert list(excluded) == [list(world.sources)[-1]] and "failed" in next(iter(excluded.values()))
    assert [c.case_id for c in suite.cases] == list(world.sources)[:-1]
    assert not stages.stage_cases(world.plan, "parent", {}, {})


def test_the_handoff_is_the_sharpest_of_the_last_eight_with_sixteen_frames_before_it(
    world: World, tmp_path: Path
) -> None:
    frames = world.parent_frames(20)
    handoffs, _ = stages.choose_handoffs(
        {"jobs": [{"case_id": "x", "status": "completed", "frames": frames}]}, tmp_path / "h"
    )
    chosen = handoffs["x"]

    assert chosen["index"] == 19 and len(chosen["lead"]) == stages.LEAD_FRAMES
    assert plan_mod.file_sha256(Path(chosen["png"])) == chosen["sha256"]
    assert Path(chosen["lead"][-1]).read_bytes() == Path(chosen["png"]).read_bytes()
    short, excluded = stages.choose_handoffs(
        {"jobs": [{"case_id": "y", "status": "completed", "frames": frames[:10]}]}, tmp_path / "h2"
    )
    assert not short and "need 16" in excluded["y"]


# ------------------------------------------------------------------ dry run


def test_dry_run_prints_the_digest_and_compiles_every_stage_offline(
    world: World, tmp_path: Path, monkeypatch, capsys
) -> None:
    def forbidden(*_a, **_k):
        raise AssertionError("a dry run must not build a stack, preflight or probe the GPU")

    for name in ("_build_stack", "preflight", "_driver_gpu"):
        monkeypatch.setattr(headless.harness, name, forbidden)
    monkeypatch.setattr(plan_mod, "load_plan", lambda *_a: copy.deepcopy(world.plan))

    code = cli.main(
        [
            "--dry-run",
            "--workdir",
            str(tmp_path / "dry"),
            "--source-dir",
            str(tmp_path / "originals"),
            "--label-file",
            str(tmp_path / "none.json"),
            "--plan-digest",
            world.digest,
        ]
    )

    out = capsys.readouterr().out
    assert code == 0
    assert f"plan digest:          {world.digest}" in out and "matches this plan" in out
    assert "digest without arm C:" in out and "estimated GPU time:" in out
    for stage in ("parent", "A", "B", "C"):
        assert f"== stage {stage}" in out
    assert "The suite opts in to experimental workflows for arms: b" in out
    assert "wan22_i2v_a14b_svi 1.0.0" in out and "Seed 3001, 3201, 3301" in out
    assert "(no GPU used)" in out and "Not queueable" not in out


def test_dry_run_stops_when_a_source_picture_cannot_be_found(
    world: World, tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(plan_mod, "load_plan", lambda *_a: copy.deepcopy(world.plan))

    code = cli.main(
        ["--dry-run", "--workdir", str(tmp_path / "dry"), "--source-dir", str(tmp_path / "nowhere")]
    )

    out = capsys.readouterr().out
    assert code == cli.EXIT_REFUSED and "no file with SHA-256" in out
    assert "plan digest:" in out  # the plan and its digest print even without the pictures


# ------------------------------------------------------------------ the run driver


class FakeRunner:
    """Stands in for ``eval_suite_acceptance.main``: records the call and leaves the files a finished stage leaves."""

    def __init__(self, codes: dict[str, int] | None = None) -> None:
        self.calls: list[dict[str, str]] = []
        self.codes = codes or {}

    def __call__(self, argv: list[str]) -> int:
        options = dict(zip(argv[::2], argv[1::2], strict=True))
        suite = json.loads(Path(options["--suite"]).read_text(encoding="utf-8"))
        stage_dir = Path(options["--reports-dir"])
        run = stage_dir / "workspace" / "output" / "video_eval" / "r1"
        run.mkdir(parents=True)
        arm = suite["arms"][0]["arm_id"]
        jobs = [
            {"case_id": c["case_id"], "arm_id": arm, "job_id": uuid.uuid4().hex}
            for c in suite["cases"]
        ]
        (run / "run.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
        self.calls.append({**options, "arm": arm})
        return self.codes.get(arm, 0)


def _args(world: World, *extra: str, digest: str | None = None) -> Any:
    return cli.build_parser().parse_args(
        [
            "--run",
            "--plan-digest",
            digest or world.digest,
            "--workdir",
            str(world.tmp / "work"),
            "--source-dir",
            str(world.tmp / "originals"),
            *extra,
        ]
    )


@pytest.fixture
def driven(world: World, monkeypatch):
    monkeypatch.setattr(plan_mod, "load_plan", lambda *_a: copy.deepcopy(world.plan))
    closed: list[bool] = []

    class Repo:
        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(
        stages,
        "repository_readers",
        lambda _dir: (lambda _job: "completed", lambda _job: world.parent_frames(), Repo()),
    )
    return closed


def test_a_run_goes_through_the_headless_runner_stage_by_stage_from_the_parents_handoffs(
    world: World, driven, capsys
) -> None:
    runner = FakeRunner()

    code = cli.run_screen(_args(world), runner)

    assert code == 0 and [c["arm"] for c in runner.calls] == ["parent", "a", "b", "c"]
    for (
        call
    ) in runner.calls:  # a failed job never stops the next; every job has the 75 minute hang limit
        assert call["--consecutive-failure-limit"] == "0" and call["--job-timeout-minutes"] == "75"
    work = world.tmp / "work"
    handoffs = json.loads((work / "handoff" / "handoff.json").read_text(encoding="utf-8"))[
        "handoffs"
    ]
    suite_b = json.loads((work / "suites" / "B.suite.json").read_text(encoding="utf-8"))
    case = suite_b["cases"][0]
    assert case["segments"][1]["anchor_sha256"] == handoffs[case["case_id"]]["sha256"]
    summary = json.loads((work / "screen.json").read_text(encoding="utf-8"))
    assert summary["plan_digest"] == world.digest and set(summary["exit_codes"]) == {
        "parent",
        "A",
        "B",
        "C",
    }
    assert (work / "stages" / "A" / "stage.json").is_file()
    assert "--build-sittings" in capsys.readouterr().out


def test_a_run_refuses_a_wrong_digest_and_a_used_work_folder_before_anything_runs(
    world: World, driven
) -> None:
    runner = FakeRunner()
    assert cli.run_screen(_args(world, digest="0" * 64), runner) == cli.EXIT_REFUSED

    (world.tmp / "work").mkdir()
    (world.tmp / "work" / "old.txt").write_text("evidence", encoding="utf-8")
    assert cli.run_screen(_args(world), runner) == cli.EXIT_REFUSED
    assert runner.calls == []


def test_device_loss_after_the_parents_stops_the_screen_there(world: World, driven) -> None:
    runner = FakeRunner({"parent": 2})

    code = cli.run_screen(_args(world), runner)

    assert code == 2 and [c["arm"] for c in runner.calls] == ["parent"]


def test_dropping_arm_c_runs_three_stages_under_its_own_digest(world: World, driven) -> None:
    runner = FakeRunner()
    digest = plan_mod.plan_digest(plan_mod.without_arm_c(world.plan))

    assert cli.run_screen(_args(world, "--without-c", digest=digest), runner) == 0
    assert [c["arm"] for c in runner.calls] == ["parent", "a", "b"]
    assert cli.run_screen(_args(world, digest=digest), FakeRunner()) == cli.EXIT_REFUSED


def test_the_runner_stops_on_consecutive_failures_only_when_asked(tmp_path: Path) -> None:
    failed = {"label": "x", "status": "failed", "error": "boom", "wall_seconds": 5}

    never = headless.StopRules(consecutive_limit=0)
    assert [never.check(dict(failed)) for _ in range(4)] == [None] * 4
    default = headless.StopRules()
    assert (
        default.check(dict(failed)) is None
        and default.check(dict(failed))[1] == headless.EXIT_STOPPED
    )
    assert headless.build_parser().parse_args(["--suite", "s"]).consecutive_failure_limit == 2


# ------------------------------------------------------------------ the compiled arm B and its run


class PadComfy(FakeComfy):
    """The sequence tests' fake backend, also recording the reference-pad picture each dispatch would load."""

    def __init__(self) -> None:
        super().__init__()
        self.pads: list[bytes] = []

    def execute(self, pipeline: Any, request: Any):
        pad = request.stage_config["source_preparation"]["prepared_image_path"]
        self.pads.append(Image.open(pad).convert("RGB").tobytes())
        return super().execute(pipeline, request)


def _pixels(path: str | Path) -> bytes:
    return Image.open(path).convert("RGB").tobytes()


@needs_ffmpeg
def test_arm_b_dispatches_the_original_as_reference_and_the_handoff_as_start_image(
    tmp_path: Path,
) -> None:
    world = World(tmp_path, cases=1, frames=17)
    case = world.plan["cases"][0]["case"]
    handoffs, _ = stages.choose_handoffs(
        {"jobs": [{"case_id": case, "status": "completed", "frames": world.parent_frames()}]},
        tmp_path / "h",
    )
    suite = stages.build_suite(world.plan, "B", world.sources, handoffs, tmp_path / "s")
    output = tmp_path / "out"
    output.mkdir()
    queued = headless.make_controller(None, output).preview_eval_run(suite)
    assert queued.eligible, queued.errors
    segments = queued.jobs[0].njr.config["video_workflow"]["sequence_metadata"]["segments"]
    assert [s["anchor_policy"] for s in segments] == ["source", "provided", "carry_last_frame"]
    assert segments[1]["anchor_sha256"] == handoffs[case]["sha256"]

    backend = PadComfy()
    result = _runner(tmp_path, backend).run_njr(queued.jobs[0].njr, cancel_token=None)

    assert result.success, result.error
    crop = _pixels(world.sources[case].crop)
    first, second, third = backend.requests
    assert _pixels(first["input"]) == crop  # throwaway: the original picture
    assert _pixels(second["input"]) == _pixels(
        handoffs[case]["png"]
    )  # hop 1 starts from the hand-off frame
    assert backend.pads == [crop, crop, crop]  # every segment pads with the original picture
    ledger_path = Path(result.metadata["sequence_artifact"]["ledger_path"])
    ledger = read_ledger(ledger_path)
    assert (
        third["input_sha"] == ledger.segments[1].final_frame.file.sha256
    )  # hop 2 carries hop 1's last frame
    assert [s.seed for s in ledger.segments] == [
        world.plan["cases"][0]["seeds"][k] for k in ("throwaway", "hop1", "hop2")
    ]

    frames = sittings.rating_frames(world.plan, "B", ledger_path, handoffs[case])
    assert (
        len(frames) == 16 + 16 + 16
    )  # lead, hop 1 without its first frame, hop 2 without its carry frame
    assert [str(p) for p in frames[:16]] == handoffs[case]["lead"]
    assert frames[16] == Path(ledger.segments[1].frames[1].path)
    assert frames[-1] == Path(ledger.segments[2].frames[-1].path)


def _ledger(folder: Path, counts: list[int]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    segments = []
    for index, count in enumerate(counts):
        records = []
        for number in range(count):
            frame = folder / f"s{index}_{number:03d}.png"
            Image.new("RGB", (4, 4), (index * 40, number, 7)).save(frame)
            records.append({"path": str(frame), "sha256": plan_mod.file_sha256(frame), "bytes": 1})
        segments.append({"index": index, "frames": records})
    path = folder / "sequence_state.json"
    path.write_text(json.dumps({"state": "completed", "segments": segments}), encoding="utf-8")
    return path


def test_a_rating_clip_is_176_frames_for_every_arm_and_a_changed_frame_is_refused(
    tmp_path: Path,
) -> None:
    plan = plan_mod.load_plan()
    lead = []
    for number in range(16):
        frame = tmp_path / f"lead{number:02d}.png"
        Image.new("RGB", (4, 4), (200, number, 1)).save(frame)
        lead.append(str(frame))
    handoff = {"lead": lead}
    a = _ledger(tmp_path / "a", [81, 81])
    b = _ledger(tmp_path / "b", [17, 81, 81])

    for stage, ledger in (("A", a), ("C", a), ("B", b)):
        assert len(sittings.rating_frames(plan, stage, ledger, handoff)) == 176
    frames_a = sittings.rating_frames(plan, "A", a, handoff)
    assert (
        frames_a[16].name == "s0_001.png" and frames_a[96].name == "s1_001.png"
    )  # first frames dropped
    frames_b = sittings.rating_frames(plan, "B", b, handoff)
    assert frames_b[16].name == "s1_001.png"  # the throwaway segment is not in the clip

    (tmp_path / "a" / "s0_010.png").write_bytes(b"changed")
    with pytest.raises(sittings.SittingRefused, match="missing or changed"):
        sittings.rating_frames(plan, "A", a, handoff)
    data = json.loads(b.read_text(encoding="utf-8"))
    data["state"] = "failed"
    b.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(sittings.SittingRefused, match="not completed"):
        sittings.rating_frames(plan, "B", b, handoff)


def test_collecting_a_stage_reads_its_run_manifest_and_finds_each_ledger(tmp_path: Path) -> None:
    stage_dir = tmp_path / "stage"
    job_id = uuid.uuid4().hex
    run = stage_dir / "workspace" / "output" / "video_eval" / "r1"
    run.mkdir(parents=True)
    (run / "run.json").write_text(
        json.dumps({"jobs": [{"case_id": "c1", "arm_id": "a", "job_id": job_id}]}), encoding="utf-8"
    )
    folder = stage_dir / "workspace" / "output" / f"20261206_run_{job_id[:8]}"
    ledger = _ledger(folder, [2, 2])
    data = json.loads(ledger.read_text(encoding="utf-8"))
    ledger.write_text(json.dumps({**data, "job_id": job_id}), encoding="utf-8")

    record = stages.collect_stage(stage_dir, sequence=True, status_of=lambda _job: "completed")

    assert record["jobs"][0]["ledger"] == str(ledger.resolve())
    assert json.loads((stage_dir / "stage.json").read_text(encoding="utf-8")) == record
    failed = stages.collect_stage(stage_dir, sequence=True, status_of=lambda _job: "failed")
    assert "ledger" not in failed["jobs"][0]


# ------------------------------------------------------------------ the sittings


def _clips(
    tmp_path: Path, world: World, arms: tuple[str, ...] = ("a", "b")
) -> dict[str, dict[str, Path]]:
    clips: dict[str, dict[str, Path]] = {}
    for case in world.sources:
        for arm in arms:
            clip = tmp_path / "clips" / f"{case}__{arm}.mp4"
            clip.parent.mkdir(exist_ok=True)
            clip.write_bytes(f"{case}-{arm}".encode())
            clips.setdefault(case, {})[arm] = clip
    return clips


def test_the_pairs_sitting_is_blind_valid_and_registers_for_the_phone(
    world: World, tmp_path: Path
) -> None:
    pictures = {case: item.crop for case, item in world.sources.items()}
    folder = tmp_path / "pairs"

    built = sittings.build_pairs_sitting(
        _clips(tmp_path, world),
        pictures,
        "a",
        "b",
        folder,
        task_id=sittings.PAIRS_TASK,
        title="CONT-3",
    )

    spec = json.loads(Path(built["spec"]).read_text(encoding="utf-8"))
    validate_spec(spec)
    assert spec["task_id"] == "cont3-svi-ref-pairs" and spec["kind"] == "pairs"
    assert [c["label"] for c in spec["criteria"]] == list(sittings.QUESTIONS.values())
    assert [c["criterion_id"] for c in spec["criteria"]] == [
        f"{q}_better" for q in sittings.QUESTIONS
    ]
    blind = sorted(p.name for p in (folder / "pairwise_blind").iterdir())
    assert blind == [f"p{n:02d}_{side}.mp4" for n in range(1, 4) for side in "AB"]
    text = json.dumps(spec)
    for hidden in [*world.sources, "__a", "__b", world.plan["motions"]["hop1"]]:
        assert hidden not in text  # nothing the phone receives names a case, an arm or a prompt
    assert all(item["reference"].endswith(".png") for item in spec["items"])
    key = json.loads((folder / "pairwise_key.json").read_text(encoding="utf-8"))["key"]
    assert {frozenset(v.values()) for v in key.values()} == {frozenset({"a", "b"})}
    assert {
        k for k, v in key.items() if v["A"] == "b"
    }  # sides are randomised; a rebuild is identical
    again = sittings.build_pairs_sitting(
        _clips(tmp_path, world),
        pictures,
        "a",
        "b",
        tmp_path / "pairs2",
        task_id="cont3-again",
        title="x",
    )
    assert (
        json.loads((Path(again["spec"]).parent / "pairwise_key.json").read_text(encoding="utf-8"))[
            "key"
        ]
        == key
    )

    registered = sittings.register(Path(built["spec"]), tmp_path / "rating")
    assert [s.task_id for _p, s, _e in load_rating_specs(tmp_path / "rating") if s] == [
        spec["task_id"]
    ]
    assert registered.is_file()


def test_the_same_person_sitting_shuffles_every_clip_and_keeps_the_key_off_the_phone(
    world: World, tmp_path: Path
) -> None:
    pictures = {case: item.crop for case, item in world.sources.items()}

    built = sittings.build_same_person_sitting(
        _clips(tmp_path, world), pictures, ("a", "b"), tmp_path / "single"
    )

    spec = json.loads(Path(built["spec"]).read_text(encoding="utf-8"))
    validate_spec(spec)
    assert built["items"] == 6 and spec["result"] == {
        "adapter": "answer_file",
        "path": "answers/cont3-same-person.json",
    }
    assert [o["value"] for o in spec["criteria"][0]["options"]] == ["yes", "partly", "no"]
    assert not any(arm in json.dumps(spec) for arm in ("__a", "__b", "same_person_key"))
    with pytest.raises(sittings.SittingRefused, match="never rebuilt"):
        sittings.build_same_person_sitting(
            _clips(tmp_path, world), pictures, ("a", "b"), tmp_path / "single"
        )


def test_answered_sittings_tally_into_the_verdict_end_to_end(world: World, tmp_path: Path) -> None:
    pictures = {case: item.crop for case, item in world.sources.items()}
    clips = _clips(tmp_path, world)
    pairs = sittings.build_pairs_sitting(
        clips, pictures, "a", "b", tmp_path / "pairs", task_id=sittings.PAIRS_TASK, title="p"
    )
    single = sittings.build_same_person_sitting(clips, pictures, ("a", "b"), tmp_path / "single")
    pair_spec = validate_spec(json.loads(Path(pairs["spec"]).read_text(encoding="utf-8")))
    key = json.loads((tmp_path / "pairs" / "pairwise_key.json").read_text(encoding="utf-8"))["key"]
    rows = list(
        __import__("csv").DictReader((tmp_path / "pairs" / "pairwise.csv").open(encoding="utf-8"))
    )
    answers = []
    for row in rows:  # B wins every question on every pair, except one Same
        side = "A" if key[row["case_id"]]["A"] == "b" else "B"
        values = {f"{q}_better": side for q in sittings.QUESTIONS}
        if row["pair"] == "p01":
            values["anatomy_better"] = "tie"
        answers.append({"item_id": row["pair"], "clip_id": "", "values": values, "notes": ""})
    apply_answers(pair_spec, answers)
    single_spec = validate_spec(json.loads(Path(single["spec"]).read_text(encoding="utf-8")))
    single_key = json.loads(
        (tmp_path / "single" / "same_person_key.json").read_text(encoding="utf-8")
    )["key"]
    apply_answers(
        single_spec,
        [
            {
                "item_id": item,
                "clip_id": "A",
                "values": {"still_same_person": "yes" if entry["arm"] == "b" else "no"},
                "notes": "",
            }
            for item, entry in single_key.items()
        ],
    )

    tally = verdict.tally_pairs(
        tmp_path / "pairs" / "pairwise.csv", tmp_path / "pairs" / "pairwise_key.json"
    )
    same = verdict.tally_same_person(
        tmp_path / "single" / "answers" / "cont3-same-person.json",
        tmp_path / "single" / "same_person_key.json",
    )

    assert (
        tally.w("same_person", "b"),
        tally.w("same_person", "a"),
        tally.pairs,
        tally.complete,
    ) == (3, 0, 3, 3)
    assert (tally.w("anatomy", "b"), tally.same["anatomy"]) == (2, 1)
    assert same == {"b": {"yes": 3, "partly": 0, "no": 0}, "a": {"yes": 0, "partly": 0, "no": 3}}


# ------------------------------------------------------------------ the pass rule


def _tally(
    same_person: tuple[int, int], *, complete: int = 8, **others: tuple[int, int]
) -> verdict.PairTally:
    """``question -> (w(A), w(B))``; every unnamed question is level."""

    wins = {q: {"a": 0, "b": 0} for q in sittings.QUESTIONS}
    wins["same_person"] = {"a": same_person[0], "b": same_person[1]}
    for question, (wa, wb) in others.items():
        wins[question] = {"a": wa, "b": wb}
    return verdict.PairTally(wins, dict.fromkeys(sittings.QUESTIONS, 0), complete, 8)


GOOD = {"a": {"yes": 4, "partly": 2, "no": 2}, "b": {"yes": 6, "partly": 1, "no": 1}}


@pytest.mark.parametrize(
    ("tally", "single", "outcome"),
    [
        (_tally((1, 6)), GOOD, verdict.PASS),
        (_tally((0, 5)), GOOD, verdict.PASS),  # exactly the thresholds
        (_tally((2, 5)), GOOD, verdict.INCONCLUSIVE),  # net 3 with every guard holding
        (_tally((0, 4)), GOOD, verdict.INCONCLUSIVE),  # net 4 but w(B) < 5
        (_tally((3, 5)), GOOD, verdict.NOT_SHOWN),  # net 2
        (_tally((1, 6), artifacts=(2, 0)), GOOD, verdict.INCONCLUSIVE),  # G1 misses by exactly one
        (_tally((1, 6), artifacts=(3, 0)), GOOD, verdict.NOT_SHOWN),  # G1 misses by two
        (_tally((1, 6), anatomy=(3, 0)), GOOD, verdict.INCONCLUSIVE),  # G2 misses by one
        (_tally((1, 6), motion=(4, 0)), GOOD, verdict.NOT_SHOWN),  # G3 misses by two
        (_tally((1, 6), keep=(3, 2)), GOOD, verdict.INCONCLUSIVE),  # G4 misses by one
        (
            _tally((1, 6), artifacts=(2, 0), anatomy=(3, 0)),
            GOOD,
            verdict.NOT_SHOWN,
        ),  # two guards miss
        (
            _tally((1, 6)),
            {**GOOD, "b": {"yes": 3, "partly": 4, "no": 1}},
            verdict.INCONCLUSIVE,
        ),  # G5 yes short by one
        (
            _tally((1, 6)),
            {**GOOD, "b": {"yes": 4, "partly": 0, "no": 4}},
            verdict.NOT_SHOWN,
        ),  # G5 no over by two
        (_tally((1, 6), complete=6), GOOD, verdict.INCONCLUSIVE),  # fewer than 7 complete pairs
        (_tally((1, 6)), {}, verdict.INCONCLUSIVE),  # the single-clip sitting is not rated yet
    ],
)
def test_the_pass_rule(tally: verdict.PairTally, single: dict[str, Any], outcome: str) -> None:
    assert verdict.screen_verdict(tally, single).outcome == outcome


def test_one_answer_moving_to_same_can_turn_a_pass_into_inconclusive_never_not_shown() -> None:
    passing = verdict.screen_verdict(_tally((1, 5), artifacts=(1, 0)), GOOD)
    moved = verdict.screen_verdict(
        _tally((1, 4), artifacts=(1, 0)), GOOD
    )  # one B answer became Same

    assert (passing.outcome, moved.outcome) == (verdict.PASS, verdict.INCONCLUSIVE)


def test_the_separate_reference_matters_only_with_a_net_three_and_few_ghosts() -> None:
    def bc(same: tuple[int, int], artifacts: tuple[int, int]) -> verdict.PairTally:
        tally = _tally((0, 0), artifacts=artifacts)
        tally.wins["same_person"] = {"b": same[0], "c": same[1]}
        tally.wins["artifacts"] = {"b": artifacts[0], "c": artifacts[1]}
        return tally

    assert verdict.reference_matters(bc((5, 2), (4, 4)))
    assert not verdict.reference_matters(bc((4, 2), (4, 4)))  # net 2
    assert not verdict.reference_matters(
        bc((6, 2), (1, 3))
    )  # C has two more ghosts-free wins than B
    assert re.fullmatch(r"[0-9a-f]{64}", FULL_DIGEST)


# ------------------------------------------------------------------ through the idle-GPU inbox (IG-8)


def _inbox_args(world: World, phase: str, inbox: Path, *extra: str) -> list[str]:
    return [
        "--to-inbox",
        phase,
        "--plan-digest",
        world.digest,
        "--workdir",
        str(world.tmp / "work"),
        "--source-dir",
        str(world.tmp / "originals"),
        "--inbox-root",
        str(inbox),
        *extra,
    ]


def test_the_parent_stage_goes_to_the_inbox_as_one_valid_batch_without_a_stack(
    world: World, monkeypatch, capsys
) -> None:
    from src.app.batch_inbox.validator import parse_batch_bytes

    def forbidden(*_a, **_k):
        raise AssertionError("--to-inbox must not build a stack, preflight or probe the GPU")

    for name in ("_build_stack", "preflight", "_driver_gpu"):
        monkeypatch.setattr(headless.harness, name, forbidden)
    monkeypatch.setattr(plan_mod, "load_plan", lambda *_a: copy.deepcopy(world.plan))
    inbox = world.tmp / "inbox"

    assert cli.main(_inbox_args(world, "parent", inbox)) == 0

    (written,) = (inbox / "incoming").glob("*.batch.json")
    batch = parse_batch_bytes(written.read_bytes(), source_roots=[world.tmp / "work"])
    assert batch.batch_id == f"cont3-{world.digest[:12]}-parent"
    assert batch.plan_digest == "sha256:" + world.digest
    assert batch.review.kind == "outputs"
    (intent,) = batch.intents
    assert intent.kind == "eval_suite_run" and Path(intent.suite).name == "parent.suite.json"


def test_to_inbox_refuses_a_wrong_digest_and_arms_before_the_parents_were_collected(
    world: World, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(plan_mod, "load_plan", lambda *_a: copy.deepcopy(world.plan))
    inbox = world.tmp / "inbox"
    wrong = _inbox_args(world, "parent", inbox)
    wrong[wrong.index("--plan-digest") + 1] = "0" * 64
    assert cli.main(wrong) == cli.EXIT_REFUSED
    assert cli.main(_inbox_args(world, "arms", inbox)) == cli.EXIT_REFUSED
    assert not (inbox / "incoming").exists()
    assert "no hand-off frames yet" in capsys.readouterr().out


def test_parents_are_collected_by_id_then_the_arms_go_as_one_rated_batch(
    world: World, monkeypatch, capsys
) -> None:
    from src.app.batch_inbox.planning import eval_run_id
    from src.app.batch_inbox.validator import parse_batch_bytes
    from tools.acceptance import inbox_batch
    from tools.qualification.cont3_svi_ref import inbox as inbox_mod

    monkeypatch.setattr(plan_mod, "load_plan", lambda *_a: copy.deepcopy(world.plan))
    inbox = world.tmp / "inbox"
    output = world.tmp / "app_output"
    assert cli.main(_inbox_args(world, "parent", inbox)) == 0
    batch_id = f"cont3-{world.digest[:12]}-parent"
    run = output / "video_eval" / eval_run_id(batch_id, 0)
    run.mkdir(parents=True)
    jobs = [
        {"case_id": name, "arm_id": "parent", "job_id": f"job-{name}"} for name in world.sources
    ]
    (run / "run.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
    db = world.tmp / "jobs.sqlite3"
    db.write_bytes(b"")
    state = {"value": "queued"}
    monkeypatch.setattr(
        inbox_batch,
        "snapshot_repository",
        lambda _db, dest: Path(dest).parent.mkdir(parents=True, exist_ok=True) or Path(dest),
    )
    monkeypatch.setattr(
        stages,
        "readers_over",
        lambda _repo, _dir: (lambda _job: state["value"], lambda _job: world.parent_frames()),
    )
    collect_args = [
        "--collect",
        "parent",
        "--workdir",
        str(world.tmp / "work"),
        "--output-root",
        str(output),
        "--jobs-db",
        str(db),
    ]

    assert cli.main(collect_args) == cli.EXIT_REFUSED  # still queued: nothing is read as done
    assert "not finished yet" in capsys.readouterr().out
    state["value"] = "completed"
    assert cli.main(collect_args) == 0
    assert (world.tmp / "work" / "handoff" / "handoff.json").is_file()
    record = json.loads(
        (world.tmp / "work" / "stages" / "parent" / "stage.json").read_text("utf-8")
    )
    assert [job["job_id"] for job in record["jobs"]] == [job["job_id"] for job in jobs]

    assert cli.main(_inbox_args(world, "arms", inbox)) == 0
    written = inbox / "incoming" / f"cont3-{world.digest[:12]}-arms.batch.json"
    batch = parse_batch_bytes(written.read_bytes(), source_roots=[world.tmp / "work"])
    assert [Path(i.suite).name for i in batch.intents] == [
        "A.suite.json",
        "B.suite.json",
        "C.suite.json",
    ]
    assert (batch.review.kind, batch.review.sitting) == ("rating", "pairs")
    assert inbox_mod.phase_stages(world.plan, "arms") == ("A", "B", "C")
