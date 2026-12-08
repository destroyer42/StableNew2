"""The source-backed capability/qualification ledger: load, validate, derive status, reconcile with live code.

``ledger.v1.json`` records, per capability: identity, reachability, evidence (offline, standalone feasibility, production
workflow, owner decision, owner rating), the resource/quality/integration qualification, current governance, holds, the
next smallest admissible test and the provenance of every claim.  The rules below make the ledger refuse the inferences
the campaign forbids: a status is derived from recorded evidence (never from merged source, green CI or a decodable
artifact) and evidence for a different model/workflow/runtime identity does not count (a patch-version bump is the same
identity).  USABLE is the owner's one bar: a canonical-path run with VRAM and host-RAM peaks, from a verified source,
plus the owner's PASS or keep with who rated it and the sitting id (the newest rating decides).  Runs and ratings are
written by ``record.py``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.operator_journey.workspace import REPO_ROOT
from tools.qualification.system840.arms import ARM_BY_ID, ARMS
from tools.qualification.system840.statuses import (
    NON_EXECUTABLE,
    Confidence,
    EvidenceKind,
    Status,
)

LEDGER_PATH = Path(__file__).with_name("ledger.v1.json")
SCHEMA = "stablenew.qual-system-840.ledger.v1"
DIMENSIONS = ("resource", "quality", "integration")
#: Dimension values the ledger may record.
DIMENSION_STATUSES = frozenset(
    {
        Status.PARTIALLY_QUALIFIED,
        Status.FEASIBLE,
        Status.INCONCLUSIVE,
        Status.NOT_TESTED,
        Status.NO_GO,
    }
)
#: Declared statuses that are decisions rather than derivations from the dimensions.
OVERRIDES = frozenset({Status.HOLD, Status.NO_GO, Status.UNSUPPORTED, Status.INCONCLUSIVE})
UNVERIFIED_PREFIX = "unverified"
#: Owner verdicts an ``owner_rating`` may record; only the first two meet the usable bar.
OWNER_PASSES = ("PASS", "KEEP")
OWNER_VERDICTS = (*OWNER_PASSES, "FAIL")
#: A canonical run records ``peaks``: the VRAM peak and one of the two host-RAM figures, in GB as its record states.
VRAM_PEAK = "vram_peak_gb"
RAM_FIGURES = ("ram_peak_gb", "ram_free_min_gb")
#: Evidence sources that are not repository files (a rating sitting, a job id, a record kept outside the repo).
EXTERNAL_SOURCES = ("sitting:", "job:", "record:")
#: ``X.Y.Z`` and a commit hash that follows it; both are dropped when identities are compared.
_PATCH_VERSION = re.compile(r"(?<![\d.])(\d+\.\d+)\.\d+(?:\s+[0-9a-f]{7,40}\b)?(?![\d.])")


@dataclass(frozen=True)
class Entry:
    data: dict[str, Any]

    @property
    def id(self) -> str:
        return str(self.data["id"])

    @property
    def arm(self) -> str:
        return str(self.data["arm_id"])

    @property
    def status(self) -> Status:
        return Status(self.data["status"])

    @property
    def identity(self) -> dict[str, Any]:
        return dict(self.data.get("identity") or {})

    @property
    def evidence(self) -> list[dict[str, Any]]:
        return list(self.data.get("evidence") or [])

    def dimension(self, name: str) -> Status:
        return Status(self.data["qualification"][name])


class Ledger:
    def __init__(self, document: Mapping[str, Any]) -> None:
        self.document = dict(document)
        self._entries = [Entry(dict(c)) for c in document.get("capabilities", [])]
        self._by_id = {e.id: e for e in self._entries}

    def __iter__(self) -> Iterator[Entry]:
        return iter(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, capability_id: str) -> Entry | None:
        return self._by_id.get(capability_id)

    def for_arm(self, arm_id: str) -> list[Entry]:
        return [e for e in self._entries if e.arm == arm_id]

    @property
    def standing_holds(self) -> dict[str, dict[str, Any]]:
        return {h["id"]: h for h in self.document.get("standing_holds", [])}


def load_ledger(path: Path | str | None = None) -> Ledger:
    document = json.loads(Path(path or LEDGER_PATH).read_text(encoding="utf-8"))
    return Ledger(document)


# --------------------------------------------------------------------------------------------------------------------
# Evidence rules
# --------------------------------------------------------------------------------------------------------------------


def evidence_kind(item: Mapping[str, Any]) -> EvidenceKind:
    return EvidenceKind(item["kind"])


def without_patch(value: Any) -> Any:
    return _PATCH_VERSION.sub(r"\1", value) if isinstance(value, str) else value


def evidence_applies(item: Mapping[str, Any], identity: Mapping[str, Any]) -> bool:
    """Evidence counts only for the identity it was taken on (model, workflow, runtime, profile...), any patch of it."""

    return all(
        without_patch(identity.get(key)) == without_patch(value)
        for key, value in (item.get("applies_to") or {}).items()
    )


def is_verified_source(item: Mapping[str, Any]) -> bool:
    exact = str(item.get("exact_source") or "")
    return bool(exact) and not exact.lower().startswith(UNVERIFIED_PREFIX)


def is_failed_attempt(item: Mapping[str, Any]) -> bool:
    """A recorded attempt that ended NO-GO or FAIL: it is history, never evidence that the workflow works."""

    result = str(item.get("result") or "").upper().replace("_", "-")
    return "NO-GO" in result or "FAIL" in result


def applicable_physical(entry: Entry) -> list[dict[str, Any]]:
    return [
        e
        for e in entry.evidence
        if evidence_kind(e).physical and evidence_applies(e, entry.identity)
    ]


def has_peaks(item: Mapping[str, Any]) -> bool:
    peaks = item.get("peaks") or {}
    return _positive(peaks.get(VRAM_PEAK)) and any(_positive(peaks.get(k)) for k in RAM_FIGURES)


def _positive(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def is_canonical_run(item: Mapping[str, Any]) -> bool:
    """A successful canonical-path run from a verified source that recorded VRAM and host-RAM peaks."""

    return (
        evidence_kind(item) == EvidenceKind.PRODUCTION_WORKFLOW
        and is_verified_source(item)
        and not is_failed_attempt(item)
        and has_peaks(item)
    )


def is_owner_pass(item: Mapping[str, Any]) -> bool:
    return (
        evidence_kind(item) == EvidenceKind.OWNER_RATING
        and item.get("verdict") in OWNER_PASSES
        and bool(item.get("rated_by"))
        and bool(item.get("sitting_id"))
    )


def latest_rating_passes(evidence: list[Mapping[str, Any]]) -> bool:
    """The newest owner rating by date decides; a FAIL on that date beats a PASS or keep on it."""

    ratings = [e for e in evidence if evidence_kind(e) == EvidenceKind.OWNER_RATING]
    if not ratings:
        return False
    newest = max(str(e.get("date", "")) for e in ratings)
    deciding = [e for e in ratings if str(e.get("date", "")) == newest]
    return all(e.get("verdict") != "FAIL" for e in deciding) and any(map(is_owner_pass, deciding))


def usable_bar(entry: Entry) -> tuple[bool, bool]:
    """(a canonical run with peaks is on record, the latest owner rating is a PASS or keep), for the row's identity."""

    applicable = [e for e in entry.evidence if evidence_applies(e, entry.identity)]
    return any(map(is_canonical_run, applicable)), latest_rating_passes(applicable)


