"""MATRIX-M3 runner: a plan becomes one idle-GPU inbox batch per family and tier.

The only way a job starts is a ``stablenew.batch-inbox.v1`` file handed to the batch inbox (``tools.acceptance.inbox_batch``,
created_by ``tools.matrix``, the standing idle-GPU authorization).  An image cell is an ``image_recipe`` intent: the
recipe the owner bound to a family supplies the model, sampler and steps, and the inbox plans hires, ADetailer and upscale
off.  A video cell is a ``video_workflow`` intent with the test picture as its one source; cells whose job raises a warning
(an experimental workflow) get a batch of their own, because the inbox holds a whole batch for the owner's OK.  A cell the inbox cannot express (no recipe, a stage the intent cannot carry, no compiled intent yet) is not worked
round: it is listed in the app-closed lane (``app_closed.json``) and recorded as ``gap``.

Nothing here runs a job, contacts a backend or touches a GPU.  Writing the same batch again admits nothing twice: the
batch id is fixed by the plan digest, family, tier and attempt, a waiting or taken file is never replaced, and a cell
whose state is not ``pending`` (or ``failed`` under ``retry_missing``) is skipped.
"""

from __future__ import annotations

import re
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.acceptance import inbox_batch
from tools.matrix import jsonl
from tools.matrix import state as st
from tools.matrix.intent import (
    EDIT_FEATURES,
    SEED,
    edit_blocks,
    write_edit_pictures,
    write_source_picture,
)
from tools.matrix.video_intent import VIDEO_KIND, video_check_intent, video_inbox_intent

CREATED_BY = "tools.matrix"
IMAGE_FEATURES = (
    "txt2img",
    "img2img",
    "negative_prompt",
    "lora",
    "hires",
    "adetailer",
    "upscale",
    *EDIT_FEATURES,
)
#: What an ``image_recipe`` intent can carry: prompt, negative prompt, seed, size, source picture, and one mask, outpaint or
#: ControlNet block.  A LoRA is a tag in the prompt.
INBOX_FEATURES = ("txt2img", "img2img", "negative_prompt", "lora", *EDIT_FEATURES)
#: What a ``video_workflow`` intent can carry from the matrix's one test picture, and what still has no intent.
VIDEO_FEATURES = ("i2v", "lora", "smooth", "seedvr2", "continue")
VIDEO_NO_INTENT = ("flf", "driver", "audio")
TIERS: dict[str, tuple[str, ...]] = {
    "smoke": ("txt2img", "i2v"),
    "settings": INBOX_FEATURES + VIDEO_FEATURES,
    "full": IMAGE_FEATURES + VIDEO_FEATURES + VIDEO_NO_INTENT,
}
STANDING_REASON = "feature matrix test (tools.matrix); settings only, idle GPU"


class RunError(ValueError):
    """The run cannot start (bad option, unknown tier or recipe)."""


@dataclass(frozen=True)
class Recipe:
    name: str
    revision: int


def parse_recipes(items: Iterable[str]) -> dict[str, Recipe]:
    """``family=recipe@revision`` pairs (the recipe is the owner's Custom profile for that family)."""

    found: dict[str, Recipe] = {}
    for item in items:
        match = re.fullmatch(r"([a-z0-9_]+)=([^/\\@=]+)@([0-9]+)", item.strip())
        if not match:
            raise RunError(f"recipe {item!r} must look like family=recipe@revision")
        found[match.group(1)] = Recipe(match.group(2), int(match.group(3)))
    return found


def parse_clips(items: Iterable[str]) -> dict[str, Path]:
    """``family=clip`` pairs: the finished clip the family's ``continue`` cell takes further."""

    found: dict[str, Path] = {}
    for item in items:
        family, _, path = item.partition("=")
        if not re.fullmatch(r"[a-z0-9_]+", family.strip()) or not path.strip():
            raise RunError(f"clip {item!r} must look like family=path")
        found[family.strip()] = Path(path.strip()).absolute()
    return found


def lora_prompt(intent: Mapping[str, Any]) -> str:
    """The prompt as the product writes it: the LoRA is a ``<lora:name:weight>`` tag after the text."""

    lora = intent.get("lora")
    tag = f" <lora:{lora['name'].rsplit('.', 1)[0]}:{lora['weight']}>" if lora else ""
    return str(intent["prompt"]) + tag


def is_video(compiled: Mapping[str, Any] | None) -> bool:
    return bool(compiled) and compiled["intent"].get("kind") == VIDEO_KIND


