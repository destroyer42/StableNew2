"""Operator verdicts on compatibility probes (MEC-902) and the explicit classification they may lead to.

A verdict records what the operator saw after reviewing a probe: whether the checkpoint runs here, which lineage it
looks like, and which recipe was best. It is **advisory** (owner decision D3): it is shown in the Model Evidence
Catalog and never changes a model policy, family, recommendation, Apply or profile by itself.

A recorded verdict is the probe's rating (owner, 2026-12-08): ``recorded_for`` says whether one covers an
experiment. There is one verdict per checkpoint, from the desk or the phone (``probe_rating``), and the newer one
replaces the older; replaced notes are kept under ``history/``.

Classification is a separate explicit decision. ``classification_sidecar`` builds a ``.civitai.info``-style sidecar
whose ``baseModel`` label the existing registry family evidence already reads. It is written only when the checkpoint
has no sidecar at all (never overwriting Civitai's or anyone else's), after the operator confirms the exact path, and
it carries a provenance block saying StableNew wrote it at the operator's request.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.learning.compatibility_probe import STUDY_TYPE
from src.utils.atomic_io import atomic_write_text

CONTRACT = "stablenew_probe_verdict/1"
SIDECAR_CONTRACT = "stablenew_operator_classification/1"

RUNS_YES, RUNS_ARTIFACTS, RUNS_NO = "works", "works_with_artifacts", "does_not_work"
RUNS_LABELS = {
    RUNS_YES: "Works",
    RUNS_ARTIFACTS: "Works, with artifacts",
    RUNS_NO: "Does not work here",
}
#: Lineage -> (display label, ``baseModel`` label the registry family evidence maps to the right family).
LINEAGES: dict[str, tuple[str, str]] = {
    "unknown": ("Not sure", ""),
    "sd15": ("SD 1.5", "SD 1.5"),
    "sd2": ("SD 2.x", "SD 2.1"),
    "sdxl": ("SDXL", "SDXL 1.0"),
    "pony": ("Pony (SDXL-based)", "SDXL 1.0 (Pony)"),
    "illustrious": ("Illustrious (SDXL-based)", "SDXL 1.0 (Illustrious)"),
    "sdxl_turbo": ("SDXL Turbo", "SDXL Turbo"),
    "sdxl_lightning": ("SDXL Lightning / Hyper", "SDXL Lightning"),
    "flux": ("Flux", "Flux.1 D"),
}
_SHA = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class ProbeVerdict:
    sha256: str
    model: str
    runs: str
    lineage: str = "unknown"
    best_recipe: str = ""
    notes: str = ""
    probe_ids: tuple[str, ...] = ()
    recorded_at: str = ""

    def validate(self) -> None:
        if not _SHA.fullmatch(self.sha256):
            raise ValueError("A verdict needs the checkpoint's verified SHA-256.")
        if self.runs not in RUNS_LABELS:
            raise ValueError("Choose whether the checkpoint works.")
        if self.lineage not in LINEAGES:
            raise ValueError("Unknown lineage.")
        if len(self.notes) > 4000 or len(self.best_recipe) > 400:
            raise ValueError("Notes are limited to 4000 characters.")

    def to_dict(self) -> dict[str, Any]:
        return {"contract": CONTRACT, **asdict(self), "probe_ids": list(self.probe_ids)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ProbeVerdict:
        if data.get("contract") != CONTRACT:
            raise ValueError("Unsupported verdict document")
        verdict = cls(
            sha256=str(data["sha256"]),
            model=str(data.get("model") or ""),
            runs=str(data["runs"]),
            lineage=str(data.get("lineage") or "unknown"),
            best_recipe=str(data.get("best_recipe") or ""),
            notes=str(data.get("notes") or ""),
            probe_ids=tuple(str(item) for item in data.get("probe_ids") or ()),
            recorded_at=str(data.get("recorded_at") or ""),
        )
        verdict.validate()
        return verdict

    def describe(self) -> list[str]:
        lines = [
            f"{RUNS_LABELS[self.runs]}; looks like {LINEAGES[self.lineage][0]}"
            + (f"; best recipe: {self.best_recipe}" if self.best_recipe else "")
            + (f" (recorded {self.recorded_at[:10]})" if self.recorded_at else "")
        ]
        if self.notes:
            lines.append("Notes: " + " ".join(self.notes.split()))
        return lines


def default_root() -> Path:
    from src.generation_profiles.evidence_catalog import operator_catalog_root

    return operator_catalog_root() / "verdicts"


class VerdictStore:
    """One JSON per checkpoint SHA-256; the latest verdict replaces the earlier one (atomic write).

    A replaced verdict whose notes the new one does not repeat is copied to ``history/`` first. ``load`` and
    ``load_all`` never read that folder.
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_root()

    def path_for(self, sha256: str) -> Path:
        if not _SHA.fullmatch(sha256 or ""):
            raise ValueError("Invalid checkpoint SHA-256")
        return self.root / f"{sha256}.json"

    def save(self, verdict: ProbeVerdict) -> ProbeVerdict:
        verdict.validate()
        if not verdict.recorded_at:
            verdict = ProbeVerdict(
                **{
                    **asdict(verdict),
                    "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
                }
            )
        self.root.mkdir(parents=True, exist_ok=True)
        self._keep_notes(verdict)
        atomic_write_text(
            self.path_for(verdict.sha256), json.dumps(verdict.to_dict(), indent=2, sort_keys=True)
        )
        return verdict

    def _keep_notes(self, verdict: ProbeVerdict) -> None:
        before = self.load(verdict.sha256)
        if before is None or not before.notes or before.notes == verdict.notes:
            return
        document = json.dumps(before.to_dict(), indent=2, sort_keys=True)
        digest = hashlib.sha256(document.encode("utf-8")).hexdigest()[:8]
        folder = self.root / "history"
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write_text(folder / f"{before.sha256}-{digest}.json", document)

    def stamp(self) -> tuple[tuple[str, int], ...]:
        """The recorded verdicts' names and write times, for a cache of what is derived from them."""
        found = []
        for path in sorted(self.root.glob("*.json")) if self.root.is_dir() else ():
            try:
                found.append((path.name, path.stat().st_mtime_ns))
            except OSError:
                continue
        return tuple(found)

    def load(self, sha256: str) -> ProbeVerdict | None:
        try:
            path = self.path_for(sha256)
            if not path.is_file():
                return None
            return ProbeVerdict.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def load_all(self) -> dict[str, ProbeVerdict]:
        result: dict[str, ProbeVerdict] = {}
        if not self.root.is_dir():
            return result
        for path in self.root.glob("*.json"):
            verdict = self.load(path.stem)
            if verdict is not None:
                result[verdict.sha256] = verdict
        return result


