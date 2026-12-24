"""The offline capability probe: one outcome per cell (family x feature).

Outcomes, strongest first: ``refused`` (the product refuses it), ``needs_owner`` (an owner decision is open), ``missing``
(something needed is not installed), ``runnable``.  Only registries, policies, the ledger and a plain inventory are read.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from types import ModuleType
from typing import Any

from tools.matrix import product as default_product
from tools.matrix.inventory import Inventory
from tools.matrix.spec_loader import Spec, SpecError

REFUSED = "refused"
NEEDS_OWNER = "needs_owner"
MISSING = "missing"
RUNNABLE = "runnable"
OUTCOMES = (REFUSED, NEEDS_OWNER, MISSING, RUNNABLE)

#: The only words a cell's check state may take once runs exist (M3+).  "validated" is never one of them.
CHECK_STATES = ("ran_pass", "ran_fail")
USABLE = "USABLE"


@dataclass(frozen=True)
class CellResult:
    cell: str
    family: str
    feature: str
    outcome: str
    reason: str
    workflow_id: str = ""
    ledger_ids: tuple[str, ...] = ()
    ledger_status: dict[str, str] = field(default_factory=dict)
    validated: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ledger_ids"] = list(self.ledger_ids)
        return data


def ledger_statuses(ledger: Any) -> dict[str, str]:
    """``{row id: status word}`` read from the system840 ledger (read-only)."""

    return {entry.id: entry.status.value for entry in ledger}


def _ledger_view(
    probe: Mapping[str, Any], statuses: Mapping[str, str]
) -> tuple[tuple[str, ...], dict[str, str], bool]:
    ids = tuple(probe.get("ledger_ids", ()))
    seen = {i: statuses.get(i, "absent") for i in ids}
    validated = bool(ids) and all(s == USABLE for s in seen.values())
    return ids, seen, validated


def _open_decisions(spec: Spec, probe: Mapping[str, Any]) -> list[str]:
    open_ids = {d["id"] for d in spec.probes["owner_decisions"] if d["status"] == "open"}
    return [d for d in probe["needs_owner_when"] if d in open_ids]


def _video_candidates(feature: str, workflows: list[Any]) -> list[Any]:
    special = ("end_frame_video", "pose_video", "motion_paths")

    def plain(w: Any) -> bool:
        return not any(t in w.tags for t in special) and "audio" not in w.workflow_id

    if feature == "flf":
        found = [w for w in workflows if "end_frame_video" in w.tags]
    elif feature == "driver":
        found = [w for w in workflows if "pose_video" in w.tags]
    elif feature == "audio":
        found = [w for w in workflows if "audio" in w.workflow_id]
    elif feature == "seedvr2":  # the upscale reads the saved frames
        saving = [w for w in workflows if w.saves_frames]
        # A driven workflow stands in only when the family has no plain one (Animate-2).
        found = [w for w in saving if plain(w)] or [w for w in saving if "pose_video" in w.tags]
    else:  # i2v, lora, smooth, continue
        found = [w for w in workflows if plain(w)]
        if feature == "continue":
            found = [w for w in found if w.takes_length]
        if feature == "lora":  # a pinned helper is the only video LoRA an inbox intent can name
            found = [w for w in found if w.takes_helpers]
    return sorted(found, key=lambda w: (w.governance_state != "approved",))


def _result(
    probe: Mapping[str, Any],
    statuses: Mapping[str, str],
    outcome: str,
    reason: str,
    workflow: str = "",
) -> CellResult:
    ids, seen, validated = _ledger_view(probe, statuses)
    return CellResult(
        cell=probe["id"],
        family=probe["family"],
        feature=probe["feature"],
        outcome=outcome,
        reason=reason,
        workflow_id=workflow,
        ledger_ids=ids,
        ledger_status=seen,
        validated=validated,
    )


def _ledger_flags(
    probe: Mapping[str, Any], statuses: Mapping[str, str]
) -> tuple[list[str], list[str]]:
    no_go = [i for i in probe.get("ledger_ids", ()) if statuses.get(i) == "NO-GO"]
    hold = [i for i in probe.get("ledger_ids", ()) if statuses.get(i) == "HOLD"]
    return no_go, hold


LORA_MISSING = "no installed LoRA reports family {family}: ask Rob which LoRA to use"
LORA_UNKNOWABLE = (
    "the asset registry has no LoRA family {family}, so it cannot say which installed LoRA fits: "
    "ask Rob which LoRA to use"
)


def _absent_lora(inventory: Inventory, family: Mapping[str, Any], product: ModuleType) -> str:
    """Why no installed LoRA fits an image family, or ``""``."""

    name = family.get("lora_family")
    if inventory.of_kind("lora", name):
        return ""
    text = LORA_MISSING if name in product.known_lora_families() else LORA_UNKNOWABLE
    return text.format(family=name)


def _absent_video_files(inventory: Inventory, workflow: Any) -> list[str]:
    """The workflow's weights ComfyUI would not find: a pinned file must lie in the folder kind the inbox checks."""

    pinned = {name: folder for folder, name in workflow.pinned_files}
    gone = [
        name if inventory.comfy is None else f"{name} (models/{folder})"
        for name, folder in pinned.items()
        if not inventory.has_comfy_file(folder, name)
    ]
    return gone + [f for f in workflow.model_files if f not in pinned and not inventory.has_file(f)]


