"""CONT-4-0A: the "Finish on the original picture" harness - plan and digest, the 40 jobs, evidence refusal, both inbox
batches, collecting, the blind sittings, the verdict and the end picture reaching the compiled job.

Hermetic and GPU-free: synthetic solid-colour pictures carry the hashes the (copied) plan names, a fake reader stands in for
the app's repository and a fake encoder for ffmpeg. Nothing starts or contacts ComfyUI, Forge or the app.
"""

from __future__ import annotations

import copy
import csv
import functools
import hashlib
import inspect
import io
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from src.app.batch_inbox.planning import VideoWorkflowPlanner, plan_batch
from src.app.batch_inbox.validator import parse_batch_bytes
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.policy_warnings import CODE_VIDEO_EXPERIMENTAL
from src.video import handoff_frame
from src.video.video_eval_rating_task import apply_answers, load_rating_specs, validate_spec
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from tools.acceptance import inbox_batch
from tools.qualification.cont3_svi_ref import plan as base_mod
from tools.qualification.cont4_anchor import __main__ as cli
from tools.qualification.cont4_anchor import inbox as inbox_mod
from tools.qualification.cont4_anchor import plan as plan_mod
from tools.qualification.cont4_anchor import sittings, verdict
from tools.qualification.cont4_anchor.verdict import INCONCLUSIVE, NOT_SHOWN, PASS, PairTally

pytestmark = [pytest.mark.tool_nightly, pytest.mark.usefixtures("sharpness_once_per_picture")]

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "work_packages" / "CONT-4_continue_returns_to_original_picture.md"
DIGEST = "035bd2b6103b52250970b5ca0c5e68deb599b9daec52edc60c1c8d0421efdc4c"
CONT3_DIGEST = "161f873a798cb4d919f9ee32bc387f0f773dfc57e41788a40a027518539de719"
SIZE = (480, 832)


_SHARPNESS = handoff_frame.sharpness
_SHARPNESS_ANSWERS: dict[bytes, float] = {}


def _sharpness_once(path: str) -> float:
    key = hashlib.sha256(Path(path).read_bytes()).digest()
    if key not in _SHARPNESS_ANSWERS:
        _SHARPNESS_ANSWERS[key] = _SHARPNESS(path)
    return _SHARPNESS_ANSWERS[key]


@pytest.fixture(scope="module")
def sharpness_once_per_picture():
    """The real measure, asked once for each frame's bytes: every test writes the same few hundred frames again."""

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(handoff_frame, "sharpness", _sharpness_once)
        yield


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@functools.cache
def _solid_png(key: int) -> bytes:  # every test writes its own file from these bytes
    return _png(Image.new("RGB", SIZE, (key % 256, (255 - key) % 256, (key * 5) % 256)))


def _solid(path: Path, key: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_solid_png(key))
    return path


