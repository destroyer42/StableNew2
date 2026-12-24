"""MATRIX-M4: every video cell gets a compiled intent or a plain reason.  Hermetic: tmp dirs, no ComfyUI, no weights."""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest

from tools.matrix import product
from tools.matrix.checks import metadata
from tools.matrix.cli import video_lines
from tools.matrix.intent import build_intents
from tools.matrix.inventory import Inventory
from tools.matrix.plan import build_plan
from tools.matrix.probe import NEEDS_OWNER, REFUSED, RUNNABLE, run_probe
from tools.matrix.readback import result_record
from tools.matrix.runner import RunError, parse_clips, run_plan, select_cells
from tools.matrix.spec_loader import load_spec

pytestmark = pytest.mark.tool_nightly

SHA = "c" * 40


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
    files.update(f.lower() for f in product.helper_lora_files())
    return Inventory(files=frozenset(files))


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
        if r.cell == "wan_animate2.seedvr2":
            assert "driving video" in item["needs_intent"]  # its frames version is a driven one
        elif r.feature in ("i2v", "lora", "smooth", "seedvr2"):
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
    assert by_cell["wan22_5b.lora"].outcome == REFUSED
    assert "helper LoRA" in by_cell["wan22_5b.lora"].reason
    # ANIMATE2-FRAMES-OUT: a version saves frames, so the pair is possible; the matrix still has no driving video.
    assert by_cell["wan_animate2.seedvr2"].outcome != REFUSED
    assert by_cell["wan_animate2.seedvr2"].workflow_id == "wan_animate2_drive_i2v_v1"
    assert by_cell["ltx25.smooth"].outcome == NEEDS_OWNER
    assert "needs_intent" in intents["wan22_a14b.flf"]


def test_digest_does_not_depend_on_the_folders_used(spec, inventory, built, tmp_path):
    results, intents = built
    again = build_intents(spec, results, inventory, source_dir=tmp_path / "elsewhere")
    assert build_plan(spec, results, SHA, again) == build_plan(
        spec, results, SHA, list(intents.values())
    )


def _run(spec, built, tmp_path, tier, family, **options):
    results, intents = built
    plan = build_plan(spec, results, SHA, list(intents.values()))
    probes = {p["id"]: p for p in spec.probes["probes"]}
    return run_plan(
        run_dir=tmp_path / "run",
        plan=plan,
        probe_results=[r.to_dict() for r in results],
        rows=select_cells(plan, probes, tier, [family]),
        recipes={},
        inbox_root=tmp_path / "inbox",
        source_dir=tmp_path / "src",
        **options,
    )


def _incoming(tmp_path):
    return sorted((tmp_path / "inbox" / "incoming").glob("*.batch.json"))


def test_video_cells_become_one_batch_and_are_admitted_once(spec, built, tmp_path):
    report = _run(spec, built, tmp_path, "settings", "wan22_a14b")
    plain, held = sorted(report.batches, key=lambda b: bool(b["warnings"]))
    # no RIFE in this test, so smooth falls back to a method that raises a warning too
    assert held["cells"] == ["wan22_a14b.smooth", "wan22_a14b.seedvr2"]
    assert held["batch_id"].endswith("-ok")
    assert "video_upscale_experimental" in held["warnings"]
    assert sorted(plain["cells"]) == [f"wan22_a14b.{f}" for f in ("i2v", "lora")]
    assert len({*plain["job_ids"], *held["job_ids"]}) == 4
    assert [c["cell"] for c in report.app_closed] == ["wan22_a14b.continue"]  # no --clip given
    assert not report.rejected
    fields = {}
    for path, batch in ((Path(b["file"]), b) for b in report.batches):
        written = json.loads(path.read_text(encoding="utf-8"))
        assert written["review"] == {"kind": "outputs"} and "capability" not in written
        for cell, intent in zip(batch["cells"], written["intents"], strict=True):
            assert intent["kind"] == "video_workflow" and len(intent["sources"]) == 1
            assert Path(intent["sources"][0]).is_file()
            fields[cell] = intent["fields"]
    assert fields["wan22_a14b.lora"]["loras"] == [{"helper": product.helper_lora_id()}]
    assert fields["wan22_a14b.smooth"]["smooth"] is True
    assert fields["wan22_a14b.seedvr2"]["seedvr2"] == {"enabled": True}

    before = {p: p.read_bytes() for p in _incoming(tmp_path)}
    again = _run(spec, built, tmp_path, "settings", "wan22_a14b")
    assert not again.batches and len(again.skipped) == 4
    assert len(before) == 2 and {p: p.read_bytes() for p in _incoming(tmp_path)} == before