def check_intent(compiled: Mapping[str, Any]) -> dict[str, Any]:
    """The intent in the shape the M2 checks read (flags, not values)."""

    if is_video(compiled):
        return video_check_intent(compiled)
    intent = compiled["intent"]
    return {
        "mode": intent["mode"],
        "negative_prompt": bool(intent["negative_prompt"])
        and intent["cell"].endswith(".negative_prompt")
        and "negative_prompt" not in compiled.get("product_changed", ()),
        "hires": bool(intent["hires"]),
        "adetailer": bool(intent["adetailer"]),
        "upscale": bool(intent["upscale"]),
    }


def inbox_gap(
    feature: str,
    compiled: Mapping[str, Any] | None,
    recipe: Recipe | None,
    source: Path | None,
    clip: Path | None = None,
) -> str:
    """Why the inbox cannot express this cell, or ``""``."""

    if compiled is None:
        return "no compiled intent for this cell yet"
    if "refusal" in compiled:
        return ""
    if is_video(compiled):
        if compiled.get("needs_intent"):
            return str(compiled["needs_intent"])
        if compiled["intent"].get("needs_clip"):
            return "" if clip else "no finished clip to continue (pass --clip family=path)"
        return "" if source else "no source picture for the clip"
    if feature not in INBOX_FEATURES:
        return f"the inbox image_recipe intent carries no {feature} stage"
    if recipe is None:
        return "no recipe bound to this family (pass --recipe family=name@revision)"
    if feature == "img2img" and source is None:
        return "no source picture for img2img"
    return ""


def inbox_intent(
    compiled: Mapping[str, Any],
    recipe: Recipe | None,
    source: Path | None,
    pictures: Mapping[str, Path] | None = None,
    clip: Path | None = None,
) -> dict[str, Any]:
    """The inbox intent of a cell for which ``inbox_gap`` found no reason against it.  ``pictures`` are the generated
    pictures of the mask, outpaint and ControlNet cells."""

    if is_video(compiled) and source is not None:
        return video_inbox_intent(compiled, source, clip)
    if recipe is None:
        raise RunError(f"no recipe for {compiled['intent'].get('cell')}")
    intent = compiled["intent"]
    out: dict[str, Any] = {
        "kind": "image_recipe",
        "recipe": recipe.name,
        "revision": recipe.revision,
        "prompt": lora_prompt(intent),
        "seed": int(intent.get("seed", SEED)),
        "width": int(intent["width"]),
        "height": int(intent["height"]),
    }
    if intent.get("negative_prompt"):
        out["negative_prompt"] = intent["negative_prompt"]
    if intent.get("img2img") and source is not None:
        out["source"] = str(source)
    if intent.get("edit") or intent.get("controlnet"):
        out.update(edit_blocks(intent, pictures or {}))
    if intent.get("edit"):  # the size comes from the source and the sides that grow
        del out["width"], out["height"]
    return out


def batch_id_for(digest: str, family: str, tier: str, attempt: int, held: bool = False) -> str:
    text = f"matrix-{digest[:8]}-{family}-{tier}" + ("-ok" if held else "")
    text += f"-r{attempt}" if attempt > 1 else ""
    return re.sub(r"[^a-z0-9._-]", "-", text.lower())[:64]


def common_capability(rows: Sequence[Mapping[str, Any]]) -> str | None:
    """The one ledger row every cell of the batch names, else ``None`` (a capability is one id)."""

    sets = [set(r.get("ledger_ids") or ()) for r in rows]
    common = set.intersection(*sets) if sets else set()
    return next(iter(common)) if len(common) == 1 else None


@dataclass
class RunReport:
    digest: str
    run_dir: Path
    batches: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    unknown: list[dict[str, Any]] = field(default_factory=list)
    refused: list[dict[str, str]] = field(default_factory=list)
    app_closed: list[dict[str, str]] = field(default_factory=list)
    rejected: list[dict[str, str]] = field(default_factory=list)
    dry_run: bool = False


def select_cells(
    plan: Mapping[str, Any],
    probes: Mapping[str, Mapping[str, Any]],
    tier: str,
    families: Sequence[str],
) -> list[dict[str, Any]]:
    """The tier's cells of the plan, in plan order, each with what a later read-back needs."""

    if tier not in TIERS:
        raise RunError(f"unknown tier {tier!r}; the tiers are {', '.join(TIERS)}")
    wanted = set(TIERS[tier])
    rows = []
    for entry in plan["cells"]:
        if entry["feature"] not in wanted or (families and entry["family"] not in families):
            continue
        probe = probes.get(entry["cell"], {})
        rows.append(
            {
                "key": st.cell_key(plan["digest"], entry["cell"], tier),
                "cell": entry["cell"],
                "family": entry["family"],
                "feature": entry["feature"],
                "tier": tier,
                "checks": list(probe.get("checks", ())),
                "ledger_ids": list(probe.get("ledger_ids", ())),
                "compiled": entry.get("compiled"),
            }
        )
    return rows


