"""Write canonical runs and owner ratings into the qualification ledger.

python -m tools.qualification.system840 record-run ...      one successful canonical-path run with its peaks
python -m tools.qualification.system840 record-outcome ...  the owner's PASS/keep/fail from a finished rating sitting

Each write re-derives the row's status, validates the whole ledger and refuses to save an invalid one.  A HOLD, NO-GO
or UNSUPPORTED row is a decision and keeps its status; so does an INCONCLUSIVE row that names holds.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from tools.qualification.system840 import ledger as ledger_mod
from tools.qualification.system840.statuses import NON_EXECUTABLE, EvidenceKind, Status

#: Identity keys new evidence is bound to, so a different model, workflow minor or profile does not inherit it.
BOUND_IDENTITY = ("workflow", "profile", "model_sha256")


class RecordRefused(ValueError):
    """The evidence was not written."""


@dataclass(frozen=True)
class Recorded:
    capability: str
    evidence_id: str
    status: Status
    has_run: bool
    has_pass: bool
    changed: bool

    def message(self) -> str:
        verb = "recorded" if self.changed else "already recorded"
        yes_no = ("missing", "present")
        text = (
            f"{self.capability}: {verb} as {self.evidence_id}; canonical run with peaks {yes_no[self.has_run]}, "
            f"owner PASS/keep {yes_no[self.has_pass]}; status {self.status.value}"
        )
        if self.has_run and self.has_pass and self.status != Status.USABLE:
            text += " (the bar is met but the row's recorded decision stands)"
        return text


def bound_identity(identity: Mapping[str, Any]) -> dict[str, Any]:
    return {k: identity[k] for k in BOUND_IDENTITY if identity.get(k)}


def add_evidence(
    capability_id: str,
    item: Mapping[str, Any],
    *,
    ledger_path: Path | None = None,
    repo_root: Path = ledger_mod.REPO_ROOT,
) -> Recorded:
    """Append one evidence item (without ``id``) to a row, re-derive its status and save."""

    path = Path(ledger_path or ledger_mod.LEDGER_PATH)
    raw = path.read_bytes()
    document = json.loads(raw)
    rows = {c["id"]: c for c in document["capabilities"]}
    row = rows.get(capability_id)
    if row is None:
        raise RecordRefused(f"no capability {capability_id} in the ledger")
    for existing in row["evidence"]:
        if {k: v for k, v in existing.items() if k != "id"} == dict(item):
            return _result(row, existing["id"], changed=False)
    before = set(ledger_mod.validate_ledger(ledger_mod.Ledger(document), repo_root=repo_root))
    evidence_id = _next_id(row["evidence"])
    row["evidence"].append({"id": evidence_id, **item})
    entry = ledger_mod.Entry(row)
    if entry.status not in NON_EXECUTABLE:
        derived = ledger_mod.derive_status(entry)
        if entry.status != Status.INCONCLUSIVE or (
            derived == Status.USABLE and not row.get("holds")
        ):
            row["status"] = derived.value
    new = [
        p
        for p in ledger_mod.validate_ledger(ledger_mod.Ledger(document), repo_root=repo_root)
        if p not in before
    ]
    if new:
        raise RecordRefused("; ".join(new))
    _save(path, document, newline="\r\n" if b"\r\n" in raw else "\n")
    return _result(row, evidence_id, changed=True)


def run_evidence(
    *,
    claim: str,
    source: str,
    exact_source: str,
    on: str,
    vram_peak_gb: float,
    ram_peak_gb: float | None = None,
    ram_free_min_gb: float | None = None,
    surface: str | None = None,
    result: str = "PASS",
    applies_to: Mapping[str, Any],
) -> dict[str, Any]:
    peaks: dict[str, float] = {ledger_mod.VRAM_PEAK: vram_peak_gb}
    if ram_peak_gb is not None:
        peaks["ram_peak_gb"] = ram_peak_gb
    if ram_free_min_gb is not None:
        peaks["ram_free_min_gb"] = ram_free_min_gb
    item: dict[str, Any] = {
        "kind": EvidenceKind.PRODUCTION_WORKFLOW.value,
        "claim": claim,
        "source": source,
        "date": _iso(on),
        "exact_source": exact_source,
        "result": result,
        "peaks": peaks,
        "applies_to": dict(applies_to),
    }
    if surface:
        item["surface"] = surface
    if not ledger_mod.has_peaks(item):
        raise RecordRefused("a run needs a positive VRAM peak and a positive host-RAM figure")
    return item


def rating_evidence(
    *,
    sitting_id: str,
    verdict: str,
    rated_by: str,
    claim: str,
    folder: Path,
    applies_to: Mapping[str, Any],
    on: str | None = None,
) -> dict[str, Any]:
    """An ``owner_rating`` item, only for a registered sitting whose answers have come back."""

    from src.video.video_eval_rating_task import (
        OutcomeRefused,
        load_rating_specs,
        sitting_outcome,
    )
    from tools.review_gateway_rating import sitting_status

    folder = Path(folder)
    spec = next(
        (s for _p, s, _e in load_rating_specs(folder) if s and s.task_id == sitting_id), None
    )
    if spec is None:
        raise RecordRefused(f"no registered rating sitting {sitting_id}")
    status = sitting_status(folder, sitting_id)
    if status != "done":
        raise RecordRefused(f"sitting {sitting_id} is not finished ({status})")
    if on is None:
        stamp = (folder / "state" / f"{sitting_id}.json").stat().st_mtime
        on = date.fromtimestamp(stamp).isoformat()
    item: dict[str, Any] = {
        "kind": EvidenceKind.OWNER_RATING.value,
        "claim": claim,
        "source": f"sitting:{sitting_id}",
        "date": _iso(on),
        "verdict": verdict,
        "rated_by": rated_by,
        "sitting_id": sitting_id,
        "applies_to": dict(applies_to),
    }
    try:
        item["result_sha256"] = sitting_outcome(spec)["result_sha256"]
    except OutcomeRefused:
        pass  # per-picture rankings and unkeyed sittings have no outcome document; the sitting id is the record
    return item


def record_batch(
    packet: Mapping[str, Any],
    *,
    folder: Path,
    ledger_path: Path | None = None,
    repo_root: Path = ledger_mod.REPO_ROOT,
) -> list[Recorded]:
    """IG-7: write one rated idle batch: its owner rating, and its run when the app's commit and peaks are known."""

    path = Path(ledger_path or ledger_mod.LEDGER_PATH)
    capability = str(packet["capability"])
    entry = ledger_mod.load_ledger(path).get(capability)
    if entry is None:
        raise RecordRefused(f"no capability {capability} in the ledger")
    identity = bound_identity(entry.identity)
    count = len(packet["job_ids"])
    rating = rating_evidence(
        sitting_id=str(packet["sitting_id"]),
        verdict=str(packet["verdict"]),
        rated_by=str(packet["rated_by"]),
        claim=f"Idle batch of {count} job(s): owner verdict {packet['verdict']}",
        folder=folder,
        applies_to=identity,
        on=str(packet["rated_on"]),
    )
    items = []
    peaks = packet.get("peaks") or {}
    vram, ram = peaks.get("peak_vram_mib"), peaks.get("peak_ram_mib")
    if peaks.get("app_commit") and vram and ram:
        items.append(
            run_evidence(
                claim=f"Idle batch of {count} job(s) completed on the queue; machine-wide peaks",
                source=f"record:inbox-batch {packet['batch_id']}",
                exact_source=str(peaks["app_commit"]),
                on=str(packet["rated_on"]),
                vram_peak_gb=round(vram / 1024, 2),
                ram_peak_gb=round(ram / 1024, 2),
                applies_to=identity,
            )
        )
    return [
        add_evidence(capability, item, ledger_path=path, repo_root=repo_root)
        for item in [*items, rating]
    ]


def _iso(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise RecordRefused(f"{value!r} is not a YYYY-MM-DD date") from None


def _next_id(evidence: list[dict[str, Any]]) -> str:
    used = [int(e["id"][1:]) for e in evidence if str(e.get("id", ""))[1:].isdigit()]
    return f"e{max(used, default=0) + 1}"


def _result(row: dict[str, Any], evidence_id: str, *, changed: bool) -> Recorded:
    entry = ledger_mod.Entry(row)
    run, kept = ledger_mod.usable_bar(entry)
    return Recorded(entry.id, evidence_id, entry.status, run, kept, changed)


def _save(path: Path, document: Mapping[str, Any], *, newline: str) -> None:
    text = json.dumps(document, indent=2, ensure_ascii=True) + "\n"
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(text.replace("\n", newline).encode("ascii"))
    temp.replace(path)
