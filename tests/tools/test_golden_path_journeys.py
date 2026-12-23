"""Golden-path journeys end to end (PR-TEST-DESKTOP-830).

* Simulated lane (``journey`` marker): the three journeys through the real GUI, intent, compiler, NJR, JobService,
  SQLite queue and runner, with loopback fakes only at the WebUI/Comfy API boundary.  Semantic Tk driver, hidden window.
* Windows desktop lane: opt-in (``STABLENEW_DESKTOP_LANE=1``), local interactive Windows desktop only, never in CI.  It
  drives the same journeys with real mouse and keyboard input and runs the narrow-window reachability check.  Its
  result is mandatory for local acceptance of this package.
Physical GPU execution has no test here by design: it is never run from pytest or CI.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.tools.test_operator_journey_gui import (
    REPO_ROOT,
    _journey_subprocess_env,
    _shim_dir,
    _tracked_state,
)
from tests.tools.test_operator_journey_gui import (
    _require_display as _require_tk_display,
)

pytestmark = [pytest.mark.journey, pytest.mark.tool_nightly]

_DESKTOP_LANE = os.environ.get("STABLENEW_DESKTOP_LANE") == "1"


def _require_display() -> None:
    """StableNew's GUI is supported on Windows only; the journeys are not exercised on other platforms."""

    if sys.platform != "win32":
        pytest.skip("the golden-path GUI journeys run on Windows only (the supported platform)")
    _require_tk_display()


def _fail_with_diagnostics(result: dict, failed: list) -> None:
    """Fail with the full, untruncated story: what stopped the journey and what the application itself said."""

    lines = [
        f"verdict={result.get('verdict')} failed_assertion={result.get('failed_assertion')}",
        f"abort={result.get('abort_reason')} hold={result.get('hold_reason')} no_go={result.get('no_go_reason')}",
        f"failed checks={failed}",
    ]
    for obs in result.get("observations", []):
        if obs["name"] in ("operator_log_tail", "captured_log_tail"):
            lines.append(f"--- {obs['name']}")
            lines.extend(str(v) for v in obs["value"])
    pytest.fail(chr(10).join(lines), pytrace=False)


def _run_suite(tmp_path: Path, *args: str, timeout: float = 580) -> tuple[int, dict, Path]:
    _require_display()
    env = _journey_subprocess_env(_shim_dir(tmp_path))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "tools.operator_journey",
            "--suite",
            "golden-paths",
            "--evidence-dir",
            str(tmp_path),
            *args,
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    bundle = next(tmp_path.iterdir())
    evidence = json.loads((bundle / "evidence.json").read_text(encoding="utf-8"))
    return result.returncode, evidence, bundle


@pytest.mark.parametrize("journey", ["image", "video", "learning"])
def test_simulated_journey_passes_through_the_canonical_path(tmp_path: Path, journey: str) -> None:
    before = _tracked_state()
    code, evidence, bundle = _run_suite(tmp_path, "--journey", journey, "--hide-window")
    ((journey_id, result),) = evidence["journeys"].items()
    if result["verdict"] == "HOLD" and "FFmpeg is not available" in (
        result.get("hold_reason") or ""
    ):
        # An honest HOLD (recorded in the evidence), not a PASS; the encoder tool is absent on this host.
        pytest.skip(result["hold_reason"])
    failed = [c for c in result["checks"] if not c["passed"]]
    if not (code == 0 and result["verdict"] == "PASS"):
        _fail_with_diagnostics(result, failed)
    assert evidence["mode"] == "simulated" and evidence["desktop_driver"] == "tk"
    assert {t["driver"] for t in result["action_trace"]} == {"tk"}
    captured = result["captured_errors"]
    assert captured["gui"] == [] and captured["threads"] == [] and captured["logs"] == []
    assert result["isolation_violations"] == []
    for name in ("plan.json", "evidence.json", "summary.md", "actions.jsonl", "artifacts.json"):
        assert (bundle / name).is_file()
    assert _tracked_state() == before, "the journey left changes in tracked files"
    # a simulated run never claims physical evidence and labels its fixture values as such
    sources = {o["source"] for o in result["observations"]}
    assert "simulated_fixture" in sources or journey == "image"


#: journey key -> (expected verdict, the only checks allowed to fail).  A product defect found by a journey is pinned here
#: with its finding id, so the journey stays honest until the defect is repaired (then the entry changes to PASS).
#: GP832-F1/F3 are repaired, so OPS-01 and IMG-03 are PASS with every check required to hold.  VID-02 is HOLD unless an
#: explicit Blender is supplied (STABLENEW_JOURNEY_BLENDER); with one it must PASS *and* prove a real conversion.
_ADVANCED_EXPECTED = {
    "recovery": ("PASS", set()),
    "prompt-model": ("PASS", set()),
    "learning-profile": ("PASS", set()),
    "storyboard": ("PASS", set()),
    "image-edit": ("PASS", set()),
    "motion-assets": ("HOLD", set()),
}


