"""The run summary: which tests run and why, and on a full run what a selection would have missed. Standard library only.

Never supplies pytest arguments or changes a verdict. Missing/invalid evidence is reported as unavailable.
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from census_summary import module_file_from_classname  # noqa: E402


def _code(value: object) -> str:
    return f"<code>{html.escape(str(value)).replace(chr(10), ' ').replace(chr(13), ' ')}</code>"


def scope_lines(plan: dict) -> list[str]:
    """Which tests run and why, in a few lines (CI-PR-AFFECTED)."""

    tests, jobs = plan["tests"], plan["jobs"]
    if plan["cheap_path"]:
        what = "No tests: documentation only, or already tested."
    elif tests["scope"] == "full":
        what = f"Every test runs: {_code(tests['reason'])}"
    else:
        what = (
            f"{len(tests['files'])} test files run: {tests['always_run_count']} on the always-run list and "
            f"{tests['affected_count']} more that this change can affect. main runs everything after the merge."
        )
    return ["## Tests in this run", "", what, "", f"{len(jobs)} jobs: {', '.join(jobs)}", ""]


def report(plan_path: Path, results_dir: Path | None = None, *, shards: int = 5) -> str:
    """List failing nodes and changed test files outside the selected file set, even with partial results."""

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    head = scope_lines(plan) if "tests" in plan else []
    if head and (plan["cheap_path"] or plan["tests"]["scope"] != "full"):
        return "\n".join(head)
    shadow = plan["affected_shadow"]
    selected = set(shadow["selected_files"])
    changed = plan["changed_files"]
    if not all(isinstance(path, str) for path in [*selected, *changed]):
        raise ValueError("plan paths must be strings")
    edited_misses = sorted(
        path
        for path in changed
        if path.startswith("tests/")
        and Path(path).name.startswith("test_")
        and path.endswith(".py")
        and path not in selected
    )
    failed_misses: set[str] = set()
    notes = []
    if results_dir is None:
        notes.append("Shard results unavailable in this job; see full-suite when it runs.")
    else:
        for index in range(shards):
            path = results_dir / f"census-shard-{index}.xml"
            try:
                tree = ET.parse(path)
            except (OSError, ET.ParseError) as exc:
                notes.append(f"Shard {index} unavailable: {exc}")
                continue
            for case in tree.iter("testcase"):
                if case.find("failure") is None and case.find("error") is None:
                    continue
                classname = case.get("classname") or ""
                name = case.get("name") or "(unknown)"
                file = case.get("file") or module_file_from_classname(classname or name)
                if file.replace("\\", "/") not in selected:
                    failed_misses.add(f"{classname}::{name}")
    return "\n".join(
        [
            *head,
            "## Affected-test shadow (measurement only)",
            "",
            f"Selected {shadow['selected_count']} / {shadow['full_count']} census test files. Full execution is unchanged.",
            f"Fallback to everything: {_code(shadow['fallback_reason'] or 'none')}",
            "",
            "### Failed tests outside selection",
            *(f"- {_code(node)}" for node in sorted(failed_misses)),
            *([] if failed_misses else ["None observed in available shard results."]),
            "",
            "### PR-edited test files outside selection",
            *(f"- {_code(path)}" for path in edited_misses),
            *([] if edited_misses else ["None."]),
            "",
            *(f"- {_code(note)}" for note in notes),
            "",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--results-dir", type=Path)
    parser.add_argument("--shards", type=int, default=5)
    args = parser.parse_args(argv)
    try:
        print(report(args.plan, args.results_dir, shards=args.shards))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"## Affected-test shadow\n\nReport unavailable: {_code(exc)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