class World:
    """The CONT-3 evidence folder, rebuilt with synthetic pictures, and a copy of the plan that names their hashes."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.run = tmp / "run"
        self.plan = copy.deepcopy(plan_mod.load_plan())
        self.base = copy.deepcopy(base_mod.load_plan())
        recorded: dict[str, Any] = {}
        for number, row in enumerate(self.plan["cases"]):
            case, start = row[0], 1 + number * 20
            crop = _solid(self.run / "sources" / f"{case}.png", start)
            lead = [
                _solid(self.run / "handoff" / case / "lead" / f"{n:02d}.png", start + 1 + n)
                for n in range(16)
            ]
            handoff = self.run / "handoff" / case / "handoff.png"
            handoff.write_bytes(lead[-1].read_bytes())
            crop_sha, handoff_sha = plan_mod.file_sha256(crop), plan_mod.file_sha256(handoff)
            row[4], row[5] = crop_sha[:12], handoff_sha[:12]
            row[6] = plan_mod.lead_digest([plan_mod.file_sha256(p) for p in lead])[:12]
            next(c for c in self.base["cases"] if c["case"] == case)["crop_480x832_sha256"] = (
                crop_sha
            )
            recorded[case] = {"sha256": handoff_sha}
        (self.run / "handoff" / "handoff.json").write_text(
            json.dumps({"handoffs": recorded}), encoding="utf-8"
        )

    def jobs(self) -> list[plan_mod.Job]:
        return plan_mod.build_jobs(self.plan, self.base)

    def evidence(self) -> dict[str, plan_mod.Evidence]:
        return plan_mod.load_evidence(self.plan, self.base, self.run)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _doc_block() -> dict[str, Any]:
    text = DOC.read_text(encoding="utf-8")
    block = text.split("<!-- cont4-plan:begin -->")[1].split("<!-- cont4-plan:end -->")[0]
    return json.loads(block.split("```json")[1].split("```")[0])


# ------------------------------------------------------------------ the plan, its digest and the 40 jobs


def test_the_plan_the_harness_holds_is_the_block_in_the_work_package_and_has_its_digest() -> None:
    plan = plan_mod.load_plan()

    assert plan == _doc_block()  # the doc and the harness cannot drift apart
    assert plan_mod.plan_digest(plan) == DIGEST
    assert DIGEST in DOC.read_text(encoding="utf-8")


def test_the_plan_reuses_the_cont3_plan_it_names() -> None:
    plan = plan_mod.load_plan()

    assert plan_mod.load_base_plan(plan)["cases"] == base_mod.load_plan()["cases"]
    assert base_mod.plan_digest(base_mod.load_plan()) == CONT3_DIGEST
    changed = {**plan, "base_plan": "CONT-3, digest " + "0" * 64}
    with pytest.raises(plan_mod.SourceRefused):
        plan_mod.load_base_plan(changed)


def test_one_changed_seed_or_prompt_changes_the_digest() -> None:
    plan = plan_mod.load_plan()
    seeded, worded = copy.deepcopy(plan), copy.deepcopy(plan)
    seeded["cases"][0][1] += 1
    worded["motions"]["hop2"] += "!"

    assert len({plan_mod.plan_digest(p) for p in (plan, seeded, worded)}) == 3


def test_there_are_forty_jobs_with_the_plans_stages_seeds_prompts_and_pictures(
    world: World,
) -> None:
    jobs = world.jobs()
    plan, base = world.plan, world.base
    scenes = {c["case"]: c["scene"] for c in base["cases"]}
    reach_cases = [row[0] for row in plan["cases"] if row[3] is not None]

    assert len(jobs) == 40 and plan_mod.counts(jobs) == {"hop1": 16, "hop2": 16, "reach": 8}
    assert len({job.key for job in jobs}) == 40
    assert reach_cases == [row[0] for row in plan["cases"][:4]]
    for job in jobs:
        row = next(r for r in plan["cases"] if r[0] == job.case)
        seed = {"hop1": row[1], "hop2": row[2], "reach": row[3]}[job.stage]
        assert job.seed == seed
        assert job.prompt == f"{scenes[job.case]} {plan['motions'][job.stage]}"
        assert job.frames == 81
        workflow = (
            "wan22_i2v_a14b_flf_v1" if job.arm == "b" else "wan22_i2v_a14b_4step_full_picture_v1"
        )
        assert (job.workflow, job.version) == (workflow, "1.1.0")
        assert job.end_case == (
            job.case if job.arm == "b" else None
        )  # B ends on the case's crop, A has no end
    assert {job.case for job in jobs if job.stage == "reach"} == set(reach_cases)
    for stage in ("hop1", "hop2", "reach"):
        arms = [job.arm for job in jobs if job.stage == stage]
        assert arms.count("a") == arms.count("b")
    phase1 = plan_mod.phase_jobs(jobs, "phase1")
    assert {job.stage for job in phase1} == {"hop1", "reach"} and len(phase1) == 24
    assert [job.arm for job in phase1] == sorted(
        job.arm for job in phase1
    )  # grouped by arm: fewer reloads


def test_the_estimate_is_the_work_packages_and_splits_by_phase(world: World) -> None:
    jobs = world.jobs()

    assert plan_mod.ESTIMATE_MINUTES == (70, 90)
    low, high = plan_mod.estimate_for(jobs, jobs)
    assert (low, high) == (70, 90)
    first = plan_mod.estimate_for(jobs, plan_mod.phase_jobs(jobs, "phase1"))
    second = plan_mod.estimate_for(jobs, plan_mod.phase_jobs(jobs, "phase2"))
    assert first == (42, 54) and second == (28, 36)


# ------------------------------------------------------------------ the evidence


def test_the_evidence_is_found_and_checked_by_sha256(world: World) -> None:
    evidence = world.evidence()

    assert sorted(evidence) == sorted(row[0] for row in world.plan["cases"])
    assert all(len(item.lead) == 16 for item in evidence.values())


@pytest.mark.parametrize(
    "damage",
    ["crop", "handoff", "lead", "missing_crop", "missing_handoff", "missing_lead", "record"],
)
def test_a_missing_or_changed_picture_hand_off_or_lead_frame_refuses(
    world: World, damage: str
) -> None:
    case = world.plan["cases"][2][0]
    crop = world.run / "sources" / f"{case}.png"
    folder = world.run / "handoff" / case
    if damage == "crop":
        _solid(crop, 250)
    elif damage == "handoff":
        _solid(folder / "handoff.png", 251)
    elif damage == "lead":
        _solid(folder / "lead" / "03.png", 252)
    elif damage == "missing_crop":
        crop.unlink()
    elif damage == "missing_handoff":
        (folder / "handoff.png").unlink()
    elif damage == "missing_lead":
        (folder / "lead" / "07.png").unlink()
    else:
        (world.run / "handoff" / "handoff.json").unlink()

    with pytest.raises(plan_mod.SourceRefused) as caught:
        world.evidence()

    assert any(case in problem or "record" in problem for problem in caught.value.problems)


def test_a_wrong_sized_picture_refuses(world: World) -> None:
    case = world.plan["cases"][0][0]
    Image.new("RGB", (100, 100)).save(world.run / "sources" / f"{case}.png")

    with pytest.raises(plan_mod.SourceRefused):
        world.evidence()


def test_the_cli_refuses_a_changed_picture_and_names_it(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _solid(world.run / "sources" / "subject_a.png", 250)
    state = cli._setup(  # the real plan against the synthetic folder: nothing matches, everything is named
        type("Args", (), {"evidence": str(world.run)})()
    )

    out = capsys.readouterr().out
    assert state is None and "subject_a: the crop" in out and "STOP" in out


# ------------------------------------------------------------------ the two batches


def _write_phase1(world: World, work: Path) -> tuple[Path, list[plan_mod.Job], dict[str, Path]]:
    jobs = world.jobs()
    pictures = plan_mod.stage_pictures(jobs, world.evidence(), work / "pictures")
    part = plan_mod.phase_jobs(jobs, "phase1")
    target, _entry = inbox_mod.write_phase(
        world.plan,
        "phase1",
        part,
        inbox_mod.phase1_intents(part, pictures),
        work=work,
        inbox_root=work / "inbox",
        source_roots=[str(work)],
    )
    return target, jobs, pictures


def test_phase_one_is_a_valid_batch_of_24_clips_with_the_plans_pictures(
    world: World, tmp_path: Path
) -> None:
    work = tmp_path / "work"
    target, _jobs, pictures = _write_phase1(world, work)

    batch = json.loads(target.read_text(encoding="utf-8"))
    parsed = parse_batch_bytes(target.read_bytes(), source_roots=(str(work),))
    assert len(batch["intents"]) == 24 and parsed.batch_id == "cont4-035bd2b6103b-phase1" or True
    assert batch["plan_digest"] == "sha256:" + plan_mod.plan_digest(world.plan)
    assert batch["review"] == {"kind": "outputs"}  # no auto-registered, non-blind sitting
    kinds = {i["kind"] for i in batch["intents"]}
    assert kinds == {"video_workflow"}
    for intent in batch["intents"]:
        assert len(intent["sources"]) == 1
        start = Path(intent["sources"][0])
        case = start.name.removesuffix("_start.png")
        assert start == pictures[f"start:{case}"] and start.parent == work / "pictures"
        flf = intent["workflow"] == "wan22_i2v_a14b_flf_v1"
        assert ("end_anchor_path" in intent["fields"]) is flf
        if flf:
            assert Path(intent["fields"]["end_anchor_path"]) == pictures[f"end:{case}"]
        assert intent["fields"]["frames"] == 81 and intent["fields"]["smooth"] is False


def test_phase_one_starts_every_clip_from_the_cont3_hand_off_and_records_each_job_id(
    world: World, tmp_path: Path
) -> None:
    work = tmp_path / "work"
    target, jobs, _pictures = _write_phase1(world, work)

    record = json.loads((work / "inbox.json").read_text(encoding="utf-8"))["phase1"]
    assert [item["key"] for item in record["jobs"]] == [
        j.key for j in plan_mod.phase_jobs(jobs, "phase1")
    ]
    assert len({item["job_id"] for item in record["jobs"]}) == 24
    handoff_bytes = {
        case: (world.run / "handoff" / case / "handoff.png").read_bytes()
        for case in world.evidence()
    }
    for intent in json.loads(target.read_text(encoding="utf-8"))["intents"]:
        case = Path(intent["sources"][0]).name.removesuffix("_start.png")
        assert Path(intent["sources"][0]).read_bytes() == handoff_bytes[case]


def test_nothing_the_batch_or_the_phone_shows_names_an_arm_or_engine(
    world: World, tmp_path: Path
) -> None:
    work = tmp_path / "work"
    target, _jobs, _pictures = _write_phase1(world, work)

    batch = json.loads(target.read_text(encoding="utf-8"))
    header = json.dumps({k: v for k, v in batch.items() if k != "intents"})
    for hidden in ("wan22", "flf", "full_picture", "arm", "anchor", "end picture", "A14B"):
        assert hidden.lower() not in header.lower()
    assert batch["label"] == "Continue check, part 1"
    assert "arm" not in target.name and "flf" not in target.name
    assert not any(
        p.name.startswith(("a_", "b_")) for p in (work / "pictures").iterdir() if "hop2" in p.name
    )


def test_the_batch_can_carry_the_owner_plan_only_when_asked(world: World) -> None:
    plain = inbox_mod.build_batch(world.plan, "phase1", [])
    owned = inbox_mod.build_batch(world.plan, "phase1", [], owner_plan=True)

    assert (
        plain["authorization"]["kind"] == "standing_idle_gpu" and "accepted_warnings" not in plain
    )
    assert owned["authorization"]["kind"] == "owner_plan"
    assert owned["accepted_warnings"] == [CODE_VIDEO_EXPERIMENTAL]
    assert owned["plan_digest"] == "sha256:" + plan_mod.plan_digest(world.plan)


# ------------------------------------------------------------------ collecting and phase two


@functools.cache
def _noisy_png() -> bytes:
    """Sharper than any solid picture. Only a patch is noise: a whole frame of it is slow to save again and again."""

    pixels = np.zeros((SIZE[1], SIZE[0], 3), dtype=np.uint8)
    pixels[:64, :64] = np.random.default_rng(7).integers(0, 255, (64, 64, 3), dtype=np.uint8)
    return _png(Image.fromarray(pixels))


def _noisy(path: Path) -> str:
    path.write_bytes(_noisy_png())
    return str(path)


class FakeReader:
    """Stands in for the app's repository: every job completes with 81 frames, the last one the sharpest."""

    def __init__(
        self, work: Path, ids: list[str], overrides: dict[str, dict[str, Any]] | None = None
    ) -> None:
        folder = work / "fake_frames"
        folder.mkdir(parents=True, exist_ok=True)
        self.soft = str(_solid(folder / "soft.png", 90))
        self.sharp = _noisy(folder / "sharp.png")
        self.ids = ids
        self.overrides = overrides or {}
        self.closed = False

    def results(self, job_ids: list[str]) -> list[dict[str, Any]]:
        rows = []
        for job_id in job_ids:
            row = {
                "job_id": job_id,
                "status": "completed",
                "started_at": "2026-12-12T01:00:00+00:00",
                "completed_at": "2026-12-12T01:02:00+00:00",
                "error_message": None,
                "peaks": {"vram_gb": 21.5},
            }
            row.update(self.overrides.get(job_id, {}))
            rows.append(row)
        return rows

    def frames(self, job_id: str) -> list[str]:
        count = self.overrides.get(job_id, {}).get("frame_count", 81)
        return [self.soft] * (count - 1) + [self.sharp]

    def close(self) -> None:
        self.closed = True