@pytest.mark.parametrize("journey", list(_ADVANCED_EXPECTED))
def test_advanced_simulated_journey_reaches_its_expected_verdict(
    tmp_path: Path, journey: str
) -> None:
    before = _tracked_state()
    code, evidence, bundle = _run_suite(
        tmp_path, "--journey", journey, "--hide-window", timeout=900
    )
    ((journey_id, result),) = evidence["journeys"].items()
    expected, allowed_failures = _ADVANCED_EXPECTED[journey]
    verdict = result["verdict"]
    if verdict == "HOLD" and "FFmpeg is not available" in (result.get("hold_reason") or ""):
        pytest.skip(result["hold_reason"])
    failed = {c["name"] for c in result["checks"] if not c["passed"]}
    blender_supplied = bool(os.environ.get("STABLENEW_JOURNEY_BLENDER"))
    acceptable = {"PASS"} if journey == "motion-assets" and blender_supplied else {expected}
    if verdict not in acceptable or not failed <= allowed_failures:
        _fail_with_diagnostics(result, sorted(failed))
    assert evidence["mode"] == "simulated" and evidence["desktop_driver"] == "tk"
    if journey == "motion-assets" and verdict == "HOLD":
        # Without a supplied executable the HOLD says exactly that; it is not a claim that the host lacks Blender.
        assert "No Blender executable was supplied" in result["hold_reason"]
        assert "no render was faked" in result["hold_reason"]
    if journey == "motion-assets" and verdict == "PASS":
        # A PASS is only possible if a real conversion completed and its outputs were inspected independently.
        checks = {c["name"]: c["passed"] for c in result["checks"]}
        assert checks.get("a_real_conversion_completed") is True
    captured = result["captured_errors"]
    assert captured["gui"] == [] and captured["threads"] == []
    if (
        journey != "recovery"
    ):  # OPS-01 injects backend faults on purpose; the application logs their handling
        assert captured["logs"] == []
    assert result["isolation_violations"] == [], (
        "an advanced journey touched the operator's real data"
    )
    assert _tracked_state() == before, "the journey left changes in tracked files"
    for name in ("plan.json", "evidence.json", "summary.md", "actions.jsonl", "artifacts.json"):
        assert (bundle / name).is_file()


def test_simulated_run_starts_no_model_runtime_and_refuses_real_backend_options(
    tmp_path: Path,
) -> None:
    _require_display()
    env = _journey_subprocess_env(_shim_dir(tmp_path))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "tools.operator_journey",
            "--suite",
            "golden-paths",
            "--real-backend",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0 and "no real-backend options" in result.stderr


def _rehearse(tmp_path: Path, journey: str, *extra: str) -> tuple[int, dict, str]:
    _require_display()
    env = _journey_subprocess_env(_shim_dir(tmp_path))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "tools.operator_journey.golden.rehearsal",
            "--journey",
            journey,
            "--evidence-dir",
            str(tmp_path),
            *extra,
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=580,
    )
    evidence = json.loads((tmp_path / "rehearsal_evidence.json").read_text(encoding="utf-8"))
    return result.returncode, evidence, result.stderr


@pytest.mark.parametrize("journey", ["image", "image-edit", "video", "learning"])
def test_the_physical_code_path_needs_no_fake_backend_object_and_submits_the_frozen_plan(
    tmp_path: Path, journey: str
) -> None:
    """Regression for the PR-830 executor gaps: physical VID-01/LRN-01 touched fake objects, and values were not the plan's."""

    code, evidence, _ = _rehearse(tmp_path, journey)
    if evidence["verdict"] == "HOLD" and "FFmpeg is not available" in (
        evidence.get("hold_reason") or ""
    ):
        pytest.skip(evidence["hold_reason"])
    failed = [c for c in evidence["checks"] if not c["passed"]]
    if not (code == 0 and evidence["verdict"] == "PASS"):
        _fail_with_diagnostics(evidence, failed)
    assert evidence["execution_mode"] == "rehearsal" and evidence["backend_mode"] == "rehearsal"
    names = {o["name"] for o in evidence["observations"]}
    assert "fixture_image_generator" not in names and "fixture_video_generator" not in names
    assert (
        "fixture_backend" not in names and "comfy_runtime" not in names
    )  # nothing fake was handed to the journey
    if journey == "image-edit":
        _assert_img03_typed_the_frozen_inputs(evidence)
    else:
        assert any(o["name"] == "settings_report" for o in evidence["observations"])