def probe_image_cell(
    spec: Spec,
    probe: Mapping[str, Any],
    inv: Inventory,
    statuses: Mapping[str, str],
    product: ModuleType,
    cache: dict[str, Any],
) -> CellResult:
    family = spec.family(probe["family"])
    if family["id"] not in cache:
        cache[family["id"]] = product.image_product(family["source"])
    prod = cache[family["id"]]
    feature = probe["feature"]
    refused_when = set(probe["refused_when"])
    no_go, hold = _ledger_flags(probe, statuses)

    if "profile_refusal" in refused_when and prod.refusal:
        return _result(probe, statuses, REFUSED, prod.refusal)
    if (
        feature in product.MODE_FEATURES
        and "mode_not_qualified" in refused_when
        and feature not in prod.modes
    ):
        return _result(
            probe,
            statuses,
            REFUSED,
            f"{prod.display_name} qualifies the modes {', '.join(prod.modes)}; {feature} is not one of them",
        )
    if feature in product.POLICY_FEATURES and "policy_unsupported" in refused_when:
        support, note = prod.features[feature]
        if support == "unsupported":
            return _result(
                probe,
                statuses,
                REFUSED,
                f"{prod.display_name}: {feature} is unsupported" + (f" ({note})" if note else ""),
            )
    if feature in product.EDIT_FEATURES and "edit_refused" in refused_when and prod.edits[feature]:
        return _result(probe, statuses, REFUSED, prod.edits[feature])
    if no_go and "ledger_no_go" in refused_when:
        return _result(probe, statuses, REFUSED, f"ledger NO-GO: {', '.join(no_go)}")

    owner = _open_decisions(spec, probe)
    if owner:
        return _result(probe, statuses, NEEDS_OWNER, "open owner decision: " + ", ".join(owner))
    if hold and "ledger_hold" in probe["needs_owner_when"]:
        return _result(probe, statuses, NEEDS_OWNER, f"ledger HOLD: {', '.join(hold)}")

    missing_when = set(probe["missing_when"])
    absent: list[str] = []
    if "profile_files_absent" in missing_when:
        absent += [f for f in prod.required_files if not inv.has_file(f)]
    if "checkpoint_family_absent" in missing_when and not inv.of_kind(
        "checkpoint", family.get("checkpoint_family")
    ):
        absent.append(f"a {family.get('checkpoint_family')} checkpoint")
    if "asset_kind_absent" in missing_when and not inv.of_kind(probe.get("needs_asset_kind", "")):
        absent.append(f"an installed {probe.get('needs_asset_kind')} model")
    if "lora_absent" in missing_when and (why := _absent_lora(inv, family, product)):
        absent.append(why)
    if absent:
        return _result(probe, statuses, MISSING, "not installed: " + "; ".join(absent))
    return _result(probe, statuses, RUNNABLE, "")