def _known_cells(run_dir: Path, digest: str) -> dict[str, Any]:
    """The run folder's ``cells.json``, read before anything is written: a damaged file, or the folder of another plan,
    stops the run with every file as it was."""

    plan_path, cells_path = run_dir / "plan.json", run_dir / "cells.json"
    if plan_path.is_file():
        found = jsonl.read_json(plan_path, dict).get("digest")
        if found != digest:
            raise RunError(f"{run_dir} belongs to plan {found}, not {digest}")
    return jsonl.read_json(cells_path, dict) if cells_path.is_file() else {}


def run_plan(
    *,
    run_dir: Path,
    plan: Mapping[str, Any],
    probe_results: Sequence[Mapping[str, Any]],
    rows: Sequence[dict[str, Any]],
    recipes: Mapping[str, Recipe],
    inbox_root: Path | None,
    source_dir: Path,
    clips: Mapping[str, Path] | None = None,
    retry_missing: bool = False,
    dry_run: bool = False,
) -> RunReport:
    """Write the batches for the cells that may run now.  ``rows`` come from ``select_cells``."""

    digest = plan["digest"]
    clips = dict(clips or {})
    report = RunReport(digest=digest, run_dir=run_dir, dry_run=dry_run)
    state = st.StateFile(run_dir / "state.jsonl")
    latest = state.latest()
    known = _known_cells(run_dir, digest)
    source: Path | None = None
    scratch: tempfile.TemporaryDirectory[str] | None = None
    pictures: dict[str, Path] = {}
    edits = any(r["feature"] in EDIT_FEATURES for r in rows)
    if edits or any(r["feature"] == "img2img" or is_video(r["compiled"]) for r in rows):
        if (
            dry_run
        ):  # the inbox's own check reads the picture, so a dry run makes one that goes away again
            scratch = tempfile.TemporaryDirectory(prefix="matrix_dry_")
            source_dir = Path(scratch.name)
        source = write_source_picture(source_dir)[0]
        pictures = write_edit_pictures(source_dir) if edits else {}
    if not dry_run:
        jsonl.write_json(
            run_dir / "plan.json",
            {k: v for k, v in plan.items() if k != "cells"}
            | {"cells": [{k: v for k, v in c.items() if k != "compiled"} for c in plan["cells"]]},
        )
        jsonl.write_json(run_dir / "probe_results.json", list(probe_results))
        for r in rows:
            built = r["compiled"] if r["compiled"] and "refusal" not in r["compiled"] else None
            if built and "needs_intent" in built:
                built = None
            known[r["key"]] = {
                **{k: v for k, v in r.items() if k != "compiled"},
                "intent": (r["compiled"] or {}).get("intent"),
                "check_intent": check_intent(built) if built else None,
            }
        jsonl.write_json(run_dir / "cells.json", known)
        state.plan_cells(
            {"key": r["key"], "cell": r["cell"], "tier": r["tier"], "family": r["family"]}
            for r in rows
        )

    groups: dict[tuple[str, str, int, bool], list[dict[str, Any]]] = {}
    for row in rows:
        status = latest.get(row["key"], {}).get("status", st.PENDING)
        compiled = row["compiled"]
        label = {"cell": row["cell"], "tier": row["tier"]}
        if status == st.RUNNING:
            report.unknown.append({**label, "job_id": latest[row["key"]].get("job_id", "")})
            continue
        if status in (st.WRITTEN, st.DONE, st.REFUSED):
            report.skipped.append({**label, "why": f"already {status}"})
            continue
        if status == st.FAILED and not retry_missing:
            report.skipped.append({**label, "why": "failed; --retry-missing runs it again"})
            continue
        if status in (st.PENDING, st.GAP) and retry_missing:
            continue  # --retry-missing runs failed cells only
        recipe = recipes.get(row["family"])
        gap = inbox_gap(row["feature"], compiled, recipe, source, clips.get(row["family"]))
        if compiled and "refusal" in compiled:
            report.refused.append({**label, "why": str(compiled["refusal"])})
            if not dry_run:
                state.append(
                    row["key"],
                    st.REFUSED,
                    cell=row["cell"],
                    tier=row["tier"],
                    error=compiled["refusal"],
                )
            continue
        if gap:
            report.app_closed.append({**label, "family": row["family"], "why": gap})
            if (
                not dry_run and status != st.GAP
            ):  # judged again every run: a recipe may be bound now
                state.append(row["key"], st.GAP, cell=row["cell"], tier=row["tier"], error=gap)
            continue
        attempt = (
            sum(
                1
                for line in state.lines()
                if line["key"] == row["key"] and line["status"] == st.WRITTEN
            )
            + 1
        )
        held = bool(compiled and compiled.get("warnings"))
        groups.setdefault((row["family"], row["tier"], attempt, held), []).append(row)

    # The matrix's own check; the app's inbox then takes a clip only from its output folder.
    roots = [source_dir, *(clip.parent for clip in clips.values())]
    for (family, tier, attempt, held), members in groups.items():
        batch_id = batch_id_for(digest, family, tier, attempt, held)
        # a capability needs a rating sitting, and clips have none yet (M7): their batches are plain outputs
        video = any(is_video(m["compiled"]) for m in members)
        capability = None if video else common_capability(members)
        batch = inbox_batch.build_batch(
            batch_id=batch_id,
            label=f"matrix {family} {tier}"[:120],
            reason=STANDING_REASON,
            created_by=CREATED_BY,
            intents=[
                inbox_intent(
                    m["compiled"], recipes.get(family), source, pictures, clips.get(family)
                )
                for m in members
            ],
            review={"kind": "rating", "sitting": "scores"} if capability else {"kind": "outputs"},
            plan_digest="sha256:" + digest,
            capability=capability,
        )
        try:
            checked = inbox_batch.check_batch(batch, roots)
        except ValueError as exc:  # BatchRejected: the app's own reason, kept as it is
            for member in members:
                report.rejected.append({"cell": member["cell"], "tier": tier, "why": str(exc)})
                if not dry_run:
                    state.append(
                        member["key"],
                        st.FAILED,
                        cell=member["cell"],
                        tier=tier,
                        attempt=attempt,
                        error=str(exc),
                    )
            continue
        job_ids = inbox_batch.job_ids_for(checked, [1] * len(members))
        entry = {
            "batch_id": batch_id,
            "family": family,
            "tier": tier,
            "attempt": attempt,
            "cells": [m["cell"] for m in members],
            "job_ids": list(job_ids),
            "capability": capability,
            "warnings": sorted({w for m in members for w in m["compiled"].get("warnings", ())}),
            "file": "",
        }
        if not dry_run:
            existing = inbox_batch.find_batch(batch_id, inbox_root=inbox_root)
            if existing is None:
                try:
                    target, _ = inbox_batch.write_batch(
                        batch, source_roots=roots, inbox_root=inbox_root
                    )
                    existing = target
                except FileExistsError:
                    existing = inbox_batch.find_batch(batch_id, inbox_root=inbox_root)
            if existing is None or existing.read_bytes() != inbox_batch.encode_batch(batch):
                # the job ids come from the file's content, so ids from this batch would match no job of that file
                why = (
                    f"another batch file {batch_id} is already in the inbox with different content"
                )
                report.rejected.extend(
                    {"cell": m["cell"], "tier": tier, "why": why} for m in members
                )
                continue
            entry["file"] = str(existing)
            jsonl.write_json(run_dir / "batches" / f"{batch_id}.batch.json", batch)
            for member, job_id in zip(members, job_ids, strict=True):
                state.append(
                    member["key"],
                    st.WRITTEN,
                    cell=member["cell"],
                    tier=tier,
                    family=family,
                    batch_id=batch_id,
                    job_id=job_id,
                    attempt=attempt,
                    file=str(existing),
                )
        report.batches.append(entry)
    if not dry_run:
        jsonl.write_json(run_dir / "app_closed.json", app_closed_lane(rows, recipes, source, clips))
    if scratch is not None:
        scratch.cleanup()
    return report