def _assert_img03_typed_the_frozen_inputs(evidence: dict) -> None:
    """IMG-03's rehearsal plan differs from the journey defaults in every typed value; the evidence shows the plan's."""

    from tools.operator_journey.golden.img03_frozen import default_inputs
    from tools.operator_journey.golden.rehearsal import REHEARSAL_IMAGE_EDIT_INPUTS

    observed = {o["name"]: o["value"] for o in evidence["observations"]}
    frozen = observed["frozen_inputs"]
    assert frozen["from"] == "frozen plan target"
    for key, value in REHEARSAL_IMAGE_EDIT_INPUTS.items():
        assert frozen[key] == value and value != default_inputs()[key], key
    assert observed["optional_steps"] == {
        "run": ["outpaint", "regenerate", "replay"],
        "not_selected": [],
    }
    assert observed["regenerate_njr"]["seed"] == REHEARSAL_IMAGE_EDIT_INPUTS["regenerate_seed"]
    checks = {c["name"] for c in evidence["checks"]}
    assert {
        "mask_geometry_frozen",
        "edited_region_changed",
        "original_pixels_preserved_at_the_frozen_bbox",
        "frozen_extents_and_geometry",
        "only_the_edited_fields_changed",
        "replay_is_a_new_identity_with_parent_lineage",
        "every_selected_step_submitted_exactly_one_job",
    } <= checks
    # Backend compositing is asserted only against a real Forge, never claimed from the loopback server.
    assert "protected_region_byte_identical" not in checks
    assert "protected_region_not_asserted" in observed


@pytest.mark.parametrize(
    ("journey", "tamper"),
    [
        ("image", "steps"),
        ("image", "width"),
        ("image", "model"),
        ("image", "prompt"),
        ("video", "frames"),
        ("video", "seed"),
    ],
)
def test_a_plan_that_disagrees_with_the_njr_is_no_go_before_anything_is_queued(
    tmp_path: Path, journey: str, tamper: str
) -> None:
    code, evidence, _ = _rehearse(tmp_path, journey, "--tamper", tamper)
    if evidence["verdict"] == "HOLD" and "FFmpeg is not available" in (
        evidence.get("hold_reason") or ""
    ):
        pytest.skip(evidence["hold_reason"])
    # The journey applied the true plan; the gate compared against a corrupted copy.  The gate must decline the
    # submission (NO-GO) before anything reaches the queue.
    assert evidence["verdict"] == "NO-GO" and code == 3, evidence
    reason = evidence.get("no_go_reason") or ""
    assert "frozen plan" in reason, reason
    jobs = [o for o in evidence["observations"] if o["name"] == "job_row"]
    assert jobs == [], "a job reached the queue although the plan disagreed with the NJR"


@pytest.mark.parametrize(
    ("tamper", "queued_before_the_decline"),
    [("steps", 0), ("edit_prompt", 1), ("outpaint_extents", 2), ("regenerate_seed", 3)],
)
def test_img03_declines_the_first_step_whose_njr_disagrees_with_the_plan(
    tmp_path: Path, tamper: str, queued_before_the_decline: int
) -> None:
    """Each IMG-03 step is gated: the job whose NJR disagrees is declined (NO-GO) and nothing after it is queued."""

    code, evidence, _ = _rehearse(tmp_path, "image-edit", "--tamper", tamper)
    assert evidence["verdict"] == "NO-GO" and code == 3, evidence.get("abort_reason")
    assert "frozen plan" in (evidence.get("no_go_reason") or "")
    jobs = [o for o in evidence["observations"] if o["name"] == "job_row"]
    assert len(jobs) == queued_before_the_decline, [j["value"]["job_id"] for j in jobs]


needs_desktop = pytest.mark.skipif(
    not (_DESKTOP_LANE and sys.platform == "win32") or os.environ.get("CI"),
    reason="Windows desktop lane is opt-in: set STABLENEW_DESKTOP_LANE=1 on an interactive Windows desktop (never CI)",
)


@needs_desktop
def test_windows_desktop_lane_runs_all_three_journeys_with_real_input(tmp_path: Path) -> None:
    code, evidence, _bundle = _run_suite(
        tmp_path, "--journey", "all", "--desktop-driver", "windows"
    )
    assert code == 0 and evidence["overall_verdict"] == "PASS", {
        k: v.get("failed_assertion") for k, v in evidence["journeys"].items()
    }
    assert evidence["display"]["scaling_percent"] and evidence["display"]["width"]
    for journey_id, result in evidence["journeys"].items():
        drivers = {t["driver"] for t in result["action_trace"]}
        assert drivers == {"windows"}, (journey_id, drivers)
        assert any(t["action"] == "click" for t in result["action_trace"])
        assert any(t["action"] == "close_window" for t in result["action_trace"]), (
            "no normal exit path"
        )


@needs_desktop
def test_windows_desktop_lane_narrow_window_reachability(tmp_path: Path) -> None:
    _require_display()
    env = _journey_subprocess_env(_shim_dir(tmp_path))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "tools.operator_journey.golden.narrow",
            "--evidence-dir",
            str(tmp_path),
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    evidence = json.loads((tmp_path / "narrow_evidence.json").read_text(encoding="utf-8"))
    blocked = [(c["name"], c["detail"]) for c in evidence["checks"] if not c["passed"]]
    assert result.returncode == 0 and evidence["verdict"] == "PASS" and not blocked, (
        evidence.get("failed_assertion"),
        blocked,
    )
    assert {t["driver"] for t in evidence["action_trace"]} == {"windows"}
