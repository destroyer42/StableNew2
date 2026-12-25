"""Part 2: the 24 clips through the app's idle batch inbox, the blind sitting and the verdict.

    python -m tools.qualification.char_views.clips --dry-run
    python -m tools.qualification.char_views.clips --approve
    python -m tools.qualification.char_views.clips --to-inbox --source-root ROOT [--owner-plan]
    python -m tools.qualification.char_views.clips --collect --jobs-db DB
    python -m tools.qualification.char_views.clips --build-sitting VIDEOS.json [--register]
    python -m tools.qualification.char_views.clips --verdict

``--dry-run`` uses grey stand-in pictures, validates the batch with the app's own validator into a preview folder and writes
nothing to the live inbox. ``--approve`` turns the stills sitting's Yes answers (and the pictures already approved in the
plan) into ``approved.json``. ``--collect`` reads the finished jobs back by id, read-only, and writes ``VIDEOS.json`` in the
work folder: each clip key (see ``inbox.json``) and its un-smoothed video file. It refuses while a job is unfinished. Which arm
is which stays in ``inbox.json`` and ``char-views-clips.key.json``, both outside the sitting folder.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from src.pipeline.policy_warnings import CODE_VIDEO_EXPERIMENTAL
from tools.acceptance import inbox_batch
from tools.qualification.char_views import plan as plan_mod
from tools.qualification.char_views import stills as stills_mod

TASK_ID = "char-views-clips"
Encoder = Callable[[Path, Path], bool]
Reader = Callable[[list[str]], list[dict[str, Any]]]
Probe = Callable[[Path], tuple[int, int, int]]


def _fit(source: Path, size: list[int], target: Path) -> Path:
    """Centre-crop to the clip's shape, the same way for both arms, without metadata."""

    width, height = size
    with Image.open(source) as image:
        picture = image.convert("RGB")
    w, h = picture.size
    if w * height > h * width:
        cut = (w - round(h * width / height)) // 2
        picture = picture.crop((cut, 0, w - cut, h))
    elif w * height < h * width:
        cut = (h - round(w * height / width)) // 2
        picture = picture.crop((0, cut, w, h - cut))
    target.parent.mkdir(parents=True, exist_ok=True)
    picture.save(target, format="PNG")
    return target


def _dropped(approved: Mapping[str, Mapping[str, str]], plan: Mapping[str, Any]) -> tuple:
    return tuple(
        (name, view)
        for name in plan["characters"]
        for view in ("front", *plan["clips"]["views"])
        if view not in approved.get(name, {})
    )


def approved_stills(
    plan: Mapping[str, Any], work: Path, root: Path = plan_mod.HOME
) -> dict[str, dict[str, str]]:
    """``{character: {view: file}}``: the plan's already-approved pictures plus the Yes answers of the stills sitting."""

    found: dict[str, dict[str, str]] = {name: {} for name in plan["characters"]}
    for name, character in plan["characters"].items():
        for view, entry in character["approved"].items():
            found[name][view] = str(plan_mod.pinned(entry["path"], entry["sha256"], root))
    key_file = work / "sitting" / f"{stills_mod.TASK_ID}.key.json"
    answers = work / "sitting" / stills_mod.TASK_ID / "answers" / f"{stills_mod.TASK_ID}.json"
    if not key_file.is_file() or not answers.is_file():
        raise plan_mod.Refused("the stills sitting is not built or not answered yet")
    key = json.loads(key_file.read_text(encoding="utf-8"))
    yes = [
        key[a["item_id"]]
        for a in json.loads(answers.read_text(encoding="utf-8")).get("answers", [])
        if a["values"].get("approve") == "yes"
    ]
    for row in sorted(yes, key=lambda r: r["seed"]):
        found[row["character"]].setdefault(row["view"], str(work / "stills" / f"{row['key']}.png"))
    return found


def build_batch(
    plan: Mapping[str, Any],
    clips: list[plan_mod.Clip],
    pictures: Mapping[str, Path],
    *,
    owner_plan: bool = False,
) -> dict[str, Any]:
    digest = plan_mod.digest(plan)
    authorization, warnings = None, ()
    if owner_plan:
        authorization = {
            "kind": "owner_plan",
            "reference": f"owner approval of plan digest {digest[:12]}",
        }
        warnings = (CODE_VIDEO_EXPERIMENTAL,)
    intents = [
        {
            "kind": "video_workflow",
            "workflow": plan["clips"]["workflow"],
            "version": plan["clips"]["version"],
            "fields": {
                "prompt": clip.prompt,
                "seed": clip.seed,
                "frames": plan["clips"]["frames"],
                "smooth": False,
            },
            "sources": [str(pictures[clip.key])],
        }
        for clip in clips
    ]
    return inbox_batch.build_batch(
        batch_id=f"charviews-{digest[:12]}",
        label="Character views",
        reason=f"Character views test, plan {digest[:12]}",
        created_by="tools.qualification.char_views.clips",
        intents=intents,
        review={"kind": "outputs"},
        authorization=authorization,
        plan_digest="sha256:" + digest,
        accepted_warnings=warnings,
    )


