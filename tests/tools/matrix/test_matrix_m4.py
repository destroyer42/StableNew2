"""MATRIX-M4: every video cell gets a compiled intent or a plain reason.  Hermetic: tmp dirs, no ComfyUI, no weights."""

from __future__ import annotations

import pytest

from tools.matrix import product
from tools.matrix.cli import video_lines
from tools.matrix.intent import build_intents
from tools.matrix.inventory import InstalledAsset, Inventory
from tools.matrix.plan import build_plan
from tools.matrix.probe import NEEDS_OWNER, REFUSED, RUNNABLE, run_probe
from tools.matrix.runner import inbox_gap, run_plan, select_cells
from tools.matrix.spec_loader import load_spec

SHA = "c" * 40
LORA_FAMILIES = ("wan22_a14b", "wan22_5b", "wan_animate2", "wan21")


@pytest.fixture(scope="module", autouse=True)
def _installed_and_offline():
    """Passes look installed and RIFE is absent: the host's ComfyUI is never read."""

    builder = "src.video.video_workflow_njr_builder."
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(builder + "configured_upscale_issues", lambda: ())
        patch.setattr(builder + "configured_pass_issues", lambda finishing_pass: ())
        patch.delenv("STABLENEW_RIFE_EXE", raising=False)
        patch.setenv("PATH", "")
        yield


@pytest.fixture(scope="module")
def spec():
    return load_spec()


@pytest.fixture(scope="module")
def inventory(spec):
    files: set[str] = set()
    for family in spec.families["families"]:
        if family["kind"] == "video":
            for workflow in product.video_workflows(family["source"]["workflow_ids"]):
                files.update(f.lower() for f in workflow.model_files)
    loras = tuple(InstalledAsset("lora", f"{k}_l.safetensors", k) for k in LORA_FAMILIES)
    return Inventory(loras, frozenset(files))


@pytest.fixture(scope="module")
def built(spec, inventory, tmp_path_factory):
    results = run_probe(spec, inventory, {})
    intents = build_intents(spec, results, inventory, source_dir=tmp_path_factory.mktemp("src"))
    return results, {i["intent"]["cell"]: i for i in intents}


def test_every_video_cell_is_compiled_or_says_why(spec, built):
    results, intents = built
    video = [r for r in results if spec.family(r.family)["kind"] == "video"]
    assert {r.feature for r in video} >= {"lora", "smooth", "seedvr2"}
    for r in video:
        if r.outcome != RUNNABLE:
            assert r.reason, r.cell
            continue
        item = intents[r.cell]
        assert {"job", "refusal", "needs_intent"} & set(item), r.cell
        if r.feature in ("i2v", "lora", "smooth", "seedvr2"):
            assert "needs_intent" not in item, r.cell
    lines = video_lines(spec, results, list(intents.values()))
    assert len(lines) == len(video) and all(line.split(": ", 1)[1] for line in lines)


def test_the_built_job_carries_what_the_cell_asks_for(built):
    _, intents = built
    a14b = {f: intents[f"wan22_a14b.{f}"] for f in ("i2v", "lora", "smooth", "seedvr2")}
    assert a14b["lora"]["job"]["helper_loras"][0]["helper"] == product.helper_lora_id()
    assert a14b["smooth"]["job"]["interpolation"]["enabled"] is True
    assert "upscale" in a14b["seedvr2"]["job"]["finishing"]
    assert not {"helper_loras", "interpolation", "finishing"} & set(a14b["i2v"]["job"])


def test_families_that_cannot_say_why_in_the_products_words(built):
    results, intents = built
    by_cell = {r.cell: r for r in results}
    assert "does not take helper LoRAs" in intents["wan22_5b.lora"]["refusal"]
    assert by_cell["wan_animate2.seedvr2"].outcome == REFUSED  # it saves no frames
    assert by_cell["ltx25.smooth"].outcome == NEEDS_OWNER
    assert "needs_intent" in intents["wan22_a14b.flf"]


def test_digest_does_not_depend_on_the_folders_used(spec, inventory, built, tmp_path):
    results, intents = built
    again = build_intents(spec, results, inventory, source_dir=tmp_path / "elsewhere")
    assert build_plan(spec, results, SHA, again) == build_plan(
        spec, results, SHA, list(intents.values())
    )


def test_the_runner_lists_video_cells_and_queues_none(spec, built, tmp_path):
    results, intents = built
    plan = build_plan(spec, results, SHA, list(intents.values()))
    probes = {p["id"]: p for p in spec.probes["probes"]}
    rows = select_cells(plan, probes, "full", ["wan22_a14b"])
    assert [r["cell"] for r in rows] == ["wan22_a14b.lora"]
    assert inbox_gap("lora", rows[0]["compiled"], None, None) == (
        "this runner does not queue video cells yet"
    )

    report = run_plan(
        run_dir=tmp_path / "run",
        plan=plan,
        probe_results=[r.to_dict() for r in results],
        rows=rows,
        recipes={},
        inbox_root=tmp_path / "inbox",
        source_dir=tmp_path / "src",
    )
    assert not report.batches and [c["cell"] for c in report.app_closed] == ["wan22_a14b.lora"]
