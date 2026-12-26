"""MATRIX-M0: spec schema, probe outcomes, plan digest, writer, and the tool/src import boundary.  Hermetic."""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path

import pytest

from tools.matrix import product
from tools.matrix.cli import main as cli_main
from tools.matrix.inventory import InstalledAsset, Inventory
from tools.matrix.plan import build_plan, plan_digest
from tools.matrix.probe import (
    MISSING,
    NEEDS_OWNER,
    REFUSED,
    RUNNABLE,
    check_registry_agreement,
    run_probe,
)
from tools.matrix.spec_loader import (
    SPEC_DIR,
    Spec,
    SpecError,
    check_cross_references,
    load_spec,
    validate_against_schema,
)
from tools.matrix.writer import write_catalogue

pytestmark = pytest.mark.tool_nightly

REPO = Path(__file__).resolve().parents[3]
SHA = "a" * 40


@pytest.fixture(scope="module")
def spec() -> Spec:
    return load_spec()


def cells(results):
    return {r.cell: r for r in results}


def full_inventory(spec: Spec, *, loras: tuple[InstalledAsset, ...] = ()) -> Inventory:
    """Every file the profiles and workflows name, so only the feature rules decide."""

    files: set[str] = set()
    for family in spec.families["families"]:
        if family["kind"] == "image":
            files.update(f.lower() for f in product.image_product(family["source"]).required_files)
        else:
            for wf in product.video_workflows(family["source"]["workflow_ids"]):
                files.update(f.lower() for f in wf.model_files)
    files.update(f.lower() for f in product.helper_lora_files())
    assets = (
        InstalledAsset("checkpoint", "x.safetensors", "sdxl"),
        InstalledAsset("adetailer", "face.pt"),
        InstalledAsset("upscaler", "up.pth"),
        *loras,
    )
    return Inventory(assets=assets, files=frozenset(files))


# -- schema -------------------------------------------------------------------------------------------------------


def test_spec_files_validate_and_cross_reference(spec: Spec):
    check_cross_references(spec)
    ids = {f["id"] for f in spec.families["families"]}
    assert {
        "sdxl",
        "flux1",
        "z_image",
        "ideogram4",
        "flux2_klein",
        "wan22_a14b",
        "wan22_5b",
        "ltx25",
    } <= ids
    assert "Pony" in spec.family("sdxl")["includes"]


def test_schema_rejects_bad_documents(spec: Spec):
    bad = copy.deepcopy(spec.probes)
    bad["probes"][0]["refused_when"] = ["because"]
    with pytest.raises(SpecError):
        validate_against_schema(bad, SPEC_DIR / "probes.schema.json")
    bad = copy.deepcopy(spec.families)
    del bad["families"][0]["source"]
    with pytest.raises(SpecError):
        validate_against_schema(bad, SPEC_DIR / "families.schema.json")
    bad = copy.deepcopy(spec.probes)
    bad["probes"][0]["needs_owner_when"] = ["no_such_decision"]
    with pytest.raises(SpecError):
        check_cross_references(Spec(bad, spec.families))


def test_every_registered_video_workflow_is_covered(spec: Spec):
    check_registry_agreement(spec, product)
    broken = copy.deepcopy(spec.families)
    broken["excluded_workflows"] = {}
    with pytest.raises(SpecError, match="covered by no family"):
        check_registry_agreement(Spec(spec.probes, broken), product)


# -- probe outcomes -----------------------------------------------------------------------------------------------


def test_refused_carries_the_products_reason(spec: Spec):
    out = cells(run_probe(spec, full_inventory(spec), {}))
    cell = out["flux1.img2img"]
    assert cell.outcome == REFUSED and "img2img" in cell.reason
    assert (
        out["flux2_klein.lora"].outcome == MISSING
    )  # taken since KLEIN-V8-PROOF; no Klein LoRA is installed here
    assert out["wan22_a14b.audio"].outcome == REFUSED


def test_missing_when_nothing_is_installed(spec: Spec):
    out = cells(run_probe(spec, Inventory(), {}))
    assert out["qwen_image.txt2img"].outcome == MISSING
    assert "qwen_image_fp8_e4m3fn.safetensors" in out["qwen_image.txt2img"].reason
    assert out["sdxl.txt2img"].outcome == MISSING
    assert out["wan22_5b.i2v"].outcome == MISSING
    # a refusal still wins over a missing file
    assert out["flux1.hires"].outcome == REFUSED


def test_lora_probe_only_when_installed_else_missing_ask_rob(spec: Spec):
    out = cells(run_probe(spec, full_inventory(spec), {}))
    assert out["qwen_image.lora"].outcome == MISSING
    assert "ask Rob" in out["qwen_image.lora"].reason
    lora = InstalledAsset("lora", "q.safetensors", "qwen_image")
    out = cells(run_probe(spec, full_inventory(spec, loras=(lora,)), {}))
    assert out["qwen_image.lora"].outcome == RUNNABLE
    assert out["sdxl.lora"].outcome == MISSING  # a Qwen LoRA does not count for SDXL


