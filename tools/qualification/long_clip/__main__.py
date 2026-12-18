"""VIDEO-06B CLI; never run a physical trial or register ratings without fresh owner approval.

Offline: plan --inputs pictures.json --root R; check --root R;
report --root R --report DIR. See plan.py for the six-picture input schema.
Future PC-only: run --root R --run --plan-digest D --jobs-db DB --report DIR
[--resume] [--session-hours H] [--comfy-root DIR --comfy-release v0.48.2 --comfy-port 8191];
sitting --root R [--register --rating-folder DIR]. The run requires an idle queue,
preinstalled hash-pinned files and the owner's RIFLEx k, and never downloads.
--resume continues the same root and plan digest: finished clips are re-checked and skipped,
others are redone (at most two submissions per clip). --jobs-db is opened read-only.
Keep reports under reports/video-06b in the owner's checkout in that PC phase.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.utils.atomic_io import atomic_write_json
from src.video.managed_comfy_runtime import verify_a14b_launch_args
from src.video.owned_comfy_nodes import load_owned_nodes, owned_node_problem
from tools.qualification.bernini_trial.run import (
    Layout,
    RunStopped,
    TrialRefused,
    TrialRuntime,
    active_jobs,
    load_results,
)
from tools.qualification.long_clip import plan as plan_mod
from tools.qualification.long_clip import run as run_mod
from tools.qualification.long_clip import sitting as sitting_mod
from tools.qualification.wan_move.run import check_models


class Runtime(TrialRuntime):
    """Use existing managed ownership; verify launch policy and owned node identity."""

    def start(self) -> str:
        if "--disable-pinned-memory" not in self.command:
            raise TrialRefused("long clips require --disable-pinned-memory")
        verify_a14b_launch_args(self.command, "baseline")
        return super().start()

    def verify_nodes(self, info: dict) -> None:
        problem = owned_node_problem(
            info,
            "StableNewRiflexPatch",
            "stablenew_riflex_patch.py",
            self._manager.launched_owned_nodes,
            load_owned_nodes(),
        )
        if problem:
            raise RunStopped(problem)


def model_folders(runtime: Runtime) -> dict[str, list[Path]]:
    """The runtime's search folders plus the chosen install's own ``models/clip_vision``."""

    folders = dict(runtime.prepare())
    folders["clip_vision"] = [
        *folders.get("clip_vision", []),
        runtime.workdir / "models" / "clip_vision",
    ]
    return folders


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "check", "run", "sitting", "report"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--plan-digest")
    parser.add_argument("--jobs-db", type=Path)
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--rating-folder", type=Path)
    parser.add_argument("--resume", action="store_true", help="continue an existing root")
    parser.add_argument("--session-hours", type=float, help="stop before the next clip after this")
    parser.add_argument("--comfy-root", type=Path, help="folder holding <release>-py<minor>")
    parser.add_argument("--comfy-release", help="release of that install, e.g. v0.48.2")
    parser.add_argument("--comfy-port", type=int, default=8188)
    args = parser.parse_args(argv)
    layout = Layout(args.root / "run")
    plan_file = args.root / "plan.json"
    try:
        if args.command == "plan":
            if not args.inputs or plan_file.exists() or layout.root.exists():
                raise ValueError("plan needs --inputs and a fresh root; preserve existing evidence")
            plan = plan_mod.make_plan(args.inputs)
            atomic_write_json(plan_file, plan, indent=1)
            print(f"30 clips; plan digest {plan_mod.plan_digest(plan)}")
            return 0
        plan = plan_mod.load_plan(plan_file)
        digest = plan_mod.plan_digest(plan)
        if args.command == "run":
            if not args.run or args.plan_digest != digest or not args.jobs_db or not args.report:
                raise ValueError(f"run needs --run, --report, --jobs-db and --plan-digest {digest}")
            plan_mod.check_inputs(plan)
            # No runtime/model/database access above the explicit physical-run gate.
            if active_jobs(args.jobs_db) != 0:
                raise ValueError("app queue must be empty; phone submissions take priority")
            if (layout.results.exists() or layout.submitted.exists()) and not args.resume:
                raise ValueError("existing run evidence: pass --resume to continue it; it is kept")
            runtime = Runtime(
                layout,
                args.root / "models",
                port=args.comfy_port,
                install_root=args.comfy_root,
                release=args.comfy_release,
            )
            check_models(plan, model_folders(runtime), cache_file=layout.hash_cache)
            try:
                outcome = run_mod.run_trial(
                    plan,
                    layout,
                    runtime,
                    queue_count=lambda: active_jobs(args.jobs_db),
                    resume=args.resume,
                    session_seconds=args.session_hours * 3600 if args.session_hours else None,
                )
                if outcome.get("paused"):
                    print(f"PAUSED: {outcome['paused']}")
            except RunStopped as exc:
                results = load_results(layout, digest)
                print(f"STOPPED: {exc}")
                print(sitting_mod.write_report(plan, results, args.report))
                return 2
            print(sitting_mod.write_report(plan, load_results(layout, digest), args.report))
            return 0
        if args.command == "check":
            plan_mod.check_inputs(plan)
            print(
                f"offline input and graph checks PASS; models/runtime NOT CHECKED; digest {digest}"
            )
            return 0
        # Reviewing failed evidence must reach precheck/report, including a mismatched digest.
        results = (
            json.loads(layout.results.read_text(encoding="utf-8"))
            if layout.results.exists()
            else {"plan_digest": digest, "rows": [], "stop_reason": ""}
        )
        if args.command == "report":
            if not args.report:
                raise ValueError("report needs --report DIR")
            print(sitting_mod.write_report(plan, results, args.report))
            return 0
        if reasons := sitting_mod.precheck(plan, results):
            report = sitting_mod.write_report(plan, results, layout.root / "precheck")
            raise ValueError("; ".join(reasons) + f"; report: {report}")
        folder, keys = layout.root / "sitting", layout.root / "keys"
        if not (folder / "rating_set.json").exists():
            sitting_mod.build_sitting(plan, results, folder, keys)
        if args.register:
            if not args.rating_folder:
                raise ValueError("registration needs an explicit --rating-folder")
            print(sitting_mod.register_sitting(plan, results, folder, keys, args.rating_folder))
        else:
            print(folder / "rating_set.json")
        return 0
    except (plan_mod.SourceRefused, TrialRefused, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"REFUSED: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