def hand_over(
    plan: Mapping[str, Any],
    approved: Mapping[str, Mapping[str, str]],
    *,
    work: Path,
    source_root: Path,
    inbox_root: Path | None,
    owner_plan: bool = False,
) -> dict[str, Any]:
    """Stage neutral-named start pictures, validate and write the batch (warm-up first), and record the key."""

    record_file = work / "inbox.json"
    if record_file.exists():
        raise plan_mod.Refused(f"{record_file} exists: these clips were already handed over")
    clips = plan_mod.clips_of(plan, _dropped(approved, plan))
    if not clips:
        raise plan_mod.Refused("no pair has both its approved stills")
    jobs = [plan_mod.warmup_of(clips), *clips]
    folder = source_root / f"_char_views_{plan_mod.digest(plan)[:12]}"
    pictures = {}
    for number, clip in enumerate(jobs):
        view = "front" if clip.arm == "warmup" else clip.start_view
        source = Path(approved[clip.character][view])
        pictures[clip.key] = _fit(source, plan["clips"]["size"], folder / f"start_{number:02d}.png")
    target, checked = inbox_batch.write_batch(
        build_batch(plan, jobs, pictures, owner_plan=owner_plan),
        source_roots=[str(source_root)],
        inbox_root=inbox_root,
    )
    ids = inbox_batch.job_ids_for(checked, [1] * len(jobs))
    record = {
        "plan_digest": plan_mod.digest(plan),
        "batch_id": checked.batch_id,
        "file": str(target),
        "approved": {name: dict(views) for name, views in approved.items()},
        "jobs": [{"key": c.key, "job_id": i} for c, i in zip(jobs, ids, strict=True)],
    }
    work.mkdir(parents=True, exist_ok=True)
    record_file.write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def _video_of(row: Mapping[str, Any]) -> str:
    """The un-smoothed clip the job recorded, or an empty string."""

    metadata = (row.get("result") or {}).get("metadata") or {}
    artifact = (metadata.get("diagnostics_descriptor") or {}).get("primary_artifact") or {}
    return str(artifact.get("primary_path") or "")


def collect(
    plan: Mapping[str, Any], work: Path, *, read: Reader, probe: Probe
) -> tuple[dict[str, str], dict[str, str]]:
    """``(videos, failed)`` by clip key, also written to ``VIDEOS.json``. The warm-up clip is thrown away."""

    record_file = work / "inbox.json"
    if not record_file.is_file():
        raise plan_mod.Refused(f"no clips were handed over from {work}")
    record = json.loads(record_file.read_text(encoding="utf-8"))
    if record["plan_digest"] != plan_mod.digest(plan):
        raise plan_mod.Refused("the clips were handed over for another plan")
    rows = read([job["job_id"] for job in record["jobs"]])
    waiting = [r["status"] for r in rows if r["status"] in ("queued", "running", "not_admitted")]
    if waiting:
        raise plan_mod.Refused(
            f"{len(waiting)} of {len(rows)} jobs are not finished ({', '.join(sorted(set(waiting)))})"
        )
    wanted = (*plan["clips"]["size"], plan["clips"]["frames"])
    videos: dict[str, str] = {}
    failed: dict[str, str] = {}
    for job, row in zip(record["jobs"], rows, strict=True):
        if job["key"].endswith("_warmup"):
            continue
        path = _video_of(row)
        if row["status"] != "completed":
            failed[job["key"]] = f"{row['status']}: {str(row.get('error_message') or '')[:200]}"
        elif not path or not Path(path).is_file():
            failed[job["key"]] = "the job recorded no video file that still exists"
        elif (found := probe(Path(path))) != wanted:
            failed[job["key"]] = f"width, height and frames are {found}, the plan says {wanted}"
        else:
            videos[job["key"]] = path
    (work / "VIDEOS.json").write_text(json.dumps(videos, indent=1), encoding="utf-8")
    return videos, failed


def _probe(path: Path) -> tuple[int, int, int]:
    """Width, height and frame count; zeros for a file that cannot be read, so one bad clip does not stop the rest."""

    from src.video.movie_assembly_compiler import MovieAssemblyAdmissionError, probe_video

    try:
        facts = probe_video(path)
    except MovieAssemblyAdmissionError:
        return 0, 0, 0
    return facts.width, facts.height, round(facts.duration_seconds * (facts.fps or 0))


