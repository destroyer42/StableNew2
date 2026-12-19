"""The direct runner's live executor with a fake launch and a fake stack: no process, GPU or network."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.video import comfy_process_manager as cpm
from src.video.workflow_registry import build_default_workflow_registry
from tools.qualification.char_lib_cls1.run import Guards, RunRefused
from tools.qualification.limits_item5 import direct as direct_mod
from tools.qualification.limits_item5 import live as live_mod
from tools.qualification.limits_item5 import plan as plan_mod

PIN = "--disable-pinned-memory"


@pytest.fixture
def plan(tmp_path: Path) -> dict[str, Any]:
    still = tmp_path / "still.png"
    Image.new("RGB", (832, 1216), "gray").save(still)
    return plan_mod.load_plan(bindings={"sources": {"still": str(still)}})


class FakeStack:
    def __init__(self, arm_dir: Path, spec: Mapping[str, Any], config: Any) -> None:
        self.output_dir = arm_dir / "output"
        self.job_service = object()
        self.log = "Enabled pinned memory 26000"
        self.pids = [7, 7]
        self.closed = 0

    def run(self, job_id: str) -> dict[str, Any]:
        peaks = {"peak_vram_mib": 9000, "peak_ram_mib": 30000}
        return {
            "status": "completed",
            "error": "",
            "result": {"metadata": {"resource_peaks": peaks}},
        }

    def owned_pid(self) -> int | None:
        return self.pids.pop(0)

    def log_text(self) -> str:
        return self.log

    def close(self) -> None:
        self.closed += 1


def _run(plan: dict[str, Any], tmp_path: Path, arm: str, tune: Any = None, **kw: Any) -> Any:
    stacks: list[FakeStack] = []

    def factory(*args: Any) -> FakeStack:
        stacks.append(FakeStack(*args))
        if tune:
            tune(stacks[-1])
        return stacks[-1]

    kw.setdefault("config_factory", lambda arm_dir: SimpleNamespace(command=["python", "main.py"]))
    executor = live_mod.LiveExecutor(
        plan,
        workdir=tmp_path / "w",
        stack_factory=factory,
        submit=lambda *a, **k: "job",
        **kw,
    )
    outcome = direct_mod.run_direct(
        plan,
        expected_digest=plan_mod.plan_digest(plan),
        workdir=tmp_path / "w",
        executor=executor,
        guards=Guards(app_running=lambda: False, forge_listening=lambda: None),
        comfy_listening=lambda: False,
        arms=[arm],
    )
    return outcome, stacks


def test_both_runs_share_one_stack_which_is_closed(plan: dict[str, Any], tmp_path: Path) -> None:
    outcome, stacks = _run(plan, tmp_path, "KEEPWARM-TI2V")
    assert outcome.complete and len(stacks) == 1 and stacks[0].closed == 1
    assert outcome.rows[0]["peak_vram_mib"] == 9000 and outcome.rows[1]["peak_ram_mib"] == 30000


def test_a_trial_that_did_not_happen_is_not_a_measurement(
    plan: dict[str, Any], tmp_path: Path
) -> None:
    cold, _ = _run(plan, tmp_path / "a", "KEEPWARM-TI2V", lambda s: s.pids.__setitem__(1, 8))
    assert [r["status"] for r in cold.rows] == ["completed", "failed"]
    pinned, _ = _run(plan, tmp_path / "b", "PIN-A14B", lambda s: setattr(s, "log", ""))
    assert all("not measured" in r["error"] for r in pinned.rows)


def test_no_launch_command_refuses_before_the_marker(plan: dict[str, Any], tmp_path: Path) -> None:
    with pytest.raises(RunRefused, match="no managed ComfyUI"):
        _run(plan, tmp_path, "PIN-A14B", config_factory=lambda arm_dir: None)
    assert not (tmp_path / "w").exists()


def test_the_pin_flag_is_dropped_only_from_the_launched_argv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched: list[list[str]] = []

    def factory(command: list[str], **kwargs: Any) -> Any:
        launched.append(command)
        process = SimpleNamespace(poll=lambda: None, pid=7)
        return SimpleNamespace(
            start=lambda: process, process=process, pid=7, is_running=lambda: True
        )

    monkeypatch.setattr(cpm, "probe_comfy_endpoint", lambda *a, **k: "free")
    monkeypatch.setattr(cpm, "plan_comfy_launch", lambda c, w, req, **k: (*c, *req))
    monkeypatch.setattr(cpm, "install_owned_nodes", lambda *a: {})
    monkeypatch.setattr(cpm, "_GLOBAL_COMFY_PROCESS_MANAGER", None)
    monkeypatch.setattr(cpm, "_LAST_LAUNCH_CONFIG", None)
    config = cpm.ComfyProcessConfig(command=["python", "main.py"], autostart_enabled=True)

    manager = live_mod.trial_manager(config, (PIN,), factory)
    manager.start(required_flags=(PIN,))

    assert PIN not in launched[0] and PIN not in manager.running_command
    assert PIN in manager.verified_launch_flags


def test_the_keep_warm_trial_changes_one_private_registry_entry(plan: dict[str, Any]) -> None:
    spec = plan["arms"]["KEEPWARM-TI2V"]
    key = (spec["workflow"], spec["version"])
    policy = live_mod.trial_registry(spec).get(*key, allow_experimental=True).backend_defaults
    assert policy["runtime_policy"]["keep_warm_between_jobs_seconds"] == 120
    fresh = live_mod.trial_registry({**spec, "runtime_policy": {}}).get(
        *key, allow_experimental=True
    )
    shipped = build_default_workflow_registry().get(*key, allow_experimental=True)
    # An empty trial policy leaves the shipped entry's own runtime policy untouched.
    assert fresh.backend_defaults["runtime_policy"] == shipped.backend_defaults["runtime_policy"]


def test_the_ltx_job_is_queued_through_the_controller_with_the_attestation(
    plan: dict[str, Any], tmp_path: Path
) -> None:
    queued: list[Any] = []
    service = SimpleNamespace(submit_njrs=lambda njrs, policy: queued.extend(njrs) or ["job-1"])
    spec = plan["arms"]["LTX-CW"]
    source = plan["bindings"]["sources"]["still"]

    with pytest.raises(RunRefused, match="attestation"):
        live_mod.submit_job(service, tmp_path, spec, 1, source, attested=False)
    job_id = live_mod.submit_job(service, tmp_path, spec, 1, source, attested=True)

    assert job_id == "job-1" and len(queued) == 1
    assert queued[0].extra_metadata["licence_attestation"]["attested"] is True