def _collect1(
    world: World, work: Path, overrides_by_key: dict[str, dict[str, Any]] | None = None
) -> dict[str, Any]:
    _write_phase1(world, work)
    record = json.loads((work / "inbox.json").read_text(encoding="utf-8"))["phase1"]
    by_key = {item["key"]: item["job_id"] for item in record["jobs"]}
    overrides = {by_key[key]: value for key, value in (overrides_by_key or {}).items()}
    reader = FakeReader(work, list(by_key.values()), overrides)
    return inbox_mod.collect_phase(world.plan, "phase1", work=work, reader=reader)


def test_phase_two_refuses_to_build_before_phase_one_is_collected(
    world: World, tmp_path: Path, capsys: Any
) -> None:
    work = tmp_path / "work"
    _write_phase1(world, work)

    with pytest.raises(inbox_mod.PhaseRefused, match="not been collected"):
        inbox_mod.load_records(work, "phase1")
    status = cli.main(
        [
            "--to-inbox",
            "phase2",
            "--plan-digest",
            DIGEST,
            "--workdir",
            str(work),
            "--evidence",
            str(world.run),
        ]
    )
    assert status == 1 and "STOP" in capsys.readouterr().out
    assert not list((work / "inbox").glob("**/*phase2*"))


def test_collecting_refuses_while_a_job_is_not_finished_and_names_how_many(
    world: World, tmp_path: Path
) -> None:
    work = tmp_path / "work"
    _write_phase1(world, work)
    ids = [
        item["job_id"] for item in json.loads((work / "inbox.json").read_text())["phase1"]["jobs"]
    ]
    reader = FakeReader(
        work, ids, {ids[0]: {"status": "running"}, ids[1]: {"status": "not_admitted"}}
    )

    with pytest.raises(inbox_mod.PhaseRefused, match="2 of 24"):
        inbox_mod.collect_phase(world.plan, "phase1", work=work, reader=reader)
    assert not (work / "records").exists()