def derive_status(entry: Entry) -> Status:
    """The status the evidence supports (overrides are checked separately)."""

    run, kept = usable_bar(entry)
    if run and kept:
        return Status.USABLE
    if run or kept or any(entry.dimension(d) == Status.PARTIALLY_QUALIFIED for d in DIMENSIONS):
        return Status.PARTIALLY_QUALIFIED
    if applicable_physical(entry):
        return Status.FEASIBLE
    return Status.NOT_TESTED


# --------------------------------------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------------------------------------


def validate_ledger(
    ledger: Ledger, *, repo_root: Path = REPO_ROOT, check_paths: bool = True
) -> list[str]:
    """Completeness and consistency problems (empty means the ledger is valid)."""

    problems: list[str] = []
    document = ledger.document
    if document.get("schema") != SCHEMA:
        problems.append(f"ledger schema is not {SCHEMA}")
    holds = ledger.standing_holds
    seen: set[str] = set()
    for entry in ledger:
        cid, data = entry.id, entry.data
        if cid in seen:
            problems.append(f"{cid}: duplicate capability id")
        seen.add(cid)
        if entry.arm not in ARM_BY_ID:
            problems.append(f"{cid}: unknown arm {entry.arm}")
            continue
        if not cid.startswith(f"{entry.arm}."):
            problems.append(f"{cid}: id must start with its arm ({entry.arm}.)")
        for key in (
            "version",
            "title",
            "identity",
            "reachability",
            "evidence",
            "qualification",
            "status",
            "governance",
            "next_test",
            "confidence",
            "sources",
        ):
            if not data.get(key):
                problems.append(f"{cid}: {key} is required")
        try:
            Confidence(data.get("confidence"))
            status = entry.status
            dims = {d: entry.dimension(d) for d in DIMENSIONS}
        except (ValueError, KeyError) as exc:
            problems.append(f"{cid}: {exc}")
            continue
        for name, value in dims.items():
            if value not in DIMENSION_STATUSES:
                problems.append(f"{cid}: {name} may not be {value.value}")
        for item in entry.evidence:
            problems += _evidence_problems(cid, item)
        physical = applicable_physical(entry)
        for name, value in dims.items():
            if value in (Status.PARTIALLY_QUALIFIED, Status.FEASIBLE) and not physical:
                problems.append(
                    f"{cid}: {name} is {value.value} without applicable physical evidence"
                )
        # Status rules.
        if status in OVERRIDES:
            if status == Status.HOLD and not data.get("holds"):
                problems.append(f"{cid}: HOLD must name its holds")
            if status == Status.INCONCLUSIVE and not physical:
                problems.append(f"{cid}: INCONCLUSIVE needs a physical attempt on record")
            if status == Status.NO_GO and not entry.evidence:
                problems.append(f"{cid}: NO-GO needs evidence or a recorded decision")
        else:
            derived = derive_status(entry)
            if derived != status:
                problems.append(
                    f"{cid}: declared {status.value} but the evidence supports {derived.value}"
                )
        for hold_id in data.get("holds") or []:
            if hold_id not in holds:
                problems.append(f"{cid}: hold {hold_id} is not a standing hold")
        nxt = data.get("next_test") or {}
        if nxt.get("arm_id") not in ARM_BY_ID:
            problems.append(f"{cid}: next_test names an unknown arm")
        if (
            status in NON_EXECUTABLE
            and nxt.get("admissible")
            and nxt.get("needs_owner_authorization")
        ):
            problems.append(
                f"{cid}: a {status.value} capability cannot have an authorizable next test"
            )
        if check_paths:
            problems += _path_problems(cid, entry, repo_root)
    for arm in ARMS:
        if not ledger.for_arm(arm.arm_id):
            problems.append(f"arm {arm.arm_id} has no capability in the ledger")
        for hold in arm.holds:
            if hold.hold_id not in holds:
                problems.append(
                    f"arm {arm.arm_id}: hold {hold.hold_id} is not a standing hold in the ledger"
                )
            for target in hold.targets:
                if ledger.get(target) is None:
                    problems.append(
                        f"arm {arm.arm_id}: hold {hold.hold_id} names unknown capability {target}"
                    )
    return problems


