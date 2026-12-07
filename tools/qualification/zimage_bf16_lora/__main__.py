"""Z9 accept check (design: ``docs/work_packages/Z9_bf16_lora_slot.md``). The study folder is outside the repository.

    python -m tools.qualification.zimage_bf16_lora --dry-run [--plan-digest D] [--workdir DIR]
    python -m tools.qualification.zimage_bf16_lora --run --plan-digest D [--workdir DIR]
    python -m tools.qualification.zimage_bf16_lora --report [--workdir DIR]

``--dry-run`` compiles the eight jobs offline, checks them, prints them with the plan digest and writes ``plan.json``.
No GPU, Forge, queue or app. ``--run`` refuses unless ``--plan-digest`` is that digest, while StableNew (port 47631) or
any listener on the managed Forge's endpoint is up, or when the folder already holds a run; it then starts one managed
Forge, runs the pictures, stops it and writes the report. ``--report`` rebuilds the report from the finished run.

Exit codes: 0 ok (for ``--run`` and ``--report``: the check passed), 1 refused, 2 stopped before it finished,
3 refused at the guards (the app or a Forge is up), 5 the check did not pass.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json, atomic_write_text
from tools.qualification.char_lib_cls1.run import Guards, RunRefused
from tools.qualification.zimage_bf16_lora import plan as plan_mod
from tools.qualification.zimage_bf16_lora import run as run_mod

DEFAULT_WORKDIR = Path.home() / "qual" / "z9" / "study"
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_GUARD, EXIT_FAILED = 0, 1, 2, 3, 5


def _compile() -> tuple[list, list[dict[str, Any]], str]:
    pairs = plan_mod.compile_all()
    rows = [plan_mod.describe(picture, record) for picture, record in pairs]
    return pairs, rows, plan_mod.plan_digest(rows)


def _write_report(folder: Path) -> int:
    document = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    report = run_mod.build_report(document)
    atomic_write_json(folder / "report.json", report, indent=1)
    text = run_mod.report_text(report)
    atomic_write_text(folder / "report.md", text)
    print(text)
    print(f"report written: {folder / 'report.md'}")
    return EXIT_OK if report["passed"] else EXIT_FAILED


def dry_run(folder: Path, given_digest: str) -> int:
    _pairs, rows, digest = _compile()
    print(f"Z9 check: {len(rows)} pictures, {plan_mod.PROFILE.reference()}, one managed Forge")
    for row in rows:
        loras = " + ".join(f"{x['name']} {x['strength']:g}" for x in row["loras"]) or "no LoRA"
        print(f"  {row['job_id']}: seed {row['seed']}, {row['size'][0]}x{row['size'][1]}, {loras}")
    for prompt_id, (_seed, text) in plan_mod.PROMPTS.items():
        print(f"  prompt {prompt_id}: {text}")
    print(
        f"pass rule: all complete, no out-of-memory or device loss, each LoRA picture at least "
        f"{plan_mod.MIN_MEAN_DIFF:g} mean difference from its control"
    )
    print(f"plan digest: {digest}")
    if given_digest:
        print(
            f"--plan-digest {'matches' if given_digest == digest else 'DOES NOT MATCH'} this plan"
        )
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_json(folder / "plan.json", {"plan_sha256": digest, "pictures": rows}, indent=1)
    print(f"plan written: {folder / 'plan.json'}")
    return EXIT_OK


def run_check(
    folder: Path,
    given_digest: str,
    *,
    guards: Guards | None = None,
    executor: Callable[..., dict] | None = None,
) -> int:
    pairs, rows, digest = _compile()
    if given_digest != digest:
        print(f"STOP: --plan-digest {given_digest!r} is not this plan's {digest}; nothing was run.")
        return EXIT_REFUSED
    try:
        (guards or Guards()).check()
    except RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_GUARD
    if (folder / "submitted.json").exists():
        print(f"STOP: {folder} already holds a run; use a new --workdir. Nothing was run.")
        return EXIT_REFUSED
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_json(folder / "plan.json", {"plan_sha256": digest, "pictures": rows}, indent=1)
    descriptions = {row["job_id"]: row for row in rows}
    try:
        document = (executor or run_mod.execute)(folder, pairs, descriptions, plan_sha=digest)
    except Exception as exc:  # noqa: BLE001 - a runtime that will not start or never lists the checkpoint
        print(f"STOP: {type(exc).__name__}: {exc}")
        return EXIT_STOPPED
    code = _write_report(folder)
    return code if document.get("complete") else EXIT_STOPPED


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        prog="zimage_bf16_lora",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    for flag in ("dry-run", "run", "report"):
        mode.add_argument(f"--{flag}", action="store_true")
    parser.add_argument("--plan-digest", default="")
    parser.add_argument("--workdir", type=Path, default=DEFAULT_WORKDIR)
    args = parser.parse_args(argv)
    folder = args.workdir.resolve()
    try:
        if args.report:
            return _write_report(folder)
        if args.run:
            return run_check(folder, args.plan_digest)
        return dry_run(folder, args.plan_digest)
    except (OSError, ValueError, KeyError) as error:
        print(f"zimage_bf16_lora: {error}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
