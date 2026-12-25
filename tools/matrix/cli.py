"""``python -m tools.matrix {probe,plan,write,run,readback,sitting,verdicts,report,release,app-closed}``.

``probe``, ``plan`` and ``write`` read registries and a plain inventory.  ``run`` hands batches to the idle-GPU batch inbox;
``readback`` reads the jobs back by id from a read-only copy of the app's repository; ``sitting`` puts
passed cells on the To Rate list, blind, and ``verdicts`` reads the answers back; ``report`` regenerates the catalogue files
from a run folder.  Nothing here runs a job itself.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from tools.matrix import state as st
from tools.matrix.intent import build_intents
from tools.matrix.inventory import (
    controlnet_folder,
    default_source_dir,
    face_model_folders,
    load_inventory,
)
from tools.matrix.jsonl import DamagedFileError
from tools.matrix.plan import build_plan, main_sha
from tools.matrix.probe import CellResult, ledger_statuses, run_probe
from tools.matrix.product import video_folder_kinds
from tools.matrix.rating_adapter import RatingSpecError, default_rating_folder
from tools.matrix.readback import read_back
from tools.matrix.report import regenerate
from tools.matrix.runner import (
    RunError,
    app_closed_lane,
    parse_clips,
    parse_recipes,
    run_app_closed,
    run_plan,
    select_cells,
)
from tools.matrix.sittings import (
    DEFAULT_SIZE,
    SittingError,
    ledger_lines,
    make_sittings,
    owner_states,
    read_verdicts,
    runs_by_cell,
)
from tools.matrix.spec_loader import Spec, load_spec
from tools.matrix.writer import DEFAULT_OUT, write_catalogue


def format_table(results: Sequence[CellResult]) -> str:
    width = max((len(r.cell) for r in results), default=4)
    lines = [f"{'cell':<{width}}  {'outcome':<11}  validated  reason"]
    for r in results:
        reason = r.reason if len(r.reason) <= 90 else r.reason[:87] + "..."
        lines.append(
            f"{r.cell:<{width}}  {r.outcome:<11}  {'yes' if r.validated else 'no':<9}  {reason}"
        )
    return "\n".join(lines)


def video_lines(spec: Spec, results: Sequence[CellResult], intents: Sequence[dict]) -> list[str]:
    """One line per video cell: its compiled job's digest, or the plain reason there is none."""

    by_cell = {i["intent"]["cell"]: i for i in intents}
    lines = []
    for r in results:
        if spec.family(r.family)["kind"] != "video":
            continue
        item = by_cell.get(r.cell, {})
        if "job_digest" in item:
            text = f"compiled {item['job_digest'][:12]} ({r.workflow_id})"
        elif "refusal" in item:
            text = f"refused by the builder: {item['refusal']}"
        elif "needs_intent" in item:
            text = f"no intent: {item['needs_intent']}"
        else:
            text = f"{r.outcome}: {r.reason}"
        lines.append(f"video {r.cell}: {text}")
    return lines


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.matrix", description=__doc__)
    parser.add_argument(
        "command",
        choices=(
            "probe",
            "plan",
            "write",
            "run",
            "readback",
            "sitting",
            "verdicts",
            "report",
            "release",
            "app-closed",
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="print a short table; write nothing")
    parser.add_argument("--spec-dir", type=Path, default=None)
    parser.add_argument("--webui-root", type=Path, default=None)
    parser.add_argument(
        "--asset-cache",
        type=Path,
        default=None,
        help="asset registry cache file (read, never refreshed)",
    )
    parser.add_argument(
        "--model-root",
        type=Path,
        action="append",
        default=[],
        help="extra folder scanned for file names",
    )
    parser.add_argument(
        "--comfy-models",
        action="store_true",
        help="look for video models in the folders the app's saved settings give its ComfyUI (file names only)",
    )
    parser.add_argument("--ledger", type=Path, default=None)
    parser.add_argument("--main-sha", default=None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="where the generated test pictures are written (default: _matrix_sources in the output folder; "
        "the batch inbox refuses pictures elsewhere)",
    )
    parser.add_argument("--tier", default="smoke", help="smoke, settings or full (run, app-closed)")
    parser.add_argument(
        "--family", action="append", default=[], help="limit run to this family (repeatable)"
    )
    parser.add_argument(
        "--clip",
        action="append",
        default=[],
        help="family=path of a finished clip in the app's output folder, for the continue cell (run, app-closed)",
    )
    parser.add_argument(
        "--recipe",
        action="append",
        default=[],
        help="family=recipe@revision, the owner's recipe for a family",
    )
    parser.add_argument(
        "--inbox-root", type=Path, default=None, help="the batch inbox folder (default: the app's)"
    )
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS)
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=None,
        help="a run folder (readback, sitting, verdicts, report, release)",
    )
    parser.add_argument(
        "--jobs-db", type=Path, default=None, help="the app's job database (read-only copy)"
    )
    parser.add_argument(
        "--retry-missing", action="store_true", help="run failed cells again as a new attempt"
    )
    parser.add_argument(
        "--release-note", default="", help="release: why the unknown cells may run again"
    )
    parser.add_argument(
        "--run",
        dest="run_lane",
        action="store_true",
        help="app-closed: run the command after -- under queue_control hold",
    )
    parser.add_argument(
        "--rating-folder",
        type=Path,
        default=None,
        help="sitting: the To Rate folder (default: the app's)",
    )
    parser.add_argument("--seed", type=int, default=0, help="sitting: mixes the order")
    parser.add_argument(
        "--near-identical",
        default="",
        help="sitting: why the two pictures of a pair may look the same",
    )
    parser.add_argument(
        "--sitting-size",
        type=int,
        default=DEFAULT_SIZE,
        help="sitting: items in one sitting, at most 60",
    )
    parser.add_argument(
        "--app-commit",
        default="",
        help="verdicts: the app's commit, for results that did not record it",
    )
    parser.add_argument("--hold-timeout", type=float, default=600.0)
    return parser