def test_runnable_when_everything_is_there(spec: Spec):
    out = cells(run_probe(spec, full_inventory(spec), {}))
    assert out["qwen_image.negative_prompt"].outcome == RUNNABLE
    assert out["sdxl.hires"].outcome == RUNNABLE
    assert out["wan22_5b.driver"].outcome == RUNNABLE
    assert out["wan22_5b.driver"].workflow_id.startswith("wan22_fun_control_5b")


def test_all_ltx25_cells_stay_needs_owner(spec: Spec):
    for inventory in (Inventory(), full_inventory(spec)):
        out = run_probe(spec, inventory, {})
        ltx = [r for r in out if r.family == "ltx25"]
        assert len(ltx) == 8
        assert {r.outcome for r in ltx} == {NEEDS_OWNER}


def test_ledger_hold_is_needs_owner_and_no_go_is_refused(spec: Spec):
    statuses = {"IMG-Q1.qwen-image": "HOLD"}
    out = cells(run_probe(spec, full_inventory(spec), statuses))
    assert out["qwen_image.txt2img"].outcome == NEEDS_OWNER
    out = cells(run_probe(spec, full_inventory(spec), {"IMG-Q1.qwen-image": "NO-GO"}))
    assert out["qwen_image.txt2img"].outcome == REFUSED


def test_validated_only_for_usable_ledger_rows(spec: Spec):
    inv = full_inventory(spec)
    usable = cells(run_probe(spec, inv, {"IMG-Q1.qwen-image": "USABLE"}))["qwen_image.txt2img"]
    assert usable.validated and usable.outcome == RUNNABLE
    for word in ("PARTIALLY QUALIFIED", "FEASIBLE", "NOT TESTED", "absent"):
        row = cells(run_probe(spec, inv, {"IMG-Q1.qwen-image": word}))["qwen_image.txt2img"]
        assert not row.validated
    # a cell with several rows needs all of them
    half = cells(run_probe(spec, inv, {"IMG-Q0.sdxl-forge-baseline": "USABLE"}))["sdxl.txt2img"]
    assert not half.validated


# -- plan digest --------------------------------------------------------------------------------------------------


def test_digest_is_stable_and_changes_with_each_input(spec: Spec):
    inv = full_inventory(spec)
    base = plan_digest(spec, run_probe(spec, inv, {}), SHA)
    assert base == plan_digest(spec, run_probe(spec, inv, {}), SHA)
    assert base != plan_digest(spec, run_probe(spec, inv, {}), "b" * 40)
    assert base != plan_digest(spec, run_probe(spec, Inventory(), {}), SHA)
    changed = copy.deepcopy(spec.probes)
    changed["version"] += 1
    other = Spec(changed, spec.families)
    assert base != plan_digest(other, run_probe(other, inv, {}), SHA)
    reworded = copy.deepcopy(spec.probes)
    reworded["probes"][0]["checks"] = ["something_else"]
    other = Spec(reworded, spec.families)
    assert base != plan_digest(other, run_probe(other, inv, {}), SHA)


def test_plan_lists_only_runnable_cells_in_spec_order(spec: Spec):
    results = run_probe(spec, full_inventory(spec), {})
    plan = build_plan(spec, results, SHA)
    assert [c["cell"] for c in plan["cells"]] == [r.cell for r in results if r.outcome == RUNNABLE]
    assert [c["order"] for c in plan["cells"]] == list(range(1, len(plan["cells"]) + 1))
    assert plan["digest"] == plan_digest(spec, results, SHA)


# -- writer -------------------------------------------------------------------------------------------------------


def test_writer_shape_and_no_runs(spec: Spec, tmp_path: Path):
    results = run_probe(spec, full_inventory(spec), {"IMG-Q1.qwen-image": "USABLE"})
    plan = build_plan(spec, results, SHA)
    features_path, timings_path = write_catalogue(results, plan, tmp_path / "data")
    features = json.loads(features_path.read_text(encoding="utf-8"))
    timings = json.loads(timings_path.read_text(encoding="utf-8"))
    assert features["plan_digest"] == plan["digest"] == timings["plan_digest"]
    assert len(features["cells"]) == len(results)
    assert {c["check_state"] for c in features["cells"]} == {None}
    assert timings["runs"] == {}
    row = {c["cell"]: c for c in features["cells"]}["qwen_image.txt2img"]
    assert row["validated"] is True and row["probe"] == RUNNABLE
    assert not any(c["validated"] for c in features["cells"] if c["cell"] != "qwen_image.txt2img")


