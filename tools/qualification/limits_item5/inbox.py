"""Write the inbox-routed arms as one ``stablenew.batch-inbox.v1`` batch, and name the job ids it will become.

No new format: the batch is checked by the app's own validator (``parse_batch_bytes``) before it is written, and handed over the
way every writer does, ``<id>.batch.json.tmp`` then ``os.replace`` into ``incoming\\``. The job ids are the planner's own
(``inbox_job_id`` of the batch id, the file's digest and the intent's position), so ``--report`` reads results back by exact id,
never as "the newest N". Only the arms the inbox can carry are written; a direct arm is never put in a batch.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.app.batch_inbox.planning import inbox_job_id
from src.app.batch_inbox.schema import BATCH_SUFFIX, SCHEMA, BatchFile
from src.app.batch_inbox.validator import parse_batch_bytes
from tools.qualification.limits_item5 import plan as plan_mod

CREATED_BY = "tools.qualification.limits_item5"
AUTHORIZATION = {
    "kind": "standing_idle_gpu",
    "reference": "owner standing idle-GPU rule 2026-12-07",
}
LABEL = "LIMITS-AUDIT item 5 re-baseline"
REASON = "limit re-baseline: peaks, cold and warm times on the 48 GB host (V34, V35, I8, Q8)"


@dataclass(frozen=True)
class IntentRef:
    """Which plan run an intent of the batch is."""

    index: int
    arm: str
    run: str
    role: str
    seed: int


@dataclass
class BatchBuild:
    batch: dict[str, Any]
    refs: list[IntentRef]
    skipped: dict[str, str] = field(default_factory=dict)

    @property
    def batch_id(self) -> str:
        return str(self.batch["batch_id"])


def _intent(plan: Mapping[str, Any], arm: str, run: plan_mod.Run) -> dict[str, Any]:
    spec = plan["arms"][arm]
    fields = dict(spec["fields"])
    if spec["intent"] == "video_workflow":
        return {
            "kind": "video_workflow",
            "workflow": spec["workflow"],
            "version": spec["version"],
            "fields": {**fields, "seed": run.seed},
            "sources": [plan["bindings"]["sources"][spec["source"]]],
        }
    recipe = plan["bindings"]["recipes"][spec["binding"]]
    return {
        "kind": "image_recipe",
        "recipe": recipe["recipe"],
        "revision": recipe["revision"],
        "prompt": fields["prompt"],
        "seed": run.seed,
        "width": fields["width"],
        "height": fields["height"],
    }


def build_batch(
    plan: Mapping[str, Any], batch_id: str, arms: Sequence[str] | None = None
) -> BatchBuild:
    """The inbox arms in plan order, each arm's runs back to back. An arm that is unbound is left out with the reason."""

    chosen = [a for a in plan_mod.arms_of(plan, plan_mod.ROUTE_INBOX) if not arms or a in arms]
    intents: list[dict[str, Any]] = []
    refs: list[IntentRef] = []
    skipped: dict[str, str] = {}
    for arm in chosen:
        reason = plan_mod.unbound_reason(plan, arm)
        if reason:
            skipped[arm] = reason
            continue
        for run in plan_mod.runs_of(plan, arm):
            refs.append(IntentRef(len(intents), arm, run.label, run.role, run.seed))
            intents.append(_intent(plan, arm, run))
    batch = {
        "schema": SCHEMA,
        "batch_id": batch_id,
        "label": LABEL,
        "reason": REASON,
        "created_by": CREATED_BY,
        "authorization": dict(AUTHORIZATION),
        "plan_digest": "sha256:" + plan_mod.plan_digest(plan),
        "review": {"kind": "outputs"},
        "intents": intents,
    }
    return BatchBuild(batch, refs, skipped)


def source_roots(batch: Mapping[str, Any]) -> list[str]:
    """The folders the batch's source pictures sit in: the allow-list the validator needs to accept them."""

    roots: dict[str, None] = {}
    for intent in batch["intents"]:
        for source in intent.get("sources", []):
            roots[str(Path(source).parent)] = None
    return list(roots)


def encode(batch: Mapping[str, Any]) -> bytes:
    return json.dumps(batch, indent=2, ensure_ascii=True, sort_keys=True).encode("ascii") + b"\n"


def validate(batch: Mapping[str, Any], roots: Iterable[str] | None = None) -> BatchFile:
    """Run the app's validator over the encoded batch. Raises ``BatchRejected`` with its closed reason code."""

    return parse_batch_bytes(encode(batch), source_roots=list(roots or source_roots(batch)))


def write_batch(build: BatchBuild, incoming: Path, roots: Iterable[str] | None = None) -> BatchFile:
    """Validate, then hand over atomically. An empty batch (every arm unbound) is refused here, not left for the app."""

    if not build.batch["intents"]:
        raise ValueError("nothing to write: every inbox arm is unbound")
    checked = validate(build.batch, roots)
    incoming.mkdir(parents=True, exist_ok=True)
    final = incoming / f"{build.batch_id}{BATCH_SUFFIX}"
    if final.exists():
        raise FileExistsError(f"{final} already exists; use a new --batch-id")
    temp = final.with_name(final.name + ".tmp")
    temp.write_bytes(encode(build.batch))
    os.replace(temp, final)
    return checked


def job_ids(build: BatchBuild, checked: BatchFile) -> dict[str, IntentRef]:
    """Job id -> plan run, exactly as the planner will mint them (one record per intent here)."""

    return {inbox_job_id(checked.batch_id, checked.digest, ref.index, 0): ref for ref in build.refs}
