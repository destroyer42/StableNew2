"""CHAR-LIB CL-S1: the screen's plan and digest, poses, offline compile, guarded run, blind sitting and verdict.

Hermetic and GPU-free: synthetic 768x1024 pictures stand in for the owner's (the plan is copied and re-pinned to them), the
checkpoint-family evidence is injected, and the arm executor is replaced by a fake that writes what a finished arm leaves. The
compile runs through the real PromptPack builder (with the CL-0 identity units) and Review's Klein edit builder. Nothing starts
or contacts Forge, ComfyUI or the app.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import re
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.conditioning import pose_advisories
from src.video.video_eval_rating_task import apply_answers, load_rating_specs, validate_spec
from tools.qualification.char_lib_cls1 import __main__ as cli
from tools.qualification.char_lib_cls1 import compile as compile_mod
from tools.qualification.char_lib_cls1 import plan as plan_mod
from tools.qualification.char_lib_cls1 import poses, sittings, verdict
from tools.qualification.char_lib_cls1 import retry as retry_mod
from tools.qualification.char_lib_cls1 import run as run_mod

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "work_packages" / "CHAR-LIB_character_library_design.md"
PLAN_DIGEST = "c26312d17acea4b0fce65ea1a603389dbc783660590bba74f20a2e9250645ccc"
_SDXL = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
FAMILY = {"family_lookup": lambda _name: _SDXL, "header_probe": lambda _name: _SDXL}


@pytest.fixture(autouse=True)
def _forge_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    for target in (
        "src.image_backends.image_backend_types.configured_image_backend_id",
        "src.pipeline.klein_edit_reprocess.configured_image_backend_id",
        "src.pipeline.reprocess_builder.configured_image_backend_id",
    ):
        try:
            monkeypatch.setattr(target, lambda: "forge_webui")
        except AttributeError:
            pass


_POSE_CHECK = pose_advisories.looks_like_openpose
_POSE_ANSWERS: dict[tuple[tuple[int, ...], str], bool] = {}


@pytest.fixture(autouse=True)
def _pose_check_once_per_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real pose-map check, asked once for each picture: its answer depends on the pixels alone."""

    def check(rgb: Any) -> bool:
        array = np.asarray(rgb)
        key = (array.shape, hashlib.sha256(array.tobytes()).hexdigest())
        if key not in _POSE_ANSWERS:
            _POSE_ANSWERS[key] = _POSE_CHECK(rgb)
        return _POSE_ANSWERS[key]

    monkeypatch.setattr(pose_advisories, "looks_like_openpose", check)


@cache
def _png(shade: int, size: tuple[int, int], text: str = "") -> bytes:
    """The synthetic picture's file, encoded once per test process: hundreds of tests' pictures are the same few."""

    image = Image.new("RGB", size, (shade, 90, 60))
    for x in range(0, size[0], 11):
        image.putpixel((x, shade), (255, 255, 255))
    info = PngInfo()
    if text:
        info.add_text("parameters", text)
    out = io.BytesIO()
    image.save(out, format="PNG", pnginfo=info if text else None)
    return out.getvalue()


def _picture(
    path: Path, shade: int, size: tuple[int, int] = (768, 1024), *, text: str = ""
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_png(shade, size, text))
    return path


