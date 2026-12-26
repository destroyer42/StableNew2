"""VIDEO-05B, gate 2: SVI 2.0 Pro against today's Continue (a screen, not product work).

    python -m tools.qualification.svi_gate2 run --root DIR --cont3-run DIR --pictures DIR --models-root DIR
    python -m tools.qualification.svi_gate2 sitting --root DIR --cont3-run DIR --pictures DIR --report DIR --hard A B
    python -m tools.qualification.svi_gate2 read --report DIR

``run`` needs the queue paused (``tools/queue_control.py``). It uses a ComfyUI it starts itself and carries on where it
stopped. Nothing downloads. Register the built set with ``tools/review_gateway_rating.py register ... --prepared``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from tools.qualification.bernini_trial.run import Layout, TrialRuntime
from tools.qualification.svi_gate2 import plan as plan_mod
from tools.qualification.svi_gate2 import sitting as sitting_mod
from tools.qualification.svi_gate2.run import Screen


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tools.qualification.svi_gate2", description=__doc__)
    p.add_argument("command", choices=("run", "sitting", "read"))
    for name in ("root", "cont3-run", "pictures", "models-root", "report"):
        p.add_argument(f"--{name}", default="")
    p.add_argument("--hard", nargs="*", default=[], help="hard cases to add to the sitting")
    args = p.parse_args(argv)
    report = Path(args.report)
    folder, keys = report / "sitting", report / "keys"
    if args.command == "read":
        print(json.dumps(sitting_mod.read(folder, keys), indent=1))
        return 0
    screen = Screen(
        plan_mod.load(), Layout(Path(args.root)), Path(args.cont3_run), Path(args.pictures)
    )
    if args.command == "run":
        runtime = TrialRuntime(screen.layout, Path(args.models_root))
        runtime.prepare()
        screen.run(runtime)
        return 0
    names = [c["case"] for c in plan_mod.cases(screen.plan) if c["group"] == plan_mod.MAIN]
    print(sitting_mod.build(screen, [*names, *args.hard], folder, keys))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
