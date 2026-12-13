"""Not-tested capabilities as idle-GPU batch files (AUDIT-20B).

For every ledger row marked NOT TESTED this writes either a batch file for the idle-GPU inbox, carrying the row's id as
its ``capability`` so a rated result can be credited to that row, or one line saying why the row cannot be expressed
with the inbox's intent kinds yet. It also prints the capability count by status (a report only; nothing is capped).

It queues nothing: files go to ``--out``, never the live inbox. Placing one in the inbox starts GPU work when the queue
is empty, so that step is the owner's.

    python -m tools.qualification.system840.batches --out DIR [--source IMAGE --source-root FOLDER] [--prompt TEXT]
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.batch_inbox.reasons import BatchRejected
from src.app.batch_inbox.schema import BATCH_SUFFIX, INTENT_VIDEO_WORKFLOW
from src.app.batch_inbox.store import default_inbox_root
from tools.acceptance.inbox_batch import build_batch, check_batch, encode_batch
from tools.qualification.system840.ledger import Entry, Ledger, load_ledger, summarize
from tools.qualification.system840.statuses import Status

CREATED_BY = "tools.qualification.system840.batches"
REPORT_NAME = "report.txt"
DEFAULT_PROMPT = (
    "The subject breathes and turns their head slightly, natural motion, steady camera."
)

_NO_IMAGE_EDIT = "image_recipe has no mask or canvas field"
_NO_CONTROLNET = "image_recipe has no ControlNet unit or control map field"
_HISTORY_ACTION = "it is a Job History action, not a request any intent kind makes"
_NO_SVD = "video_workflow runs only catalog workflows, and no intent kind runs native SVD"
_NO_AI = "AI Assist runs a model in a CPU child; no intent kind runs one"

#: Why a row cannot be a batch yet. A row absent here and not a workflow version gets ``NO_RECIPE``.
REASONS: dict[str, str] = {
    "IMG-Q2.controlnet-canny": _NO_CONTROLNET,
    "IMG-Q2.controlnet-depth": _NO_CONTROLNET,
    "IMG-Q2.reference-map-creation": "map creation is a CPU dialog action; no intent kind makes a map",
    "IMG-Q3.masked-inpaint": _NO_IMAGE_EDIT,
    "IMG-Q3.outpaint": _NO_IMAGE_EDIT,
    "IMG-Q3.original-pixel-preservation": _NO_IMAGE_EDIT,
    "IMG-Q3.regenerate-with-changes": _HISTORY_ACTION,
    "IMG-Q3.compare-with-parent": _HISTORY_ACTION,
    "IMG-Q3.replay-and-provenance": _HISTORY_ACTION,
    "VID-Q1.svd-xt-native": _NO_SVD,
    "VID-Q1.svd-rife-smoothing": f"its next test smooths an SVD clip; {_NO_SVD}",
    "VID-Q1.svd-loop-export": _NO_SVD,
    "VID-Q2.motion-library": "it is an offline panel action; there is nothing to queue",
    "VID-Q5.make-video": (
        "the row is the Make Video handoff; a video_workflow intent enters at the builder and skips it"
    ),
    "VID-Q5.prepare-motion-source": "it is an offline preparation step; no intent kind runs it",
    "VID-Q5.playback-and-history": "it is checked by playing a clip in the app; there is nothing to queue",
    "VID-Q5.movie-clips-assembly": "no intent kind queues a movie_assembly job",
    "VID-Q5.storyboard-save-reopen": "no intent kind takes a storyboard or a sequence",
    "VID-Q5.eval-kit-and-ratings": (
        "its next test reports on an already finished clip; eval_suite_run would render new ones"
    ),
    "AI-Q1.qwen3.5-9b-q4_k_m-unsloth": _NO_AI,
    "AI-Q1.qwen3.5-9b-q5_k_m-unsloth": _NO_AI,
    "AI-Q1.qwen3.5-4b-q8_0-unsloth": _NO_AI,
    "AI-Q1.qwen3.5-4b-q4_k_m-unsloth": _NO_AI,
    "AI-Q1.lfm3-1.7b-q4_k_m-liquidai": _NO_AI,
    "AI-Q1.lfm3-1.7b-q8_0-liquidai": _NO_AI,
    "AI-Q2.prompt-suggest-integration": _NO_AI,
    "AI-Q3.sam21-small": _NO_AI,
    "AI-Q3.florence2-base-ft": _NO_AI,
}
NO_RECIPE = "no batch recipe is defined for this row yet"
NEEDS_SOURCE = "needs a source image: pass --source IMAGE and --source-root FOLDER"


@dataclass(frozen=True)
class Row:
    """One not-tested row: the batch to write, or the reason there is none."""

    capability: str
    batch: dict[str, Any] | None = None
    reason: str = ""
    needs_owner_ok: bool = False


def workflow_of(entry: Entry) -> tuple[str, str] | None:
    """``(id, version)`` when the row *is* one workflow version (it pins the spec), not a feature that uses one."""

    identity = entry.identity
    workflow, _, version = str(identity.get("workflow") or "").partition("@")
    if not identity.get("spec_sha256") or not workflow or not version or "|" in version:
        return None
    return workflow, version


def batch_id_for(capability: str, intent: dict[str, Any]) -> str:
    """The same row and request give the same id (the app's no-op); a changed request gives a new one."""

    content = json.dumps(intent, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return f"{capability.lower()[:55].rstrip('.-_')}-{hashlib.sha256(content).hexdigest()[:8]}"


def plan_row(entry: Entry, *, source: str, source_roots: Sequence[str], prompt: str) -> Row:
    """The batch for one row, checked by the inbox's own validator, or why there is none."""

    workflow = workflow_of(entry)
    if workflow is None:
        return Row(entry.id, reason=REASONS.get(entry.id, NO_RECIPE))
    next_test = entry.data.get("next_test") or {}
    if not next_test.get("admissible"):
        return Row(entry.id, reason="the ledger says its next test is not admissible yet")
    if not source:
        return Row(entry.id, reason=NEEDS_SOURCE)
    name, version = workflow
    intent = {
        "kind": INTENT_VIDEO_WORKFLOW,
        "workflow": name,
        "version": version,
        "fields": {"prompt": prompt},
        "sources": [source],
    }
    batch = build_batch(
        batch_id=batch_id_for(entry.id, intent),
        label=f"Qualify {entry.id}"[:120],
        reason=f"{entry.id} is not tested in the capability ledger; rate the clip to credit that row.",
        created_by=CREATED_BY,
        intents=[intent],
        review={"kind": "rating", "sitting": "scores"},
        supports=f"workflow:{name}@{version}",
        capability=entry.id,
    )
    try:
        check_batch(batch, source_roots)
    except BatchRejected as refused:
        return Row(entry.id, reason=f"the inbox would refuse it: {refused}")
    return Row(
        entry.id, batch=batch, needs_owner_ok=bool(next_test.get("needs_owner_authorization"))
    )


def plan_rows(
    ledger: Ledger, *, source: str = "", source_roots: Sequence[str] = (), prompt: str
) -> list[Row]:
    return [
        plan_row(entry, source=source, source_roots=source_roots, prompt=prompt)
        for entry in ledger
        if entry.status == Status.NOT_TESTED
    ]


def count_lines(ledger: Ledger) -> list[str]:
    counts = summarize(ledger)["by_status"]
    return [f"Capabilities by state ({len(ledger)} in all):"] + [
        f"  {status.value}: {counts.get(status.value, 0)}" for status in Status
    ]


def write_rows(rows: Sequence[Row], out: Path) -> list[str]:
    """Write each batch into ``out`` and return one line per row."""

    out.mkdir(parents=True, exist_ok=True)
    lines = []
    for row in rows:
        if row.batch is None:
            lines.append(f"{row.capability}: {row.reason}")
            continue
        name = f"{row.batch['batch_id']}{BATCH_SUFFIX}"
        (out / name).write_bytes(encode_batch(row.batch))
        note = " (the ledger asks for your OK; placing the file gives it)"
        lines.append(f"{row.capability}: wrote {name}{note if row.needs_owner_ok else ''}")
    return lines


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.qualification.system840.batches",
        description="Write idle-GPU batch files for the not-tested capabilities. Queues nothing.",
    )
    parser.add_argument("--out", required=True, help="folder to write into; never the live inbox")
    parser.add_argument("--source", default="", help="source image for video workflow rows")
    parser.add_argument(
        "--source-root",
        action="append",
        default=[],
        help="a folder the app accepts sources from (its output folder by default); repeatable",
    )
    parser.add_argument("--prompt", default=DEFAULT_PROMPT, help="motion prompt for video rows")
    parser.add_argument("--ledger", help="ledger file (default: the committed one)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if bool(args.source) != bool(args.source_root):
        parser.error("--source and --source-root go together")
    out = Path(args.out).resolve()
    if out.is_relative_to(default_inbox_root().resolve()):
        parser.error("--out is inside the live inbox; write elsewhere and move a file in yourself")
    ledger = load_ledger(args.ledger)
    rows = plan_rows(
        ledger,
        source=str(Path(args.source).absolute()) if args.source else "",
        source_roots=[str(Path(root).absolute()) for root in args.source_root],
        prompt=args.prompt,
    )
    written = sum(row.batch is not None for row in rows)
    report = [
        *count_lines(ledger),
        "",
        f"Not tested: {len(rows)}; batch files written: {written}. Nothing was queued.",
        *write_rows(rows, out),
    ]
    (out / REPORT_NAME).write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
