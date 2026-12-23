"""ID-COLOUR: the per-arm CFG override, the check plan and its digest, the 16 compiled jobs, the colour report and the blind sitting.

Hermetic and GPU-free, on the same footing as ``test_char_lib_cls1``: synthetic 768x1024 pictures stand in for the owner's (the
screen's plan is copied and re-pinned to them and the check plan is re-based onto that copy), the checkpoint-family evidence is
injected and the arm executor is a fake. Nothing starts or contacts Forge, ComfyUI or the app.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from src.video.video_eval_rating_task import apply_answers, load_rating_specs, validate_spec
from tests.tools import test_char_lib_cls1 as base
from tools.qualification.char_lib_cls1 import __main__ as cli
from tools.qualification.char_lib_cls1 import compile as compile_mod
from tools.qualification.char_lib_cls1 import idcheck, sittings
from tools.qualification.char_lib_cls1 import plan as plan_mod

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "work_packages" / "ID-COLOUR_instantid_colour_check.md"
CHECK_DIGEST = "902364f6c037175693c3270ba6a9bbcea2dbee92e04fb5e62dd5aa63ecbb86e9"
FAMILY = base.FAMILY
VARIANTS = ("V1", "V2", "V3", "V4")
CELLS = [("dalinar", "c1"), ("dalinar", "c4"), ("dalinar", "c2"), ("jasnah", "c2")]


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


class CheckWorld:
    """The screen's plan re-pinned to synthetic pictures, the check plan re-based onto it, and a finished synthetic screen run."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.screen_world = base.World(tmp_path)
        self.screen = self.screen_world.plan
        plans = tmp_path / "plans"
        plans.mkdir()
        (plans / "plan.json").write_text(json.dumps(self.screen), encoding="utf-8")
        check = json.loads(plan_mod.CHECK_PLAN_FILE.read_text(encoding="utf-8"))
        check["base"]["digest"] = plan_mod.plan_digest(self.screen)
        self.check_file = plans / "plan_idcheck.json"
        self.check_file.write_text(json.dumps(check), encoding="utf-8")
        self.plan = plan_mod.load_plan(self.check_file)
        self.work = tmp_path / "idrun"  # the check's workspace, with its references and pose maps
        self.fresh = (
            tmp_path / "fresh"
        )  # a folder that does not exist yet, for the tests that run the check
        self.workspace = compile_mod.prepare_workspace(
            self.plan, self.work, label_file=None, search_dirs=[tmp_path / "originals"]
        )
        self.screen_dir = base._finished_run(self.screen_world, tmp_path)
        (self.screen_dir / "screen.json").write_text(
            json.dumps({"plan_digest": plan_mod.plan_digest(self.screen), "arms": {}}),
            encoding="utf-8",
        )

    def compile(self, arm: str) -> list[tuple[plan_mod.Job, Any]]:
        return compile_mod.compile_arm(self.plan, self.workspace, arm, **FAMILY)

    def finish_variants(self, *, skip: set[str] | None = None) -> None:
        """What a finished check leaves: each variant's results and pictures (a PNG that carries generation text)."""

        for number, arm in enumerate(VARIANTS):
            folder = self.workspace.arm_dir(arm)
            rows = []
            for index, job in enumerate(plan_mod.jobs_of(self.plan, arm)):
                if job.job_id in (skip or set()):
                    continue
                picture = base._picture(
                    folder / "output" / f"{job.job_id}.png", 140 + number * 5 + index
                )
                info = PngInfo()
                info.add_text("parameters", f"SECRET-PROMPT {arm} seed {job.seed}")
                with Image.open(picture) as image:
                    image.save(picture, pnginfo=info)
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

    def args(self, **overrides: Any) -> Any:
        values: dict[str, Any] = {
            "plan": str(self.check_file),
            "screen_dir": str(self.screen_dir),
            "workdir": str(self.work),
            "label_file": str(self.tmp / "no-labels.json"),
            "source_dir": [str(self.tmp / "originals")],
        }
        values.update(overrides)
        return base._args(**values)


@pytest.fixture
def cw(tmp_path: Path) -> CheckWorld:
    return CheckWorld(tmp_path)


# ------------------------------------------------------------------ the per-arm CFG override


def test_the_screens_plan_and_its_arms_carry_no_cfg_override() -> None:
    plan = plan_mod.load_plan()

    assert plan_mod.plan_digest(plan) == base.PLAN_DIGEST  # the screen's plan is untouched
    assert not any("cfg_scale" in spec for spec in plan["arms"].values())
    assert {plan_mod.cfg_scale_of(plan, arm) for arm in plan["arms"]} == {7.5}