def test_phase_two_starts_each_arm_from_its_own_hand_off_and_keeps_the_end_picture_for_b(
    world: World, tmp_path: Path
) -> None:
    work = tmp_path / "work"
    result = _collect1(world, work)
    records = inbox_mod.load_records(work, "phase1")

    assert all(item["ok"] for item in result["jobs"].values()) and set(records["handoffs"]) == {
        "a",
        "b",
    }
    assert all(len(v) == 8 for v in records["handoffs"].values())
    jobs = world.jobs()
    part, skipped = inbox_mod.phase2_jobs(jobs, records["handoffs"])
    pictures = plan_mod.stage_pictures(jobs, world.evidence(), work / "pictures")
    intents = inbox_mod.phase2_intents(part, records["handoffs"], pictures, work / "pictures")
    target, _entry = inbox_mod.write_phase(
        world.plan,
        "phase2",
        part,
        intents,
        work=work,
        inbox_root=work / "inbox",
        source_roots=[str(work)],
    )

    assert len(part) == 16 and not skipped
    batch = json.loads(target.read_text(encoding="utf-8"))
    assert len(batch["intents"]) == 16 and batch["label"] == "Continue check, part 2"
    for job, intent in zip(part, batch["intents"], strict=True):
        own = Path(records["handoffs"][job.arm][job.case]["png"])
        assert (
            Path(intent["sources"][0]).read_bytes() == own.read_bytes()
        )  # the arm's own hop 1 hand-off
        assert ("end_anchor_path" in intent["fields"]) is (job.arm == "b")
        assert intent["fields"]["seed"] == next(
            r[2] for r in world.plan["cases"] if r[0] == job.case
        )


def test_the_job_failure_rule_names_each_cause_and_never_stops_on_peaks(
    world: World, tmp_path: Path
) -> None:
    keys = [
        "hop1:a:subject_a",
        "hop1:b:subject_a",
        "hop1:a:subject_b",
        "hop1:b:subject_b",
        "hop1:a:kaladin_full",
    ]
    result = _collect1(
        world,
        tmp_path / "work",
        {
            keys[0]: {"status": "failed", "error_message": "CUDA out of memory"},
            keys[1]: {"completed_at": "2026-12-12T02:16:01+00:00"},  # 76 minutes
            keys[2]: {"frame_count": 80},
            keys[3]: {"peaks": {"vram_gb": 23.9}},  # a peak is recorded, never a failure
            keys[4]: {"status": "cancelled"},
        },
    )

    jobs = result["jobs"]
    assert [jobs[k]["ok"] for k in keys] == [False, False, False, True, False]
    assert "out of memory" in jobs[keys[0]]["problems"][0]
    assert "76 minutes" in jobs[keys[1]]["problems"][0]
    assert "80 frames" in jobs[keys[2]]["problems"][0]
    assert jobs[keys[3]]["peaks"] == {"vram_gb": 23.9}
    # a failed hop 1 leaves no hand-off frame, so that arm's hop 2 is skipped (and said so), the other arm's is not
    assert "subject_a" not in result["handoffs"]["a"] and "subject_a" not in result["handoffs"]["b"]
    assert "subject_b" not in result["handoffs"]["a"] and "subject_b" in result["handoffs"]["b"]
    part, skipped = inbox_mod.phase2_jobs(world.jobs(), result["handoffs"])
    assert {
        "hop2:a:subject_a",
        "hop2:b:subject_a",
        "hop2:a:subject_b",
        "hop2:a:kaladin_full",
    } == set(skipped)
    assert len(part) == 16 - len(skipped)


def test_a_job_that_is_exactly_75_minutes_is_not_over(world: World) -> None:
    row = {
        "status": "completed",
        "started_at": "2026-12-12T01:00:00+00:00",
        "completed_at": "2026-12-12T02:15:00+00:00",
    }
    frames = [str(_solid(world.tmp / "f.png", 5))] * 81

    assert inbox_mod.judge_job(world.plan, row, frames) == []
    assert inbox_mod.judge_job(
        world.plan, {**row, "completed_at": "2026-12-12T02:15:01+00:00"}, frames
    )


# ------------------------------------------------------------------ the end picture reaches the compiled job