def test_writer_keeps_run_records_and_never_invents_validated(spec: Spec, tmp_path: Path):
    results = run_probe(spec, full_inventory(spec), {})
    plan = build_plan(spec, results, SHA)
    out = tmp_path / "data"
    out.mkdir()
    (out / "matrix_features.json").write_text(
        json.dumps(
            {
                "schema": "matrix.features",
                "cells": [
                    {"cell": "sdxl.hires", "check_state": "ran_pass"},
                    {"cell": "sdxl.upscale", "check_state": "validated"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (out / "matrix_timings.json").write_text(
        json.dumps({"schema": "matrix.timings", "runs": {"sdxl.hires": [1.5]}}), encoding="utf-8"
    )
    write_catalogue(results, plan, out)
    rows = {c["cell"]: c for c in json.loads((out / "matrix_features.json").read_text())["cells"]}
    assert rows["sdxl.hires"]["check_state"] == "ran_pass"
    assert rows["sdxl.hires"]["validated"] is False  # a passing check is not validation
    assert rows["sdxl.upscale"]["check_state"] is None
    assert json.loads((out / "matrix_timings.json").read_text())["runs"] == {"sdxl.hires": [1.5]}


def test_cli_dry_run_writes_nothing(tmp_path: Path, capsys):
    out = tmp_path / "data"
    code = cli_main(["write", "--dry-run", "--main-sha", SHA, "--out", str(out)])
    assert code == 0 and not out.exists()
    printed = capsys.readouterr().out
    assert "outcome" in printed and "dry run" in printed


def test_cli_probe_and_plan(capsys):
    assert cli_main(["probe", "--main-sha", SHA]) == 0
    assert "ltx25.i2v" in capsys.readouterr().out
    assert cli_main(["plan", "--main-sha", SHA]) == 0
    assert "digest" in capsys.readouterr().out


# -- boundaries ---------------------------------------------------------------------------------------------------


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def test_nothing_in_src_imports_tools_matrix():
    offenders = [
        str(p.relative_to(REPO))
        for p in (REPO / "src").rglob("*.py")
        if any(m == "tools.matrix" or m.startswith("tools.matrix.") for m in _imports(p))
    ]
    assert offenders == []


def test_only_the_adapters_import_src():
    allowed = {"product.py", "inventory.py", "rating_adapter.py", "results_adapter.py"}
    for path in (REPO / "tools" / "matrix").glob("*.py"):
        uses_src = any(m == "src" or m.startswith("src.") for m in _imports(path))
        assert not uses_src or path.name in allowed, path.name
    text = (REPO / "tools" / "matrix" / "inventory.py").read_text(encoding="utf-8")
    assert (
        "refresh(" not in text
    )  # the asset registry is read from its cache, never scanned or hashed


def test_tools_matrix_never_queues_or_runs_jobs():
    banned = ("job_service", "JobService", "batch_inbox", "subprocess.Popen", "requests", "urllib")
    for path in (REPO / "tools" / "matrix").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        if path.name == "product.py":
            # MATRIX-M4C: the adapter may use the inbox's pure modules (form mapping, intent type and, since MATRIX-M6, the
            # planning of mask, outpaint and ControlNet blocks), nothing else.
            used = {m for m in _imports(path) if "batch_inbox" in m}
            assert used <= {
                "src.app.batch_inbox.image_edits",
                "src.app.batch_inbox.planning",
                "src.app.batch_inbox.schema",
            }
            for module in used:
                text = text.replace(f"from {module} import", "")
        if path.name == "rating_adapter.py":
            # MATRIX-M7: sittings use the product's rating format and registration, which queue nothing.
            used = {m for m in _imports(path) if m.startswith("src")}
            assert used == {
                "src.app.batch_inbox.rating_sitting",
                "src.app.review_gateway_ratings",
                "src.video.rating_set_rules",
                "src.video.video_eval_rating_task",
            }
            text = text.replace("from src.app.batch_inbox.rating_sitting import", "")
        assert not [w for w in banned if w in text], path.name


def test_the_inbox_edit_planner_imports_nothing_that_queues_or_runs_a_job():
    """``image_edits`` plans only.  Every ``src`` module it names is listed here, so a new import has to be judged.  The
    two edit services do hand back a preview with a ``submit`` method that needs a job service; this module names no job
    service, queue or runner, calls no submit, and takes the preview's ``job`` only."""

    inbox = REPO / "src" / "app" / "batch_inbox" / "image_edits.py"
    assert {m for m in _imports(inbox) if m.startswith("src")} == {
        "src.app.batch_inbox.reasons",
        "src.app.batch_inbox.schema",
        "src.assets",
        "src.assets.controlnet_identity",
        "src.assets.controlnet_structure",
        "src.conditioning.controlnet",
        "src.conditioning.openpose",
        "src.controller.masked_edit_service",
        "src.controller.outpaint_edit_service",
        "src.image_backends.image_backend_types",
        "src.pipeline.compile_evidence",
        "src.pipeline.controlnet_compile",
        "src.pipeline.image_edit_inputs",
        "src.pipeline.job_models_v2",
        "src.pipeline.openpose_compile",
        "src.pipeline.outpaint_canvas",
        "src.pipeline.policy_warnings",
    }
    tree = ast.parse(inbox.read_text(encoding="utf-8"))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    runs = ("submit", "enqueue", "queue", "jobservice", "job_service", "runner", "run_njr", "popen")
    assert not [name for name in names if any(word in name.lower() for word in runs)]