class World:
    """The plan re-pinned to synthetic pictures, and a private workspace holding them and the drawn pose maps."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.plan = plan_mod.load_plan()
        for number, character in enumerate(self.plan["characters"]):
            original = _picture(tmp_path / "originals" / f"{character['id']}.png", 20 + number)
            character["original_sha256"] = plan_mod.file_sha256(original)
        self.workspace = compile_mod.prepare_workspace(
            self.plan, tmp_path / "work", label_file=None, search_dirs=[tmp_path / "originals"]
        )

    def compile(self, arm: str) -> list[tuple[plan_mod.Job, Any]]:
        return compile_mod.compile_arm(self.plan, self.workspace, arm, **FAMILY)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _doc_block() -> dict[str, Any]:
    text = DOC.read_text(encoding="utf-8")
    block = text.split("<!-- cls1-plan:begin -->")[1].split("<!-- cls1-plan:end -->")[0]
    return json.loads(block.split("```json")[1].split("```")[0])


# ------------------------------------------------------------------ the plan and its digest


def test_the_plan_the_harness_holds_is_the_block_in_the_work_package_and_has_its_digest() -> None:
    plan = plan_mod.load_plan()
    text = DOC.read_text(encoding="utf-8")

    assert plan == _doc_block()  # the doc and the harness cannot drift apart
    assert plan_mod.plan_digest(plan) == PLAN_DIGEST
    assert text.count(f"**Plan digest:** `{PLAN_DIGEST}`") == 1
    assert f"-PlanDigest {PLAN_DIGEST}" in text or f"--plan-digest {PLAN_DIGEST}" in text


def test_the_plan_is_five_arms_of_twelve_paired_pictures() -> None:
    plan = plan_mod.load_plan()
    jobs = plan_mod.all_jobs(plan)

    assert plan_mod.arms_of(plan) == ("A0", "A1", "A2", "A3", "A4")
    assert (len(plan["characters"]), len(plan["cases"]), plan_mod.job_count(plan)) == (3, 4, 60)
    assert len({job.job_id for job in jobs}) == 60
    seeds = {(j.character, j.case): j.seed for j in plan_mod.jobs_of(plan, "A0")}
    assert len(set(seeds.values())) == 12  # one seed per case
    for arm in plan_mod.arms_of(plan):  # shared by every arm (paired)
        assert {(j.character, j.case): j.seed for j in plan_mod.jobs_of(plan, arm)} == seeds
    assert plan_mod.estimate_minutes(plan) == (44, 69)  # about 1 h, plan 1.5 h
    assert len({c["original_sha256"] for c in plan["characters"]}) == 3


def test_every_word_the_screen_uses_is_sfw() -> None:
    plan = plan_mod.load_plan()
    words = [c["description"] for c in plan["characters"]]
    words += [c["setting"] + " " + c["klein"] for c in plan["cases"]]
    words += list(plan["prompt_rule"].values())
    banned = re.compile(
        r"nsfw|nude|naked|explicit|lingerie|bikini|topless|underwear|sexy|erotic|cleavage|swimsuit|bra\b|panties",
        re.IGNORECASE,
    )

    assert not [w for w in words if banned.search(w)]
    assert banned.search(plan["negative_prompt"])  # the negative prompt is where adult words belong
    assert plan["content"].startswith("sfw only")


def test_a_changed_seed_weight_or_wording_changes_the_digest() -> None:
    plan = plan_mod.load_plan()
    seeded, weighed, worded, ruled = (copy.deepcopy(plan) for _ in range(4))
    seeded["seeds"]["jasnah"]["c1"] += 1
    weighed["arms"]["A1"]["identity_units"][0]["weight"] = 0.6
    worded["cases"][0]["setting"] += "!"
    ruled["pass_rule"]["keep_yes_min"] = 5

    assert len({plan_mod.plan_digest(p) for p in (plan, seeded, weighed, worded, ruled)}) == 5


def test_the_pass_rule_and_arm_table_match_the_design_wording() -> None:
    plan = plan_mod.load_plan()
    rule = plan["pass_rule"]

    assert (rule["same_person_yes_min"], rule["net_over_control_min"]) == (8, 4)
    assert (rule["pose_setting_ok_min"], rule["keep_yes_min"], rule["control"]) == (10, 6, "A0")
    assert [len(plan["arms"][a]["identity_units"]) for a in plan_mod.ARMS] == [0, 1, 1, 2, 0]
    assert [plan["arms"][a]["pose"] for a in plan_mod.ARMS] == [True, True, True, False, False]
    assert plan["checkpoint"] == "photoMomentumSDXLNSFW_v20.safetensors"
    assert plan["adetailer"]["enabled"] is True


# ------------------------------------------------------------------ the pose maps


def test_the_drawn_pose_maps_are_the_pinned_pixels_and_pass_the_cn_ux_checks(
    tmp_path: Path,
) -> None:
    plan = plan_mod.load_plan()
    size = [plan["recipe"]["width"], plan["recipe"]["height"]]
    files = poses.write_pose_library(plan["poses"], size, tmp_path / "lib")

    assert sorted(files) == sorted(plan["poses"])
    for name in files.values():
        with Image.open(tmp_path / "lib" / name) as image:
            assert image.size == (768, 1024)
    assert (
        poses.advisories(tmp_path / "lib", files, size) == {}
    )  # no name/size, twin, aspect or colour advisory
    assert (
        len({spec["pixels_sha256"] for spec in plan["poses"].values()}) == 4
    )  # no two maps are twins


def test_a_pose_whose_pixels_differ_from_the_plan_or_leave_the_canvas_is_refused(
    tmp_path: Path,
) -> None:
    plan = plan_mod.load_plan()
    size = [768, 1024]
    moved = copy.deepcopy(plan["poses"])
    moved["standing"]["keypoints"][0][0] += 1
    with pytest.raises(poses.PoseSpecError, match="standing"):
        poses.write_pose_library(moved, size, tmp_path / "a")
    outside = copy.deepcopy(plan["poses"]["waving"]["keypoints"])
    outside[4][1] = -5
    with pytest.raises(poses.PoseSpecError, match="outside"):
        poses.render_pose(outside, size)
    with pytest.raises(poses.PoseSpecError, match="18 keypoints"):
        poses.render_pose(outside[:5], size)


def test_a_map_the_advisories_flag_is_reported(tmp_path: Path) -> None:
    library = tmp_path / "lib"
    library.mkdir()
    Image.new("RGB", (1200, 800), (0, 0, 0)).save(library / "wrong_768x1024.png")

    found = poses.advisories(library, {"x": "wrong_768x1024.png"}, [768, 1024])

    assert set(found["wrong_768x1024.png"]) >= {"name_size_mismatch", "aspect_mismatch"}


# ------------------------------------------------------------------ reference pictures


def test_a_picture_is_found_by_its_hash_not_its_name_and_a_changed_one_is_refused(
    tmp_path: Path,
) -> None:
    plan = plan_mod.load_plan()
    for number, character in enumerate(plan["characters"]):
        original = _picture(tmp_path / "originals" / f"renamed_{number}.png", 30 + number)
        character["original_sha256"] = plan_mod.file_sha256(original)

    prepared = plan_mod.prepare_references(plan, tmp_path / "ids", None, [tmp_path / "originals"])
    assert sorted(prepared) == ["adolin", "dalinar", "jasnah"]
    assert (
        prepared["jasnah"].read_bytes() == (tmp_path / "originals" / "renamed_0.png").read_bytes()
    )

    plan["characters"][0]["original_sha256"] = "0" * 64
    with pytest.raises(plan_mod.SourceRefused, match="jasnah: no file"):
        plan_mod.prepare_references(plan, tmp_path / "ids2", None, [tmp_path / "originals"])


def test_a_reference_of_another_size_is_refused_because_klein_admits_only_the_plans_sizes(
    tmp_path: Path,
) -> None:
    plan = plan_mod.load_plan()
    for number, character in enumerate(plan["characters"]):
        size = (576, 1024) if number == 1 else (768, 1024)
        original = _picture(tmp_path / "originals" / f"p{number}.png", 40 + number, size)
        character["original_sha256"] = plan_mod.file_sha256(original)

    with pytest.raises(plan_mod.SourceRefused, match=r"dalinar: the picture is 576x1024"):
        plan_mod.prepare_references(plan, tmp_path / "ids", None, [tmp_path / "originals"])


def test_the_labels_file_names_candidates_but_only_bytes_decide(tmp_path: Path) -> None:
    plan = plan_mod.load_plan()
    originals = []
    for number, character in enumerate(plan["characters"]):
        original = _picture(tmp_path / "elsewhere" / f"q{number}.png", 50 + number)
        character["original_sha256"] = plan_mod.file_sha256(original)
        originals.append(str(original))
    labels = tmp_path / "labels.json"
    labels.write_text(
        json.dumps({"sources": [{"path": p} for p in [str(tmp_path / "missing.png"), *originals]]}),
        encoding="utf-8",
    )

    found, missing = plan_mod.find_originals(plan, labels, [])

    assert missing == [] and {k: str(v) for k, v in found.items()} == dict(
        zip(["jasnah", "dalinar", "adolin"], originals, strict=True)
    )


# ------------------------------------------------------------------ the offline compile


@pytest.mark.parametrize("arm", ["A0", "A1", "A2", "A3"])
def test_an_sdxl_arm_compiles_twelve_checked_jobs_with_the_arms_units(
    world: World, arm: str
) -> None:
    pairs = world.compile(arm)
    spec = world.plan["arms"][arm]

    assert [job.job_id for job, _ in pairs] == [j.job_id for j in plan_mod.jobs_of(world.plan, arm)]
    for job, record in pairs:
        assert list(record.stage_chain_labels) == ["txt2img", "adetailer"]
        assert record.seed == job.seed and record.negative_prompt == world.plan["negative_prompt"]
        assert (record.width, record.height) == (768, 1024)
        units = compile_mod._frozen_units(record)
        modalities = [u["modality"] for u in units]
        assert modalities == [u["modality"] for u in spec["identity_units"]] + (
            ["openpose"] if spec["pose"] else []
        )
        for unit in units:
            if unit["modality"] != "openpose":
                assert unit["asset"] == f"{job.character}/reference.png"
                assert (
                    unit["asset_sha256"]
                    == plan_mod.character_of(world.plan, job.character)["original_sha256"]
                )
        assert record.config["global_prompt_policy_source"] == "frozen_njr"
        assert record.config["pipeline"]["apply_global_negative_txt2img"] is False
        assert record.config["adetailer"]["enabled"] is True
        assert record.config["adetailer"]["ad_mask_min_ratio"] == 0.0


def test_a_pose_follows_its_case_and_instantid_runs_without_a_pose_map(world: World) -> None:
    a1 = {job.case: record for job, record in world.compile("A1") if job.character == "jasnah"}
    pose_assets = {
        case: compile_mod._frozen_units(record)[1]["asset"] for case, record in a1.items()
    }

    assert pose_assets == {
        "c1": "cls1_standing_768x1024.png",
        "c2": "cls1_walking_768x1024.png",
        "c3": "cls1_seated_768x1024.png",
        "c4": "cls1_waving_768x1024.png",
    }
    for _job, record in world.compile("A3"):
        assert [u["modality"] for u in compile_mod._frozen_units(record)] == [
            "identity",
            "identity_keypoints",
        ]


def test_the_klein_arm_is_a_review_single_reference_edit_with_no_seed(world: World) -> None:
    from src.image_backends.forge_klein_profile import KLEIN_EDIT_METADATA_KEY, latest_klein_profile

    pairs = world.compile("A4")

    assert len(pairs) == 12
    for job, record in pairs:
        assert list(record.stage_chain_labels) == ["img2img"]
        assert record.config["model"] == latest_klein_profile().transformer.filename
        assert record.negative_prompt == "" and record.seed is None
        assert [Path(p).name for p in record.input_image_paths] == ["reference.png"]
        assert Path(record.input_image_paths[0]).parent.name == job.character
        assert record.positive_prompt == plan_mod.klein_prompt(world.plan, job)
        marker = record.to_dict()["workload"]["metadata"]["reprocess"]["source_items"][0][
            "metadata"
        ]
        assert marker[KLEIN_EDIT_METADATA_KEY]["mode"] == "single_reference_edit"


def test_every_record_is_checked_against_the_plan(world: World) -> None:
    pairs = world.compile("A1")
    job, record = pairs[0]
    assert compile_mod.verify_record(world.plan, world.workspace, job, record) == []

    changed = copy.deepcopy(world.plan)
    changed["arms"]["A1"]["identity_units"][0]["weight"] = 0.55
    changed["recipe"]["steps"] = 41
    changed["negative_prompt"] += ", extra"
    problems = compile_mod.verify_record(changed, world.workspace, job, record)

    assert any("steps" in p for p in problems) and any("negative prompt" in p for p in problems)
    assert any("ControlNet unit 1" in p and "0.55" in p for p in problems)


def test_the_compiled_intent_digest_is_path_free_and_follows_the_plan(
    world: World, tmp_path: Path
) -> None:
    first = {arm: world.compile(arm) for arm in ("A1", "A4")}
    digest, per_arm = cli.intent_digest_of(world.plan, world.workspace, first)

    other = compile_mod.prepare_workspace(
        world.plan, tmp_path / "elsewhere", label_file=None, search_dirs=[tmp_path / "originals"]
    )
    second = {
        arm: compile_mod.compile_arm(world.plan, other, arm, **FAMILY) for arm in ("A1", "A4")
    }
    assert cli.intent_digest_of(world.plan, other, second) == (
        digest,
        per_arm,
    )  # another folder, same intent

    moved = copy.deepcopy(world.plan)
    moved["seeds"]["jasnah"]["c1"] += 1
    changed = {"A1": compile_mod.compile_arm(moved, other, "A1", **FAMILY)}
    assert cli.intent_digest_of(moved, other, changed)[1]["A1"] != per_arm["A1"]


def test_a_compile_that_differs_from_the_plan_refuses_the_arm(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = compile_mod.verify_record

    def tampered(plan, workspace, job, record):
        return real({**plan, "negative_prompt": "something else"}, workspace, job, record)

    monkeypatch.setattr(compile_mod, "verify_record", tampered)
    with pytest.raises(compile_mod.CompileRefused, match="negative prompt"):
        world.compile("A0")


# ------------------------------------------------------------------ dry run and run guards


def _args(**overrides: Any) -> Any:
    values = {
        "dry_run": False,
        "run": False,
        "build_sittings": False,
        "verdict": False,
        "retry_missing": False,
        "supplement": False,
        "plan_digest": "",
        "intent_digest": "",
        "arms": "",
        "workdir": "",
        "label_file": "",
        "source_dir": [],
        "check_files": False,
        "per_sitting": 60,
        "register": False,
        "rating_folder": "",
    }
    values.update(overrides)
    return type("Args", (), values)()


@pytest.fixture
def driven(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The CLI pointed at the synthetic originals, with the plan swapped for the re-pinned copy."""
    monkeypatch.setattr(plan_mod, "load_plan", lambda *_a, **_k: copy.deepcopy(world.plan))

    def make(**overrides: Any) -> Any:
        values: dict[str, Any] = {
            "workdir": str(tmp_path / "cli"),
            "source_dir": [str(tmp_path / "originals")],
        }
        values.update(overrides)
        return _args(**values)

    return make