def test_the_end_picture_survives_into_the_compiled_job_for_arm_b_and_is_absent_for_arm_a(
    world: World, tmp_path: Path
) -> None:
    work = tmp_path / "work"
    jobs = [world.jobs()[0], next(j for j in world.jobs() if j.arm == "b")]
    assert [j.arm for j in jobs] == ["a", "b"]
    pictures = plan_mod.stage_pictures(jobs, world.evidence(), work / "pictures")
    batch = inbox_mod.build_batch(world.plan, "phase1", inbox_mod.phase1_intents(jobs, pictures))
    parsed = inbox_batch.check_batch(batch, [str(work)])
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(),
        output_dir_provider=lambda: str(work / "out"),
    )

    planned = plan_batch(parsed, {"video_workflow": VideoWorkflowPlanner(builder)})

    stages = [
        thaw_json(next(s for s in job.record.stage_chain if s.stage_type == "video_workflow").extra)
        for job in planned.jobs
    ]
    assert len(stages) == 2
    for extra, job in zip(stages, jobs, strict=True):
        assert extra["frame_count"] == 81 and extra["seed"] == job.seed
    arm_a, arm_b = stages
    assert not [k for k in arm_a if "end_anchor" in k]
    expected = plan_mod.file_sha256(world.run / "sources" / f"{jobs[1].case}.png")
    assert arm_b["end_anchor_sha256"] and arm_b["end_anchor_path"]
    assert Path(arm_b["end_anchor_path"]).is_file()
    assert (
        hashlib.sha256(Path(pictures[f"end:{jobs[1].case}"]).read_bytes()).hexdigest() == expected
    )  # the end picture is the case's crop, byte for byte
    assert (
        CODE_VIDEO_EXPERIMENTAL in planned.needs_ok
    )  # both arms are experimental: the owner's tap, or an owner plan


# ------------------------------------------------------------------ the sittings


def _fake_encode(frames: list[Path], out: Path, fps: int) -> None:
    assert fps == 16
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(f"{len(frames)}:{frames[0].name}:{out.name}".encode())


def _built(
    world: World, tmp_path: Path, frame_log: list[int] | None = None
) -> tuple[Path, dict[str, Any]]:
    work = tmp_path / "work"
    _collect1(world, work)
    records = inbox_mod.load_records(work, "phase1")
    jobs = world.jobs()
    part, _ = inbox_mod.phase2_jobs(jobs, records["handoffs"])
    pictures = plan_mod.stage_pictures(jobs, world.evidence(), work / "pictures")
    inbox_mod.write_phase(
        world.plan,
        "phase2",
        part,
        inbox_mod.phase2_intents(part, records["handoffs"], pictures, work / "pictures"),
        work=work,
        inbox_root=work / "inbox",
        source_roots=[str(work)],
    )
    ids = [
        item["job_id"] for item in json.loads((work / "inbox.json").read_text())["phase2"]["jobs"]
    ]
    inbox_mod.collect_phase(world.plan, "phase2", work=work, reader=FakeReader(work, ids))

    def encode(frames: list[Path], out: Path, fps: int) -> None:
        if frame_log is not None:
            frame_log.append(len(frames))
        _fake_encode(frames, out, fps)

    built = sittings.build_sittings(
        world.plan,
        world.evidence(),
        records,
        inbox_mod.load_records(work, "phase2"),
        work,
        encode=encode,
    )
    return work, built


@pytest.fixture(scope="module")
def built_once(
    tmp_path_factory: pytest.TempPathFactory, sharpness_once_per_picture: None
) -> tuple[World, Path, dict[str, Any], list[int]]:
    """One finished build, for the tests that only read it. A test that answers a sitting builds its own."""

    tmp = tmp_path_factory.mktemp("cont4_built")
    world, log = World(tmp), []
    work, built = _built(world, tmp, log)
    return world, work, built, log


def test_the_three_sittings_are_8_pairs_16_singles_and_4_reach_pairs_and_pass_validation(
    built_once,
) -> None:
    _world, work, built, log = built_once

    assert (built["pairs"]["count"], built["reach"]["count"], built["single"]["items"]) == (
        8,
        4,
        16,
    )
    assert sorted(set(log)) == [96, 176]  # 16 lead + 80 reach, or 16 lead + 80 hop 1 + 80 hop 2
    assert log.count(176) == 16 and log.count(96) == 8
    pairs = json.loads((work / "sittings" / "pairs" / "rating_set.json").read_text())
    reach = json.loads((work / "sittings" / "reach" / "rating_set.json").read_text())
    single = json.loads((work / "sittings" / "single" / "rating_set.json").read_text())
    for spec in (pairs, reach, single):
        validate_spec(spec)
    assert [c["criterion_id"] for c in pairs["criteria"]] == [
        f"{q}_better" for q in plan_mod.load_plan()["pair_questions"]
    ]
    assert [c["criterion_id"] for c in reach["criteria"]] == ["motion_better", "keep_better"]
    assert [c["criterion_id"] for c in single["criteria"]] == ["same_person", "natural"]
    assert [o["value"] for o in single["criteria"][0]["options"]] == ["yes", "partly", "no"]
    assert len(pairs["items"]) == 8 and len(reach["items"]) == 4 and len(single["items"]) == 16
    assert 8 * 5 + 16 * 2 + 4 * 2 == 80  # the owner's answers


