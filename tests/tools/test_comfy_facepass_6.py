"""COMFY-FACEPASS part 6 harness, with fake engines only: no ComfyUI, no Forge, no GPU, no job database."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from src.pipeline import adetailer_localized as localized
from src.video.video_eval_rating_task import validate_spec
from tools.qualification.comfy_facepass import __main__ as cli
from tools.qualification.comfy_facepass import checks, sitting
from tools.qualification.comfy_facepass import plan as plan_mod
from tools.qualification.comfy_facepass import run as run_mod

pytestmark = pytest.mark.tool_nightly

FORGE, COMFY = plan_mod.FORGE, plan_mod.COMFY
SETTINGS = {
    "adetailer_steps": 20,
    "adetailer_denoise": 0.3,
    "adetailer_hands_steps": 12,
    "adetailer_hands_denoise": 0.25,
    "enable_face_pass": True,
    "enable_hands_pass": True,
}
BOX = [100.0, 100.0, 400.0, 400.0]
SIZE = (1000, 1000)


def _detections(kind: str):
    face = (BOX, 0.9)
    small = ([10, 10, 60, 60], 0.9)
    return {
        "large": ([face], [], SIZE),
        "small": ([small], [], SIZE),
        "several": ([face, small], [], SIZE),
        "hands": ([face], [([400, 400, 600, 600], 0.8)], SIZE),
    }[kind]


def _make_plan(tmp_path: Path, lora_pictures: int = 8, per_kind: int = 9) -> dict:
    folder = tmp_path / "pictures"
    folder.mkdir()
    names = []
    for kind in ("large", "small", "several", "hands"):
        for number in range(per_kind):
            path = folder / f"{kind}-{number}.png"
            Image.new("RGB", (8, 8), (90, 40 + len(names), 200)).save(path)
            names.append(path)
    tagged = {p.name for p in sorted(names, key=lambda p: (p.stem[-1], p.stem))[:lora_pictures]}

    def read(path: Path) -> dict:
        tag = " <lora:hero:0.8>" if path.name in tagged else ""
        return {
            "prompt": "a person" + tag,
            "negative_prompt": "",
            "model": "xl",
            "vae": "",
            "clip_skip": 2,
            "sampling": {"sampler_name": "DPM++ 2M", "steps": 20, "width": 1024, "height": 1024},
        }

    return plan_mod.build_plan(
        [folder],
        SETTINGS,
        ["hero"],
        detect=lambda path: _detections(path.stem.split("-")[0]),
        read=read,
        sdxl=lambda _model: True,
    )


def test_plan_picks_six_per_group_with_the_lora_floor(tmp_path: Path) -> None:
    plan = _make_plan(tmp_path)

    assert [sum(c["group"] == g for c in plan["cases"]) for g in plan_mod.GROUPS] == [6, 6, 6, 6]
    assert sum(c["lora_rule"] for c in plan["cases"]) >= 6
    assert not any(plan["unfilled"].values())
    assert len(plan_mod.whole_job_cases(plan)) == 4


def test_plan_says_what_it_could_not_fill_and_cannot_be_run(tmp_path: Path) -> None:
    plan = _make_plan(tmp_path, lora_pictures=2, per_kind=4)

    assert plan["unfilled"]["hands"] == 2
    assert plan["unfilled"]["character_lora"] == 4
    with pytest.raises(plan_mod.PlanRefused):
        plan_mod.require_full(plan)


# -- the run ----------------------------------------------------------------------------------------------------------


def _mask_file(folder: Path, name: str, box: list[float]) -> str:
    image = Image.new("L", (64, 64), 0)
    ImageDraw.Draw(image).rectangle([int(v) - 1 for v in box], fill=255)
    path = folder / f"{name}.png"
    image.save(path)
    return str(path)


def _facepass(case: dict) -> dict:
    """What a correct ComfyUI records for SETTINGS and ``BOX`` (a square, so 1024 x 1024)."""

    loras = [{"requested": "hero", "weight": 0.8}] if case["lora_rule"] else []
    mask = {"redraw_size": [1024, 1024]}
    return {
        "passes": [
            {
                "label": "face",
                "boxes": [{"box": BOX, "kept": True}],
                "masks": [{**mask, "start_step": 13}],
                "loras": loras,
            },
            {
                "label": "hands",
                "boxes": [{"box": BOX, "kept": True}],
                "masks": [{**mask, "start_step": 8}],
                "loras": [],
            },
        ]
    }


class FakeEngines:
    def __init__(self, tmp_path: Path, fail: str = "") -> None:
        self.folder, self.fail, self.log = tmp_path, fail, []
        self.picture = tmp_path / "out.png"
        Image.new("RGB", (8, 8), "red").save(self.picture)

    def require_stopped(self) -> None:
        self.log.append("checked")

    @contextmanager
    def block(self, engine: str, name: str):
        self.log.append(f"start {name} {engine}")
        try:
            yield self._run
        finally:
            self.log.append(f"stop {name}")

    def _run(self, job: dict) -> dict:
        self.log.append(job["job_id"])
        if job["job_id"] == self.fail:
            return {"status": "failed", "error": "boom", "seconds": 1}
        mask = _mask_file(self.folder, "mask", [10, 10, 30, 30])
        return {
            "status": "completed",
            "error": "",
            "seconds": 10,
            "peaks": {"vram_peak_mib": 100},
            "output": str(self.picture),
            "masks": {"face": [mask]},
            "preserved": True,
            "facepass": _facepass(job["case"]) if job["engine"] == COMFY else None,
            "comfy_starts": 1,
        }


def test_the_order_of_the_runs(tmp_path: Path) -> None:
    plan = _make_plan(tmp_path)
    engines = FakeEngines(tmp_path)

    run_mod.run_all(plan, tmp_path, engines, log=lambda _line: None)

    starts = [line for line in engines.log if line.startswith("start")]
    assert starts == [
        f"start b1 {FORGE}",
        f"start b2 {COMFY}",
        f"start b3 {COMFY}",
        f"start b4 {FORGE}",
        f"start whole {COMFY}",
    ]
    ids = [c["id"] for c in plan["cases"]]
    first = engines.log[engines.log.index(f"start b1 {FORGE}") + 1 :]
    assert first[:13] == ["warm-b1", *[f"{FORGE}-{i}" for i in ids[:12]]]
    assert f"{COMFY}-{ids[12]}" in engines.log[engines.log.index(f"start b3 {COMFY}") :]
    assert not any(line.startswith("warm-whole") for line in engines.log)
    results = run_mod.load_results(tmp_path, plan)
    assert sum(r["kind"] == "pass" for r in results["rows"]) == 48
    assert sum(r["kind"] == "whole" for r in results["rows"]) == 4


def test_a_stopped_run_carries_on_and_stops_its_engine(tmp_path: Path) -> None:
    plan = _make_plan(tmp_path)
    failing = f"{COMFY}-{plan['cases'][3]['id']}"
    engines = FakeEngines(tmp_path, fail=failing)
    with pytest.raises(run_mod.RunStopped):
        run_mod.run_all(plan, tmp_path, engines, log=lambda _line: None)
    assert engines.log[-1] == "stop b2"

    again = FakeEngines(tmp_path)
    results = run_mod.run_all(plan, tmp_path, again, log=lambda _line: None)

    assert f"start b1 {FORGE}" not in again.log  # a finished block is not started again
    ran = again.log[again.log.index(f"start b2 {COMFY}") + 1 :]
    assert ran[:2] == ["warm-b2", failing]
    assert len(results["rows"]) == 52


# -- the checks -------------------------------------------------------------------------------------------------------


def _complete(tmp_path: Path) -> tuple[dict, dict]:
    plan = _make_plan(tmp_path)
    return plan, run_mod.run_all(plan, tmp_path, FakeEngines(tmp_path), log=lambda _line: None)


def _failed_checks(plan: dict, results: dict) -> list[str]:
    return [name for name, problems in checks.collect(plan, results)["checks"].items() if problems]


def _comfy_row(results: dict, number: int = 0) -> dict:
    return [r for r in results["rows"] if r["engine"] == COMFY and r["kind"] == "pass"][number]


def test_all_checks_hold_on_a_clean_run(tmp_path: Path) -> None:
    found = checks.collect(*_complete(tmp_path))

    assert found["passed"], found["checks"]
    assert found["5_time_and_memory"][FORGE]["median_seconds"] == 10
    assert found["5_time_and_memory"][COMFY]["peaks"] == {"vram_peak_mib": 100}


@pytest.mark.parametrize("damage", ["missing", "two_starts"])
def test_check_1_fails_alone(tmp_path: Path, damage: str) -> None:
    plan, results = _complete(tmp_path)
    whole = next(r for r in results["rows"] if r["kind"] == "whole")
    if damage == "missing":
        results["rows"].remove(whole)
    else:
        whole["comfy_starts"] = 2

    assert _failed_checks(plan, results) == ["1_all_complete"]


def test_check_2_allows_two_other_counts_but_not_three(tmp_path: Path) -> None:
    plan, results = _complete(tmp_path)
    for number in (0, 1):
        _comfy_row(results, number)["masks"] = {}
    assert _failed_checks(plan, results) == []

    _comfy_row(results, 2)["masks"] = {}
    assert _failed_checks(plan, results) == ["2_masks"]


def test_check_2_fails_on_a_mask_that_overlaps_too_little(tmp_path: Path) -> None:
    plan, results = _complete(tmp_path)
    _comfy_row(results)["masks"] = {"face": [_mask_file(tmp_path, "shifted", [11, 10, 31, 30])]}

    assert _failed_checks(plan, results) == ["2_masks"]


def _extra_hand(results: dict, tmp_path: Path, number: int, score: float) -> None:
    row = _comfy_row(results, number)
    row["masks"] = {**row["masks"], "hands": [_mask_file(tmp_path, "hand", [40, 40, 50, 50])]}
    row["facepass"]["passes"][1]["boxes"][0]["score"] = score


def test_check_2_leaves_out_a_hand_only_comfyui_barely_found(tmp_path: Path) -> None:
    plan, results = _complete(tmp_path)
    plan["settings"] = {**plan["settings"], "adetailer_hands_confidence": 0.25}
    for number in (0, 1, 2):
        _extra_hand(results, tmp_path, number, 0.26)
    found = checks.collect(plan, results)

    assert found["checks"]["2_masks"] == []
    assert list(found["hands_left_out"].values()) == [{0: 0.26}] * 3


def test_check_2_counts_a_clear_extra_hand(tmp_path: Path) -> None:
    plan, results = _complete(tmp_path)
    plan["settings"] = {**plan["settings"], "adetailer_hands_confidence": 0.25}
    for number in (0, 1, 2):
        _extra_hand(results, tmp_path, number, 0.31)  # 0.30 is the line

    assert _failed_checks(plan, results) == ["2_masks"]
    assert checks.weak_hands(plan, results) == {}


def test_check_2_keeps_a_weak_hand_both_engines_found(tmp_path: Path) -> None:
    plan, results = _complete(tmp_path)
    plan["settings"] = {**plan["settings"], "adetailer_hands_confidence": 0.25}
    _extra_hand(results, tmp_path, 0, 0.26)
    row = _comfy_row(results, 0)
    forge = next(r for r in results["rows"] if r["case"] == row["case"] and r["engine"] == FORGE)
    forge["masks"] = {**forge["masks"], "hands": row["masks"]["hands"]}

    assert _failed_checks(plan, results) == []
    assert checks.weak_hands(plan, results) == {}


@pytest.mark.parametrize(
    ("requested", "name"),
    [("Hero-2.1", "hero-2.1"), ("sub/Hero-2.1.safetensors", "hero-2.1"), ("hero", "hero")],
)
def test_a_dot_in_a_lora_name_is_kept(requested: str, name: str) -> None:
    assert checks._lora_name(requested) == name


def test_check_6_fails_alone_on_a_black_redraw(tmp_path: Path) -> None:
    plan, results = _complete(tmp_path)
    row = _comfy_row(results)
    row["output"] = str(tmp_path / "black.png")
    Image.new("RGB", (8, 8)).save(row["output"])

    found = checks.collect(plan, results)

    assert found["checks"].pop("6_not_black") == [f"{row['job_id']}: face mask 1 turned black"]
    assert not any(found["checks"].values()) and not found["passed"]


def test_check_3_fails_alone(tmp_path: Path) -> None:
    plan, results = _complete(tmp_path)
    _comfy_row(results)["preserved"] = False

    assert _failed_checks(plan, results) == ["3_outside_unchanged"]


@pytest.mark.parametrize("field", ["start_step", "redraw_size", "loras"])
def test_check_4_fails_alone(tmp_path: Path, field: str) -> None:
    plan, results = _complete(tmp_path)
    face = _comfy_row(results)["facepass"]["passes"][0]
    if field == "loras":
        face["loras"] = [{"requested": "other", "weight": 1.0}]
    else:
        face["masks"][0][field] = 1 if field == "start_step" else [512, 512]

    assert _failed_checks(plan, results) == ["4_recorded_values"]


def test_masks_are_captured_as_the_product_reads_them(tmp_path: Path) -> None:
    mask = Image.new("L", (32, 32), 0)
    ImageDraw.Draw(mask).rectangle([4, 4, 12, 12], fill=255)
    source = Image.new("RGB", (32, 32), "white")
    response = {
        "schema": localized.SCHEMA,
        "companion_version": "x",
        "source": {"width": 32, "height": 32, "sha256": localized.pixel_sha256(source)},
        "passes": [
            {"label": "face", "model": "m", "masks": [localized.encode_png(mask)], "mask_count": 1}
        ],
        "sampled": True,
        "image": localized.encode_png(source),
    }

    with run_mod.capture_masks(tmp_path / "m") as masks:
        localized.verify_and_composite(
            original=source, response=response, passes=[("face", {"ad_model": "m"})]
        )

    assert [Path(p).name for p in masks["face"]] == ["face-1.png"]
    assert localized._decode_image.__name__ == "_decode_image"  # put back


def test_both_engines_get_the_same_job_but_for_the_backend(tmp_path: Path) -> None:
    plan = _make_plan(tmp_path)
    case = plan["cases"][0]

    forge, comfy = (run_mod.job_config(plan, case, e) for e in (FORGE, COMFY))

    assert forge.pop("backend_options") == {"image": {"backend_id": FORGE}}
    assert comfy.pop("backend_options") == {"image": {"backend_id": COMFY}}
    assert forge == comfy
    assert forge["adetailer"]["seed"] == case["seed"]


@pytest.mark.parametrize("kind", ["pass", "whole"])
def test_the_jobs_compile(tmp_path: Path, kind: str) -> None:
    plan = _make_plan(tmp_path)
    job = {"case": plan["cases"][0], "engine": COMFY, "kind": kind}

    njr = run_mod.build_njr(plan, job, tmp_path / "out", "job-1")

    assert njr.job_id == "job-1"
    stages = [stage.stage_type for stage in njr.stage_chain]
    assert stages == (["adetailer"] if kind == "pass" else ["txt2img", "adetailer"])


# -- the sitting and the rule -----------------------------------------------------------------------------------------


def test_the_sitting_is_blind_and_balanced(tmp_path: Path) -> None:
    plan, results = _complete(tmp_path)

    made = sitting.build_sitting(plan, results, tmp_path / "sitting", tmp_path / "key.json")

    assert made["items"] == 24
    spec = json.loads((tmp_path / "sitting" / "rating_set.json").read_text(encoding="utf-8"))
    assert spec.pop("set_type") == "repair"  # register reads and removes it
    assert spec["criteria"][0]["criterion_id"] == "fixed"
    for item in spec["items"]:
        assert (tmp_path / "sitting" / item["reference"]).is_file()
    validate_spec(spec)
    shown = json.dumps({"items": spec["items"], "criteria": spec["criteria"]}).lower()
    assert "forge" not in shown and "comfy" not in shown
    key = json.loads((tmp_path / "key.json").read_text(encoding="utf-8"))["key"]
    assert sum(entry["engines"]["A"] == COMFY for entry in key.values()) == 12


def test_a_second_sitting_has_its_own_task_and_answers(tmp_path: Path) -> None:
    plan, results = _complete(tmp_path)
    folder, key = tmp_path / "sitting", tmp_path / "key.json"
    sitting.build_sitting(plan, results, folder, key, "comfy-facepass-again")
    spec = json.loads((folder / "rating_set.json").read_text(encoding="utf-8"))
    assert spec["task_id"] == "comfy-facepass-again"
    values = {"better": "same", "broken": "none"}
    (folder / "answers").mkdir()
    (folder / spec["result"]["path"]).write_text(
        json.dumps({"answers": [{"item_id": "s01", "values": values}]}), encoding="utf-8"
    )
    assert [a["better"] for a in sitting.read_answers(folder, key)] == ["same"]


def _answers(forge: int, same: int = 0, comfy_broken: int = 0, forge_broken: int = 0) -> list:
    engines = {"A": FORGE, "B": COMFY}
    picks = ["A"] * forge + ["same"] * same + ["B"] * (24 - forge - same)
    broken = ["B"] * comfy_broken + ["A"] * forge_broken
    broken += ["none"] * (24 - len(broken))
    return [
        {"engines": engines, "better": b, "broken": k} for b, k in zip(picks, broken, strict=True)
    ]


@pytest.mark.parametrize(
    ("answers", "passes"),
    [
        (_answers(14), True),
        (_answers(15), False),
        (_answers(13, same=2), True),  # 13 + 1
        (_answers(14, same=1), False),  # 14.5: "same" is half a point
        (_answers(10, comfy_broken=1), True),
        (_answers(10, comfy_broken=2), False),
        (_answers(10, comfy_broken=2, forge_broken=1), True),
    ],
)
def test_the_pass_rule_at_its_edges(tmp_path: Path, answers: list, passes: bool) -> None:
    plan = {"cases": [None] * 24, "rules": plan_mod.RULES}

    assert sitting.score(plan, answers, True)["passes"] is passes
    assert sitting.score(plan, answers, False)["passes"] is False
    assert sitting.score(plan, answers[:23], True)["passes"] is None


# -- the commands -----------------------------------------------------------------------------------------------------


def test_every_command_has_a_dry_run_that_writes_nothing(tmp_path: Path, capsys) -> None:
    plan, results = _complete(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    (root / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (root / "results.json").write_text(json.dumps(results), encoding="utf-8")
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps(SETTINGS), encoding="utf-8")
    empty = tmp_path / "new"
    key = str(tmp_path / "k.json")
    before = sorted(hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir())

    plan_args = ["--folder", str(tmp_path), "--settings", str(settings)]
    assert cli.main(["plan", "--root", str(empty), "--dry", *plan_args]) == 0
    for command in ("run", "collect", "sitting", "score"):
        assert cli.main([command, "--root", str(root), "--key-file", key, "--dry"]) == 0

    assert not empty.exists() and not Path(key).exists()
    assert sorted(hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir()) == before


def test_a_root_inside_the_repository_is_refused() -> None:
    assert cli.main(["collect", "--root", str(cli.REPOSITORY / "x")]) == cli.EXIT_REFUSED


def test_run_needs_the_approved_digest(tmp_path: Path) -> None:
    plan = _make_plan(tmp_path)
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    assert cli.main(["run", "--root", str(tmp_path), "--run"]) == cli.EXIT_REFUSED


class _FakeStages:
    """A fake engine registered for both stages; writes the picture and a manifest, and no more."""

    def __init__(self, backend_id):
        from src.image_backends import ImageBackendCapabilities

        self.backend_id = backend_id
        self.capabilities = ImageBackendCapabilities(
            backend_id=backend_id, stage_types=("txt2img", "adetailer")
        )

    def execute(self, pipeline, request):
        from src.image_backends import ImageExecutionResult
        from src.pipeline.artifact_contract import artifact_manifest_payload
        from src.utils.atomic_io import atomic_write_json

        stage = str(request.stage_name)
        out = Path(request.output_dir)
        (out / "manifests").mkdir(parents=True, exist_ok=True)
        target = out / f"{request.job_id}-{stage}.png"
        Image.new("RGB", (64, 48), (90, 90, 90)).save(target)
        manifest = out / "manifests" / f"{target.stem}.json"
        metadata = {"name": target.stem, "path": str(target), "output_path": str(target),
                    "all_paths": [str(target)], "manifest_path": str(manifest)}  # fmt: skip
        if stage == "adetailer":
            metadata["adetailer_localized"] = {"preservation": {"verified": True}}
            metadata["comfy_facepass"] = {"seen": self.backend_id}
        metadata["artifact"] = artifact_manifest_payload(
            stage=stage, image_or_output_path=target, manifest_path=manifest,
            output_paths=[str(target)], job_id=request.job_id,
        )  # fmt: skip
        atomic_write_json(manifest, metadata)
        return ImageExecutionResult.from_stage_result(
            backend_id=self.backend_id, stage_name=stage, result=metadata,
            backend_metadata={"backend_id": self.backend_id},
        )  # fmt: skip


@pytest.mark.parametrize("engine", [plan_mod.FORGE, plan_mod.COMFY])
@pytest.mark.parametrize("kind", ["pass", "whole"])
def test_a_job_goes_through_the_queue_and_its_pass_record_is_read_back(
    tmp_path, monkeypatch, kind, engine
):
    from unittest.mock import Mock

    from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
    from src.image_backends import ImageBackendRegistry, comfy_face_pass, model_policy
    from tools.acceptance.img_comfy_381_compare import build_stack

    sdxl = Mock(
        return_value=CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
    )
    monkeypatch.setattr(model_policy, "RegistryFamilyLookup", lambda *a, **k: sdxl)
    # The converted detector files are on the owner's PC only.
    monkeypatch.setattr(comfy_face_pass, "require_detector_files", lambda _settings: None)
    registry = ImageBackendRegistry()
    registry.register(_FakeStages(engine))

    class NoWebUI:
        client = None

        def _begin_run_metrics(self):
            return None

        def get_run_efficiency_metrics(self, _count):
            return {}

    def prepare(runner):
        runner._pipeline = NoWebUI()

    picture = tmp_path / "in.png"
    Image.new("RGB", (64, 48), (10, 20, 30)).save(picture)
    case = {"id": "c1", "path": str(picture), "prompt": "a person", "negative_prompt": "",
            "model": "base.safetensors", "vae": "Automatic", "seed": 5, "lora_rule": False,
            "sampling": {"sampler_name": "DPM++ 2M", "scheduler": "Karras", "steps": 20,
                         "cfg_scale": 6.0, "width": 1024, "height": 1024}}  # fmt: skip
    plan = {"settings": {"adetailer_model": "face_yolov8n.pt"}}
    engines = run_mod.AppEngines(plan, tmp_path, {"endpoint": "http://127.0.0.1:7860"})
    stack = build_stack(tmp_path / "state", tmp_path / "output", Mock(), registry, prepare)
    try:
        row = engines._run(
            stack, {"kind": kind, "engine": engine, "case": case}, tmp_path / "output", "j1"
        )
    finally:
        stack.service.stop()
        stack.repository.close()
    assert row["status"] == "completed", row["error"]
    assert row["preserved"] is True
    assert row["facepass"] == {"seen": engine}
    assert Path(row["output"]).name.endswith("-adetailer.png")
    assert Path(row["output"]).is_relative_to(tmp_path / "output")


@pytest.mark.parametrize("port", [7871, 8000])
def test_a_running_engine_is_seen_on_its_configured_port(
    tmp_path: Path, monkeypatch, port: int
) -> None:
    import psutil

    from src.video import comfy_process_manager

    monkeypatch.setattr(
        comfy_process_manager,
        "build_default_comfy_process_config",
        lambda: SimpleNamespace(base_url="http://127.0.0.1:8000"),
    )
    listening = [SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=port))]
    monkeypatch.setattr(psutil, "net_connections", lambda kind: listening)
    engines = run_mod.AppEngines({}, tmp_path, {"endpoint": "http://127.0.0.1:7871"})
    with pytest.raises(plan_mod.PlanRefused, match=str(port)):
        engines.require_stopped()
    listening.clear()
    engines.require_stopped()
