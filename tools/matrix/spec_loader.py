"""Load and validate the two spec files against their JSON schemas."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from tools.matrix.canonical import sha256_of

SPEC_DIR = Path(__file__).resolve().parent / "spec"


class SpecError(ValueError):
    """The spec files are invalid or disagree with each other."""


@dataclass(frozen=True)
class Spec:
    probes: dict[str, Any]
    families: dict[str, Any]

    @property
    def versions(self) -> dict[str, Any]:
        """Version numbers plus a content hash, so any edit to a spec changes the plan digest."""

        return {
            "probes": {"version": self.probes["version"], "sha256": sha256_of(self.probes)},
            "families": {"version": self.families["version"], "sha256": sha256_of(self.families)},
        }

    def family(self, family_id: str) -> dict[str, Any]:
        for family in self.families["families"]:
            if family["id"] == family_id:
                return family
        raise SpecError(f"unknown family {family_id!r}")


def _read_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SpecError(f"{path.name} is not a mapping")
    return data


def validate_against_schema(document: dict[str, Any], schema_path: Path) -> None:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(document), key=lambda e: list(e.path)
    )
    if errors:
        first = errors[0]
        where = "/".join(str(p) for p in first.path) or "(root)"
        raise SpecError(f"{schema_path.name}: {where}: {first.message}")


def check_cross_references(spec: Spec) -> None:
    """Probes name known families and decisions; ids are unique; every family has probes."""

    family_ids = [f["id"] for f in spec.families["families"]]
    if len(set(family_ids)) != len(family_ids):
        raise SpecError("duplicate family id")
    decisions = {d["id"] for d in spec.probes["owner_decisions"]}
    seen: set[str] = set()
    for probe in spec.probes["probes"]:
        if probe["id"] in seen:
            raise SpecError(f"duplicate probe id {probe['id']}")
        seen.add(probe["id"])
        if probe["id"] != f"{probe['family']}.{probe['feature']}":
            raise SpecError(f"probe id {probe['id']} must be family.feature")
        if probe["family"] not in family_ids:
            raise SpecError(f"probe {probe['id']} names unknown family {probe['family']}")
        for decision in probe["needs_owner_when"]:
            if decision != "ledger_hold" and decision not in decisions:
                raise SpecError(f"probe {probe['id']} names unknown owner decision {decision}")
    for family_id in family_ids:
        if not any(p["family"] == family_id for p in spec.probes["probes"]):
            raise SpecError(f"family {family_id} has no probes")


def load_spec(spec_dir: Path | None = None) -> Spec:
    directory = Path(spec_dir) if spec_dir else SPEC_DIR
    probes = _read_yaml(directory / "probes.v1.yaml")
    families = _read_yaml(directory / "families.v1.yaml")
    validate_against_schema(probes, SPEC_DIR / "probes.schema.json")
    validate_against_schema(families, SPEC_DIR / "families.schema.json")
    spec = Spec(probes=probes, families=families)
    check_cross_references(spec)
    return spec