def probe_video_cell(
    spec: Spec,
    probe: Mapping[str, Any],
    inv: Inventory,
    statuses: Mapping[str, str],
    product: ModuleType,
    cache: dict[str, Any],
) -> CellResult:
    family = spec.family(probe["family"])
    if family["id"] not in cache:
        cache[family["id"]] = product.video_workflows(family["source"]["workflow_ids"])
    workflows = cache[family["id"]]
    candidates = _video_candidates(probe["feature"], workflows)
    refused_when = set(probe["refused_when"])
    no_go, hold = _ledger_flags(probe, statuses)

    owner = _open_decisions(spec, probe)
    if owner:
        return _result(probe, statuses, NEEDS_OWNER, "open owner decision: " + ", ".join(owner))
    if not candidates and "no_workflow_supports" in refused_when:
        return _result(
            probe,
            statuses,
            REFUSED,
            f"no registered {family['label']} workflow supports {probe['feature']}"
            + (" (a pinned helper LoRA)" if probe["feature"] == "lora" else ""),
        )
    if no_go and "ledger_no_go" in refused_when:
        return _result(probe, statuses, REFUSED, f"ledger NO-GO: {', '.join(no_go)}")
    if hold and "ledger_hold" in probe["needs_owner_when"]:
        return _result(probe, statuses, NEEDS_OWNER, f"ledger HOLD: {', '.join(hold)}")

    missing_when = set(probe["missing_when"])
    best: Any = None
    best_missing: list[str] = []
    for workflow in candidates:
        gone = _absent_video_files(inv, workflow) if "workflow_files_absent" in missing_when else []
        if best is None or len(gone) < len(best_missing):
            best, best_missing = workflow, gone
        if not gone:
            break
    absent = list(best_missing)
    if "lora_absent" in missing_when:
        absent += [f for f in product.helper_lora_files() if not inv.has_comfy_file("loras", f)]
    if absent:
        return _result(
            probe,
            statuses,
            MISSING,
            f"{best.workflow_id}: not installed: " + "; ".join(absent),
            best.workflow_id,
        )
    note = (
        " (experimental workflow: needs the per-job opt-in)"
        if best.governance_state != "approved"
        else ""
    )
    return _result(probe, statuses, RUNNABLE, note.strip(), best.workflow_id)


def check_registry_agreement(spec: Spec, product: ModuleType) -> None:
    """Every registered video workflow is claimed by one family or listed as excluded, and no id is claimed twice."""

    claimed: dict[str, str] = {}
    for family in spec.families["families"]:
        if family["kind"] != "video":
            continue
        for workflow_id in family["source"]["workflow_ids"]:
            if workflow_id in claimed:
                raise SpecError(
                    f"workflow {workflow_id} claimed by {claimed[workflow_id]} and {family['id']}"
                )
            claimed[workflow_id] = family["id"]
    registered = set(product.registered_workflow_ids())
    for workflow_id in claimed:
        if workflow_id not in registered:
            raise SpecError(
                f"families spec names workflow {workflow_id}, which the app's registry does not have"
            )
    left = registered - set(claimed) - set(spec.families["excluded_workflows"])
    if left:
        raise SpecError("registered workflows covered by no family: " + ", ".join(sorted(left)))


def run_probe(
    spec: Spec,
    inventory: Inventory,
    statuses: Mapping[str, str],
    product: ModuleType = default_product,
) -> list[CellResult]:
    check_registry_agreement(spec, product)
    cache: dict[str, Any] = {}
    results: list[CellResult] = []
    for probe in spec.probes["probes"]:
        kind = spec.family(probe["family"])["kind"]
        fn = probe_image_cell if kind == "image" else probe_video_cell
        results.append(fn(spec, probe, inventory, statuses, product, cache))
    return results