def test_dry_run_prints_the_digest_and_compiles_all_sixty_jobs_offline(
    world: World, driven, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = plan_mod.plan_digest(world.plan)

    code = cli.dry_run(driven(plan_digest=digest), **FAMILY)
    text = capsys.readouterr().out

    assert code == 0
    assert f"plan digest:          {digest}" in text and "matches this plan" in text
    assert "3 characters x 4 cases x 5 arms = 60 pictures" in text
    assert "estimated GPU time:   44 to 69 min" in text
    for arm in ("A0", "A1", "A2", "A3", "A4"):
        assert f"== arm {arm}:" in text
    assert "(12 jobs, compiled intent " in text and "compiled intent digest" in text
    assert "not carried" in text  # Klein's seed


def test_dry_run_says_when_the_given_digest_is_not_the_plans(
    driven, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.dry_run(driven(plan_digest="0" * 64), **FAMILY)

    assert code == 0 and "DOES NOT MATCH" in capsys.readouterr().out


def test_dry_run_stops_when_a_reference_picture_cannot_be_found(
    driven, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for path in (tmp_path / "originals").glob("*.png"):
        path.unlink()

    code = cli.dry_run(driven(), **FAMILY)

    assert code == cli.EXIT_REFUSED and "no file with SHA-256" in capsys.readouterr().out


def test_dry_run_stops_when_the_configured_backend_is_not_forge(
    driven, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "comfyui"
    )

    assert cli.dry_run(driven(), **FAMILY) == cli.EXIT_REFUSED
    assert "not forge_webui" in capsys.readouterr().out


def test_dry_run_can_check_the_pinned_identity_files_in_place(
    world: World, driven, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[str] = []

    def fake_check(compiled: dict[str, Any], **_kw: Any) -> list[str]:
        seen.extend(compiled)
        return [
            f"{arm}: 2 pinned file(s) verified" for arm in compiled if arm in ("A1", "A2", "A3")
        ]

    monkeypatch.setattr(cli, "check_identity_files", fake_check)

    assert cli.dry_run(driven(check_files=True), **FAMILY) == 0
    assert "A1: 2 pinned file(s) verified" in capsys.readouterr().out and seen[0] == "A0"


class Quiet(run_mod.Guards):
    def __init__(self, app: bool = False, forge: str | None = None) -> None:
        self.app_running = lambda: app
        self.forge_listening = lambda: forge


def _fake_executor(
    calls: list[str],
    *,
    fail: dict[str, str] | None = None,
    lose: str = "",
    bad: set[str] | None = None,
):
    """What a finished arm leaves. ``bad`` names the job ids that fail with no picture (default: the first A2 picture fails)."""

    def execute(plan, workspace, arm, pairs, descriptions, *, plan_sha, intent_sha):
        calls.append(arm)
        if fail and arm in fail:
            raise RuntimeError(fail[arm])
        folder = workspace.arm_dir(arm)
        (folder / "output").mkdir(parents=True, exist_ok=True)
        (folder / "submitted.json").write_text("{}", encoding="utf-8")
        result = run_mod.ArmRun(arm)
        for number, (job, _record) in enumerate(pairs):
            picture = _picture(folder / "output" / f"{job.job_id}.png", 100 + number)
            failed = job.job_id in bad if bad is not None else (arm == "A2" and number == 0)
            row = {
                **descriptions[job.job_id],
                "status": "failed" if failed else "completed",
                "error": "CUDA error: device lost"
                if arm == lose and number == 0
                else ("ControlNet routes returned 404" if failed and bad is not None else ""),
                "wall_seconds": 12.5,
                "path": str(picture),
                "flags": [],
            }
            if failed and bad is not None:
                row.pop("path"), row.pop("flags")
            result.rows.append(row)
        result.complete = True
        (folder / "results.json").write_text(
            json.dumps({"complete": True, "jobs": result.rows}), encoding="utf-8"
        )
        return result

    return execute


def test_a_run_refuses_a_wrong_digest_and_nothing_is_compiled_or_started(
    driven, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    code = cli.run_screen(
        driven(run=True, plan_digest="0" * 64),
        executor=_fake_executor(calls),
        guards=Quiet(),
        **FAMILY,
    )

    assert code == cli.EXIT_REFUSED and calls == [] and not (tmp_path / "cli").exists()
    assert "is not the digest of this plan" in capsys.readouterr().out


@pytest.mark.parametrize(
    "guards, fragment",
    [
        (Quiet(app=True), "StableNew is running (port 47631)"),
        (Quiet(forge="http://127.0.0.1:7860"), "listens at the managed Forge endpoint"),
    ],
)
def test_a_run_refuses_while_the_app_or_an_unowned_forge_is_up(
    world: World,
    driven,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    guards: Quiet,
    fragment: str,
) -> None:
    calls: list[str] = []

    code = cli.run_screen(
        driven(run=True, plan_digest=plan_mod.plan_digest(world.plan)),
        executor=_fake_executor(calls),
        guards=guards,
        **FAMILY,
    )

    assert code == cli.EXIT_GUARD and calls == [] and not (tmp_path / "cli").exists()
    assert fragment in capsys.readouterr().out


def test_the_default_guards_probe_the_apps_port_and_the_managed_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str, int]] = []
    monkeypatch.setattr(
        run_mod, "port_open", lambda host, port, timeout=0.5: asked.append((host, port)) or True
    )

    assert run_mod.APP_PORT == 47631 and run_mod._default_app_running() is True
    assert asked == [("127.0.0.1", 47631)]
    with pytest.raises(run_mod.RunRefused, match="StableNew is running"):
        run_mod.Guards(app_running=run_mod._default_app_running).check()


def test_a_run_compiles_every_arm_then_runs_them_in_order_and_records_the_screen(
    world: World, driven, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []
    digest = plan_mod.plan_digest(world.plan)

    code = cli.run_screen(
        driven(run=True, plan_digest=digest),
        executor=_fake_executor(calls),
        guards=Quiet(),
        **FAMILY,
    )

    record = json.loads((tmp_path / "cli" / "screen.json").read_text(encoding="utf-8"))
    assert calls == ["A0", "A1", "A2", "A3", "A4"]
    assert code == cli.EXIT_INCOMPLETE  # the fake fails one A2 picture
    assert record["plan_digest"] == digest and set(record["intent_digest"]) == set(calls)
    assert record["arms"]["A2"]["not_completed"] == 1 and record["arms"]["A0"]["not_completed"] == 0
    assert "next: --build-sittings" in capsys.readouterr().out


def test_a_run_refuses_a_compiled_intent_that_is_not_the_one_approved(
    world: World, driven, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    code = cli.run_screen(
        driven(run=True, plan_digest=plan_mod.plan_digest(world.plan), intent_digest="f" * 64),
        executor=_fake_executor(calls),
        guards=Quiet(),
        **FAMILY,
    )

    assert code == cli.EXIT_REFUSED and calls == []
    assert "is not the compiled intent above" in capsys.readouterr().out


def test_an_arm_is_never_run_twice_and_a_folder_of_another_plan_is_refused(
    world: World, driven, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = plan_mod.plan_digest(world.plan)
    calls: list[str] = []
    first = cli.run_screen(
        driven(run=True, plan_digest=digest, arms="A0,A1"),
        executor=_fake_executor(calls),
        guards=Quiet(),
        **FAMILY,
    )
    assert first == 0 and calls == ["A0", "A1"]

    again = cli.run_screen(
        driven(run=True, plan_digest=digest, arms="A1,A3"),
        executor=_fake_executor(calls),
        guards=Quiet(),
        **FAMILY,
    )
    assert again == cli.EXIT_REFUSED and calls == ["A0", "A1"]
    assert "already submitted" in capsys.readouterr().out

    more = cli.run_screen(
        driven(run=True, plan_digest=digest, arms="A3"),
        executor=_fake_executor(calls),
        guards=Quiet(),
        **FAMILY,
    )
    assert more == 0 and calls == [
        "A0",
        "A1",
        "A3",
    ]  # the rest of the screen may follow in the same folder

    screen = tmp_path / "cli" / "screen.json"
    record = json.loads(screen.read_text(encoding="utf-8"))
    record["plan_digest"] = "1" * 64
    screen.write_text(json.dumps(record), encoding="utf-8")
    other = cli.run_screen(
        driven(run=True, plan_digest=digest, arms="A4"),
        executor=_fake_executor(calls),
        guards=Quiet(),
        **FAMILY,
    )
    assert other == cli.EXIT_REFUSED and "another plan" in capsys.readouterr().out


def test_a_runtime_that_will_not_start_or_a_lost_device_stops_the_later_arms(
    world: World, driven, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = plan_mod.plan_digest(world.plan)
    calls: list[str] = []
    code = cli.run_screen(
        driven(run=True, plan_digest=digest),
        executor=_fake_executor(calls, fail={"A1": "the managed runtime did not become ready"}),
        guards=Quiet(),
        **FAMILY,
    )
    assert code == cli.EXIT_STOPPED and calls == ["A0", "A1"]
    assert "later arms were not run" in capsys.readouterr().out

    lost: list[str] = []
    code = cli.run_screen(
        driven(run=True, plan_digest=digest, workdir=str(tmp_path / "cli2")),
        executor=_fake_executor(lost, lose="A3"),
        guards=Quiet(),
        **FAMILY,
    )
    assert code == cli.EXIT_STOPPED and lost == ["A0", "A1", "A2", "A3"]


def test_an_unknown_arm_is_refused(driven, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.dry_run(driven(arms="A9"), **FAMILY) == cli.EXIT_REFUSED
    assert "unknown arm(s) A9" in capsys.readouterr().out


# ------------------------------------------------------------------ the arm on the real queue (fake Forge wire)


def test_an_arm_runs_on_the_real_queue_and_runner_against_a_fake_forge(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``run_arm`` -> ``JobService.submit_njrs`` -> SQLite queue -> runner -> ``PipelineRunner`` -> Forge backend -> fake wire."""

    from src.api.forge_client import ForgeWebUIClient
    from src.queue.job_model import JobStatus
    from tests.helpers.fake_webui_transport import FakeWebUITransport
    from tools.acceptance.img_forge_100_acceptance import build_stack

    plan = world.plan
    plan["characters"] = plan["characters"][:1]
    plan["cases"] = plan["cases"][:2]
    pairs = compile_mod.compile_arm(plan, world.workspace, "A0", **FAMILY)
    assert len(pairs) == 2
    monkeypatch.setenv("STABLENEW_WEBUI_ROOT", str(tmp_path / "webui"))
    from PIL import ImageDraw

    from src.pipeline.adetailer_localized import encode_png
    from tests.helpers.fake_webui_transport import FakeResponse

    class FaceTransport(FakeWebUITransport):
        """The Forge fake plus a face-sized picture and the companion's localized ADetailer endpoint."""

        def _post(self, path, body):  # noqa: ANN001
            if path == "/sdapi/v1/txt2img":
                payload = dict(super()._post(path, body).json())
                payload["images"] = [
                    encode_png(Image.new("RGB", (768, 1024), "#445566")),
                    *payload["images"][1:],  # Forge's detected maps follow the generated picture
                ]
                return FakeResponse(payload)
            if path != "/stablenew/v1/adetailer/localized":
                return super()._post(path, body)
            self.payloads[path].append(dict(body))
            face = Image.new("L", (768, 1024), 0)
            ImageDraw.Draw(face).rectangle((300, 200, 460, 400), fill=255)
            return FakeResponse(
                {
                    "schema": body["schema"],
                    "companion_version": "1.0.0",
                    "adetailer_version": "26.2.0",
                    "source": body["source"],
                    "sampled": True,
                    "image": encode_png(Image.new("RGB", (768, 1024), "#998877")),
                    "passes": [
                        {
                            "label": p["label"],
                            "model": p["args"]["ad_model"],
                            "mask_count": 1,
                            "masks": [encode_png(face)],
                        }
                        for p in body["passes"]
                    ],
                }
            )

    transport = FaceTransport(
        flavor="forge",
        checkpoint=plan["checkpoint"],
        controlnet_models=["thibaud_xl_openpose [a1b2c3d4]"],
        controlnet_modules=["None"],
        seed=7101,
    )
    client = ForgeWebUIClient(base_url="http://127.0.0.1:7861", options_write_enabled=True)
    client._session.request = transport  # type: ignore[method-assign]
    client._options_min_interval_seconds = 0.0
    from tests.conditioning.openpose_fixtures_210 import write_controlnet_weights

    write_controlnet_weights(
        tmp_path / "webui" / "models" / "ControlNet" / "thibaud_xl_openpose.safetensors", "sdxl"
    )
    rows = compile_mod.describe(plan, world.workspace, "A0", pairs)
    from unittest.mock import patch

    from src.api.webui_api import WebUIAPI

    with (
        patch.object(WebUIAPI, "wait_until_true_ready", return_value=True),
        patch("src.api.client.wait_for_webui_ready", return_value=True),
        patch("src.api.client.validate_webui_health", return_value=True),
        patch.object(client, "get_current_model", return_value=plan["checkpoint"]),
        patch.object(client, "set_model", return_value=True),
    ):
        result = run_mod.run_arm(
            world.workspace,
            "A0",
            pairs,
            {row["job_id"]: row for row in rows},
            plan_sha=plan_mod.plan_digest(plan),
            intent_sha="i" * 64,
            size=[768, 1024],
            stack_factory=lambda state, out: build_stack(
                state, out, "forge_webui", "http://127.0.0.1:7861", client=client
            ),
            timeout_seconds=60.0,
        )

    folder = world.workspace.arm_dir("A0")
    saved = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    assert result.complete and saved["complete"] is True and len(saved["jobs"]) == 2
    assert {row["status"] for row in saved["jobs"]} == {JobStatus.COMPLETED.value}
    assert all(Path(row["path"]).is_file() for row in saved["jobs"])
    sent = transport.payloads["/sdapi/v1/txt2img"]
    assert [p["seed"] for p in sent] == [7101, 7102]  # the plan's seeds, in the plan's order
    args = sent[0]["alwayson_scripts"]["ControlNet"]["args"]
    assert [a["module"] for a in args] == ["None"]  # the OpenPose map only: A0 has no identity unit
    with pytest.raises(FileExistsError, match="never submitted twice"):
        run_mod.run_arm(
            world.workspace,
            "A0",
            pairs,
            {},
            plan_sha="p",
            intent_sha="i",
            size=[768, 1024],
            stack_factory=lambda *_a: None,
        )


# ------------------------------------------------------------------ the blind sitting


def _finished_run(world: World, tmp_path: Path) -> Path:
    work = tmp_path / "finished"
    workspace = compile_mod.Workspace(work)
    plan_mod.prepare_references(world.plan, workspace.identity_root, None, [tmp_path / "originals"])
    for arm in plan_mod.arms_of(world.plan):
        folder = workspace.arm_dir(arm)
        rows = []
        for number, job in enumerate(plan_mod.jobs_of(world.plan, arm)):
            picture = folder / "output" / f"{job.job_id}.png"
            # a PNG that carries generation text, as the app writes
            _picture(picture, 100 + number, text=f"SECRET-PROMPT arm {arm} seed {job.seed}")
            rows.append(
                {
                    "job_id": job.job_id,
                    "arm": arm,
                    "character": job.character,
                    "case": job.case,
                    "status": "completed",
                    "path": str(picture),
                }
            )
        (folder / "results.json").write_text(
            json.dumps({"complete": True, "jobs": rows}), encoding="utf-8"
        )
    return work


def _references(world: World, work: Path) -> dict[str, Path]:
    return {
        c["id"]: compile_mod.Workspace(work).reference_path(c["id"])
        for c in world.plan["characters"]
    }


def test_the_sitting_is_one_blind_valid_task_of_sixty_with_the_key_off_the_phone(
    world: World, tmp_path: Path
) -> None:
    work = _finished_run(world, tmp_path)

    built = sittings.build_sittings(
        world.plan, work, work / "sittings", references=_references(world, work)
    )

    assert [(b["task_id"], b["items"]) for b in built] == [("cls1-screen", 60)]
    root = work / "sittings" / "cls1-screen"
    spec = json.loads((root / "rating_set.json").read_text(encoding="utf-8"))
    validate_spec(spec)
    assert [i["item_id"] for i in spec["items"]] == sorted(i["item_id"] for i in spec["items"])
    assert [c["criterion_id"] for c in spec["criteria"]] == ["same_person", "pose_setting", "keep"]
    assert spec["result"] == {"adapter": "answer_file", "path": "answers/cls1-screen.json"}
    shown = json.dumps(spec)
    assert not re.search(
        r"A[0-4]|jasnah|dalinar|adolin|cls1-a|seed|7101", shown.replace("cls1-screen", "")
    )
    for item in spec["items"]:
        assert (root / item["reference"]).is_file() and (root / item["clips"][0]["path"]).is_file()
        with Image.open(root / item["clips"][0]["path"]) as image:
            assert (
                "parameters" not in image.info
            )  # re-saved from pixels: no generation text reaches the phone
    key = json.loads((work / "sittings" / "cls1-screen.key.json").read_text(encoding="utf-8"))[
        "key"
    ]
    assert sorted({v["arm"] for v in key.values()}) == ["A0", "A1", "A2", "A3", "A4"]
    assert not any((root).rglob("*.key.json"))
    # arms are not clustered: the first dozen items are not one arm
    assert len({key[i["item_id"]]["arm"] for i in spec["items"][:12]}) > 1


def test_every_item_shows_the_pose_and_setting_that_was_asked_and_nothing_about_the_method(
    world: World, tmp_path: Path
) -> None:
    work = _finished_run(world, tmp_path)
    sittings.build_sittings(
        world.plan, work, work / "sittings", references=_references(world, work)
    )
    root = work / "sittings" / "cls1-screen"
    spec = json.loads((root / "rating_set.json").read_text(encoding="utf-8"))
    key = json.loads((work / "sittings" / "cls1-screen.key.json").read_text(encoding="utf-8"))[
        "key"
    ]
    for item in spec["items"]:
        case = next(c for c in world.plan["cases"] if c["case"] == key[item["item_id"]]["case"])
        assert item["title"].startswith(f"Pose: {case['pose']} · Setting: ")
        assert len(item["title"]) <= 120
        assert case["setting"].split(",")[0] in item["title"]
        assert case["pose"] in item["context"] and case["setting"] in item["context"]
        shown = f"{item['title']} {item['context']}"
        assert not re.search(r"\bA[0-4]\b|seed|ip-?adapter|klein|faceid|openpose|sdxl", shown, re.I)
        for arm_label in (a["label"] for a in world.plan["arms"].values()):
            assert arm_label not in shown
    # a sitting built before the text existed is relabelled in place: same ids, same order, no answers touched
    stripped = [
        {k: v for k, v in i.items() if k not in ("title", "context")} for i in spec["items"]
    ]
    old = {**spec, "items": stripped}
    (root / "rating_set.json").write_text(json.dumps(old), encoding="utf-8")
    key_file = work / "sittings" / "cls1-screen.key.json"
    assert sittings.relabel(world.plan, root / "rating_set.json", key_file) == 60
    again = json.loads((root / "rating_set.json").read_text(encoding="utf-8"))
    assert again["items"] == spec["items"]
    assert sittings.relabel(world.plan, root / "rating_set.json", key_file) == 0
    (root / "answers" / "cls1-screen.json").write_text("{}", encoding="utf-8")
    with pytest.raises(sittings.SittingRefused, match="answers"):
        sittings.relabel(world.plan, root / "rating_set.json", key_file)


def test_the_sitting_can_be_split_and_is_never_rebuilt_over_its_answers(
    world: World, tmp_path: Path
) -> None:
    work = _finished_run(world, tmp_path)
    references = _references(world, work)

    built = sittings.build_sittings(
        world.plan, work, work / "sittings", references=references, per_sitting=25
    )

    assert [(b["task_id"], b["items"]) for b in built] == [
        ("cls1-screen-01", 25),
        ("cls1-screen-02", 25),
        ("cls1-screen-03", 10),
    ]
    with pytest.raises(sittings.SittingRefused, match="never rebuilt"):
        sittings.build_sittings(
            world.plan, work, work / "sittings", references=references, per_sitting=25
        )
    with pytest.raises(sittings.SittingRefused, match="1 to 60"):
        sittings.build_sittings(world.plan, work, work / "x", references=references, per_sitting=61)


def test_a_run_with_no_completed_picture_has_nothing_to_rate(world: World, tmp_path: Path) -> None:
    with pytest.raises(sittings.SittingRefused, match="no completed picture"):
        sittings.build_sittings(world.plan, tmp_path / "empty", tmp_path / "s", references={})


def test_the_sitting_registers_for_the_phone_and_answers_read_back(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = _finished_run(world, tmp_path)
    rating = tmp_path / "ratings"

    code = cli.build_sittings_command(
        _args(build_sittings=True, workdir=str(work), register=True, rating_folder=str(rating))
    )

    assert code == 0 and "built cls1-screen: 60 items" in capsys.readouterr().out
    found = load_rating_specs(rating)
    assert [(spec.task_id, error) for _path, spec, error in found] == [("cls1-screen", "")]
    spec = found[0][1]
    values = {"same_person": "yes", "pose_setting": "partly", "keep": "no"}
    apply_answers(
        spec, [{"item_id": item, "clip_id": clip, "values": values} for item, clip in spec.units()]
    )
    rows, waiting = sittings.answered(work / "sittings")
    assert len(rows) == 60 and waiting == []


# ------------------------------------------------------------------ the verdict


def _answers(
    tallies: dict[str, tuple[int, int, int, int]],
) -> list[tuple[dict[str, Any], dict[str, str]]]:
    """``arm -> (same-person Yes, pose Yes-or-Partly, keep Yes, answered)`` as 12 answered items per arm."""

    rows = []
    for arm, (same, pose, keep, answered) in tallies.items():
        for number in range(answered):
            rows.append(
                (
                    {"arm": arm, "job_id": f"{arm}-{number}"},
                    {
                        "same_person": "yes"
                        if number < same
                        else ("partly" if number % 2 else "no"),
                        "pose_setting": "yes" if number < pose else "no",
                        "keep": "yes" if number < keep else "no",
                    },
                )
            )
    return rows


ALL = {"A0": (3, 12, 4, 12)}


def _verdict(arms: dict[str, tuple[int, int, int, int]], rule_change: dict[str, Any] | None = None):
    plan = plan_mod.load_plan()
    rule = {**plan["pass_rule"], **(rule_change or {})}
    others = dict.fromkeys(
        ("A1", "A2", "A3", "A4"), (0, 12, 0, 12)
    )  # answered, and clearing nothing
    return verdict.screen_verdict(
        verdict.tally(_answers({**ALL, **others, **arms})),
        rule,
        arms=plan_mod.arms_of(plan),
        per_arm=12,
    )


def test_a_method_that_clears_every_line_is_the_pick() -> None:
    result = _verdict({"A1": (9, 11, 7, 12), "A2": (7, 12, 12, 12)})

    assert (result.outcome, result.pick, result.candidates) == (verdict.PICK, "A1", ["A1"])
    assert result.lines["A2"]["same person Yes"] == (False, 1)


def test_the_candidate_with_the_most_same_person_yes_wins_and_ties_follow_the_plans_order() -> None:
    most = _verdict({"A1": (8, 12, 12, 12), "A3": (10, 12, 12, 12)})
    tied = _verdict({"A1": (9, 12, 12, 12), "A3": (9, 12, 12, 12), "A4": (9, 12, 12, 12)})

    assert most.pick == "A3"
    assert tied.pick == "A4" and "tie on 9" in tied.reasons[0]  # the plan's order is A4, A1, A3, A2


@pytest.mark.parametrize(
    "arm, line",
    [
        ((7, 12, 12, 12), "same person Yes"),
        ((8, 12, 12, 12), "net over the control"),  # A0 has 5 here, so 8 - 5 = 3 < 4
        ((9, 9, 12, 12), "pose and setting Yes or Partly"),
        ((9, 12, 5, 12), "keep Yes"),
    ],
)
def test_each_line_of_the_rule_can_fail_a_method(arm: tuple[int, int, int, int], line: str) -> None:
    base = {"A0": (5, 12, 4, 12)} if line == "net over the control" else {}
    plan = plan_mod.load_plan()
    result = verdict.screen_verdict(
        verdict.tally(_answers({**ALL, **base, "A1": arm})),
        plan["pass_rule"],
        arms=plan_mod.arms_of(plan),
        per_arm=12,
    )

    assert result.pick is None and "A1" not in result.candidates
    assert result.lines["A1"][line][0] is False


def test_a_method_one_answer_from_one_line_is_inconclusive_and_two_misses_are_not() -> None:
    near = _verdict({"A1": (7, 12, 12, 12)})  # 7 of 8, net 4 holds (A0 has 3)
    far = _verdict({"A1": (7, 12, 5, 12)})  # two lines miss by one each

    assert near.outcome == verdict.INCONCLUSIVE and near.near == ["A1"]
    assert far.outcome == verdict.NONE and far.near == []
    assert "curate alone" in far.reasons[0]


def test_no_candidate_and_nothing_near_means_the_library_runs_on_curate_alone() -> None:
    result = _verdict(
        {"A1": (4, 12, 12, 12), "A2": (3, 12, 12, 12), "A3": (2, 12, 12, 12), "A4": (1, 12, 12, 12)}
    )

    assert result.outcome == verdict.NONE and "curate" in result.reasons[0]


def test_an_unanswered_sitting_is_inconclusive_whatever_the_counts() -> None:
    result = _verdict({"A1": (9, 12, 12, 12), "A2": (9, 12, 12, 10)})

    assert result.outcome == verdict.INCONCLUSIVE and result.pick is None
    assert "A2 10 of 12" in result.reasons[0]


def test_the_owner_can_change_a_threshold_in_the_plan_and_the_rule_follows() -> None:
    strict = _verdict({"A1": (9, 12, 12, 12)}, {"same_person_yes_min": 10})

    assert strict.outcome == verdict.INCONCLUSIVE and strict.near == ["A1"]


def test_an_answer_outside_the_options_is_an_error() -> None:
    with pytest.raises(ValueError, match="same_person 'maybe'"):
        verdict.tally(
            [
                (
                    {"arm": "A1", "job_id": "x"},
                    {"same_person": "maybe", "pose_setting": "yes", "keep": "yes"},
                )
            ]
        )


def test_the_verdict_command_reads_the_answered_sittings(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = _finished_run(world, tmp_path)
    sittings.build_sittings(
        world.plan, work, work / "sittings", references=_references(world, work)
    )
    key = json.loads((work / "sittings" / "cls1-screen.key.json").read_text(encoding="utf-8"))[
        "key"
    ]
    assert cli.print_verdict(_args(verdict=True, workdir=str(work))) == 0
    assert "waiting for answers: cls1-screen" in capsys.readouterr().out

    answers = []
    for ident, item in key.items():
        good = item["arm"] == "A1"
        answers.append(
            {
                "item_id": ident,
                "values": {
                    "same_person": "yes"
                    if good or item["arm"] == "A0" and item["case"] == "c1"
                    else "no",
                    "pose_setting": "yes",
                    "keep": "yes" if good else "no",
                },
            }
        )
    target = work / "sittings" / "cls1-screen" / "answers" / "cls1-screen.json"
    target.write_text(json.dumps({"answers": answers}), encoding="utf-8")

    assert cli.print_verdict(_args(verdict=True, workdir=str(work))) == 0
    text = capsys.readouterr().out
    assert "verdict: pick, pick A1" in text and "candidates: A1" in text
    assert "A0: answered 12; same person Yes 3" in text


# ------------------------------------------------------------------ retrying the pictures that did not complete

#: The three pictures the live screen lost to the early ControlNet 404 (one each in A1, A2 and A3).
LOST = {"cls1-a1-jasnah-c1", "cls1-a2-dalinar-c3", "cls1-a3-adolin-c2"}


def _retry_executor(calls: list[Any], *, still_bad: set[str] | None = None):
    """What a retry leaves in its own folder; ``still_bad`` names pictures that fail again."""

    def execute(plan, workspace, arm, pairs, descriptions, *, plan_sha, intent_sha, folder):
        calls.append(
            {
                "arm": arm,
                "ids": [job.job_id for job, _record in pairs],
                "folder": folder,
                "output_dirs": {str(Path(record.path_output_dir)) for _job, record in pairs},
                "intent": intent_sha,
            }
        )
        (folder / "output").mkdir(parents=True)
        (folder / "submitted.json").write_text("{}", encoding="utf-8")
        result = run_mod.ArmRun(arm)
        for number, (job, _record) in enumerate(pairs):
            bad = job.job_id in (still_bad or set())
            row = {
                **descriptions[job.job_id],
                "status": "failed" if bad else "completed",
                "error": "still down" if bad else "",
                "wall_seconds": 9.0,
            }
            if not bad:
                row["path"] = str(_picture(folder / "output" / f"{job.job_id}.png", 150 + number))
                row["flags"] = []
            result.rows.append(row)
        result.complete = True
        (folder / "results.json").write_text(
            json.dumps({"complete": True, "jobs": result.rows}), encoding="utf-8"
        )
        return result

    return execute


def _snapshot(folder: Path, *, skip: str = "") -> dict[str, bytes]:
    """Every file under ``folder`` (path relative to it) with its bytes, leaving out paths that contain ``skip``."""

    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and not (skip and skip in path.relative_to(folder).as_posix())
    }


@pytest.fixture
def first_run(world: World, driven, tmp_path: Path):
    """The screen as the owner has it: 60 pictures run, three of them (one each in A1, A2, A3) failed. Returns ``(work, digest)``."""

    digest = plan_mod.plan_digest(world.plan)
    code = cli.run_screen(
        driven(run=True, plan_digest=digest),
        executor=_fake_executor([], bad=LOST),
        guards=Quiet(),
        **FAMILY,
    )
    assert code == cli.EXIT_INCOMPLETE
    return tmp_path / "cli", digest


def _retry(driven, digest: str, calls: list[Any], **overrides: Any) -> int:
    still_bad = overrides.pop("still_bad", None)
    guards = overrides.pop("guards", Quiet())
    return cli.retry_missing_command(
        driven(retry_missing=True, plan_digest=digest, **overrides),
        executor=_retry_executor(calls, still_bad=still_bad),
        guards=guards,
        **FAMILY,
    )


def test_a_retry_runs_exactly_the_missing_pictures_each_in_a_new_folder_and_merges_them(
    world: World, driven, first_run, capsys: pytest.CaptureFixture[str]
) -> None:
    work, digest = first_run
    before = _snapshot(work / "arms")
    calls: list[Any] = []

    code = _retry(driven, digest, calls)
    text = capsys.readouterr().out

    assert code == cli.EXIT_OK
    assert [(c["arm"], c["ids"]) for c in calls] == [
        ("A1", ["cls1-a1-jasnah-c1"]),
        ("A2", ["cls1-a2-dalinar-c3"]),
        ("A3", ["cls1-a3-adolin-c2"]),
    ]  # A0 and A4 had nothing missing and were not run
    for call in calls:
        assert call["folder"] == work / "arms" / call["arm"] / "retry-1"
        assert call["output_dirs"] == {
            str(call["folder"] / "output")
        }  # the pictures go to the retry folder
    assert "compiled intent digest (these retries):" in text and "nothing to retry" not in text
    # the first run's evidence is byte for byte what it was; only the retry folders are new
    assert _snapshot(work / "arms", skip="/retry-") == before
    assert sorted(p.name for p in (work / "arms").glob("*/retry-*")) == ["retry-1"] * 3
    # the reader sees 12 completed pictures in each arm, the retried ones remembering their failure
    merged = retry_mod.merged_rows(work, "A1")
    assert [row["status"] for row in merged].count("completed") == 12 and len(merged) == 12
    retried = next(row for row in merged if row["job_id"] == "cls1-a1-jasnah-c1")
    assert retried["retry"] == 1 and Path(retried["path"]).is_file()
    assert retried["retried_from"] == [
        {
            "from": "arms/A1",
            "status": "failed",
            "error": "ControlNet routes returned 404",
            "wall_seconds": 12.5,
        }
    ]
    assert len(sittings.completed_rows(work, plan_mod.arms_of(world.plan))) == 60
    # the screen record
    record = json.loads((work / "screen.json").read_text(encoding="utf-8"))
    assert record["plan_digest"] == digest
    assert record["arms"]["A1"]["not_completed"] == 0
    assert record["arms"]["A1"]["original_not_completed"] == 1
    assert record["arms"]["A0"] == {
        "jobs": 12,
        "not_completed": 0,
        "results": "arms/A0/results.json",
    }
    note = record["arms"]["A1"]["retries"][0]
    assert note["folder"] == "arms/A1/retry-1" and note["jobs"] == ["cls1-a1-jasnah-c1"]
    assert note["completed"] == 1 and note["intent_digest"] == calls[0]["intent"]
    assert note["results"] == "arms/A1/retry-1/results.json"
    # a second retry finds nothing missing and runs nothing
    again: list[Any] = []
    assert _retry(driven, digest, again) == cli.EXIT_OK
    assert again == [] and "nothing to retry" in capsys.readouterr().out
    assert not list((work / "arms").glob("*/retry-2"))


def test_a_retry_that_fails_again_leaves_the_picture_missing_and_the_next_retry_takes_a_new_folder(
    world: World, driven, first_run
) -> None:
    work, digest = first_run
    first: list[Any] = []
    assert (
        _retry(driven, digest, first, arms="A1,A2", still_bad={"cls1-a2-dalinar-c3"})
        == cli.EXIT_INCOMPLETE
    )
    retry_one = _snapshot(work / "arms" / "A2" / "retry-1")
    record = json.loads((work / "screen.json").read_text(encoding="utf-8"))
    assert record["arms"]["A1"]["not_completed"] == 0 and record["arms"]["A2"]["not_completed"] == 1
    assert retry_mod.missing_job_ids(world.plan, work, "A2") == ["cls1-a2-dalinar-c3"]

    second: list[Any] = []
    assert _retry(driven, digest, second) == cli.EXIT_OK
    assert [(c["arm"], c["ids"], c["folder"].name) for c in second] == [
        ("A2", ["cls1-a2-dalinar-c3"], "retry-2"),
        ("A3", ["cls1-a3-adolin-c2"], "retry-1"),
    ]
    assert (
        _snapshot(work / "arms" / "A2" / "retry-1") == retry_one
    )  # a retry folder is never reused
    again = next(
        row for row in retry_mod.merged_rows(work, "A2") if row["job_id"] == "cls1-a2-dalinar-c3"
    )
    assert again["status"] == "completed" and again["retry"] == 2
    assert [note["from"] for note in again["retried_from"]] == ["arms/A2", "arms/A2/retry-1"]
    record = json.loads((work / "screen.json").read_text(encoding="utf-8"))
    assert record["arms"]["A2"]["original_not_completed"] == 1
    assert [r["folder"] for r in record["arms"]["A2"]["retries"]] == [
        "arms/A2/retry-1",
        "arms/A2/retry-2",
    ]


def test_a_retry_with_a_wrong_digest_or_in_the_wrong_folder_runs_nothing(
    world: World, driven, first_run, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work, digest = first_run
    before = _snapshot(work)
    calls: list[Any] = []

    wrong = _retry(driven, "0" * 64, calls)
    assert wrong == cli.EXIT_REFUSED and "is not the digest of this plan" in capsys.readouterr().out

    nothing = _retry(driven, digest, calls, workdir=str(tmp_path / "never_run"))
    assert nothing == cli.EXIT_REFUSED and "holds no screen.json" in capsys.readouterr().out
    assert not (tmp_path / "never_run").exists()

    original = (work / "screen.json").read_bytes()
    record = json.loads(original)
    (work / "screen.json").write_text(
        json.dumps({**record, "plan_digest": "1" * 64}), encoding="utf-8"
    )
    other = _retry(driven, digest, calls)
    assert other == cli.EXIT_REFUSED and "another plan" in capsys.readouterr().out
    (work / "screen.json").write_bytes(original)

    unknown = _retry(driven, digest, calls, arms="A9")
    assert unknown == cli.EXIT_REFUSED and "unknown arm(s) A9" in capsys.readouterr().out
    assert calls == [] and _snapshot(work) == before


@pytest.mark.parametrize(
    "guards, fragment",
    [
        (Quiet(app=True), "StableNew is running (port 47631)"),
        (Quiet(forge="http://127.0.0.1:7860"), "listens at the managed Forge endpoint"),
    ],
)
def test_a_retry_keeps_the_guards_and_the_backend_check_of_a_run(
    driven,
    first_run,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    guards: Quiet,
    fragment: str,
) -> None:
    work, digest = first_run
    before = _snapshot(work)
    calls: list[Any] = []

    assert _retry(driven, digest, calls, guards=guards) == cli.EXIT_GUARD
    assert fragment in capsys.readouterr().out

    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "comfyui"
    )
    assert _retry(driven, digest, calls) == cli.EXIT_REFUSED
    assert "not forge_webui" in capsys.readouterr().out
    assert calls == [] and _snapshot(work) == before


def test_a_retry_prints_the_intent_digest_of_its_subset_and_honours_the_one_approved(
    world: World, driven, first_run, capsys: pytest.CaptureFixture[str]
) -> None:
    work, digest = first_run
    dry = cli.dry_run(driven(dry_run=True, retry_missing=True, plan_digest=digest), **FAMILY)
    text = capsys.readouterr().out
    shown = re.search(r"compiled intent digest \(these retries\): ([0-9a-f]{64})", text)

    assert dry == cli.EXIT_OK and shown
    for ident in sorted(LOST):
        assert ident in text
    assert "retry 1 of 12 pictures" in text and "== arm A0" not in text and "== arm A4" not in text
    # it is the digest of exactly those three compiled records, not of the arms they belong to
    subset = {
        job.arm: [(job, record)]
        for arm in ("A1", "A2", "A3")
        for job, record in world.compile(arm)
        if job.job_id in LOST
    }
    assert shown.group(1) == cli.intent_digest_of(world.plan, world.workspace, subset)[0]
    whole = cli.intent_digest_of(
        world.plan, world.workspace, {a: world.compile(a) for a in ("A1", "A2", "A3")}
    )[0]
    assert shown.group(1) != whole

    calls: list[Any] = []
    assert _retry(driven, digest, calls, intent_digest="f" * 64) == cli.EXIT_REFUSED
    assert "is not the compiled intent above" in capsys.readouterr().out and calls == []
    assert _retry(driven, digest, calls, intent_digest=shown.group(1)) == cli.EXIT_OK
    assert len(calls) == 3


def test_a_dry_run_retry_writes_no_retry_folder_and_can_be_limited_to_arms(
    driven, first_run, capsys: pytest.CaptureFixture[str]
) -> None:
    work, digest = first_run
    before = _snapshot(work / "arms")

    assert (
        cli.dry_run(driven(dry_run=True, retry_missing=True, arms="A2,A4"), **FAMILY) == cli.EXIT_OK
    )
    text = capsys.readouterr().out

    assert "arm A4: every picture completed" in text and "cls1-a2-dalinar-c3" in text
    assert "cls1-a1-jasnah-c1" not in text
    assert _snapshot(work / "arms") == before and not list(work.glob("arms/*/retry-*"))
    assert cli.dry_run(driven(dry_run=True, retry_missing=True, arms="A0"), **FAMILY) == cli.EXIT_OK
    assert "nothing to retry" in capsys.readouterr().out


def test_an_arm_that_stopped_before_its_last_pictures_is_retried_for_those_too(
    world: World, driven, first_run
) -> None:
    work, digest = first_run
    results = work / "arms" / "A0" / "results.json"
    document = json.loads(results.read_text(encoding="utf-8"))
    document["jobs"] = document["jobs"][:10]  # two pictures never got a row
    results.write_text(json.dumps(document), encoding="utf-8")
    calls: list[Any] = []

    assert _retry(driven, digest, calls, arms="A0") == cli.EXIT_OK
    assert [c["ids"] for c in calls] == [["cls1-a0-adolin-c3", "cls1-a0-adolin-c4"]]


def test_the_never_run_twice_guard_still_holds_for_a_normal_run_and_a_used_retry_folder(
    world: World, driven, first_run, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work, digest = first_run
    assert _retry(driven, digest, []) == cli.EXIT_OK
    capsys.readouterr()

    again = cli.run_screen(
        driven(run=True, plan_digest=digest, arms="A1"),
        executor=_fake_executor([]),
        guards=Quiet(),
        **FAMILY,
    )
    assert again == cli.EXIT_REFUSED and "an arm is never run twice" in capsys.readouterr().out

    pairs = world.compile("A0")[:1]
    folder = work / "arms" / "A1" / "retry-1"
    with pytest.raises(FileExistsError, match="never submitted twice"):
        run_mod.run_arm(
            world.workspace,
            "A1",
            pairs,
            {},
            plan_sha="p",
            intent_sha="i",
            size=[768, 1024],
            stack_factory=lambda *_a: None,
            folder=folder,
        )


def test_retry_missing_goes_alone_or_with_dry_run_and_supplement_with_build_sittings() -> None:
    parser = cli.build_parser()

    assert parser.parse_args(["--retry-missing"]).retry_missing is True
    assert parser.parse_args(["--dry-run", "--retry-missing"]).dry_run is True
    for argv in (
        ["--retry-missing", "--run"],
        ["--supplement"],
        ["--supplement", "--verdict"],
        [],
    ):
        with pytest.raises(SystemExit):
            cli.main(argv)


# ------------------------------------------------------------------ the extra sitting and the combined verdict


def _answer_all(root: Path, task_id: str, key: dict[str, Any], values) -> None:
    answers = [{"item_id": ident, "values": values(item)} for ident, item in key.items()]
    (root / task_id / "answers" / f"{task_id}.json").write_text(
        json.dumps({"answers": answers}), encoding="utf-8"
    )


@pytest.fixture
def main_sitting(world: World, driven, first_run):
    """The live situation: the main sitting built from the 57 completed pictures (and answered or not), then the retry done."""

    work, digest = first_run
    assert cli.build_sittings_command(driven(build_sittings=True)) == 0
    assert len(json.loads((work / "sittings" / "cls1-screen.key.json").read_text())["key"]) == 57
    assert _retry(driven, digest, []) == cli.EXIT_OK
    return work


def test_the_extra_sitting_holds_only_pictures_that_are_not_in_the_main_key_and_leaves_that_sitting_alone(
    world: World, driven, main_sitting: Path, tmp_path: Path
) -> None:
    work = main_sitting
    sittings_dir = work / "sittings"
    before = _snapshot(sittings_dir)
    rating = tmp_path / "ratings"

    code = cli.build_sittings_command(
        driven(build_sittings=True, supplement=True, register=True, rating_folder=str(rating))
    )

    assert code == 0
    assert (
        _snapshot(sittings_dir, skip="cls1-screen-extra") == before
    )  # the main sitting, key and answers folder untouched
    main_key = json.loads((sittings_dir / "cls1-screen.key.json").read_text(encoding="utf-8"))[
        "key"
    ]
    extra_key = json.loads(
        (sittings_dir / "cls1-screen-extra.key.json").read_text(encoding="utf-8")
    )["key"]
    assert sorted(v["job_id"] for v in extra_key.values()) == sorted(LOST)
    assert not set(extra_key) & set(main_key)
    assert not {v["job_id"] for v in extra_key.values()} & {v["job_id"] for v in main_key.values()}
    # the same item format, questions and blinding as the main sitting
    root = sittings_dir / "cls1-screen-extra"
    spec = json.loads((root / "rating_set.json").read_text(encoding="utf-8"))
    main_spec = json.loads((sittings_dir / "cls1-screen" / "rating_set.json").read_text("utf-8"))
    validate_spec(spec)
    assert spec["task_id"] == "cls1-screen-extra" and len(spec["items"]) == 3
    assert (
        spec["criteria"] == main_spec["criteria"]
        and spec["instructions"] == main_spec["instructions"]
    )
    assert spec["result"] == {"adapter": "answer_file", "path": "answers/cls1-screen-extra.json"}
    assert spec["kind"] == main_spec["kind"] and (root / "answers").is_dir()
    for item in spec["items"]:
        case = extra_key[item["item_id"]]["case"]
        assert (item["title"], item["context"]) == sittings.item_text(world.plan, case)
        assert item["item_id"] == sittings.item_id(extra_key[item["item_id"]]["job_id"])
        assert (root / item["reference"]).is_file() and (root / item["clips"][0]["path"]).is_file()
        with Image.open(root / item["clips"][0]["path"]) as image:
            assert "parameters" not in image.info
    assert not re.search(
        r"A[0-4]|jasnah|dalinar|adolin|seed", json.dumps(spec).replace("cls1-screen", "")
    )
    assert [i["item_id"] for i in spec["items"]] == sorted(i["item_id"] for i in spec["items"])
    # registered the way the main sitting is
    found = load_rating_specs(rating)
    assert [(s.task_id, error) for _path, s, error in found] == [("cls1-screen-extra", "")]


def test_the_extra_sitting_is_refused_with_no_main_sitting_nothing_new_or_too_many(
    world: World, driven, first_run, capsys: pytest.CaptureFixture[str]
) -> None:
    work, digest = first_run
    assert (
        cli.build_sittings_command(driven(build_sittings=True, supplement=True)) == cli.EXIT_REFUSED
    )
    assert "build it without --supplement first" in capsys.readouterr().out

    assert cli.build_sittings_command(driven(build_sittings=True)) == 0  # the 57
    assert (
        cli.build_sittings_command(driven(build_sittings=True, supplement=True)) == cli.EXIT_REFUSED
    )
    assert "nothing new to rate" in capsys.readouterr().out  # the retry has not run yet

    assert _retry(driven, digest, []) == cli.EXIT_OK
    assert cli.build_sittings_command(driven(build_sittings=True, supplement=True)) == 0
    assert (
        cli.build_sittings_command(driven(build_sittings=True, supplement=True)) == cli.EXIT_REFUSED
    )
    assert "nothing new to rate" in capsys.readouterr().out
    assert not list((work / "sittings").glob("cls1-screen-extra-2*"))
    # the plain build is still refused over the existing sitting
    assert cli.build_sittings_command(driven(build_sittings=True)) == cli.EXIT_REFUSED
    assert "never rebuilt" in capsys.readouterr().out


def test_a_later_retry_gets_its_own_numbered_extra_sitting(world: World, driven, first_run) -> None:
    work, digest = first_run
    assert cli.build_sittings_command(driven(build_sittings=True)) == 0
    assert _retry(driven, digest, [], still_bad={"cls1-a2-dalinar-c3"}) == cli.EXIT_INCOMPLETE
    assert cli.build_sittings_command(driven(build_sittings=True, supplement=True)) == 0
    assert _retry(driven, digest, []) == cli.EXIT_OK
    assert cli.build_sittings_command(driven(build_sittings=True, supplement=True)) == 0

    keys = {
        path.name: sorted(v["job_id"] for v in json.loads(path.read_text("utf-8"))["key"].values())
        for path in (work / "sittings").glob("*.key.json")
    }
    assert keys["cls1-screen-extra.key.json"] == ["cls1-a1-jasnah-c1", "cls1-a3-adolin-c2"]
    assert keys["cls1-screen-extra-2.key.json"] == ["cls1-a2-dalinar-c3"]


def test_the_verdict_combines_the_main_and_the_extra_sitting(
    world: World, driven, main_sitting: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = main_sitting
    sittings_dir = work / "sittings"
    assert cli.build_sittings_command(driven(build_sittings=True, supplement=True)) == 0
    main_key = json.loads((sittings_dir / "cls1-screen.key.json").read_text("utf-8"))["key"]
    extra_key = json.loads((sittings_dir / "cls1-screen-extra.key.json").read_text("utf-8"))["key"]

    def values(item: dict[str, Any]) -> dict[str, str]:
        good = item["arm"] == "A1"
        return {
            "same_person": "yes" if good else "no",
            "pose_setting": "yes",
            "keep": "yes" if good else "no",
        }

    # only the main sitting answered: the arms that lost a picture are short of 12, so the screen cannot be decided
    _answer_all(sittings_dir, "cls1-screen", main_key, values)
    assert cli.print_verdict(driven(verdict=True)) == 0
    text = capsys.readouterr().out
    assert "waiting for answers: cls1-screen-extra" in text
    assert "A1: answered 11;" in text and "A0: answered 12;" in text
    assert "verdict: inconclusive" in text

    # both answered: every arm has its 12 and A1 is the pick
    _answer_all(sittings_dir, "cls1-screen-extra", extra_key, values)
    rows, waiting = sittings.answered(sittings_dir)
    assert len(rows) == 60 and waiting == []
    assert cli.print_verdict(driven(verdict=True)) == 0
    text = capsys.readouterr().out
    assert "waiting for answers" not in text
    for arm in ("A0", "A1", "A2", "A3", "A4"):
        assert f"{arm}: answered 12;" in text
    assert "A1: answered 12; same person Yes 12" in text
    assert "verdict: pick, pick A1" in text


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_wait_for_checkpoint_asks_again_until_a_booting_forge_lists_the_model() -> None:
    """A Forge that answers readiness with an empty list (or refuses) is asked again, not refused."""

    clock = _FakeClock()
    answers: list[Any] = [[], ConnectionError("booting"), [{"title": "model.safetensors [abc]"}]]

    def list_models() -> list[dict[str, Any]]:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    run_mod.wait_for_checkpoint(
        list_models,
        "model.safetensors",
        key=lambda name: name.split(" [")[0].lower(),
        timeout=30,
        interval=3,
        sleep=clock.sleep,
        clock=clock.clock,
    )
    assert clock.sleeps == [3, 3] and answers == []


def test_wait_for_checkpoint_refuses_after_the_deadline_with_the_last_error() -> None:
    clock = _FakeClock()

    def list_models() -> list[dict[str, Any]]:
        if clock.now >= 6:
            raise ConnectionError("refused")
        return [{"model_name": "other"}]

    with pytest.raises(
        RuntimeError, match=r"not listed by Forge \(waited 9 s; last error ConnectionError"
    ):
        run_mod.wait_for_checkpoint(
            list_models,
            "model.safetensors",
            key=str.lower,
            timeout=9,
            interval=3,
            sleep=clock.sleep,
            clock=clock.clock,
        )
    assert clock.now == 9


# ------------------------------------------------------------------ one managed Forge for arms that share requirements


class _FakeForge:
    """The managed runtime, the stack and the sampler of ``execute_arm`` faked; ``run_arm`` itself is real."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from types import SimpleNamespace

        from tools.acceptance import img_forge_100_acceptance as acceptance_100
        from tools.acceptance import img_forge_120_default_acceptance as acceptance_120
        from tools.qualification.vid110 import monitor

        self.events: list[str] = []
        self.explode: set[str] = set()
        self.failed: set[str] = set()
        fake = self

        class Runtime:
            def start(self) -> None:
                fake.events.append("start")

            def stop(self) -> None:
                fake.events.append("stop")

        def build_stack(state_dir: Path, output_dir: Path) -> Any:
            arm = state_dir.parent.name
            fake.events.append(f"arm {arm}")
            models = [
                {"model_name": run_mod.model_for(fake.plan, name)} for name in fake.plan["arms"]
            ]
            return SimpleNamespace(
                service=SimpleNamespace(submit_njrs=lambda *_: None, stop=lambda: None),
                repository=SimpleNamespace(close=lambda: None),
                client=SimpleNamespace(get_models=lambda: models),
            )

        def await_terminal(_repository: Any, job_id: str, _timeout: float) -> str:
            if job_id in fake.explode:
                raise TimeoutError(f"{job_id} never finished")
            return job_id

        class Sampler:
            peaks = None

            def __init__(self, log_path: Path) -> None:
                self.log_path = log_path

            def __enter__(self) -> None:
                self.log_path.write_text("t\n", encoding="utf-8")

            def __exit__(self, *_: Any) -> None:
                pass

        self.plan: Mapping[str, Any] = {}
        monkeypatch.setattr(acceptance_120, "DefaultManagedRuntime", Runtime)
        monkeypatch.setattr(acceptance_120, "build_default_stack", build_stack)
        monkeypatch.setattr(acceptance_100, "_await_terminal", await_terminal)
        monkeypatch.setattr(monitor, "ResourceSampler", Sampler)
        monkeypatch.setattr(
            run_mod,
            "outcome",
            lambda job_id, _size: {"status": "failed" if job_id in fake.failed else "completed"},
        )


def _forge_results(work: Path, arm: str) -> dict[str, Any]:
    return json.loads((work / "arms" / arm / "results.json").read_text(encoding="utf-8"))


def test_arms_with_one_model_share_one_forge_and_keep_their_own_folders(
    world: World, driven, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge = _FakeForge(monkeypatch)
    forge.plan = world.plan

    code = cli.run_screen(
        driven(run=True, plan_digest=plan_mod.plan_digest(world.plan), arms="A0,A1,A2,A3"),
        guards=Quiet(),
        **FAMILY,
    )

    assert code == cli.EXIT_OK
    assert forge.events == ["start", "arm A0", "arm A1", "arm A2", "arm A3", "stop"]
    work = tmp_path / "cli"
    seen: set[str] = set()
    for arm, marker in zip(
        ("A0", "A1", "A2", "A3"), ("started", "reused", "reused", "reused"), strict=True
    ):
        document = _forge_results(work, arm)
        ids = {row["job_id"] for row in document["jobs"]}
        assert document["forge"] == marker and document["complete"] and ids and not ids & seen
        seen |= ids
        folder = work / "arms" / arm
        assert all((folder / name).is_file() for name in ("submitted.json", "telemetry.csv"))


def test_another_backend_kind_gets_a_fresh_forge_each_time(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge = _FakeForge(monkeypatch)
    forge.plan = {
        "checkpoint": world.plan["checkpoint"],
        "recipe": world.plan["recipe"],
        "arms": {name: {"backend": "sdxl"} for name in ("a", "b", "c")}
        | {"k": {"backend": "klein"}},
    }
    session = run_mod.ForgeSession()
    markers = []
    for arm in ("a", "b", "k", "c"):
        folder = tmp_path / "arms" / arm
        run_mod.execute_arm(
            forge.plan,
            None,
            arm,
            [],
            {},
            plan_sha="p",
            intent_sha="i",
            folder=folder,
            forge=session,
        )
        markers.append(_forge_results(tmp_path, arm)["forge"])
    session.close()

    assert markers == ["started", "reused", "started", "started"]
    assert forge.events == [
        *("start", "arm a", "arm b", "stop"),
        *("start", "arm k", "stop"),
        *("start", "arm c", "stop"),
    ]


def test_an_error_mid_group_stops_forge_and_runs_no_later_arm(
    world: World, driven, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge = _FakeForge(monkeypatch)
    forge.plan = world.plan
    forge.explode = {"cls1-a1-jasnah-c1"}

    code = cli.run_screen(
        driven(run=True, plan_digest=plan_mod.plan_digest(world.plan), arms="A0,A1,A2"),
        guards=Quiet(),
        **FAMILY,
    )

    assert code == cli.EXIT_STOPPED
    assert forge.events == ["start", "arm A0", "arm A1", "stop"]
    assert not (tmp_path / "cli" / "arms" / "A2" / "submitted.json").exists()


def test_a_picture_that_did_not_complete_gives_the_next_arm_a_fresh_forge(
    world: World, driven, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge = _FakeForge(monkeypatch)
    forge.plan = world.plan
    forge.failed = {"cls1-a0-jasnah-c1"}

    code = cli.run_screen(
        driven(run=True, plan_digest=plan_mod.plan_digest(world.plan), arms="A0,A1"),
        guards=Quiet(),
        **FAMILY,
    )

    assert code == cli.EXIT_INCOMPLETE
    assert forge.events == ["start", "arm A0", "stop", "start", "arm A1", "stop"]
    assert _forge_results(tmp_path / "cli", "A1")["forge"] == "started"