def build_sitting(
    plan: Mapping[str, Any],
    approved: Mapping[str, Mapping[str, str]],
    videos: Mapping[str, str],
    work: Path,
    *,
    encode: Encoder | None = None,
) -> Path:
    """One item per pair: the approved front still and both clips in a hidden order. A pair with a missing clip is left out."""

    from src.app.review_gateway_ratings import encode_rating_video
    from src.video.video_eval_rating_task import SCHEMA, validate_spec

    encode = encode or (lambda source, target: encode_rating_video(source, target, lambda: False))
    root = work / "sitting" / TASK_ID
    if root.exists():
        raise plan_mod.Refused(f"{root} exists; sittings are never rebuilt over their answers")
    pairs: dict[str, list[plan_mod.Clip]] = {}
    for clip in plan_mod.clips_of(plan, _dropped(approved, plan)):
        pairs.setdefault(clip.pair, []).append(clip)
    items, key = [], {}
    for pair in sorted(pairs, key=plan_mod.opaque):
        both = sorted(pairs[pair], key=lambda c: plan_mod.opaque(c.key))
        if not all(c.key in videos and Path(videos[c.key]).is_file() for c in both):
            continue
        ident = "i-" + plan_mod.opaque(pair)[:12]
        reference = _fit(
            Path(approved[both[0].character]["front"]),
            plan["clips"]["size"],
            root / "reference" / f"{ident}.png",
        )
        entries = []
        for number, clip in enumerate(both, start=1):
            target = root / "clips" / f"{ident}-{number}.mp4"
            target.parent.mkdir(parents=True, exist_ok=True)
            if not encode(Path(videos[clip.key]), target):
                shutil.rmtree(root)
                raise plan_mod.Refused(f"could not re-encode the video of a clip in item {ident}")
            entries.append(
                {"clip_id": str(number), "label": f"Clip {number}", "path": f"clips/{target.name}"}
            )
        items.append(
            {
                "item_id": ident,
                "title": f"Shot {len(items) + 1}",
                "context": f"Asked for: {plan['clips']['views'][both[0].view]}",
                "reference": f"reference/{reference.name}",
                "clips": entries,
            }
        )
        key[ident] = {"pair": pair, "view": both[0].view, "arms": [c.arm for c in both]}
    if not items:
        raise plan_mod.Refused("no pair has both its clips")

    def question(cid: str, label: str, options: list[tuple[str, str]]) -> dict[str, Any]:
        return {
            "criterion_id": cid,
            "label": label,
            "type": "enum",
            "required": True,
            "options": [{"value": v, "label": t} for v, t in options],
        }

    same = [("yes", "Yes"), ("partly", "Partly"), ("no", "No")]
    spec = {
        "schema": SCHEMA,
        "task_id": TASK_ID,
        "title": "Character views: same person in the clip?",
        "kind": "scores",
        "instructions": "The picture is the character. Watch both clips to the end, then answer.",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(root.resolve()),
        "criteria": [
            question("same_1", "Clip 1: same person to the end?", same),
            question("same_2", "Clip 2: same person to the end?", same),
            question(
                "use",
                "Which would you use for this shot?",
                [("1", "1"), ("2", "2"), ("either", "Either"), ("neither", "Neither")],
            ),
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{TASK_ID}.json"},
    }
    validate_spec(spec)
    (root / "answers").mkdir(parents=True, exist_ok=True)
    (root / "rating_set.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    (work / "sitting" / f"{TASK_ID}.key.json").write_text(
        json.dumps(key, indent=1), encoding="utf-8"
    )
    return root / "rating_set.json"


def read_verdict(plan: Mapping[str, Any], work: Path) -> plan_mod.Result:
    key_file = work / "sitting" / f"{TASK_ID}.key.json"
    answers = work / "sitting" / TASK_ID / "answers" / f"{TASK_ID}.json"
    if not key_file.is_file() or not answers.is_file():
        raise plan_mod.Refused("the sitting is not built or not answered yet")
    key = json.loads(key_file.read_text(encoding="utf-8"))
    given = {
        a["item_id"]: a["values"]
        for a in json.loads(answers.read_text(encoding="utf-8")).get("answers", [])
    }
    if set(given) != set(key):
        raise plan_mod.Refused(f"{len(set(key) - set(given))} of {len(key)} items are not answered")
    pairs = []
    for ident, row in key.items():
        values, arms = given[ident], row["arms"]
        same = {arm: values[f"same_{n}"] for n, arm in enumerate(arms, start=1)}
        preferred = arms[int(values["use"]) - 1] if values["use"] in ("1", "2") else values["use"]
        pairs.append((row["view"], same["A"], same["B"], preferred))
    return plan_mod.judge(plan, pairs)


def dry_run(plan: Mapping[str, Any], work: Path) -> int:
    preview = work / "dry_run"
    if preview.exists():
        shutil.rmtree(preview)
    stand_in = preview / "stand_in.png"
    stand_in.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (768, 1024), (128, 128, 128)).save(stand_in)
    approved = {
        n: {v: str(stand_in) for v in ("front", *plan["clips"]["views"])}
        for n in plan["characters"]
    }
    record = hand_over(
        plan, approved, work=preview, source_root=preview, inbox_root=preview / "inbox"
    )
    clips = plan_mod.clips_of(plan)
    low, high = (
        len(record["jobs"]) * plan["clips"]["estimate"]["clip_minutes"][i]
        + plan["clips"]["estimate"]["load_minutes"][i]
        for i in (0, 1)
    )
    print(
        f"{len(clips)} clips in {len(clips) // 2} pairs plus 1 warm-up; about {low:.0f} to {high:.0f} GPU minutes"
    )
    for number, clip in enumerate(clips[:4], start=1):
        print(f"  {number}. {clip.pair} arm {clip.arm} seed {clip.seed} start {clip.start_view}")
    print(
        f"the app's validator accepts the batch; preview under {preview}; nothing written to the live inbox"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = p.add_mutually_exclusive_group(required=True)
    for flag in ("dry-run", "approve", "to-inbox", "collect", "verdict"):
        mode.add_argument(f"--{flag}", action="store_true")
    mode.add_argument("--build-sitting", metavar="VIDEOS.json")
    p.add_argument("--workdir", default=str(stills_mod.WORK))
    p.add_argument("--source-root", default="")
    p.add_argument("--jobs-db", default="")
    p.add_argument("--inbox-root", default="")
    p.add_argument("--owner-plan", action="store_true")
    p.add_argument("--register", action="store_true")
    args = p.parse_args(argv)
    plan, work = plan_mod.load_plan(), Path(args.workdir)
    approved_file = work / "approved.json"

    def approved() -> dict[str, dict[str, str]]:
        if not approved_file.is_file():
            raise plan_mod.Refused("run --approve first")
        return json.loads(approved_file.read_text(encoding="utf-8"))

    try:
        if args.dry_run:
            return dry_run(plan, work)
        if args.approve:
            found = approved_stills(plan, work)
            approved_file.write_text(json.dumps(found, indent=1), encoding="utf-8")
            print(f"approved: { {n: sorted(v) for n, v in found.items()} }")
            print(f"dropped: {_dropped(found, plan) or 'none'}")
        elif args.to_inbox:
            if not args.source_root:
                raise plan_mod.Refused(
                    "--to-inbox needs --source-root (a folder the app takes batch sources from)"
                )
            record = hand_over(
                plan,
                approved(),
                work=work,
                source_root=Path(args.source_root),
                inbox_root=Path(args.inbox_root) if args.inbox_root else None,
                owner_plan=args.owner_plan,
            )
            print(f"{len(record['jobs'])} jobs written to {record['file']}")
        elif args.collect:
            if not args.jobs_db:
                raise plan_mod.Refused("--collect needs --jobs-db")
            videos, failed = collect(
                plan,
                work,
                read=lambda ids: inbox_batch.read_results(args.jobs_db, ids),
                probe=_probe,
            )
            print(f"{len(videos)} clips fine, {len(failed)} failed: {work / 'VIDEOS.json'}")
            for name, why in failed.items():
                print(f"  failed {name}: {why}")
        elif args.build_sitting:
            videos = json.loads(Path(args.build_sitting).read_text(encoding="utf-8"))
            spec = build_sitting(plan, approved(), videos, work)
            print(f"sitting: {spec}")
            if args.register:
                from src.app.review_gateway_ratings import default_rating_folder
                from src.video.rating_set_rules import register_checked
                from tools.rating_inbox import write_sidecar

                data = json.loads(spec.read_text(encoding="utf-8"))
                print(
                    f"registered: {register_checked(data, default_rating_folder(), on_purpose='none')}"
                )
                write_sidecar(
                    default_rating_folder(),
                    TASK_ID,
                    key_file=work / "sitting" / f"{TASK_ID}.key.json",
                    package="char_views clips",
                )
        else:
            print(read_verdict(plan, work))
        return 0
    except plan_mod.Refused as exc:
        print(f"STOP: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