def app_closed_lane(
    rows: Sequence[Mapping[str, Any]],
    recipes: Mapping[str, Recipe],
    source: Path | None,
    clips: Mapping[str, Path] | None = None,
) -> list[dict[str, str]]:
    """Every selected cell the inbox cannot express, with the reason (the list an operator reads)."""

    lane = []
    for row in rows:
        compiled = row["compiled"]
        if compiled and "refusal" in compiled:
            continue
        gap = inbox_gap(
            row["feature"],
            compiled,
            recipes.get(row["family"]),
            source,
            (clips or {}).get(row["family"]),
        )
        if gap:
            lane.append(
                {"cell": row["cell"], "tier": row["tier"], "family": row["family"], "why": gap}
            )
    return lane


def hold_command(
    command: Sequence[str], *, caller: str = "matrix", timeout: float = 600.0
) -> list[str]:
    """The app-closed lane's wrapper: ``queue_control.py hold`` pauses, waits for the running job, runs, resumes."""

    return [
        sys.executable,
        "tools/queue_control.py",
        "hold",
        "--caller",
        caller,
        "--timeout",
        str(timeout),
        "--",
        *command,
    ]


def run_app_closed(
    command: Sequence[str],
    *,
    caller: str = "matrix",
    timeout: float = 600.0,
    launcher: Callable[[list[str]], int],
) -> int:
    """Only when the operator asks (``app-closed --run -- <command>``): their command runs inside the hold."""

    if not command:
        raise RunError("app-closed --run needs the command after --")
    return launcher(hold_command(command, caller=caller, timeout=timeout))
