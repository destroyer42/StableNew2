"""The plan: ordered runnable cells and a digest a later run can quote to prove which plan it ran."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tools.matrix.canonical import sha256_of
from tools.matrix.probe import RUNNABLE, CellResult
from tools.matrix.spec_loader import Spec

PLAN_SCHEMA = "matrix.plan"
PLAN_VERSION = 1


def main_sha(repo: Path | None = None) -> str:
    """The commit the plan was made against: ``origin/main`` when known, else HEAD, else ``unknown``."""

    for ref in ("origin/main", "HEAD"):
        try:
            out = subprocess.run(
                ["git", "rev-parse", ref],
                cwd=repo,
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        if out:
            return out
    return "unknown"


def plan_digest(
    spec: Spec,
    results: Sequence[CellResult],
    sha: str,
    intents: Sequence[dict[str, Any]] | None = None,
) -> str:
    """Without ``intents`` the digest is the M0 one; with them (M1) a changed intent or built job changes it."""

    document: dict[str, Any] = {
        "spec_versions": spec.versions,
        "probe_results": [r.to_dict() for r in results],
        "main_sha": sha,
    }
    if intents is not None:
        document["intents"] = list(intents)
    return sha256_of(document)


def build_plan(
    spec: Spec,
    results: Sequence[CellResult],
    sha: str,
    intents: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    runnable = [r for r in results if r.outcome == RUNNABLE]
    counts: dict[str, int] = {}
    for r in results:
        counts[r.outcome] = counts.get(r.outcome, 0) + 1
    by_cell = {i["intent"]["cell"]: i for i in intents or ()}
    plan = {
        "schema": PLAN_SCHEMA,
        "version": PLAN_VERSION,
        "main_sha": sha,
        "spec_versions": spec.versions,
        "counts": counts,
        "cells": [
            {
                "order": i + 1,
                "cell": r.cell,
                "family": r.family,
                "feature": r.feature,
                "workflow_id": r.workflow_id,
                **({"compiled": by_cell[r.cell]} if r.cell in by_cell else {}),
            }
            for i, r in enumerate(runnable)
        ],
        "digest": plan_digest(spec, results, sha, intents),
    }
    return plan