DEFAULT_RUNS = Path("docs/private/model-catalogue/matrix_runs")


def _run_folder(args: argparse.Namespace, digest: str = "") -> Path:
    return args.run_dir or args.runs_dir / digest[:12]


def _probes(spec: Spec) -> dict[str, dict]:
    return {p["id"]: p for p in spec.probes["probes"]}


def _cmd_run(args, spec, results, intents, plan) -> int:
    recipes = parse_recipes(args.recipe)
    rows = select_cells(plan, _probes(spec), args.tier, args.family)
    folder = _run_folder(args, plan["digest"])
    report = run_plan(
        run_dir=folder,
        plan=plan,
        probe_results=[r.to_dict() for r in results],
        rows=rows,
        recipes=recipes,
        clips=parse_clips(args.clip),
        inbox_root=args.inbox_root,
        source_dir=args.source_dir,
        retry_missing=args.retry_missing,
        dry_run=args.dry_run,
    )
    print(
        f"run folder {folder}; digest {plan['digest']}"
        + ("; dry run, nothing written" if args.dry_run else "")
    )
    for b in report.batches:
        print(f"batch {b['batch_id']}: {len(b['cells'])} cells ({', '.join(b['cells'])})")
        if b["warnings"]:
            print(f"  the inbox holds this batch for Rob's OK: {', '.join(b['warnings'])}")
    for kind in ("rejected", "refused", "app_closed", "skipped", "unknown"):
        for item in getattr(report, kind):
            print(
                f"{kind.replace('_', '-')} {item['cell']}: {item.get('why') or 'state unknown: release it first'}"
            )
    return 0


def _cmd_readback(args) -> int:
    if args.run_dir is None or args.jobs_db is None:
        print("readback needs --run-dir and --jobs-db", file=sys.stderr)
        return 2
    print(json.dumps(read_back(args.run_dir, args.jobs_db, inbox_root=args.inbox_root), indent=2))
    return 0


def _cmd_sitting(args) -> int:
    if args.run_dir is None:
        print("sitting needs --run-dir", file=sys.stderr)
        return 2
    folder = args.rating_folder
    if folder is None:
        folder = default_rating_folder()
    made = make_sittings(
        args.run_dir,
        folder,
        seed=args.seed,
        size=args.sitting_size,
        dry_run=args.dry_run,
        near_identical=args.near_identical,
    )
    for spec in made["sittings"]:  # only what the phone shows; the key is not printed
        print(
            f"{'would register' if args.dry_run else 'registered'} {spec['task_id']}: {spec['title']}, "
            f"{len(spec['items'])} items"
        )
        if args.dry_run:
            print(f"  {spec['instructions']}")
            for item in spec["items"]:
                names = ", ".join(c["path"] for c in item["clips"])
                print(f"  {item['item_id']}: {names}; {item.get('context', 'no text')}")
    if not made["sittings"]:
        print("nothing new to register")
    for item in made["left_out"]:
        print(f"left out {item['cell']}: {item['why']}")
    return 0


def _cmd_verdicts(args) -> int:
    if args.run_dir is None:
        print("verdicts needs --run-dir", file=sys.stderr)
        return 2
    found = read_verdicts(args.run_dir, args.app_commit)
    print(f"{len(found['added'])} verdict lines written")
    for sitting_id, why in found["waiting"].items():
        print(f"no verdicts from {sitting_id}: {why}")
    _print_owner(args.run_dir)
    lines = ledger_lines(args.run_dir)
    if lines:
        print("ledger lines you may run yourself (nothing was written to the ledger):")
    for line in lines:
        print(line)
    return 0