@pytest.mark.parametrize("arm", ["A0", "A1", "A2", "A3"])
def test_a_plan_without_an_override_compiles_byte_identically(world: base.World, arm: str) -> None:
    plan = world.plan
    pinned = copy.deepcopy(plan)
    pinned["arms"][arm]["cfg_scale"] = plan["recipe"][
        "cfg_scale"
    ]  # the same value, but now named by the arm

    plain = json.dumps(compile_mod.pack_document(plan, arm, Path("out")), sort_keys=True)
    named = json.dumps(compile_mod.pack_document(pinned, arm, Path("out")), sort_keys=True)

    assert plain == named
    assert json.loads(plain)["preset_data"]["txt2img"]["cfg_scale"] == 7.5
    # and the screen's compiled intent rows keep exactly the keys they had, so no digest of the screen moves
    pairs = world.compile(arm)
    row = compile_mod.intent_row(plan, world.workspace, *pairs[0])
    assert set(row) == {
        "job_id",
        "arm",
        "character",
        "case",
        "seed",
        "stages",
        "model",
        "size",
        "positive_prompt",
        "negative_prompt",
        "units",
        "adetailer",
    }
    assert all(
        set(unit) == {"modality", "model", "preprocessor", "weight", "asset_sha256"}
        for unit in row["units"]
    )


@pytest.fixture
def world(tmp_path: Path) -> base.World:
    return base.World(tmp_path)


def test_an_arms_own_cfg_reaches_its_pack_its_records_and_its_intent_only(
    world: base.World,
) -> None:
    plan = copy.deepcopy(world.plan)
    plan["arms"]["A1"]["cfg_scale"] = 4.5

    other = {arm: compile_mod.pack_document(plan, arm, Path("out")) for arm in ("A0", "A1", "A2")}
    cfgs = {arm: doc["preset_data"]["txt2img"]["cfg_scale"] for arm, doc in other.items()}
    assert cfgs == {"A0": 7.5, "A1": 4.5, "A2": 7.5}

    pairs = compile_mod.compile_arm(plan, world.workspace, "A1", **FAMILY)
    assert {record.cfg_scale for _job, record in pairs} == {4.5}
    for job, record in pairs:
        assert compile_mod.verify_record(plan, world.workspace, job, record) == []
        # a record at the arm's CFG is refused when the plan says another
        stale = copy.deepcopy(plan)
        stale["arms"]["A1"]["cfg_scale"] = 7.5
        assert any(
            "cfg scale" in p for p in compile_mod.verify_record(stale, world.workspace, job, record)
        )
    row = compile_mod.intent_row(plan, world.workspace, *pairs[0])
    assert row["cfg_scale"] == 4.5
    assert all(
        "guidance_end" in unit for unit in row["units"]
    )  # an override makes the whole window part of the intent


@pytest.mark.parametrize("bad", ["4.5", True, 0, -1, 31, None])
def test_a_cfg_override_that_is_not_a_plain_positive_number_is_refused(bad: Any) -> None:
    plan = plan_mod.load_plan()
    plan["arms"]["A1"]["cfg_scale"] = bad

    with pytest.raises(ValueError, match="cfg_scale"):
        plan_mod.check_arm_overrides(plan)


# ------------------------------------------------------------------ the check plan


def test_the_check_plan_is_sixteen_pictures_in_four_variants_of_the_screens_a3() -> None:
    plan = plan_mod.load_plan(plan_mod.CHECK_PLAN_FILE)
    screen = plan_mod.load_plan()
    a3 = screen["arms"]["A3"]

    assert plan_mod.is_check(plan) and not plan_mod.is_check(screen)
    assert plan_mod.arms_of(plan) == VARIANTS
    assert plan_mod.cells_of(plan) == CELLS  # dalinar c1, c4, c2 and jasnah c2, in that order
    assert plan_mod.job_count(plan) == 16
    assert plan_mod.estimate_minutes(plan) == (24, 36)
    wanted = {  # CFG, adapter (weight, end), keypoints (weight, end)
        "V1": (4.5, (0.8, 1.0), (0.8, 1.0)),
        "V2": (7.5, (0.6, 1.0), (0.8, 1.0)),
        "V3": (7.5, (0.8, 1.0), (0.8, 0.6)),
        "V4": (4.5, (0.6, 1.0), (0.7, 0.6)),
    }
    for arm, (cfg, adapter, keypoints) in wanted.items():
        spec = plan["arms"][arm]
        assert plan_mod.cfg_scale_of(plan, arm) == cfg and spec["pose"] is False
        assert [(u["weight"], u["guidance_end"]) for u in spec["identity_units"]] == [
            adapter,
            keypoints,
        ]
        for unit, original in zip(spec["identity_units"], a3["identity_units"], strict=True):
            assert (
                unit["modality"],
                unit["model"],
                unit["preprocessor"],
                unit["guidance_start"],
            ) == (
                original["modality"],
                original["model"],
                original["preprocessor"],
                original["guidance_start"],
            )
    for job in plan_mod.jobs_of(plan, "V1"):  # the screen's own seeds
        assert job.seed == screen["seeds"][job.character][job.case]
    assert [c["id"] for c in plan["characters"]] == ["jasnah", "dalinar"]
    assert plan["recipe"] == screen["recipe"] and plan["adetailer"] == screen["adetailer"]
    assert plan["check"]["baseline"]["cfg_scale"] == 7.5


