"""Stage V-A through the app's idle batch inbox: one batch of 12 ``video_workflow`` intents, read back by job id.

The pattern is CONT-4's (``cont4_anchor.inbox``): the app's own validator checks the batch before it is written, job ids are
the app's deterministic ones, results come from a private snapshot of the job repository, and a clip fails on an error, a
run over the time limit, or a wrong size or length. Review is ``outputs``: the app registers no sitting (it is built here,
blind). Nothing in the batch's label, reason, order or file names says which frame source a clip has; the key from clip to
job id stays in ``<work>/inbox.json``. Nothing here contacts a GPU, backend, gateway or GUI.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.pipeline.policy_warnings import CODE_VIDEO_EXPERIMENTAL
from tools.acceptance import inbox_batch
from tools.qualification.cont4_anchor import inbox as cont4_inbox
from tools.qualification.ident_screen import clips_plan as plan_mod

CREATED_BY = "tools.qualification.ident_screen.clips"
LABEL = "Identity clips"

Reader = cont4_inbox.Reader
RepositoryReader = cont4_inbox.RepositoryReader


class HandoverRefused(Exception):
    """The clips cannot be handed over or collected yet; nothing was written."""


def batch_id_for(plan: Mapping[str, Any]) -> str:
    return f"identclips-{plan_mod.plan_digest(plan)[:12]}"


def intent_for(plan: Mapping[str, Any], clip: plan_mod.Clip, start: Path) -> dict[str, Any]:
    """One clip: the installed workflow at its production settings, the cell's seed and prompt, one source picture."""

    return {
        "kind": "video_workflow",
        "workflow": plan["workflow"],
        "version": plan["version"],
        "fields": {
            "prompt": clip.prompt,
            "seed": clip.seed,
            "frames": int(plan["frames"]),
            "smooth": False,
        },
        "sources": [str(start)],
    }


def build_batch(
    plan: Mapping[str, Any], intents: Sequence[Mapping[str, Any]], *, owner_plan: bool = False
) -> dict[str, Any]:
    """The batch. ``owner_plan`` carries the plan digest and accepts the experimental warning in the file, so use it only
    after the owner approved this digest; without it the standing idle-GPU rule applies and any warning waits for a tap."""

    digest = plan_mod.plan_digest(plan)
    authorization: dict[str, Any] | None = None
    warnings: tuple[str, ...] = ()
    if owner_plan:
        authorization = {
            "kind": "owner_plan",
            "reference": f"owner approval of plan digest {digest[:12]}",
        }
        warnings = (CODE_VIDEO_EXPERIMENTAL,)
    return inbox_batch.build_batch(
        batch_id=batch_id_for(plan),
        label=LABEL,
        reason=f"Identity clips, plan {digest[:12]}",
        created_by=CREATED_BY,
        intents=intents,
        review={"kind": "outputs"},
        authorization=authorization,
        plan_digest="sha256:" + digest,
        accepted_warnings=warnings,
    )


def _record(work: Path) -> Path:
    return work / "inbox.json"


def write_clips(
    plan: Mapping[str, Any],
    clips: Sequence[plan_mod.Clip],
    pictures: Mapping[str, Path],
    *,
    work: Path,
    inbox_root: Path | None,
    source_roots: Sequence[str],
    owner_plan: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """Validate with the app's own validator, hand over, and remember each clip's job id in ``<work>/inbox.json``."""

    if _record(work).exists():
        raise HandoverRefused(
            f"{_record(work)} exists: these clips were already handed over; use a new work folder, or remove it only if the "
            "app refused the batch"
        )
    intents = [intent_for(plan, clip, pictures[clip.key]) for clip in clips]
    target, checked = inbox_batch.write_batch(
        build_batch(plan, intents, owner_plan=owner_plan),
        source_roots=list(source_roots),
        inbox_root=inbox_root,
    )
    ids = inbox_batch.job_ids_for(checked, [1] * len(intents))
    record = {
        "plan_digest": plan_mod.plan_digest(plan),
        "batch_id": checked.batch_id,
        "digest": checked.digest,
        "file": str(target),
        "jobs": [{"key": c.key, "job_id": job_id} for c, job_id in zip(clips, ids, strict=True)],
    }
    work.mkdir(parents=True, exist_ok=True)
    _record(work).write_text(json.dumps(record, indent=1), encoding="utf-8")
    return target, record


def collect(plan: Mapping[str, Any], *, work: Path, reader: Reader) -> dict[str, Any]:
    """Read the finished batch back by job id into ``<work>/records.json``; refuses while any job is not finished."""

    if not _record(work).is_file():
        raise HandoverRefused(f"no batch was handed over from {work}")
    entry = json.loads(_record(work).read_text(encoding="utf-8"))
    if entry["plan_digest"] != plan_mod.plan_digest(plan):
        raise HandoverRefused("the batch was handed over for another plan digest")
    rows = reader.results([item["job_id"] for item in entry["jobs"]])
    pending = [r for r in rows if r["status"] in ("queued", "running", "not_admitted")]
    if pending:
        waiting = sorted({r["status"] for r in pending})
        raise HandoverRefused(
            f"{len(pending)} of {len(rows)} job(s) are not finished ({', '.join(waiting)})"
        )
    jobs: dict[str, dict[str, Any]] = {}
    for item, row in zip(entry["jobs"], rows, strict=True):
        frames = reader.frames(item["job_id"]) if row["status"] == "completed" else []
        problems = cont4_inbox.judge_job(plan, row, frames)
        jobs[item["key"]] = {
            "job_id": item["job_id"],
            "status": row["status"],
            "ok": not problems,
            "problems": problems,
            "minutes": cont4_inbox._minutes(row),
            "peaks": row.get("peaks"),
            "frames": frames if not problems else [],
        }
    result = {"plan_digest": entry["plan_digest"], "jobs": jobs}
    (work / "records.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def load_records(work: Path) -> dict[str, Any]:
    path = work / "records.json"
    if not path.is_file():
        raise HandoverRefused(f"the clips have not been collected yet ({path} does not exist)")
    return json.loads(path.read_text(encoding="utf-8"))