def _evidence_problems(cid: str, item: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    try:
        kind = evidence_kind(item)
    except ValueError:
        return [f"{cid}/{item.get('id')}: unknown evidence kind {item.get('kind')!r}"]
    for key in ("id", "claim", "source", "date"):
        if not item.get(key):
            problems.append(f"{cid}/{item.get('id')}: {key} is required")
    if kind.physical and not item.get("exact_source"):
        problems.append(
            f"{cid}/{item.get('id')}: physical evidence must record its exact source (SHA or location)"
        )
    if kind.physical and item.get("surface") not in (None, "gui", "driver"):
        problems.append(f"{cid}/{item.get('id')}: surface must be gui or driver")
    if "peaks" in item:
        peaks = item["peaks"]
        if kind != EvidenceKind.PRODUCTION_WORKFLOW or not has_peaks(item):
            problems.append(
                f"{cid}/{item.get('id')}: peaks belong to production-workflow evidence and need {VRAM_PEAK} and one of "
                f"{' / '.join(RAM_FIGURES)}"
            )
        elif set(peaks) - {VRAM_PEAK, *RAM_FIGURES}:
            problems.append(f"{cid}/{item.get('id')}: unknown peaks key")
    if kind == EvidenceKind.OWNER_RATING:
        for key in ("rated_by", "sitting_id"):
            if not item.get(key):
                problems.append(f"{cid}/{item.get('id')}: {key} is required")
        if item.get("verdict") not in OWNER_VERDICTS:
            problems.append(
                f"{cid}/{item.get('id')}: verdict must be one of {', '.join(OWNER_VERDICTS)}"
            )
    return problems


def _path_problems(cid: str, entry: Entry, repo_root: Path) -> list[str]:
    paths = list(entry.data.get("sources") or [])
    paths += [e["source"] for e in entry.evidence if e.get("source")]
    paths += list((entry.data.get("reachability") or {}).get("modules") or [])
    paths.append((entry.data.get("governance") or {}).get("source", ""))
    return [
        f"{cid}: cited path {p} does not exist"
        for p in sorted(set(paths))
        if p and not p.startswith(EXTERNAL_SOURCES) and not (repo_root / p).exists()
    ]


# --------------------------------------------------------------------------------------------------------------------
# Reconciliation with live code (current repository evidence outranks the recorded claims)
# --------------------------------------------------------------------------------------------------------------------


def _live_workflow_states() -> dict[tuple[str, str], dict[str, Any]]:
    from src.video.workflow_catalog import build_builtin_workflow_specs

    states: dict[tuple[str, str], dict[str, Any]] = {}
    for spec in build_builtin_workflow_specs():
        readiness = (spec.backend_defaults or {}).get("resource_readiness") or {}
        states[(spec.workflow_id, spec.workflow_version)] = {
            "governance": str(spec.governance_state),
            "qualification": readiness.get("qualification_status"),
        }
    return states


def _ai_registry(repo_root: Path) -> dict[str, dict[str, Any]]:
    path = repo_root / "config" / "ai_model_registry.json"
    return {
        m["model_id"]: m for m in json.loads(path.read_text(encoding="utf-8")).get("models", [])
    }


def reconcile_with_live(ledger: Ledger, *, repo_root: Path = REPO_ROOT) -> list[dict[str, str]]:
    """Differences between recorded claims and live catalog/registry state.  Live state wins; drift must be re-recorded."""

    drift: list[dict[str, str]] = []
    states = _live_workflow_states()
    registry = _ai_registry(repo_root)
    for entry in ledger:
        gov = str((entry.data.get("governance") or {}).get("state", "")).lower()
        claimed = (
            "approved"
            if gov.startswith("approved")
            else "experimental"
            if gov.startswith("experimental")
            else None
        )
        workflow = str(entry.identity.get("workflow") or "")
        if claimed and workflow:
            for ident, live in _workflow_selection(workflow, states):
                if live["governance"] != claimed:
                    drift.append(
                        {
                            "capability": entry.id,
                            "field": f"governance[{ident}]",
                            "recorded": claimed,
                            "live": live["governance"],
                        }
                    )
                if "not_qualified" in gov and live["qualification"] != "not_qualified":
                    drift.append(
                        {
                            "capability": entry.id,
                            "field": f"qualification[{ident}]",
                            "recorded": "not_qualified",
                            "live": str(live["qualification"]),
                        }
                    )
        model_id = entry.identity.get("model_id")
        if model_id:
            live_model = registry.get(str(model_id))
            if live_model is None:
                if str(model_id).startswith("qwen"):
                    drift.append(
                        {
                            "capability": entry.id,
                            "field": "registry",
                            "recorded": "present",
                            "live": "absent",
                        }
                    )
                continue
            # D18 (2026-11-13): the LFM3 candidates are registered (unqualified); their size and SHA-256 are still
            # compared below, so registration alone is no longer drift.
            if live_model.get("sha256") != entry.identity.get("model_sha256"):
                drift.append(
                    {
                        "capability": entry.id,
                        "field": "model_sha256",
                        "recorded": str(entry.identity.get("model_sha256")),
                        "live": str(live_model.get("sha256")),
                    }
                )
            if live_model.get("bytes") != entry.identity.get("size"):
                drift.append(
                    {
                        "capability": entry.id,
                        "field": "size",
                        "recorded": str(entry.identity.get("size")),
                        "live": str(live_model.get("bytes")),
                    }
                )
            if live_model.get("qualified") and entry.status != Status.USABLE:
                drift.append(
                    {
                        "capability": entry.id,
                        "field": "qualified",
                        "recorded": entry.status.value,
                        "live": "qualified=true",
                    }
                )
    return drift


def _workflow_selection(
    workflow: str, states: Mapping[tuple[str, str], dict[str, Any]]
) -> list[tuple[str, dict[str, Any]]]:
    """``id@v1|v2`` selects those versions of one workflow; ``idA|idB`` selects every version of each id."""

    if "@" in workflow:
        wid, versions = workflow.split("@", 1)
        wanted = set(versions.split("|"))
        return [(f"{k[0]}@{k[1]}", v) for k, v in states.items() if k[0] == wid and k[1] in wanted]
    ids = set(workflow.split("|"))
    return [(f"{k[0]}@{k[1]}", v) for k, v in states.items() if k[0] in ids]


def summarize(ledger: Ledger) -> dict[str, Any]:
    by_status: dict[str, int] = {}
    by_arm: dict[str, dict[str, int]] = {}
    for entry in ledger:
        by_status[entry.status.value] = by_status.get(entry.status.value, 0) + 1
        arm = by_arm.setdefault(entry.arm, {})
        arm[entry.status.value] = arm.get(entry.status.value, 0) + 1
    return {"capabilities": len(ledger), "by_status": by_status, "by_arm": by_arm}


def usable_line(ledger: Ledger) -> str:
    """The one-line count STATUS.md quotes verbatim."""

    counts = summarize(ledger)["by_status"]
    rest = ", ".join(
        f"{counts[s.value]} {s.value}" for s in Status if s != Status.USABLE and counts.get(s.value)
    )
    return f"Qualification ledger: {counts.get(Status.USABLE.value, 0)} of {len(ledger)} capabilities USABLE ({rest})."
