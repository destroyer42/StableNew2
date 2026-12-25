"""ANIM-LONG-HARNESS: the GPU test's plan, digest, dry run, run driver, sittings and cache comparison.

Hermetic and GPU-free: a synthetic config (pictures, a FFmpeg test movie and a made-up prompt) stands in for the owner's, the run
driver uses a fake session, and the offline compile runs the real controller with a capturing job service.  Nothing starts or
contacts ComfyUI, Forge or the app, and nothing is queued.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.video.motion_intent import length_policy
from src.video.workflow_catalog_wan_animate2 import cache_variant
from src.video.workflow_frame_count import frame_count_policy
from tests.app.test_phone_follow import _movie, needs_ffmpeg
from tools.qualification.anim_long import __main__ as cli
from tools.qualification.anim_long import plan as plan_mod
from tools.qualification.anim_long import run as run_mod
from tools.qualification.anim_long import sittings

pytestmark = pytest.mark.tool_nightly

PROMPT = "zxq-secret-words-of-the-subject"


def _config(tmp_path: Path, *, movie: bool = False) -> Path:
    """A config of three cases; ``wave`` is the re-run case and, with ``long``, a 10 s driver."""

    root = tmp_path / "inputs"
    root.mkdir(exist_ok=True)
    subjects, drivers, cases = {}, {}, []
    for index, (name, long) in enumerate(
        (("a_armor_wave", True), ("b_armor_dance", False), ("c_fullbody_run", True))
    ):
        picture = root / f"{name}.png"
        Image.new("RGB", (480, 832), (index * 40, 20, 90)).save(picture)
        driver = root / f"{name}.mp4"
        if movie:
            _movie(driver, frames=240)
        else:
            driver.write_bytes(f"driver {name}".encode())
        subjects[name] = {
            "picture": str(picture),
            "sha256": plan_mod.file_sha256(picture),
            "prompt": f"{PROMPT} {name}",
        }
        drivers[name] = {
            "path": str(driver),
            "sha256": plan_mod.file_sha256(driver),
            "frames": 240 if long else 60,
            "fps": 24.0,
        }
        cases.append({"case_id": name, "subject": name, "driver": name, "long": long})
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "schema": plan_mod.CONFIG_SCHEMA,
                "seed": 1210,
                "subjects": subjects,
                "drivers": drivers,
                "cases": cases,
            }
        ),
        encoding="utf-8",
    )
    return path


def _cases(tmp_path: Path) -> tuple[plan_mod.Case, ...]:
    return plan_mod.load_config(_config(tmp_path))


# ------------------------------------------------------------------ the plan


def test_the_engine_policy_is_the_catalogs() -> None:
    registry = DefaultWorkflowRegistryPort()
    spec = registry.get("wan_animate2_drive_i2v_v1", "1.4.0")
    assert length_policy(frame_count_policy(spec)) == plan_mod.POLICY
    assert cache_variant("wan_animate2_drive_i2v_v1", "1.4.0") == (
        "wan_animate2_drive_i2v_v1",
        "1.5.0",
    )


def test_the_arms_are_the_ones_asked_for() -> None:
    controls = {arm: a.changed_controls() for arm, a in plan_mod.ARMS.items()}
    assert controls["ref_1.15"] == {"reference_image_strength": 1.15}
    assert controls["ref_1.30"] == {"reference_image_strength": 1.3}
    assert controls["pose_end_0.85"] == {"pose_end_percent": 0.85}
    assert controls["pose_end_0.70"] == {"pose_end_percent": 0.7}
    assert controls["base"] == controls["cache_on"] == {}
    assert plan_mod.ARMS["cache_on"].cache and not plan_mod.ARMS["base"].cache
    assert (plan_mod.ARMS["blend_0"].blend, plan_mod.ARMS["blend_4"].blend) == (0, 4)
    assert plan_mod.ARMS["blend_0"].whole and plan_mod.ARMS["blend_4"].whole


def test_jobs_share_the_baseline_and_whole_driver_runs_only_on_long_cases(tmp_path: Path) -> None:
    cases = _cases(tmp_path)
    jobs = plan_mod.jobs_of(cases)
    keys = [job.key for job in jobs]
    assert len(keys) == len(set(keys)) == 22  # 3 base + 3 cache + 6 ref + 6 pose + 4 whole
    assert [k for k in keys if k.endswith("__base")] == [f"{c}__base" for c in sorted_cases(cases)]
    assert {k for k in keys if "blend" in k} == {
        f"{c}__blend_{b}" for c in ("a_armor_wave", "c_fullbody_run") for b in (0, 4)
    }
    rerun = plan_mod.jobs_of(cases, ["rerun"])
    assert [job.key for job in rerun] == ["a_armor_wave__base"]
    pose = plan_mod.jobs_of(cases, ["pose"])
    assert len(pose) == 9 and all(job.arm.arm_id.startswith(("base", "pose")) for job in pose)


def sorted_cases(cases: tuple[plan_mod.Case, ...]) -> list[str]:
    return [case.case_id for case in cases]


def test_parts_and_the_estimate(tmp_path: Path) -> None:
    cases = _cases(tmp_path)
    whole = list(plan_mod.jobs_of(cases, ["blend"]))
    assert {job.key: plan_mod.parts_of(job) for job in whole} == {
        "a_armor_wave__blend_0": 2,
        "c_fullbody_run__blend_0": 2,
        "a_armor_wave__blend_4": 2,
        "c_fullbody_run__blend_4": 2,
    }
    assert plan_mod.estimate_minutes(whole) == (80, 112)
    assert plan_mod.estimate_minutes(plan_mod.jobs_of(cases, ["rerun"])) == (10, 14)


def test_a_driver_that_is_not_longer_than_a_clip_cannot_be_flagged_long(tmp_path: Path) -> None:
    path = _config(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["cases"][1]["long"] = True  # 60 frames
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(plan_mod.PlanRefused, match="not longer than one clip"):
        plan_mod.load_config(path)


@pytest.mark.parametrize(
    "mutate, expect",
    [
        (lambda d: d.update(schema="other"), "schema"),
        (lambda d: d["cases"][0].update(subject="nobody"), "known subject"),
        (lambda d: d["cases"].append(dict(d["cases"][0])), "repeat"),
        (lambda d: d.update(cases=[]), "no case"),
    ],
)
def test_a_bad_config_is_refused_with_its_problems(
    tmp_path: Path, mutate: Any, expect: str
) -> None:
    path = _config(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    mutate(data)
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(plan_mod.PlanRefused) as caught:
        plan_mod.load_config(path)
    assert expect in "; ".join(caught.value.problems)


def test_the_digest_covers_the_inputs_and_not_the_words(tmp_path: Path) -> None:
    path = _config(tmp_path)
    cases = plan_mod.load_config(path)
    digest = plan_mod.plan_digest(cases)
    assert digest == plan_mod.plan_digest(plan_mod.load_config(path))
    assert PROMPT not in json.dumps(plan_mod.plan_record(cases))
    assert plan_mod.plan_digest(cases, ["cache"]) != digest
    data = json.loads(path.read_text(encoding="utf-8"))
    data["subjects"]["b_armor_dance"]["prompt"] = "other words"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert plan_mod.plan_digest(plan_mod.load_config(path)) != digest


def test_files_are_rechecked_in_place(tmp_path: Path) -> None:
    cases = _cases(tmp_path)
    assert plan_mod.check_files(cases) == []
    Path(cases[0].driver).write_bytes(b"changed")
    Path(cases[1].picture).unlink()
    assert plan_mod.check_files(cases) == [
        "a_armor_wave: the driver changed since the config was written",
        "b_armor_dance: the picture is missing",
    ]


# ------------------------------------------------------------------ the command line


def test_dry_run_prints_the_plan_and_never_the_words(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    cases = plan_mod.load_config(config)
    assert cli.main(["--dry-run", "--config", str(config), "--check-files"]) == 0
    out = capsys.readouterr().out
    assert "22 job(s)" in out and plan_mod.plan_digest(cases) in out
    assert "a_armor_wave__blend_4" in out and "whole driver, 2 parts, join blend 4" in out
    assert "engine 1.5.0 (pose cache)" in out
    assert "estimated GPU time" in out and "every picture and driver is present" in out
    assert PROMPT not in out


def test_dry_run_says_when_a_digest_does_not_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    assert cli.main(["--dry-run", "--config", str(config), "--plan-digest", "0" * 64]) == 0
    assert "DOES NOT MATCH" in capsys.readouterr().out


def test_a_missing_config_and_unknown_choices_are_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--dry-run", "--config", str(tmp_path / "none.json")]) == 1
    config = _config(tmp_path)
    assert cli.main(["--dry-run", "--config", str(config), "--groups", "nope"]) == 1
    assert cli.main(["--dry-run", "--config", str(config), "--cases", "nope"]) == 1
    assert cli.main(["--report"]) == 1
    capsys.readouterr()


def test_cases_and_groups_narrow_the_plan_and_its_digest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    assert (
        cli.main(
            ["--dry-run", "--config", str(config), "--groups", "cache", "--cases", "b_armor_dance"]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "2 job(s)" in out and "b_armor_dance__base" in out and "b_armor_dance__cache_on" in out
    assert "a_armor_wave" not in out


def test_run_refuses_a_wrong_digest_and_a_used_folder_before_anything_starts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    made: list[Any] = []
    args = ["--run", "--config", str(config), "--workdir", str(tmp_path / "work")]
    assert (
        cli.run_plan(cli.build_parser().parse_args([*args, "--plan-digest", "bad"]), made.append)
        == 1
    )
    assert "is not the digest of this plan" in capsys.readouterr().out
    cases = plan_mod.load_config(config)
    good = plan_mod.plan_digest(cases)
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "earlier.txt").write_text("evidence")
    assert (
        cli.run_plan(cli.build_parser().parse_args([*args, "--plan-digest", good]), made.append)
        == 1
    )
    assert "is not empty" in capsys.readouterr().out
    Path(cases[0].picture).write_bytes(b"x")
    assert (
        cli.run_plan(cli.build_parser().parse_args([*args, "--plan-digest", good]), made.append)
        == 1
    )
    assert "not as the config names them" in capsys.readouterr().out
    assert made == []


# ------------------------------------------------------------------ the run driver and the report


class FakeSession:
    def __init__(self, tmp_path: Path, *, fail: dict[str, dict[str, Any]] | None = None) -> None:
        self.tmp, self.fail, self.ran = tmp_path, fail or {}, []

    def submit(self, job: plan_mod.Job) -> str:
        return f"id-{job.key}"

    def run(self, job_id: str, job: plan_mod.Job) -> dict[str, Any]:
        self.ran.append(job.key)
        record: dict[str, Any] = {
            "status": "completed",
            "wall_seconds": 100.0 + len(self.ran),
            "before": {"running": False},
            "peaks": {"ram_available_min_gb": 30.0 - len(self.ran), "vram_peak_mib": 20000},
        }
        clip = self.tmp / "clips" / f"{job.key}.mp4"
        clip.parent.mkdir(exist_ok=True)
        # A blend sitting pairs two settings: their clips differ, or the set is refused as identical.
        made = job.key if "blend" in job.key else job.key.split("__")[0]
        clip.write_bytes(made.encode() + (b"-on" if job.arm.cache else b""))
        record["video"] = {"path": str(clip), "sha256": plan_mod.file_sha256(clip)}
        record.update(self.fail.get(job.key, {}))
        return record


def _digest_of_name(path: Path) -> str:
    return f"frames-{path.name.split('__')[0]}"


def test_run_jobs_records_each_job_and_the_cache_comparison(tmp_path: Path) -> None:
    cases = _cases(tmp_path)
    jobs = plan_mod.jobs_of(cases, ["cache"])
    code, record = run_mod.run_jobs(
        jobs,
        FakeSession(tmp_path),
        tmp_path / "work",
        digest="d",
        total_ram_gb=64.0,
        digest_frames=_digest_of_name,
    )
    assert code == 0 and record["stopped"] is None
    saved = json.loads((tmp_path / "work" / "run.json").read_text(encoding="utf-8"))
    assert saved["plan_digest"] == "d" and set(saved["jobs"]) == {job.key for job in jobs}
    first = saved["jobs"]["a_armor_wave__base"]
    assert first["peak_ram_used_gb"] == 64.0 - 29.0 and first["cold_warm"] == "cold"
    assert first["frames_digest"] == "frames-a_armor_wave"
    rows = {row["case_id"]: row for row in sittings.cache_report(saved)}
    assert set(rows) == {"a_armor_wave", "b_armor_dance", "c_fullbody_run"}
    # the fake writes different bytes for the cache arm but the same decoded frames
    assert (
        rows["a_armor_wave"]["same_file"] is False and rows["a_armor_wave"]["same_frames"] is True
    )
    assert rows["a_armor_wave"]["wall_seconds_off"] == 101.0
    assert "same frames True" in sittings.cache_report_text(list(rows.values()))


def test_a_device_loss_stops_the_run_and_a_failed_job_is_recorded(tmp_path: Path) -> None:
    cases = _cases(tmp_path)
    jobs = plan_mod.jobs_of(cases, ["ref"])
    lost = FakeSession(
        tmp_path,
        fail={"b_armor_dance__base": {"status": "failed", "error": "CUDA error: device lost"}},
    )
    code, record = run_mod.run_jobs(jobs, lost, tmp_path / "w1", digest="d")
    assert code == run_mod.EXIT_DEVICE_LOSS and "device-loss" in record["stopped"]
    assert lost.ran == ["a_armor_wave__base", "b_armor_dance__base"]
    refused = FakeSession(tmp_path)
    refused.submit = lambda job: (_ for _ in ()).throw(run_mod.SubmitRefused("no driver"))  # type: ignore[method-assign]
    code, record = run_mod.run_jobs(jobs[:1], refused, tmp_path / "w2", digest="d")
    assert code == run_mod.EXIT_JOB_FAILED
    assert record["jobs"]["a_armor_wave__base"] == {
        "job": "a_armor_wave__base",
        "status": "refused",
        "error": "no driver",
    }


def test_the_frames_digest_hashes_every_decoded_frame() -> None:
    output = b"#format\n0, 0, 0, 1, 10, aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n0, 1, 1, 1, 10, bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n"
    one = run_mod.frames_digest(Path("a.mp4"), runner=lambda _c: output, ffmpeg="ffmpeg")
    two = run_mod.frames_digest(Path("b.mp4"), runner=lambda _c: output, ffmpeg="ffmpeg")
    other = run_mod.frames_digest(
        Path("c.mp4"), runner=lambda _c: output[:-30] + b"c" * 32 + b"\n", ffmpeg="ffmpeg"
    )
    assert one == two and one != other
    assert run_mod.frames_digest(Path("d.mp4"), runner=lambda _c: b"", ffmpeg="ffmpeg") is None


def test_ram_used_is_total_minus_the_lowest_available() -> None:
    assert run_mod.ram_used_gb({"ram_available_min_gb": 12.5}, 64.0) == 51.5
    assert run_mod.ram_used_gb({"ram_available_min_gb": 0.0}, 64.0) is None
    assert run_mod.ram_used_gb({"ram_available_min_gb": 5}, None) is None


# ------------------------------------------------------------------ the sittings


def _finished_run(tmp_path: Path, config: Path) -> tuple[Path, tuple[plan_mod.Case, ...]]:
    cases = plan_mod.load_config(config)
    work = tmp_path / "work"
    run_mod.run_jobs(
        plan_mod.jobs_of(cases),
        FakeSession(tmp_path),
        work,
        digest="d",
        total_ram_gb=64.0,
        digest_frames=_digest_of_name,
        select_joined=lambda raw, _job_id: {  # the fake clip stands in for a proven joined movie
            "path": raw["video"]["path"],
            "sha256": raw["video"]["sha256"],
        },
    )
    return work, cases


def test_sittings_are_blind_built_on_demand_and_never_rebuilt(tmp_path: Path) -> None:
    work, cases = _finished_run(tmp_path, _config(tmp_path))
    by_case = {case.case_id: case for case in cases}
    record = sittings.load_run(work)
    built = sittings.build("cache", record, by_case, work)
    folder = work / "sittings" / "cache"
    assert built["task_id"] == "anim-long-cache" and (folder / "rating_set.json").is_file()
    blind = sorted(path.name for path in (folder / "pairwise_blind").iterdir())
    assert blind and not any(
        arm in name for name in blind for arm in ("base", "cache_on", "a_armor")
    )
    key = json.loads((folder / "pairwise_key.json").read_text(encoding="utf-8"))
    assert "cache_on" in json.dumps(key)  # the arms are in the key, which stays on the PC
    with pytest.raises(sittings.SittingRefused, match="never rebuilt"):
        sittings.build("cache", record, by_case, work)
    sittings.build("blend", record, by_case, work)
    rerun = sittings.build("rerun", record, by_case, work)
    spec = json.loads(Path(rerun["spec"]).read_text(encoding="utf-8"))
    assert [item["item_id"] for item in spec["items"]] == ["s01"]  # one case: a_armor_wave
    assert json.loads((work / "sittings" / "rerun" / "same_person_key.json").read_text("utf-8"))[
        "key"
    ] == {"s01": {"case_id": "a_armor_wave", "arm": "base"}}
    with pytest.raises(sittings.SittingRefused, match="unknown sitting"):
        sittings.build("nope", record, by_case, work)


def test_a_sitting_needs_both_arms_completed(tmp_path: Path) -> None:
    config = _config(tmp_path)
    cases = plan_mod.load_config(config)
    work = tmp_path / "work"
    run_mod.run_jobs(plan_mod.jobs_of(cases, ["rerun"]), FakeSession(tmp_path), work, digest="d")
    record = sittings.load_run(work)
    with pytest.raises(sittings.SittingRefused, match="both base and cache_on"):
        sittings.build("cache", record, {c.case_id: c for c in cases}, work)
    with pytest.raises(sittings.SittingRefused, match="no readable run.json"):
        sittings.load_run(tmp_path / "empty")


def test_the_report_and_the_sitting_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    work, _cases_ = _finished_run(tmp_path, config)
    assert cli.main(["--report", "--workdir", str(work)]) == 0
    out = capsys.readouterr().out
    assert "cache off vs on" in out and "same frames True" in out
    assert (
        cli.main(
            [
                "--build-sittings",
                "--config",
                str(config),
                "--workdir",
                str(work),
                "--sitting",
                "cache",
            ]
        )
        == 0
    )
    assert "built anim-long-cache" in capsys.readouterr().out
    rating = tmp_path / "rating"
    registering = ["--build-sittings", "--config", str(config), "--workdir", str(work)]
    registering += ["--sitting", "blend", "--register", "--rating-folder", str(rating)]
    assert cli.main(registering) == 0
    assert (rating / "anim-long-blend.json").is_file()
    # a sitting that exists is never rebuilt over its answers
    assert (
        cli.main(
            [
                "--build-sittings",
                "--config",
                str(config),
                "--workdir",
                str(work),
                "--sitting",
                "cache",
            ]
        )
        == 1
    )
    capsys.readouterr()


# ------------------------------------------------------------------ the offline compile


@needs_ffmpeg
def test_compile_builds_every_job_through_the_controller_without_queueing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path, movie=True)
    work = tmp_path / "dry"
    args = [
        "--dry-run",
        "--compile",
        "--config",
        str(config),
        "--workdir",
        str(work),
        "--cases",
        "c_fullbody_run",
    ]
    assert cli.main([*args, "--groups", "cache", "pose", "blend"]) == 0
    out = capsys.readouterr().out
    rows = [json.loads(line.strip()) for line in out.splitlines() if line.strip().startswith('{"')]
    by_job = {row["job"]: row for row in rows}
    assert by_job["c_fullbody_run__base"]["workflow"].endswith("@1.4.0")
    assert by_job["c_fullbody_run__cache_on"]["workflow"].endswith("@1.5.0")
    assert by_job["c_fullbody_run__pose_end_0.70"]["operator_controls"]["pose_end_percent"] == 0.7
    assert by_job["c_fullbody_run__blend_4"]["segments"] == 2
    assert (
        by_job["c_fullbody_run__blend_4"]["plan_digest"]
        != by_job["c_fullbody_run__blend_0"]["plan_digest"]
    )
    assert by_job["c_fullbody_run__base"]["frame_count"] == 121
    assert PROMPT not in out
    assert "pose_prompt" not in out


def test_the_capturing_service_keeps_records_and_queues_nothing() -> None:
    service = run_mod.CapturingJobService()
    assert service.submit_njrs([SimpleNamespace(), SimpleNamespace()], None) == [
        "dry-001",
        "dry-002",
    ]
    assert len(service.records) == 2
