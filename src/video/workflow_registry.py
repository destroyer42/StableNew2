"""Resolve exact workflow versions and list offerable entries under the catalog's governance rules."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from src.video.workflow_catalog import build_builtin_workflow_specs
from src.video.workflow_contracts import WORKFLOW_GOVERNANCE_APPROVED, WorkflowSpec


class WorkflowLookupError(KeyError):
    """A workflow lookup refused for governance or identity reasons.

    It stays a ``KeyError`` for existing callers, but ``str()`` is the plain operator-readable
    message (``KeyError`` would otherwise render its repr, quotes included).
    """

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""


# Message-only record of catalog workflows that were removed.  It never resolves, aliases or
# substitutes a workflow: a retained job or history snapshot that still names one of these ids
# loads and displays as before, and an execution request for it fails with the reason below.
# Remove an entry once no retained job or history snapshot can reference it.
RETIRED_WORKFLOW_IDS: dict[str, str] = {
    "ltx_multiframe_anchor_v1": (
        "it was a disabled LTX contract example whose bridge nodes never existed and was removed"
    ),
    "ltx_multiframe_anchor_v1_conditioned": (
        "it was a disabled LTX contract example whose bridge nodes never existed and was removed"
    ),
}


def _not_registered_message(workflow_id: str, workflow_version: str | None = None) -> str:
    target = f"Workflow '{workflow_id}'"
    if workflow_version is not None:
        target += f" version '{workflow_version}'"
    reason = RETIRED_WORKFLOW_IDS.get(workflow_id)
    if reason is not None:
        return (
            f"{target} is not registered: {reason}, so a job that names it cannot be run. "
            "Choose a currently offered video workflow."
        )
    return f"{target} is not registered"


class WorkflowRegistry:
    def __init__(self) -> None:
        self._specs: dict[tuple[str, str], WorkflowSpec] = {}
        self._versions_by_id: dict[str, list[str]] = {}

    def register(self, spec: WorkflowSpec) -> None:
        key = spec.registry_key
        if key in self._specs:
            raise ValueError(
                f"Workflow '{spec.workflow_id}' version '{spec.workflow_version}' is already registered"
            )
        self._specs[key] = spec
        versions = self._versions_by_id.setdefault(spec.workflow_id, [])
        versions.append(spec.workflow_version)
        versions.sort()

    @staticmethod
    def _require_runnable(spec: WorkflowSpec, *, allow_experimental: bool = False) -> WorkflowSpec:
        if spec.is_experimental:
            # Experimental workflows run only with an explicit, per-job opt-in carried in the
            # immutable job intent; there is no process-global switch.
            if not allow_experimental:
                raise WorkflowLookupError(
                    f"Workflow '{spec.workflow_id}' version '{spec.workflow_version}' is "
                    "experimental and requires an explicit experimental opt-in for this job"
                )
        elif spec.governance_state != "approved":
            raise WorkflowLookupError(
                f"Workflow '{spec.workflow_id}' version '{spec.workflow_version}' is not approved for execution"
            )
        if not spec.pinned_revision:
            raise WorkflowLookupError(
                f"Workflow '{spec.workflow_id}' version '{spec.workflow_version}' is missing a pinned revision"
            )
        return spec

    def get(
        self,
        workflow_id: str,
        workflow_version: str | None = None,
        *,
        allow_experimental: bool = False,
    ) -> WorkflowSpec:
        workflow_key = str(workflow_id or "").strip()
        if not workflow_key:
            raise WorkflowLookupError("Workflow lookup requires a non-empty workflow_id")
        if workflow_version is not None:
            key = (workflow_key, str(workflow_version or "").strip())
            if key not in self._specs:
                raise WorkflowLookupError(
                    _not_registered_message(workflow_key, str(workflow_version))
                )
            return self._require_runnable(self._specs[key], allow_experimental=allow_experimental)

        versions = self._versions_by_id.get(workflow_key) or []
        if not versions:
            raise WorkflowLookupError(_not_registered_message(workflow_key))
        if len(versions) > 1:
            raise WorkflowLookupError(
                f"Workflow '{workflow_key}' has multiple versions registered; version is required"
            )
        return self._require_runnable(
            self._specs[(workflow_key, versions[0])], allow_experimental=allow_experimental
        )

    def list_workflow_ids(self) -> list[str]:
        return sorted(self._versions_by_id.keys())

    def list_versions(self, workflow_id: str) -> list[str]:
        return list(self._versions_by_id.get(str(workflow_id or "").strip()) or [])

    def list_specs_for_backend(self, backend_id: str) -> list[WorkflowSpec]:
        backend_key = str(backend_id or "").strip()
        return sorted(
            [
                spec
                for spec in self._specs.values()
                if spec.backend_id == backend_key and spec.is_runnable
            ],
            key=lambda spec: (spec.workflow_id, spec.workflow_version),
        )

    def list_offerable_specs(self, backend_id: str) -> list[WorkflowSpec]:
        """Approved and experimental (never disabled) specs, for producers/UI to offer."""

        backend_key = str(backend_id or "").strip()
        return sorted(
            [
                spec
                for spec in self._specs.values()
                if spec.backend_id == backend_key and spec.is_offerable
            ],
            key=lambda spec: (spec.workflow_id, spec.workflow_version),
        )

    def get_offerable(self, workflow_id: str, workflow_version: str | None = None) -> WorkflowSpec:
        """Look a spec up for form validation: experimental allowed, disabled never."""

        return self.get(workflow_id, workflow_version, allow_experimental=True)


def _version_key(version: str) -> tuple[Any, ...]:
    parts: list[tuple[int, Any]] = []
    for part in str(version or "").split("."):
        parts.append((0, int(part)) if part.isdigit() else (1, part))
    return tuple(parts)


#: Owner decisions that make one registered version the picker's version without editing a published spec (a spec's
#: pinned digest covers its governance and ``backend_defaults``).  A pin outranks governance and the
#: ``picker_default: false`` flag; the pinned version stays experimental and keeps its opt-in warning, and every other
#: version stays registered and replays as before.  Removing an entry returns the workflow to the ordering below.
#:
#: * ``wan_animate2_drive_i2v_v1`` 1.4.0 (LIM-LONG, 2026-12-06): the owner rated 121 frames better on motion than 81 in
#:   both Animate-2 pairs (fidelity and stability tied), so a driver's default clip follows its length up to 121 frames.
#: * COMFY-0482-PICKER (2026-12-17, "Make comfy 0.48.2 the default"): every workflow whose v0.48.2 copy ran in VIDEO-02
#:   (``COMFY_048_VALIDATED``) offers that copy, the copy of the version it offered before (the drive's 1.4.0 pin moves to
#:   its copy 1.6.0). The v0.38.0 versions stay registered and selectable by an explicit version, as the rollback. A
#:   workflow with no run copy (the Fun Control canny one) is not listed here and keeps its version.
OWNER_PICKER_VERSIONS: Final[Mapping[str, str]] = {
    "wan22_ti2v_5b_i2v_v1": "1.7.0",
    "wan22_ti2v_5b_i2v_720p_v1": "1.2.0",
    "wan_animate2_prompt_i2v_v1": "1.4.0",
    "wan_animate2_drive_i2v_v1": "1.6.0",
    "wan22_i2v_a14b_4step_v1": "1.5.0",
    "wan22_i2v_a14b_4step_ck_v1": "1.2.0",
    "wan22_i2v_a14b_4step_full_picture_v1": "1.3.0",
    "wan22_i2v_a14b_4step_full_picture_standard_v1": "1.2.0",
    "wan22_i2v_a14b_flf_v1": "1.3.0",
    "wan22_i2v_a14b_svi": "1.5.0",
}


def latest_spec_per_workflow(specs: list[Any]) -> list[Any]:
    """One selectable entry per workflow, ordered by workflow id.

    The entry is the version the owner pinned (:data:`OWNER_PICKER_VERSIONS`) when it is registered, else the newest
    ``approved`` version when the workflow has one, otherwise its newest registered version.  A newer experimental
    version (an eval-only candidate such as TI2V-5B 1.4.0) therefore never displaces the approved version the picker
    offers and recommends; it stays registered and reachable only by an explicit version plus the job's own opt-in.
    A version whose ``backend_defaults`` say ``picker_default: false`` (LIM-LONG: Animate-2 1.4.0 and TI2V-5B 1.5.0)
    is opt-in in the same way when the workflow has no approved version and the owner has not pinned it: it never
    displaces an older one as the picker's version, so the default version and the default length of a driver stay
    what they were.  A workflow whose ``backend_defaults`` say ``sequence_only: true`` (ANIM-LONG: the continuation
    segment of a whole-driver clip) is left out altogether: it runs only as a later segment of a sequence and is never
    listed.  Older versions stay registered so existing jobs replay against their exact pinned revision."""

    def rank(spec: Any) -> tuple[bool, bool, bool, tuple[Any, ...]]:
        defaults = getattr(spec, "backend_defaults", None)
        opt_in_only = isinstance(defaults, dict) and defaults.get("picker_default") is False
        return (
            OWNER_PICKER_VERSIONS.get(spec.workflow_id) == spec.workflow_version,
            spec.governance_state == WORKFLOW_GOVERNANCE_APPROVED,
            not opt_in_only,
            _version_key(spec.workflow_version),
        )

    latest: dict[str, Any] = {}
    for spec in specs:
        defaults = getattr(spec, "backend_defaults", None)
        if isinstance(defaults, dict) and defaults.get("sequence_only") is True:
            continue  # ANIM-LONG: a later-segment workflow is never listed, offered or chosen for a task
        current = latest.get(spec.workflow_id)
        if current is None or rank(spec) > rank(current):
            latest[spec.workflow_id] = spec
    return [latest[workflow_id] for workflow_id in sorted(latest)]


def build_default_workflow_registry() -> WorkflowRegistry:
    registry = WorkflowRegistry()
    for spec in build_builtin_workflow_specs():
        registry.register(spec)
    return registry


__all__ = [
    "RETIRED_WORKFLOW_IDS",
    "WorkflowLookupError",
    "WorkflowRegistry",
    "build_default_workflow_registry",
]
