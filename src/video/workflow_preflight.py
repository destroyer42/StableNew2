"""Read-only readiness gates for a Comfy video workflow, answered before the job is queued (PR-VID-UX-311).

Every gate here is something ``ComfyWorkflowVideoBackend.execute`` would otherwise refuse *after* the click, inside the
queue: the launch flags the workflow requires, a ComfyUI that can be reached or started, the pinned nodes and model
files. Host RAM and current GPU pressure are advisory; GPU readiness gates dispatch after runtime handoff and startup.
``evaluate_workflow_preflight`` runs them against injected probes and returns plain
data, so the Video Workflow tab can show each gate and keep Queue disabled with the reason instead.

It observes only. It never queues a prompt, starts, stops or adopts a process, writes a file or changes a setting: the
only network traffic is ``GET`` of ComfyUI's own ``/system_stats`` and ``/object_info`` on an endpoint that is already
serving. It also reads host RAM, NVIDIA driver memory, local model evidence, and the selected launcher's CLI declarations.
A gate it cannot answer without starting something is ``unknown``. Only a proven shortfall is ``blocked``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from src.video.comfy_dependency_probe import ComfyDependencyProbe
from src.video.comfy_runtime_setup import (
    ACTION_FIX_COMFY_SETUP,
    ComfyLaunchFacts,
    setup_notices,
)
from src.video.managed_comfy_runtime import (
    ManagedComfyContract,
    UnsupportedConfiguredComfyFlag,
    assess_comfy_command,
    missing_required_flags,
    plan_comfy_launch,
    workflow_launch_requirements,
)
from src.video.owned_comfy_nodes import OWNED_NODE_KIND
from src.video.runtime_version_check import qualified_comfyui_version, runtime_version_warning
from src.video.workflow_asset_integrity import configured_asset_issues
from src.video.workflow_launch_attention import launch_attention
from src.video.workflow_readiness import (
    WorkflowResourceReadiness,
    not_qualified_warning,
    required_launch_flags,
)

GATE_OK = "ok"
GATE_BLOCKED = "blocked"
GATE_UNKNOWN = "unknown"
GATE_ADVISORY = "advisory"

ENDPOINT_FREE = "free"
ENDPOINT_HEALTHY = "healthy"
ENDPOINT_OCCUPIED = "occupied"

ENGINE_SETTINGS_HINT = "Engine Settings > Video runtime (ComfyUI)"


@dataclass(frozen=True)
class PreflightGate:
    id: str
    label: str
    state: str
    detail: str
    fix: str = ""
    #: ``ACTION_FIX_COMFY_SETUP`` when Engine Settings can repair this gate; empty for every other kind of shortfall.
    action: str = ""


@dataclass(frozen=True)
class WorkflowPreflight:
    workflow_id: str
    workflow_version: str
    gates: tuple[PreflightGate, ...]
    runtime_state: str = ENDPOINT_FREE
    #: Setup facts that are not gates (an environment override, a saved change waiting for a restart).
    notices: tuple[str, ...] = ()

    @property
    def setup_repair_available(self) -> bool:
        """A blocked gate that Engine Settings > Video runtime (ComfyUI) can plausibly resolve."""

        return any(gate.action == ACTION_FIX_COMFY_SETUP for gate in self.blocking)

    @property
    def setup_repair_reason(self) -> str:
        """What Engine Settings should be opened for: the first repairable blocked gate, with its fix."""

        for gate in self.blocking:
            if gate.action == ACTION_FIX_COMFY_SETUP:
                return f"{gate.label}: {gate.detail} {gate.fix}".strip()
        return ""

    @property
    def blocking(self) -> tuple[PreflightGate, ...]:
        return tuple(gate for gate in self.gates if gate.state == GATE_BLOCKED)

    @property
    def queueable(self) -> bool:
        return not self.blocking

    @property
    def block_reason(self) -> str:
        """One line for the Queue button: the first blocked gate and what to do about it."""

        blocked = self.blocking
        if not blocked:
            return ""
        first = blocked[0]
        text = f"Queue is off: {first.label}: {first.detail}"
        if first.fix:
            text += f" {first.fix}"
        return text

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "workflow_version": self.workflow_version,
            "queueable": self.queueable,
            "runtime_state": self.runtime_state,
            "notices": list(self.notices),
            "gates": [
                {
                    "id": gate.id,
                    "label": gate.label,
                    "state": gate.state,
                    "detail": gate.detail,
                    "fix": gate.fix,
                    "action": gate.action,
                }
                for gate in self.gates
            ],
        }


@dataclass(frozen=True)
class PreflightProbes:
    """Everything the gates read, injected so tests (and the app) choose the sources."""

    command: tuple[str, ...]
    base_url: str
    autostart: bool
    endpoint_state: Callable[[str], str]
    fetch_object_info: Callable[[str], Mapping[str, Any] | None]
    fetch_system_stats: Callable[[str], Mapping[str, Any] | None]
    ram_probe: Callable[[], float]
    gpu_probe: Callable[[int], tuple[float, float] | None]
    managed_contract: ManagedComfyContract | None = None
    extras: Mapping[str, Any] = field(default_factory=dict)
    #: Saved / environment / active launch evidence. ``None`` (a bare ``command``) means nothing is known about the
    #: launcher or about who owns a serving endpoint, and is reported that way.
    launch: ComfyLaunchFacts | None = None


def _launch_facts(probes: PreflightProbes) -> ComfyLaunchFacts:
    if probes.launch is not None:
        return probes.launch
    return ComfyLaunchFacts(saved_command=tuple(probes.command))


def _launch_flags_gate(spec: Any, probes: PreflightProbes, state: str) -> PreflightGate | None:
    workflow_flags = required_launch_flags(spec)
    profile = launch_attention(spec)
    facts = _launch_facts(probes)
    command = facts.command_in_force
    if state == ENDPOINT_HEALTHY and not facts.owns_runtime:
        if not workflow_flags:
            return None
        return PreflightGate(
            "launch_flags",
            "Launch flags",
            GATE_BLOCKED,
            f"An external ComfyUI is serving. Its launch flags cannot be verified ({' '.join(workflow_flags)} required).",
            "Close the external runtime when its work is complete, then refresh.",
        )
    if workflow_flags and not command:
        return PreflightGate(
            "launch_flags",
            "Launch flags",
            GATE_BLOCKED,
            f"This workflow needs {' '.join(workflow_flags)}, and no launch command is configured.",
            f"Open {ENGINE_SETTINGS_HINT} and choose a compatible managed install.",
            ACTION_FIX_COMFY_SETUP,
        )
    try:
        required = workflow_launch_requirements(command, workflow_flags, probes.managed_contract)
        if not required and (state != ENDPOINT_FREE or not probes.autostart or facts.owns_runtime):
            return None
        if facts.owns_runtime and profile is None:
            missing = missing_required_flags(facts.verified_launch_flags, required)
            if missing:
                return PreflightGate(
                    "launch_flags",
                    "Launch flags",
                    GATE_BLOCKED,
                    f"The running StableNew-owned ComfyUI lacks verified launch flags {' '.join(missing)}.",
                    "Wait for the current runtime to be released, then refresh.",
                )
            return PreflightGate(
                "launch_flags",
                "Launch flags",
                GATE_OK,
                f"The owned ComfyUI launch used {' '.join(required)}.",
            )
        config = probes.extras.get("process_config")
        plan_comfy_launch(
            command,
            getattr(config, "working_dir", None),
            required,
            attention_profile=profile,
        )
    except UnsupportedConfiguredComfyFlag as exc:
        return PreflightGate(
            "launch_flags",
            "Launch flags",
            GATE_BLOCKED,
            str(exc),
            f"Open {ENGINE_SETTINGS_HINT} to review the launch command.",
            ACTION_FIX_COMFY_SETUP,
        )
    except ValueError as exc:
        return PreflightGate("launch_flags", "Launch flags", GATE_BLOCKED, str(exc))
    if not required:
        return None
    if profile is not None:
        return PreflightGate(
            "launch_flags",
            "Launch flags",
            GATE_OK,
            f"CLI checked for {profile} attention. StableNew will apply the profile at launch "
            "and verify the serving process before dispatch.",
        )
    return PreflightGate(
        "launch_flags",
        "Launch flags",
        GATE_OK,
        f"CLI support checked offline. StableNew will apply {' '.join(required)} at launch.",
    )


def _runtime_gate(probes: PreflightProbes, state: str) -> PreflightGate:
    url = probes.base_url
    if state == ENDPOINT_HEALTHY:
        return PreflightGate("runtime", "ComfyUI", GATE_OK, f"running at {url}.")
    if state == ENDPOINT_OCCUPIED:
        return PreflightGate(
            "runtime",
            "ComfyUI",
            GATE_BLOCKED,
            f"{url} is answering but is not a healthy ComfyUI, so StableNew cannot start its own.",
            "Close whatever is using that port (StableNew will not stop it) and refresh.",
        )
    # The endpoint is free: a configured command that autostart may launch is fine; anything else is not.
    command = _launch_facts(probes).command_in_force
    if not command:
        return PreflightGate(
            "runtime",
            "ComfyUI",
            GATE_BLOCKED,
            f"nothing is serving {url} and no launch command is configured.",
            f"Open {ENGINE_SETTINGS_HINT} and choose the managed install, or start ComfyUI yourself.",
            ACTION_FIX_COMFY_SETUP,
        )
    if not probes.autostart:
        return PreflightGate(
            "runtime",
            "ComfyUI",
            GATE_BLOCKED,
            f"ComfyUI is not running at {url} and automatic start is off.",
            "Allow automatic launch in the ComfyUI configuration (comfy_autostart_enabled or "
            "STABLENEW_COMFY_AUTOSTART), then refresh.",
        )
    assessment = (
        assess_comfy_command(command, probes.managed_contract)
        if probes.managed_contract is not None
        else None
    )
    which = {"managed": "the managed install", "custom": "your configured command"}.get(
        assessment.kind if assessment else "", "the configured command"
    )
    return PreflightGate(
        "runtime",
        "ComfyUI",
        GATE_UNKNOWN,
        f"Configured to start from {which} at {url}. Runtime health is unverified until launch.",
    )


def _dependency_gates(
    spec: Any, probes: PreflightProbes, state: str
) -> tuple[PreflightGate, PreflightGate, Mapping[str, Any] | None]:
    nodes = [d for d in spec.dependency_specs if d.dependency_kind == "stock_node"]
    files = [d for d in spec.dependency_specs if d.dependency_kind == "model_file"]
    file_lines = ", ".join(f"{d.locator} (SHA-256 {_digest(d)})" for d in files)
    if state != ENDPOINT_HEALTHY:
        when = "checked when ComfyUI starts"
        return (
            PreflightGate(
                "nodes", "Workflow nodes", GATE_UNKNOWN, f"{len(nodes)} stock nodes, {when}."
            ),
            PreflightGate(
                "model_files",
                "Model files",
                GATE_UNKNOWN,
                f"{len(files)} pinned file(s), {when}: {file_line_or_none(file_lines)}",
            ),
            None,
        )
    object_info = probes.fetch_object_info(probes.base_url)
    if object_info is None:
        unreadable = "ComfyUI is running but its node list could not be read."
        return (
            PreflightGate("nodes", "Workflow nodes", GATE_UNKNOWN, unreadable),
            PreflightGate("model_files", "Model files", GATE_UNKNOWN, unreadable),
            None,
        )
    declares_owned = any(d.dependency_kind == OWNED_NODE_KIND for d in spec.dependency_specs)
    result = ComfyDependencyProbe().probe_workflow(
        spec,
        object_info=object_info,
        launched_owned_nodes=dict(_launch_facts(probes).owned_nodes) if declares_owned else None,
    )
    details = result.details
    owned_problems = sorted(
        f"{details[key]['locator']}: {details[key]['problem']}"
        for key in result.missing_required
        if details[key]["dependency_kind"] == OWNED_NODE_KIND
    )
    missing_nodes = sorted(
        details[key]["locator"]
        for key in result.missing_required
        if details[key]["dependency_kind"] == "stock_node"
    )
    # A stock node that is present but does not offer the option the graph sets (VID-A14B-SPEED-374).
    hints = {d.dependency_id: d.version_hint for d in spec.dependency_specs}
    missing_options = sorted(
        f"{hints.get(key) or 'node option'} '{details[key]['locator']}'"
        for key in result.missing_required
        if details[key]["dependency_kind"] == "node_option"
    ) + sorted(
        # A stock node that is present but lacks an input the graph sets (VID-A14B-SVI-375).
        f"{hints.get(key) or 'node'} input '{details[key]['locator']}'"
        for key in result.missing_required
        if details[key]["dependency_kind"] == "node_input"
    )
    missing_files = sorted(
        details[key]["locator"]
        for key in result.missing_required
        if details[key]["dependency_kind"] == "model_file"
    )
    node_gate = (
        PreflightGate(
            "nodes",
            "Workflow nodes",
            GATE_BLOCKED,
            f"this ComfyUI lacks {', '.join(missing_nodes)}.",
            "Use a ComfyUI release that provides them (the managed install does).",
        )
        if missing_nodes
        else PreflightGate(
            "nodes",
            "Workflow nodes",
            GATE_BLOCKED,
            f"this ComfyUI does not offer {', '.join(missing_options)}.",
            "Use a ComfyUI build and GPU that offer it, or choose another workflow version.",
        )
        if missing_options
        else PreflightGate(
            "nodes",
            "Workflow nodes",
            GATE_BLOCKED,
            f"StableNew's own node is not ready: {'; '.join(owned_problems)}.",
            "Let StableNew start its managed ComfyUI; it installs its own nodes at launch.",
        )
        if owned_problems
        else PreflightGate("nodes", "Workflow nodes", GATE_OK, f"{len(nodes)} stock nodes present.")
    )
    file_gate = (
        PreflightGate(
            "model_files",
            "Model files",
            GATE_BLOCKED,
            f"missing from ComfyUI's model folders: {', '.join(missing_files)}.",
            "Place the pinned files (SHA-256 in the workflow catalog) in the declared folders and refresh.",
        )
        if missing_files
        else PreflightGate(
            "model_files",
            "Model files",
            GATE_OK,
            f"{len(files)} pinned file(s) present: {file_lines}",
        )
    )
    return node_gate, file_gate, object_info


def file_line_or_none(text: str) -> str:
    return text or "none declared."


def _digest(dependency: Any) -> str:
    description = str(getattr(dependency, "description", "") or "")
    marker = "sha256 "
    if marker in description:
        return description.split(marker, 1)[1].split("...", 1)[0].split(",", 1)[0] + "..."
    return "not pinned"


def _runtime_version_gate(spec: Any, probes: PreflightProbes, state: str) -> PreflightGate | None:
    """Advisory only: an approved workflow on a ComfyUI version other than the one it was qualified on.

    The version is what a serving ComfyUI reports, else the managed installation the configured command
    selects; with neither, it is unknown and nothing is said (the backend checks again at execution)."""

    if not qualified_comfyui_version(spec):
        return None
    actual = ""
    if state == ENDPOINT_HEALTHY:
        stats = probes.fetch_system_stats(probes.base_url)
        system = stats.get("system") if isinstance(stats, Mapping) else None
        actual = str(system.get("comfyui_version") or "") if isinstance(system, Mapping) else ""
    elif probes.managed_contract is not None:
        command = _launch_facts(probes).command_in_force
        if command and assess_comfy_command(command, probes.managed_contract).kind == "managed":
            actual = probes.managed_contract.version
    warning = runtime_version_warning(spec, actual)
    if warning is None:
        return None
    return PreflightGate(
        "runtime_version",
        "ComfyUI version",
        GATE_ADVISORY,
        warning,
        "Use the managed install (Engine Settings) to match the qualified version.",
    )


def _resource_gates(spec: Any, probes: PreflightProbes, state: str) -> tuple[PreflightGate, ...]:
    readiness = WorkflowResourceReadiness(ram_probe=probes.ram_probe, gpu_probe=probes.gpu_probe)
    policy = readiness.policy_for(spec)
    if policy is None:
        return ()
    unqualified = not_qualified_warning(policy)
    if (
        unqualified
    ):  # LIMITS-VIDEO: a warning; no threshold is declared, so there is nothing to measure here
        return (
            PreflightGate(
                "resource_qualification", "Hardware readiness", GATE_ADVISORY, unqualified
            ),
        )
    stats: Mapping[str, Any] | None = None
    if state == ENDPOINT_HEALTHY:
        stats = probes.fetch_system_stats(probes.base_url)
    if stats is None:
        # ComfyUI is not running (nothing of the GPU is Comfy's yet): the driver's free figure is all there is.
        stats = {"devices": [{"type": "cuda", "index": 0, "torch_vram_total": 0, "vram_free": 0}]}
    result = readiness.evaluate(spec, system_stats=stats)
    observed = result.observations
    gates: list[PreflightGate] = []
    # Low GPU memory is a warning (the job runs anyway); an unreadable device is reported the same way here,
    # because execution checks it again after the runtime handoff.
    vram_blocks = [
        *result.vram_advisories,
        *(text for text in result.blocking if "GPU" in text or "NVIDIA" in text),
    ]
    if "vram_floor_mib" in observed or vram_blocks:
        detail = (
            f"{observed.get('vram_available_to_comfy_mib', '?')} MiB available to ComfyUI "
            f"(readiness threshold {observed.get('vram_floor_mib', '?')} MiB)."
        )
        gates.append(
            PreflightGate(
                "vram",
                "GPU memory",
                GATE_ADVISORY if vram_blocks else GATE_OK,
                (vram_blocks[0] if vram_blocks else detail)
                + " Execution measures GPU memory again after runtime handoff and before dispatch;"
                " low memory there is a warning, and the job runs."
                " Consecutive standalone jobs skip that check when StableNew verifies reuse"
                " of the same held ComfyUI process."
                + (
                    " StableNew releases its own conflicting runtime; external processes stay untouched."
                    if vram_blocks
                    else ""
                ),
            )
        )
    if "ram_floor_gb" in observed:
        detail = (
            f"{observed.get('ram_available_gb', '?')} GB available; "
            f"qualification-derived cold-load advisory: {observed['ram_floor_gb']} GB."
        )
        gates.append(
            PreflightGate(
                "ram",
                "System RAM",
                GATE_ADVISORY if result.advisories else GATE_OK,
                " ".join(result.advisories) if result.advisories else detail,
            )
        )
    return tuple(gates)


def evaluate_workflow_preflight(spec: Any, probes: PreflightProbes) -> WorkflowPreflight:
    """Run every gate for ``spec``; never raises for a probe that fails (that gate is ``unknown`` or ``blocked``)."""

    state = _endpoint_state(probes)
    gates: list[PreflightGate] = []
    flags = _launch_flags_gate(spec, probes, state)
    if flags is not None:
        gates.append(flags)
    gates.append(_runtime_gate(probes, state))
    node_gate, file_gate, _info = _dependency_gates(spec, probes, state)
    gates.extend((node_gate, file_gate))
    version_gate = _runtime_version_gate(spec, probes, state)
    if version_gate is not None:
        gates.append(version_gate)
    if spec.backend_defaults.get("asset_integrity"):
        issues = configured_asset_issues(spec, probes.extras.get("process_config"))
        gates.append(
            PreflightGate(
                "asset_integrity",
                "Local model integrity",
                GATE_BLOCKED if issues else GATE_OK,
                "; ".join(issues)
                if issues
                else "All pinned model sizes and SHA-256 digests verified.",
            )
        )
    gates.extend(_resource_gates(spec, probes, state))
    return WorkflowPreflight(
        workflow_id=str(spec.workflow_id),
        workflow_version=str(spec.workflow_version),
        gates=tuple(gates),
        runtime_state=state,
        notices=setup_notices(probes.launch),
    )


def _endpoint_state(probes: PreflightProbes) -> str:
    try:
        state = str(probes.endpoint_state(probes.base_url))
    except Exception:  # noqa: BLE001 - an unreadable endpoint is treated as not serving
        return ENDPOINT_FREE
    return (
        state
        if state in {ENDPOINT_FREE, ENDPOINT_HEALTHY, ENDPOINT_OCCUPIED}
        else ENDPOINT_OCCUPIED
    )


def default_preflight_probes(
    *,
    comfy_command: Sequence[str] | None = None,
    base_url: str | None = None,
    autostart: bool | None = None,
    managed_contract: ManagedComfyContract | None = None,
    config_manager: Any = None,
) -> PreflightProbes:
    """The app's probes: the configured launch command, a 1 s endpoint check and read-only ``GET``s of a serving ComfyUI."""

    import psutil

    from src.video.comfy_api_client import ComfyApiClient
    from src.video.comfy_healthcheck import probe_comfy_endpoint
    from src.video.comfy_process_manager import (
        build_default_comfy_process_config,
        get_registered_comfy_launch_config,
        read_comfy_launch_facts,
    )
    from src.video.workflow_readiness import _driver_gpu_memory_mib

    config = get_registered_comfy_launch_config() if comfy_command is None else None
    config = config or build_default_comfy_process_config(config_manager)
    launch = read_comfy_launch_facts(config_manager)
    command = (
        tuple(comfy_command)
        if comfy_command is not None
        else tuple(getattr(config, "command", None) or ())
    )
    if comfy_command is not None:
        launch = ComfyLaunchFacts(saved_command=tuple(comfy_command))
    url = base_url or str(getattr(config, "base_url", "") or "http://127.0.0.1:8188")
    auto = bool(getattr(config, "autostart_enabled", False)) if autostart is None else autostart

    def _object_info(target: str) -> Mapping[str, Any] | None:
        try:
            return ComfyApiClient(base_url=target).get_object_info()
        except Exception:  # noqa: BLE001 - reported as an unknown gate
            return None

    def _system_stats(target: str) -> Mapping[str, Any] | None:
        try:
            return ComfyApiClient(base_url=target).get_system_stats()
        except Exception:  # noqa: BLE001
            return None

    return PreflightProbes(
        command=command,
        base_url=url,
        autostart=auto,
        endpoint_state=lambda target: probe_comfy_endpoint(target, timeout=1.0),
        fetch_object_info=_object_info,
        fetch_system_stats=_system_stats,
        ram_probe=lambda: float(psutil.virtual_memory().available) / 1e9,
        gpu_probe=_driver_gpu_memory_mib,
        managed_contract=managed_contract,
        launch=launch,
        extras={"process_config": config},
    )


__all__ = [
    "ENDPOINT_FREE",
    "ENDPOINT_HEALTHY",
    "ENDPOINT_OCCUPIED",
    "GATE_BLOCKED",
    "GATE_ADVISORY",
    "GATE_OK",
    "GATE_UNKNOWN",
    "PreflightGate",
    "PreflightProbes",
    "WorkflowPreflight",
    "default_preflight_probes",
    "evaluate_workflow_preflight",
]