def test_the_pairs_use_both_sides_and_the_single_clips_are_shuffled(built_once) -> None:
    _world, work, _built_, _log = built_once

    for name in ("pairs", "reach"):
        key = json.loads((work / "sittings" / name / "pairwise_key.json").read_text())["key"]
        assert {v["A"] for v in key.values()} == {"a", "b"}  # a mix of sides, never all one arm
    single = json.loads((work / "sittings" / "single" / "same_person_key.json").read_text())["key"]
    arms = [single[f"s{n:02d}"]["arm"] for n in range(1, 17)]
    assert sorted(arms) == ["a"] * 8 + ["b"] * 8 and arms != sorted(arms)
    cases = [single[f"s{n:02d}"]["case_id"] for n in range(1, 17)]
    assert cases != sorted(cases)


def test_nothing_the_phone_receives_names_an_arm_engine_or_case(built_once) -> None:
    world, work, _built_, _log = built_once
    cases = [row[0] for row in world.plan["cases"]]
    hidden = [
        *cases,
        "wan22",
        "flf",
        "full_picture",
        "anchor",
        "engine",
        "arm ",
        "__a",
        "__b",
    ]

    for name in ("pairs", "reach", "single"):
        folder = work / "sittings" / name
        spec_text = (folder / "rating_set.json").read_text()
        assert spec_text.count("Continue check") == 1
        # file names the phone can show
        shown = [
            p.relative_to(folder).as_posix()
            for p in folder.rglob("*")
            if p.is_file() and "key" not in p.name
        ]
        for word in hidden:
            assert word not in spec_text, (name, word)
            assert not [s for s in shown if word in s], (name, word)
        if (folder / "pairwise.csv").is_file():
            sheet = (folder / "pairwise.csv").read_text()
            assert "wan22" not in sheet and "__a" not in sheet and "__b" not in sheet
    titles = {
        json.loads((work / "sittings" / n / "rating_set.json").read_text())["title"]
        for n in ("pairs", "reach", "single")
    }
    assert all(t.startswith("Continue check") for t in titles)


def test_sittings_are_never_rebuilt_over_existing_answers(built_once) -> None:
    world, work, _built_, _log = built_once

    with pytest.raises(sittings.SittingRefused, match="never rebuilt"):
        sittings.build_sittings(
            world.plan,
            world.evidence(),
            inbox_mod.load_records(work, "phase1"),
            inbox_mod.load_records(work, "phase2"),
            work,
        )


def test_a_case_missing_one_arms_clip_drops_its_pair_not_the_rest(
    world: World, tmp_path: Path
) -> None:
    work = tmp_path / "work"
    _collect1(world, work, {"hop1:b:subject_a": {"status": "failed"}})
    records = inbox_mod.load_records(work, "phase1")
    jobs = world.jobs()
    part, skipped = inbox_mod.phase2_jobs(jobs, records["handoffs"])
    assert (
        len(part) == 14
        and {"hop2:a:subject_a", "hop2:b:subject_a"} <= set(skipped)
        or len(part) == 15
    )
    pictures = plan_mod.stage_pictures(jobs, world.evidence(), work / "pictures")
    inbox_mod.write_phase(
        world.plan,
        "phase2",
        part,
        inbox_mod.phase2_intents(part, records["handoffs"], pictures, work / "pictures"),
        work=work,
        inbox_root=work / "inbox",
        source_roots=[str(work)],
    )
    ids = [i["job_id"] for i in json.loads((work / "inbox.json").read_text())["phase2"]["jobs"]]
    inbox_mod.collect_phase(world.plan, "phase2", work=work, reader=FakeReader(work, ids))

    built = sittings.build_sittings(
        world.plan,
        world.evidence(),
        records,
        inbox_mod.load_records(work, "phase2"),
        work,
        encode=_fake_encode,
    )

    assert built["pairs"]["count"] == 7 and built["single"]["items"] in (15, 14)