def probe_sha256(payload: Mapping[str, Any] | None) -> str:
    """The checkpoint a saved compatibility probe is about ("" for any other experiment)."""
    experiment = (payload or {}).get("current_experiment")
    metadata = experiment.get("metadata") if isinstance(experiment, Mapping) else None
    design = metadata.get(STUDY_TYPE) if isinstance(metadata, Mapping) else None
    sha256 = str(design.get("sha256") or "") if isinstance(design, Mapping) else ""
    return sha256 if _SHA.fullmatch(sha256) else ""


def recorded_for(
    payload: Mapping[str, Any] | None, store: VerdictStore | None = None
) -> ProbeVerdict | None:
    """The verdict that reviewed this probe experiment, else ``None``. A probe run after it is not covered."""
    sha256 = probe_sha256(payload)
    if not payload or not sha256:
        return None
    verdict = (store or VerdictStore()).load(sha256)
    experiment_id = str((payload.get("current_experiment") or {}).get("experiment_id") or "")
    return verdict if verdict is not None and experiment_id in verdict.probe_ids else None


def existing_sidecars(model_path: Path) -> list[Path]:
    """Every sidecar name the registry would read for this checkpoint that already exists."""
    candidates = (
        model_path.with_suffix(model_path.suffix + ".civitai.info"),
        model_path.with_name(f"{model_path.stem}.civitai.info"),
    )
    return [candidate for candidate in candidates if candidate.exists()]


def classification_sidecar(model_path: Path, verdict: ProbeVerdict) -> tuple[Path, dict[str, Any]]:
    """The sidecar path and document an explicit classification would write; raises if it must not be written."""
    verdict.validate()
    label = LINEAGES[verdict.lineage][1]
    if not label:
        raise ValueError("Choose the lineage the probe showed before classifying.")
    if verdict.runs == RUNS_NO:
        raise ValueError(
            "The verdict says this checkpoint does not work here; it is not classified."
        )
    present = existing_sidecars(model_path)
    if present:
        raise ValueError(
            f"{present[0].name} already exists. StableNew never overwrites a sidecar; edit it yourself if it is wrong."
        )
    document = {
        "baseModel": label,
        "stablenew_operator_classification": {
            "contract": SIDECAR_CONTRACT,
            "lineage": verdict.lineage,
            "sha256": verdict.sha256,
            "probe_ids": list(verdict.probe_ids),
            "best_recipe": verdict.best_recipe,
            "classified_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "note": (
                "Written by StableNew at the operator's explicit request after reviewing a compatibility "
                "probe. Not downloaded from Civitai. Delete this file to undo."
            ),
        },
    }
    return model_path.with_name(f"{model_path.stem}.civitai.info"), document


def write_classification(path: Path, document: Mapping[str, Any]) -> None:
    """Create the sidecar exclusively; a file that appeared meanwhile is never replaced."""
    with path.open("x", encoding="utf-8") as stream:
        json.dump(document, stream, indent=2, sort_keys=True)