def _print_owner(run_dir: Path) -> None:
    runs = runs_by_cell(run_dir)
    for cell, state in sorted(owner_states(run_dir).items()):
        end = "validated" if state["validated"] else f"not validated: {state['why']}"
        print(
            f"{cell}: check {runs.get(cell, {}).get('state')}, owner {state['verdict']} "
            f"({state['sitting_id']}, {state['date']}); {end}"
        )


def _cmd_app_closed(args, spec, plan) -> int:
    rows = select_cells(plan, _probes(spec), args.tier, args.family)
    lane = app_closed_lane(
        rows, parse_recipes(args.recipe), args.source_dir, parse_clips(args.clip)
    )
    for item in lane:
        print(f"{item['cell']} ({item['tier']}): {item['why']}")
    if args.run_lane:
        command = args.hold_command
        code = run_app_closed(
            command, timeout=args.hold_timeout, launcher=lambda argv: subprocess.call(argv)
        )
        return code
    if lane:
        print(
            "to run them with the app closed: app-closed --run -- <your command> (queue_control.py hold wraps it)"
        )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    hold_command_args: list[str] = []
    if "--" in raw:
        split = raw.index("--")
        raw, hold_command_args = raw[:split], raw[split + 1 :]
    args = _parser().parse_args(raw)
    args.hold_command = hold_command_args
    try:
        return _dispatch(args)
    except (RunError, st.StateError, DamagedFileError, SittingError, RatingSpecError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "readback":
        return _cmd_readback(args)
    if args.command == "sitting":
        return _cmd_sitting(args)
    if args.command == "verdicts":
        return _cmd_verdicts(args)
    if args.command == "report":
        if args.run_dir is None:
            print("report needs --run-dir", file=sys.stderr)
            return 2
        features, timings, count = regenerate(args.run_dir, args.out)
        print(f"wrote {features} and {timings}; {count} cells carry a run")
        _print_owner(args.run_dir)
        return 0
    if args.command == "release":
        if args.run_dir is None or not args.release_note:
            print("release needs --run-dir and --release-note", file=sys.stderr)
            return 2
        released = st.StateFile(args.run_dir / "state.jsonl").release_unknown(args.release_note)
        print(f"released {len(released)} cells; --retry-missing may run them again")
        return 0
    from tools.qualification.system840.ledger import load_ledger

    spec = load_spec(args.spec_dir)
    inventory = load_inventory(
        webui_root=args.webui_root,
        asset_cache=args.asset_cache,
        model_roots=args.model_root,
        comfy_kinds=video_folder_kinds() if args.comfy_models else None,
        # Searched whenever the image sources are given, as the face pass is an image feature.
        face_folders=face_model_folders(args.webui_root)
        if args.webui_root or args.asset_cache
        else (),
        controlnet_root=controlnet_folder(args.webui_root)
        if args.webui_root or args.asset_cache
        else None,
    )
    results = run_probe(spec, inventory, ledger_statuses(load_ledger(args.ledger)))
    sha = args.main_sha or main_sha()
    args.source_dir = args.source_dir or default_source_dir()
    real_write = args.command == "write" and not args.dry_run
    with tempfile.TemporaryDirectory(prefix="matrix_src_") as scratch:
        # The test-pattern picture is only kept by a real write; the digest uses its content hash, not its path.
        intents = build_intents(
            spec, results, inventory, source_dir=args.source_dir if real_write else Path(scratch)
        )
    plan = build_plan(spec, results, sha, intents)
    for note in inventory.notes:
        print(f"note: {note}", file=sys.stderr)

    if args.command == "run":
        return _cmd_run(args, spec, results, intents, plan)
    if args.command == "app-closed":
        return _cmd_app_closed(args, spec, plan)
    if args.command == "probe":
        print(format_table(results))
    elif args.command == "plan":
        print(format_table([r for r in results if r.outcome == "runnable"]))
        print(f"runnable {len(plan['cells'])} of {len(results)}; digest {plan['digest']}")
        for item in intents:
            if "refusal" in item and item["intent"].get("kind") != "video":
                print(f"product refusal {item['intent']['cell']}: {item['refusal']}")
        for line in video_lines(spec, results, intents):
            print(line)
    else:
        if args.dry_run:
            print(format_table(results))
            for line in video_lines(spec, results, intents):
                print(line)
            print(
                f"dry run: would write matrix_features.json and matrix_timings.json to {args.out}; digest {plan['digest']}"
            )
        else:
            features, timings = write_catalogue(results, plan, args.out)
            print(f"wrote {features} and {timings}; digest {plan['digest']}")
    return 0