def test_the_continue_cell_is_written_as_the_clip_to_continue(spec, built, tmp_path):
    _, intents = built
    cell = intents["wan22_a14b.continue"]
    assert cell["job"]["continue_from"] == "<finished clip>"
    assert "source" not in cell["intent"]
    clip = tmp_path / "clips" / "done.mp4"
    clip.parent.mkdir()
    clip.write_bytes(b"a finished clip")
    clips = parse_clips([f"wan22_a14b={clip}"])

    report = _run(spec, built, tmp_path, "settings", "wan22_a14b", clips=clips)

    assert not report.app_closed and not report.rejected
    written = [json.loads(p.read_text(encoding="utf-8")) for p in _incoming(tmp_path)]
    (entry,) = [i for w in written for i in w["intents"] if "continue_from" in i["fields"]]
    assert entry["fields"]["continue_from"] == str(clip.absolute())
    assert entry["fields"]["smooth"] is False and "sources" not in entry


def test_only_families_that_can_continue_have_the_cell(built):
    results, _ = built
    cells = {r.cell: r for r in results if r.feature == "continue"}
    assert {"wan22_a14b.continue", "wan22_5b.continue", "wan21.continue"} <= set(cells)
    assert all(r.cell.split(".")[0] != "sdxl" for r in cells.values())
    assert cells["ltx25.continue"].outcome == NEEDS_OWNER


def test_a_clip_is_named_as_family_and_path():
    with pytest.raises(RunError, match="family=path"):
        parse_clips(["done.mp4"])


def test_experimental_cells_wait_in_a_batch_of_their_own(spec, built, tmp_path):
    report = _run(spec, built, tmp_path, "smoke", "wan21")
    (batch,) = report.batches
    assert batch["batch_id"].endswith("-wan21-smoke-ok")
    assert "video_experimental_workflow" in batch["warnings"]
    written = json.loads(_incoming(tmp_path)[0].read_text(encoding="utf-8"))
    assert "accepted_warnings" not in written  # the matrix never accepts one for the owner


def test_a_dry_run_writes_no_video_batch(spec, built, tmp_path):
    report = _run(spec, built, tmp_path, "settings", "wan22_a14b", dry_run=True)
    assert report.batches and not report.rejected and not list(tmp_path.iterdir())


def test_cells_without_an_intent_stay_app_closed(spec, built, tmp_path):
    report = _run(spec, built, tmp_path, "full", "wan22_a14b")
    why = {c["cell"]: c["why"] for c in report.app_closed}
    assert "end picture" in why["wan22_a14b.flf"]


def test_the_checks_read_a_clips_own_metadata(monkeypatch):
    helper = product.helper_lora_id()
    payload = {
        "prompt": "p",
        "workflow_id": "w",
        "helper_loras": [{"helper": helper, "high": 0.9, "low": 0.9, "files": {}}],
    }
    monkeypatch.setattr(metadata, "load_payload", lambda path, ctx: (payload, ""))
    monkeypatch.setattr("tools.matrix.checks.media.file_problem", lambda path: "")
    monkeypatch.setattr(
        "tools.matrix.readback.artifacts_of",
        lambda result: [{"path": "c.mp4", "type": "", "stage": ""}],
    )
    cell = {
        "cell": "wan22_a14b.lora",
        "tier": "settings",
        "checks": ["metadata_matches_intent", "lora_recorded"],
        "intent": {"kind": "video", "fields": {"loras": [{"helper": helper}]}},
        "check_intent": {"mode": "video", "workflow_id": "w"},
    }
    row = {"job_id": "j", "status": "completed", "result": {}}
    assert result_record(cell, {}, row, "d")["state"] == "ran_pass"
    payload["workflow_id"] = "another"
    payload["helper_loras"][0]["helper"] = "another-helper"
    record = result_record(cell, {}, row, "d")
    assert [c["state"] for c in record["checks"]] == ["ran_fail", "ran_fail"]


def test_the_ltx_cells_once_the_owner_says_what_to_test(spec, inventory, tmp_path):
    """The decision is open (every LTX cell needs the owner); this closes it in a copy to show what would queue."""

    probes = copy.deepcopy(spec.probes)
    for decision in probes["owner_decisions"]:
        decision["status"] = "closed"
    opened = replace(spec, probes=probes)
    results = [r for r in run_probe(opened, inventory, {}) if r.family == "ltx25"]
    built = {
        i["intent"]["cell"]: i
        for i in build_intents(opened, results, inventory, source_dir=tmp_path)
    }

    assert {c for c, i in built.items() if "job" in i and "refusal" not in i} >= {
        "ltx25.i2v",
        "ltx25.audio",
        "ltx25.smooth",
        "ltx25.seedvr2",
    }
    assert built["ltx25.audio"]["intent"]["workflow_id"] == "ltx25_distilled_i2v_audio_v1"
    # What is still missing, each said before anything is queued.
    reasons = {r.cell: r.reason for r in results}
    assert "lora" in reasons["ltx25.lora"] and "driver" in reasons["ltx25.driver"]
    assert "end picture" in built["ltx25.flf"]["needs_intent"]