def test_the_check_plan_has_its_own_digest_and_the_work_package_holds_the_same_block() -> None:
    plan = plan_mod.load_plan(plan_mod.CHECK_PLAN_FILE)
    text = DOC.read_text(encoding="utf-8")
    block = text.split("<!-- idcheck-plan:begin -->")[1].split("<!-- idcheck-plan:end -->")[0]

    assert json.loads(block.split("```json")[1].split("```")[0]) == json.loads(
        plan_mod.CHECK_PLAN_FILE.read_text(encoding="utf-8")
    )
    assert plan_mod.plan_digest(plan) == CHECK_DIGEST != base.PLAN_DIGEST
    assert text.count(f"**Plan digest:** `{CHECK_DIGEST}`") == 1
    assert f"-PlanDigest {CHECK_DIGEST}" in text or f"--plan-digest {CHECK_DIGEST}" in text


def test_an_edited_variant_or_screen_changes_the_digest_or_refuses_the_check(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "plans"
    folder.mkdir()
    (folder / "plan.json").write_text(
        plan_mod.PLAN_FILE.read_text(encoding="utf-8"), encoding="utf-8"
    )
    original = json.loads(plan_mod.CHECK_PLAN_FILE.read_text(encoding="utf-8"))

    def load(change: Any) -> dict[str, Any]:
        check = copy.deepcopy(original)
        change(check)
        path = folder / "plan_idcheck.json"
        path.write_text(json.dumps(check), encoding="utf-8")
        return plan_mod.load_plan(path)

    assert plan_mod.plan_digest(load(lambda c: None)) == CHECK_DIGEST
    moved = load(lambda c: c["variants"]["V2"]["units"][0].update(weight=0.55))
    assert plan_mod.plan_digest(moved) != CHECK_DIGEST
    assert (
        plan_mod.plan_digest(load(lambda c: c["variants"]["V1"].update(cfg_scale=4.0)))
        != CHECK_DIGEST
    )
    with pytest.raises(ValueError, match="may change"):
        load(lambda c: c["variants"]["V1"]["units"][0].update(model="another"))
    with pytest.raises(ValueError, match="unit"):
        load(lambda c: c["variants"]["V1"].update(units=c["variants"]["V1"]["units"][:1]))
    with pytest.raises(ValueError, match="not in the screen plan"):
        load(lambda c: c["cells"].append(["dalinar", "c9"]))
    with pytest.raises(ValueError, match="cfg_scale"):
        load(lambda c: c["variants"]["V1"].update(cfg_scale="4.5"))
    # a screen plan that was edited after the check was written refuses the check
    screen = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    screen["seeds"]["dalinar"]["c1"] += 1
    (folder / "plan.json").write_text(json.dumps(screen), encoding="utf-8")
    with pytest.raises(ValueError, match="no longer has the digest"):
        plan_mod.load_plan(folder / "plan_idcheck.json")


@pytest.mark.parametrize("arm", VARIANTS)
def test_every_variant_compiles_four_checked_jobs_with_its_cfg_weights_and_guidance(
    cw: CheckWorld, arm: str
) -> None:
    pairs = cw.compile(arm)
    spec = cw.plan["arms"][arm]

    assert [job.job_id for job, _ in pairs] == [f"cls1-{arm.lower()}-{c}-{k}" for c, k in CELLS]
    for job, record in pairs:
        assert list(record.stage_chain_labels) == ["txt2img", "adetailer"]
        assert record.seed == job.seed == cw.screen["seeds"][job.character][job.case]
        assert record.cfg_scale == plan_mod.cfg_scale_of(cw.plan, arm)
        units = compile_mod._frozen_units(record)
        assert [u["modality"] for u in units] == ["identity", "identity_keypoints"]  # no OpenPose
        assert [(u["weight"], u["guidance_start"], u["guidance_end"]) for u in units] == [
            (u["weight"], u["guidance_start"], u["guidance_end"]) for u in spec["identity_units"]
        ]
        assert {u["asset_sha256"] for u in units} == {
            plan_mod.character_of(cw.plan, job.character)["original_sha256"]
        }
        assert compile_mod.verify_record(cw.plan, cw.workspace, job, record) == []


def test_the_compiled_intent_of_each_variant_differs_and_follows_cfg_and_guidance(
    cw: CheckWorld,
) -> None:
    compiled = {arm: cw.compile(arm) for arm in VARIANTS}
    digest, per_arm = cli.intent_digest_of(cw.plan, cw.workspace, compiled)

    assert len(set(per_arm.values())) == 4
    assert all(
        "cfg_scale" in row and all("guidance_end" in u for u in row["units"])
        for arm in VARIANTS
        for row in [compile_mod.intent_row(cw.plan, cw.workspace, *compiled[arm][0])]
    )
    changed = copy.deepcopy(cw.plan)
    changed["arms"]["V3"]["identity_units"][1]["guidance_end"] = 0.7
    recompiled = {"V3": compile_mod.compile_arm(changed, cw.workspace, "V3", **FAMILY)}
    assert cli.intent_digest_of(changed, cw.workspace, recompiled)[1]["V3"] != per_arm["V3"]
    changed = copy.deepcopy(cw.plan)
    changed["arms"]["V1"]["cfg_scale"] = 4.0
    recompiled = {"V1": compile_mod.compile_arm(changed, cw.workspace, "V1", **FAMILY)}
    assert cli.intent_digest_of(changed, cw.workspace, recompiled)[1]["V1"] != per_arm["V1"]
    assert digest == cli.intent_digest_of(cw.plan, cw.workspace, compiled)[0]


# ------------------------------------------------------------------ dry run, guards and the run


def test_the_dry_run_prints_the_variants_the_digest_and_the_baseline(
    cw: CheckWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = plan_mod.plan_digest(cw.plan)

    code = cli.dry_run(
        cw.args(dry_run=True, plan_digest=digest, workdir=str(cw.tmp / "dry")), **FAMILY
    )
    text = capsys.readouterr().out

    assert code == 0
    assert f"plan digest:          {digest}" in text and "matches this plan" in text
    assert "4 pictures x 4 variants = 16 pictures" in text and "24 to 36 min" in text
    assert "all 4 cases found" in text
    for arm in VARIANTS:
        assert f"== arm {arm}:" in text
    assert "cfg: 4.5" in text and "cfg: 7.5" in text and "guidance 0.0 to 0.6" in text


def test_the_dry_run_says_when_the_baseline_pictures_are_not_there(
    cw: CheckWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.dry_run(
        cw.args(dry_run=True, screen_dir=str(cw.tmp / "nowhere"), workdir=str(cw.tmp / "dry")),
        **FAMILY,
    )

    assert code == 0  # the compile itself is fine; the run is what refuses
    assert "NOT READY" in capsys.readouterr().out


def _run(cw: CheckWorld, calls: list[str], guards: Any = None, **overrides: Any) -> int:
    return cli.run_screen(
        cw.args(
            run=True, plan_digest=plan_mod.plan_digest(cw.plan), workdir=str(cw.fresh), **overrides
        ),
        executor=base._fake_executor(calls, bad=set()),
        guards=guards or base.Quiet(),
        **FAMILY,
    )


def test_the_run_goes_through_the_screens_guards_in_an_empty_folder(
    cw: CheckWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    assert _run(cw, calls, base.Quiet(app=True)) == cli.EXIT_GUARD and calls == []
    assert _run(cw, calls, base.Quiet(forge="http://127.0.0.1:7860")) == cli.EXIT_GUARD
    assert not cw.fresh.exists() or not any(cw.fresh.iterdir())
    wrong = cli.run_screen(
        cw.args(run=True, plan_digest="0" * 64),
        executor=base._fake_executor(calls),
        guards=base.Quiet(),
        **FAMILY,
    )
    assert wrong == cli.EXIT_REFUSED and calls == []
    assert "is not the digest of this plan" in capsys.readouterr().out

    (cw.fresh / "somebody-elses").mkdir(parents=True, exist_ok=True)
    assert _run(cw, calls) == cli.EXIT_REFUSED and calls == []
    assert "is not empty" in capsys.readouterr().out
    (
        cw.fresh / "somebody-elses"
    ).rmdir()  # empty again: the folder may exist, it only has to be empty

    assert _run(cw, calls) == cli.EXIT_OK
    assert calls == list(VARIANTS)
    record = json.loads((cw.fresh / "screen.json").read_text(encoding="utf-8"))
    assert record["plan_digest"] == plan_mod.plan_digest(cw.plan) and set(record["arms"]) == set(
        VARIANTS
    )
    assert "next: --report" in capsys.readouterr().out
    assert _run(cw, calls) == cli.EXIT_REFUSED  # a finished check is never run over


def test_the_run_refuses_when_the_screens_baseline_is_missing_or_another_plans(
    cw: CheckWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    assert _run(cw, calls, screen_dir=str(cw.tmp / "nowhere")) == cli.EXIT_REFUSED
    assert "no screen.json" in capsys.readouterr().out
    (cw.screen_dir / "screen.json").write_text(
        json.dumps({"plan_digest": "f" * 64}), encoding="utf-8"
    )
    assert _run(cw, calls) == cli.EXIT_REFUSED
    assert "another plan" in capsys.readouterr().out
    (cw.screen_dir / "screen.json").write_text(
        json.dumps({"plan_digest": plan_mod.plan_digest(cw.screen)}), encoding="utf-8"
    )
    lost = cw.screen_dir / "arms" / "A3" / "results.json"
    document = json.loads(lost.read_text(encoding="utf-8"))
    document["jobs"] = [j for j in document["jobs"] if j["job_id"] != "cls1-a3-jasnah-c2"]
    lost.write_text(json.dumps(document), encoding="utf-8")
    assert _run(cw, calls) == cli.EXIT_REFUSED
    assert "cls1-a3-jasnah-c2" in capsys.readouterr().out
    assert calls == [] and not cw.fresh.exists()


def test_a_lost_picture_is_retried_alone_in_its_own_folder_and_read_by_the_report(
    cw: CheckWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = plan_mod.plan_digest(cw.plan)
    code = cli.run_screen(
        cw.args(run=True, plan_digest=digest, workdir=str(cw.fresh)),
        executor=base._fake_executor([], bad={"cls1-v2-dalinar-c4"}),
        guards=base.Quiet(),
        **FAMILY,
    )
    assert code == cli.EXIT_INCOMPLETE
    calls: list[Any] = []

    code = cli.retry_missing_command(
        cw.args(retry_missing=True, plan_digest=digest, workdir=str(cw.fresh)),
        executor=base._retry_executor(calls),
        guards=base.Quiet(),
        **FAMILY,
    )

    assert code == cli.EXIT_OK
    assert [(c["arm"], c["ids"]) for c in calls] == [("V2", ["cls1-v2-dalinar-c4"])]
    assert calls[0]["folder"] == cw.fresh / "arms" / "V2" / "retry-1"
    assert "next: --report" in capsys.readouterr().out
    assert (
        cli.report_command(
            cw.args(report=True, workdir=str(cw.fresh)), measurer=lambda _p: _fake_measures(_p)
        )
        == 0
    )


def test_the_flags_of_the_check_are_checked() -> None:
    assert (
        cli.main(["--report", "--workdir", "x"]) == cli.EXIT_REFUSED
    )  # the screen has no colour report
    assert cli.main(["--plan", "no-such-plan.json", "--dry-run"]) == cli.EXIT_REFUSED
    assert (
        cli.main(["--plan", "plan_idcheck.json", "--build-sittings", "--supplement"])
        == cli.EXIT_REFUSED
    )
    with pytest.raises(SystemExit):
        cli.main(["--report", "--retry-missing"])
    assert (
        cli.CHECK_WORKDIR.name == "idcheck"
        and cli.CHECK_WORKDIR.parent == cli.DEFAULT_WORKDIR.parent
    )


# ------------------------------------------------------------------ the colour measures and the report


def _solid(path: Path, rgb: tuple[int, int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), rgb).save(path)
    return path


def test_the_measures_of_known_pictures(tmp_path: Path) -> None:
    white = idcheck.measure(_solid(tmp_path / "white.png", (255, 255, 255)))
    black = idcheck.measure(_solid(tmp_path / "black.png", (0, 0, 0)))
    red = idcheck.measure(_solid(tmp_path / "red.png", (255, 0, 0)))
    grey = idcheck.measure(_solid(tmp_path / "grey.png", (128, 128, 128)))

    assert (white["clip_hi"], white["crush_lo"], white["saturation"]) == (1.0, 0.0, 0.0)
    assert white["chroma_p95"] == pytest.approx(0.0, abs=0.01) and white["contrast"] == 0.0
    assert (black["clip_hi"], black["crush_lo"], black["saturation"]) == (0.0, 1.0, 0.0)
    assert (red["clip_hi"], red["crush_lo"], red["saturation"]) == (1.0, 1.0, 1.0)
    assert red["chroma_p95"] == pytest.approx(
        104.55, abs=0.1
    )  # sRGB red in CIE Lab (D65): a* 80.1, b* 67.2
    assert (grey["clip_hi"], grey["crush_lo"]) == (0.0, 0.0) and grey["chroma_p95"] < 0.05

    halves = Image.new("RGB", (16, 16), (0, 0, 0))
    halves.paste((255, 255, 255), (0, 0, 8, 16))
    halves.save(tmp_path / "halves.png")
    split = idcheck.measure(tmp_path / "halves.png")
    assert split["contrast"] == pytest.approx(0.5, abs=1e-6) and split["clip_hi"] == 0.5
    assert split["crush_lo"] == 0.5 and split["saturation"] == 0.0


def test_the_percentile_is_taken_over_pixels_not_averaged(tmp_path: Path) -> None:
    image = Image.new("RGB", (20, 20), (128, 128, 128))  # 400 grey pixels, the top 10% pure red
    image.paste((255, 0, 0), (0, 0, 20, 2))
    image.save(tmp_path / "mixed.png")

    measured = idcheck.measure(tmp_path / "mixed.png")

    assert measured["chroma_p95"] == pytest.approx(104.55, abs=0.1)
    assert measured["saturation"] == pytest.approx(0.1)


def _fake_measures(path: Path) -> dict[str, float]:
    """A made-up colour for each picture, by the arm in its name (a0 control, a3 = V0, v1 to v4)."""

    shift = {"a0": 0.0, "a3": 18.0, "v1": 2.0, "v2": 9.0, "v3": 4.0, "v4": 1.0}[
        path.stem.split("-")[1]
    ]
    return {
        "chroma_p95": 50.0 + shift,
        "clip_hi": 0.02 + shift / 1000,
        "crush_lo": 0.1,
        "contrast": 0.25 + shift / 100,
        "saturation": 0.5,
    }


def test_the_report_pairs_every_picture_with_the_control_of_its_character_and_case(
    cw: CheckWorld,
) -> None:
    cw.finish_variants()

    report = idcheck.build_report(cw.plan, cw.work, cw.screen_dir, measurer=_fake_measures)

    assert report["plan_digest"] == plan_mod.plan_digest(cw.plan) and report["missing"] == []
    assert len(report["rows"]) == 4 * 6  # per case: the control, V0 and the four variants
    first = report["rows"][:6]
    assert [r["label"] for r in first] == ["A0", "V0", "V1", "V2", "V3", "V4"]
    assert {(r["character"], r["case"]) for r in first} == {("dalinar", "c1")}
    assert first[0]["delta"] is None
    by_label = {r["label"]: r for r in first}
    assert by_label["V3"]["delta"]["chroma_p95"] == pytest.approx(4.0)
    assert by_label["V3"]["delta"]["clip_hi"] == pytest.approx(0.004)
    assert by_label["V0"]["delta"]["chroma_p95"] == pytest.approx(18.0)
    assert by_label["V0"]["settings"] == "CFG 7.5; adapter 0.8 (to 1.0), keypoints 0.8 (to 1.0)"
    assert by_label["V4"]["settings"] == "CFG 4.5; adapter 0.6 (to 1.0), keypoints 0.7 (to 0.6)"
    assert [(c["character"], c["case"]) for c in report["rows"][::6]] == CELLS
    summary = {s["label"]: s for s in report["summary"]}
    assert [s["label"] for s in report["summary"]] == ["V0", "V1", "V2", "V3", "V4"]
    assert {label: s["chroma_within"] for label, s in summary.items()} == {
        "V0": 0,
        "V1": 4,
        "V2": 0,
        "V3": 4,
        "V4": 4,
    }  # the line is a change in chroma p95 of at most +5
    assert summary["V2"]["mean_delta"]["chroma_p95"] == pytest.approx(9.0)

    text = idcheck.render_report(report)
    assert (
        "| V2 | CFG 7.5; adapter 0.6 (to 1.0), keypoints 0.8 (to 1.0) | 4 | 0 of 4 | +9.0 |" in text
    )
    assert (
        "| dalinar c1 |" in text and "d Lab chroma p95" in text and "| - | - | - | - | - |" in text
    )


def test_the_report_reads_a_half_finished_check_but_not_a_missing_baseline(cw: CheckWorld) -> None:
    cw.finish_variants(skip={"cls1-v4-jasnah-c2", "cls1-v1-dalinar-c1"})

    report = idcheck.build_report(cw.plan, cw.work, cw.screen_dir, measurer=_fake_measures)

    assert sorted(p.split(":")[0] for p in report["missing"]) == ["V1", "V4"]
    assert len(report["rows"]) == 4 * 6 - 2
    assert {s["label"]: s["pictures"] for s in report["summary"]}["V1"] == 3
    assert "Not yet in the report:" in idcheck.render_report(report)
    with pytest.raises(idcheck.CheckRefused, match="A0") as refused:
        idcheck.build_report(cw.plan, cw.work, cw.tmp / "no-screen", measurer=_fake_measures)
    assert any("screen.json" in p for p in refused.value.problems)


def test_the_report_command_prints_the_table_and_writes_two_files_with_real_measures(
    cw: CheckWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    cw.finish_variants()
    for job in plan_mod.jobs_of(cw.screen, "A0"):  # the control is flat grey; V1 is pure red
        _solid(cw.screen_dir / "arms" / "A0" / "output" / f"{job.job_id}.png", (128, 128, 128))
    for job in plan_mod.jobs_of(cw.plan, "V1"):
        _solid(cw.work / "arms" / "V1" / "output" / f"{job.job_id}.png", (255, 0, 0))

    code = cli.report_command(cw.args(report=True))
    text = capsys.readouterr().out

    assert code == 0 and "Colour report" in text and "report written:" in text
    written = json.loads((cw.work / "colour_report.json").read_text(encoding="utf-8"))
    v1 = next(s for s in written["summary"] if s["label"] == "V1")
    assert v1["mean_delta"]["saturation"] == pytest.approx(1.0)
    assert v1["mean_delta"]["chroma_p95"] > 100 and v1["chroma_within"] == 0
    assert (cw.work / "colour_report.md").read_text(encoding="utf-8").startswith("Colour report")
    # the screen's folder is only read
    assert not (cw.screen_dir / "colour_report.json").exists()


# ------------------------------------------------------------------ the blind sitting


def _build(cw: CheckWorld) -> dict[str, Any]:
    cw.finish_variants()
    return idcheck.build_sitting(
        cw.plan,
        cw.work,
        cw.screen_dir,
        cw.work / "sittings",
        references={c["id"]: cw.workspace.reference_path(c["id"]) for c in cw.plan["characters"]},
    )


def test_the_sitting_is_one_blind_valid_task_per_case_with_five_neutral_pictures(
    cw: CheckWorld,
) -> None:
    built = _build(cw)

    assert (built["task_id"], built["items"], built["pictures"]) == ("idcolour-check", 4, 20)
    root = cw.work / "sittings" / "idcolour-check"
    spec = json.loads((root / "rating_set.json").read_text(encoding="utf-8"))
    validate_spec(spec)
    assert spec["kind"] == "scores" and spec["result"] == {
        "adapter": "answer_file",
        "path": "answers/idcolour-check.json",
    }
    assert [c["criterion_id"] for c in spec["criteria"]] == [
        "same_person",
        "colour",
        "framing",
        "keep",
    ]
    options = {c["criterion_id"]: [o["value"] for o in c["options"]] for c in spec["criteria"]}
    assert options == {
        "same_person": ["yes", "partly", "no"],
        "colour": ["yes", "a_bit_off", "clearly_off"],
        "framing": ["yes", "no"],
        "keep": ["yes", "no"],
    }
    assert [i["item_id"] for i in spec["items"]] == sorted(i["item_id"] for i in spec["items"])
    shown = json.dumps({k: v for k, v in spec.items() if k != "root"})
    assert not re.search(r"\bV[0-4]\b|\bA[0-4]\b|cls1|dalinar|jasnah|adolin|seed|idcheck", shown)
    for item in spec["items"]:
        assert [c["label"] for c in item["clips"]] == [f"Picture {n}" for n in range(1, 6)]
        assert item["context"].startswith("Shot asked for: full body.")
        assert item["title"].startswith("Shot: full body · Setting: ") and len(item["title"]) <= 120
        assert (root / item["reference"]).is_file()
        for clip in item["clips"]:
            with Image.open(root / clip["path"]) as image:
                assert (
                    "parameters" not in image.info
                )  # re-saved from pixels: no generation text reaches the phone
    key = json.loads(
        (cw.work / "sittings" / "idcolour-check.key.json").read_text(encoding="utf-8")
    )["key"]
    assert not any(root.rglob("*.key.json"))
    orders = []
    for item in spec["items"]:
        clips = key[item["item_id"]]["clips"]
        assert sorted(v["variant"] for v in clips.values()) == ["V0", "V1", "V2", "V3", "V4"]
        orders.append(tuple(clips[c["clip_id"]]["variant"] for c in item["clips"]))
    assert (
        len(set(orders)) > 1 and ("V0", "V1", "V2", "V3", "V4") not in orders
    )  # shuffled, case by case
    assert {
        (v["job_id"], key[i]["character"], key[i]["case"])
        for i, e in key.items()
        for v in e["clips"].values()
        if v["variant"] == "V0"
    } == {(f"cls1-a3-{c}-{k}", c, k) for c, k in CELLS}  # V0 is the screen's own A3 picture


def test_the_sitting_is_built_on_demand_only_and_never_over_an_existing_folder(
    cw: CheckWorld,
) -> None:
    references = {c["id"]: cw.workspace.reference_path(c["id"]) for c in cw.plan["characters"]}
    out = cw.work / "sittings"

    with pytest.raises(idcheck.CheckRefused, match="no completed picture"):  # nothing was run yet
        idcheck.build_sitting(cw.plan, cw.work, cw.screen_dir, out, references=references)
    assert not out.exists()
    _build(cw)
    with pytest.raises(sittings.SittingRefused, match="never rebuilt"):
        idcheck.build_sitting(cw.plan, cw.work, cw.screen_dir, out, references=references)
    (out / "idcolour-check.key.json").unlink()
    with pytest.raises(
        sittings.SittingRefused, match="never rebuilt"
    ):  # the folder alone is enough to refuse
        idcheck.build_sitting(cw.plan, cw.work, cw.screen_dir, out, references=references)


def test_the_sitting_refuses_a_check_with_a_picture_missing_or_a_screen_of_another_plan(
    cw: CheckWorld,
) -> None:
    cw.finish_variants(skip={"cls1-v3-dalinar-c2"})
    references = {c["id"]: cw.workspace.reference_path(c["id"]) for c in cw.plan["characters"]}

    with pytest.raises(idcheck.CheckRefused, match="cls1-v3-dalinar-c2"):
        idcheck.build_sitting(cw.plan, cw.work, cw.screen_dir, cw.tmp / "s1", references=references)
    cw.finish_variants()
    (cw.screen_dir / "screen.json").write_text(
        json.dumps({"plan_digest": "e" * 64}), encoding="utf-8"
    )
    with pytest.raises(idcheck.CheckRefused, match="another plan"):
        idcheck.build_sitting(cw.plan, cw.work, cw.screen_dir, cw.tmp / "s2", references=references)
    assert not (cw.tmp / "s1").exists() and not (cw.tmp / "s2").exists()


def test_the_command_builds_registers_and_unblinds_the_answers_per_variant(
    cw: CheckWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    cw.finish_variants()
    rating = cw.tmp / "ratings"

    code = cli.build_sittings_command(
        cw.args(build_sittings=True, register=True, rating_folder=str(rating))
    )

    assert code == 0 and "built idcolour-check: 4 items" in capsys.readouterr().out
    found = load_rating_specs(rating)
    assert [(spec.task_id, error) for _path, spec, error in found] == [("idcolour-check", "")]
    spec = found[0][1]
    assert cli.print_verdict(cw.args(verdict=True)) == 0
    assert "no answer file yet" in capsys.readouterr().out
    key = json.loads(
        (cw.work / "sittings" / "idcolour-check.key.json").read_text(encoding="utf-8")
    )["key"]
    answers = []
    for item, clip in spec.units():
        variant = key[item]["clips"][clip]["variant"]
        off = variant in (
            "V0",
            "V2",
        )  # the pictures made at CFG 7.5 with a full-strength keypoints unit look off
        answers.append(
            {
                "item_id": item,
                "clip_id": clip,
                "values": {
                    "same_person": "no" if variant == "V4" else "yes",
                    "colour": "clearly_off" if off else "yes",
                    "framing": "no" if variant == "V0" else "yes",
                    "keep": "no" if off else "yes",
                },
            }
        )
    apply_answers(spec, answers)

    rows = idcheck.answered(cw.work / "sittings")
    assert len(rows) == 20
    assert cli.print_verdict(cw.args(verdict=True)) == 0
    lines = capsys.readouterr().out.splitlines()
    by_variant = {line.split(" ")[0]: line for line in lines if line.startswith("V")}
    assert "colour: Yes 0, A bit off 0, Clearly off 4" in by_variant["V0"]
    assert "framing: Yes 0, No 4" in by_variant["V0"] and "framing: Yes 4, No 0" in by_variant["V1"]
    assert "same_person: Yes 0, Partly 0, No 4" in by_variant["V4"]
    assert "colour: Yes 4, A bit off 0, Clearly off 0" in by_variant["V3"]
    assert any(line.startswith("  dalinar c1 V0:") for line in lines)
    with pytest.raises(sittings.SittingRefused, match="no sitting"):
        idcheck.answered(cw.tmp / "elsewhere")