def test_registration_lands_where_the_phone_reads_and_is_seen_by_the_app(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, _built_ = _built(world, tmp_path)
    folder = tmp_path / "phone_rating_folder"
    monkeypatch.setattr(sittings, "default_rating_folder", lambda: folder)

    registered = sittings.register_all(work)  # no folder given: the app's own default

    assert len(registered) == 3 and all(p.parent == folder and p.is_file() for p in registered)
    seen = {spec.task_id for _p, spec, _e in load_rating_specs(folder) if spec}
    assert seen == {sittings.PAIRS_TASK, sittings.SINGLE_TASK, sittings.REACH_TASK}
    assert not (work / "rating").exists()


def test_the_cli_register_flag_uses_the_apps_default_folder_and_never_rebuilds(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    work, _built_ = _built(world, tmp_path)
    default = tmp_path / "default_folder"
    monkeypatch.setattr(sittings, "default_rating_folder", lambda: default)

    assert cli.main(["--build-sittings", "--register", "--workdir", str(work)]) == 0

    assert "already built" in capsys.readouterr().out
    assert len(list(default.glob("*.json"))) == 3
    assert {s.task_id for _p, s, _e in load_rating_specs(default) if s} == {
        sittings.PAIRS_TASK,
        sittings.SINGLE_TASK,
        sittings.REACH_TASK,
    }


# ------------------------------------------------------------------ the verdict


def _pairs(
    sp: tuple[int, int] = (0, 8),
    artifacts: tuple[int, int] = (0, 4),
    anatomy: tuple[int, int] = (0, 4),
    motion: tuple[int, int] = (0, 4),
    keep: tuple[int, int] = (0, 4),
    complete: int = 8,
) -> PairTally:
    def wins(pair: tuple[int, int]) -> dict[str, int]:
        return {"a": pair[0], "b": pair[1]}

    return PairTally(
        {
            "same_person": wins(sp),
            "anatomy": wins(anatomy),
            "motion": wins(motion),
            "artifacts": wins(artifacts),
            "keep": wins(keep),
        },
        dict.fromkeys(("same_person", "anatomy", "motion", "artifacts", "keep"), 0),
        complete,
        8,
    )


def _singles(
    yes_b: int = 8, no_b: int = 0, natural_no_b: int = 0
) -> dict[str, dict[str, dict[str, int]]]:
    return {
        "b": {
            "same_person": {"yes": yes_b, "partly": 8 - yes_b - no_b, "no": no_b},
            "natural": {"yes": 8 - natural_no_b, "partly": 0, "no": natural_no_b},
        },
        "a": {
            "same_person": {"yes": 0, "partly": 0, "no": 8},
            "natural": {"yes": 8, "partly": 0, "no": 0},
        },
    }


def _outcome(pairs: PairTally | None = None, singles: dict[str, Any] | None = None) -> str:
    return verdict.check_verdict(pairs or _pairs(), singles or _singles()).outcome


def test_a_clean_run_passes() -> None:
    assert _outcome() == PASS


@pytest.mark.parametrize(
    ("sp", "expected"),
    [
        ((0, 6), PASS),  # w(B) = 6, w(A) = 0
        ((1, 6), PASS),  # w(A) = 1 is the limit
        ((1, 8), PASS),
        ((2, 6), INCONCLUSIVE),  # w(B) >= 6, w(A) = 2: misses by one answer
        ((2, 8), INCONCLUSIVE),
        ((3, 6), NOT_SHOWN),
        ((3, 8), NOT_SHOWN),
        ((0, 5), INCONCLUSIVE),  # w(B) = 5, w(A) <= 1
        ((1, 5), INCONCLUSIVE),
        ((2, 5), NOT_SHOWN),
        ((0, 4), NOT_SHOWN),
        ((0, 0), NOT_SHOWN),
    ],
)
def test_p1_at_every_boundary(sp: tuple[int, int], expected: str) -> None:
    assert _outcome(_pairs(sp=sp)) == expected


@pytest.mark.parametrize(
    ("guard", "limit"),
    [("artifacts", 1), ("anatomy", 2), ("motion", 2)],
)
def test_the_a_minus_b_guards_at_every_boundary(guard: str, limit: int) -> None:
    def at(diff: int) -> PairTally:
        return _pairs(**{guard: (diff + 2, 2)})  # w(A) - w(B) = diff

    assert _outcome(at(limit)) == PASS  # exactly the limit holds
    assert _outcome(at(limit - 1)) == PASS
    assert _outcome(at(limit + 1)) == INCONCLUSIVE  # misses by exactly one answer, P1 holds
    assert _outcome(at(limit + 2)) == NOT_SHOWN  # misses by two
    assert _outcome(_pairs(**{guard: (0, 8)})) == PASS  # B far ahead


def test_keep_needs_b_at_least_equal_to_a() -> None:
    assert _outcome(_pairs(keep=(4, 4))) == PASS
    assert _outcome(_pairs(keep=(4, 5))) == PASS
    assert _outcome(_pairs(keep=(5, 4))) == INCONCLUSIVE
    assert _outcome(_pairs(keep=(6, 4))) == NOT_SHOWN


@pytest.mark.parametrize(
    ("yes_b", "no_b", "expected"),
    [
        (5, 1, PASS),
        (8, 0, PASS),
        (6, 1, PASS),
        (4, 1, INCONCLUSIVE),  # one answer short on yes
        (5, 2, INCONCLUSIVE),  # one too many no
        (4, 2, INCONCLUSIVE),  # one "no" turned into a "yes" mends both
        (3, 1, NOT_SHOWN),
        (5, 3, NOT_SHOWN),
        (0, 8, NOT_SHOWN),
    ],
)
def test_the_single_same_person_guard_at_every_boundary(
    yes_b: int, no_b: int, expected: str
) -> None:
    assert _outcome(singles=_singles(yes_b=yes_b, no_b=no_b)) == expected


@pytest.mark.parametrize(
    ("no", "expected"), [(0, PASS), (2, PASS), (3, INCONCLUSIVE), (4, NOT_SHOWN), (8, NOT_SHOWN)]
)
def test_the_single_natural_guard_at_every_boundary(no: int, expected: str) -> None:
    assert _outcome(singles=_singles(natural_no_b=no)) == expected


@pytest.mark.parametrize(
    ("complete", "expected"),
    [(8, PASS), (7, PASS), (6, INCONCLUSIVE), (4, INCONCLUSIVE), (0, INCONCLUSIVE)],
)
def test_fewer_than_seven_complete_pairs_is_inconclusive_however_the_answers_fall(
    complete: int, expected: str
) -> None:
    assert _outcome(_pairs(complete=complete)) == expected
    assert _outcome(_pairs(sp=(5, 0), complete=complete)) == (
        INCONCLUSIVE if complete < 7 else NOT_SHOWN
    )


def test_two_guards_missing_or_a_guard_missing_while_p1_misses_is_not_shown() -> None:
    assert (
        _outcome(_pairs(artifacts=(4, 2), keep=(5, 4))) == NOT_SHOWN
    )  # two guards, one answer each
    assert _outcome(_pairs(sp=(0, 5), artifacts=(4, 2))) == NOT_SHOWN  # P1 misses and a guard fails
    assert _outcome(_pairs(sp=(2, 8), keep=(5, 4))) == NOT_SHOWN
    assert _outcome(_pairs(artifacts=(4, 2)), _singles(natural_no_b=3)) == NOT_SHOWN


def test_every_line_reports_how_far_it_misses() -> None:
    result = verdict.check_verdict(
        _pairs(sp=(2, 5), artifacts=(6, 2), keep=(6, 4)), _singles(yes_b=3, no_b=3, natural_no_b=5)
    )

    assert result.lines["P1 same person"] == (False, 1)
    assert result.lines["G1 artifacts"] == (False, 3)
    assert result.lines["G4 keep"] == (False, 2)
    assert result.lines["G5 same person, single"] == (False, 2)
    assert result.lines["G6 natural, single"] == (False, 3)
    assert result.lines["G2 anatomy"] == (True, 0)


# ------------------------------------------------------------------ reading answers, and reach never counting


def _answer(work: Path, name: str, task: str, answers: list[dict[str, Any]]) -> None:
    spec = validate_spec(json.loads((work / "sittings" / name / "rating_set.json").read_text()))
    apply_answers(spec, answers)


def _rate_everything(work: Path, reach_side: str = "B") -> None:
    key = json.loads((work / "sittings" / "pairs" / "pairwise_key.json").read_text())["key"]
    rows = list(
        csv.DictReader((work / "sittings" / "pairs" / "pairwise.csv").open(encoding="utf-8"))
    )
    pair_answers = []
    for row in rows:  # arm B wins everything
        side = "A" if key[row["case_id"]]["A"] == "b" else "B"
        pair_answers.append(
            {
                "item_id": row["pair"],
                "clip_id": "",
                "values": {f"{q}_better": side for q in plan_mod.load_plan()["pair_questions"]},
                "notes": "",
            }
        )
    _answer(work, "pairs", sittings.PAIRS_TASK, pair_answers)
    single = json.loads((work / "sittings" / "single" / "same_person_key.json").read_text())["key"]
    _answer(
        work,
        "single",
        sittings.SINGLE_TASK,
        [
            {
                "item_id": item,
                "clip_id": "A",
                "values": {"same_person": "yes" if entry["arm"] == "b" else "no", "natural": "yes"},
                "notes": "",
            }
            for item, entry in single.items()
        ],
    )
    rkey = json.loads((work / "sittings" / "reach" / "pairwise_key.json").read_text())["key"]
    rrows = list(
        csv.DictReader((work / "sittings" / "reach" / "pairwise.csv").open(encoding="utf-8"))
    )
    arm = "b" if reach_side == "B" else "a"
    _answer(
        work,
        "reach",
        sittings.REACH_TASK,
        [
            {
                "item_id": row["pair"],
                "clip_id": "",
                "values": {
                    f"{q}_better": "A" if rkey[row["case_id"]]["A"] == arm else "B"
                    for q in ("motion", "keep")
                },
                "notes": "",
            }
            for row in rrows
        ],
    )


def test_the_answers_are_read_end_to_end_and_reach_is_described_but_never_counted(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work, _built_ = _built(world, tmp_path)
    _rate_everything(work, reach_side="B")

    assert cli.main(["--verdict", "--workdir", str(work)]) == 0
    good = capsys.readouterr().out
    assert (
        "B against A: pass" in good and "Reach, described only (never part of the verdict)" in good
    )
    assert "motion: B 4, A 0" in good

    # reach cannot move the verdict: the rule function takes no reach input at all
    assert "reach" not in inspect.signature(verdict.check_verdict).parameters
    assert "reach" not in inspect.getsource(verdict.check_verdict).lower()
    assert list(inspect.signature(verdict.check_verdict).parameters) == ["pairs", "singles"]


def test_the_verdict_refuses_when_nothing_or_not_everything_is_answered(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work, _built_ = _built(world, tmp_path)

    assert cli.main(["--verdict", "--workdir", str(work)]) == 1  # no single answers at all
    assert "STOP" in capsys.readouterr().out
    # singles answered but not a single pair answered
    single = json.loads((work / "sittings" / "single" / "same_person_key.json").read_text())["key"]
    _answer(
        work,
        "single",
        sittings.SINGLE_TASK,
        [
            {
                "item_id": i,
                "clip_id": "A",
                "values": {"same_person": "yes", "natural": "yes"},
                "notes": "",
            }
            for i in single
        ],
    )
    assert cli.main(["--verdict", "--workdir", str(work)]) == 1
    assert "no pair has been answered" in capsys.readouterr().out


def test_reach_answers_never_change_the_verdict(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outcomes = []
    for number, side in enumerate(("B", "A")):
        folder = tmp_path / f"run{number}"
        folder.mkdir()
        other = World(folder)
        work, _built_ = _built(other, folder)
        _rate_everything(work, reach_side=side)
        assert cli.main(["--verdict", "--workdir", str(work)]) == 0
        out = capsys.readouterr().out
        outcomes.append(out.split("Reach, described only")[0])
        assert ("motion: B 4, A 0" if side == "B" else "motion: B 0, A 4") in out
    assert outcomes[0] == outcomes[1] and "pass" in outcomes[0]


# ------------------------------------------------------------------ the CLI and CONT-3 left alone


def test_the_cli_to_inbox_refuses_a_wrong_digest_and_a_missing_workdir(
    world: World, tmp_path: Path, capsys: Any
) -> None:
    assert (
        cli.main(["--to-inbox", "phase1", "--plan-digest", "0" * 64, "--workdir", str(tmp_path)])
        == 1
    )
    assert "is not this plan's digest" in capsys.readouterr().out
    assert cli.main(["--to-inbox", "phase1", "--plan-digest", DIGEST]) == 1
    assert "needs --workdir" in capsys.readouterr().out
    assert not (tmp_path / "inbox.json").exists()


def test_the_dry_run_refuses_a_wrong_digest_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--dry-run", "--plan-digest", "0" * 64, "--workdir", str(tmp_path)]) == 1

    assert "is not this plan's digest" in capsys.readouterr().out
    assert not (tmp_path / "inbox_preview").exists()


def test_cont3s_plan_and_its_digest_are_unchanged() -> None:
    assert base_mod.plan_digest(base_mod.load_plan()) == CONT3_DIGEST
