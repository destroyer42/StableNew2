"""Enforce StableNew's physical-line ratchet on controllers and on every large source file.

In ``tools/ci/controller_surface_baseline.json``, and only ever shrinking:

* ``ceilings`` (top-level controllers), ``module_ceilings`` (other controller-surface modules, which the coverage guard
  also watches) and ``source_ceilings`` (every other file that had 1,500 lines or more): the file may not grow.
* ``recorded_large_files``: files of 801 to 1,499 lines. They may not reach 1,500.
* Any other ``src`` Python file, new ones included, may not pass 800 lines, and any other top-level controller may not
  pass ``new_controller_limit``.

    python tools/ci/check_controller_surface.py            # check
    python tools/ci/check_controller_surface.py --update   # lower ceilings and drop entries; never raises or adds
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = Path("tools/ci/controller_surface_baseline.json")
CONTROLLER_DIR = Path("src/controller")
SOURCE_DIR = Path("src")
NEW_SOURCE_LIMIT = 800
LARGE_FILE_LIMIT = 1500


@dataclass(frozen=True, order=True)
class ControllerSurfaceIssue:
    """One deterministic controller-surface failure."""

    code: str
    path: str
    detail: str

    def format(self) -> str:
        return f"{self.code}: {self.path}: {self.detail}"


def _line_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def _ceiling_map(raw: Any, name: str) -> dict[str, int]:
    if not isinstance(raw, dict):
        raise ValueError(f"{name} must be an object")
    ceilings: dict[str, int] = {}
    for raw_path, raw_ceiling in raw.items():
        path_key = str(raw_path).replace("\\", "/")
        if not isinstance(raw_ceiling, int) or raw_ceiling < 1:
            raise ValueError(f"ceiling for {path_key} must be a positive integer")
        ceilings[path_key] = raw_ceiling
    return ceilings


def _load_baseline(path: Path) -> tuple[int, dict[str, int], dict[str, int]]:
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != 1:
        raise ValueError("unsupported controller baseline schema")
    if payload.get("metric") != "physical_lines":
        raise ValueError("controller baseline metric must be physical_lines")

    new_limit = payload.get("new_controller_limit")
    if not isinstance(new_limit, int) or new_limit < 1:
        raise ValueError("new_controller_limit must be a positive integer")

    ceilings = _ceiling_map(payload.get("ceilings"), "controller ceilings")
    for path_key in ceilings:
        if Path(path_key).parent.as_posix() != CONTROLLER_DIR.as_posix():
            raise ValueError(f"ceiling is not a top-level controller: {path_key}")
    module_ceilings = _ceiling_map(payload.get("module_ceilings", {}), "module ceilings")
    for path_key in module_ceilings:
        if Path(path_key).parent.as_posix() == CONTROLLER_DIR.as_posix():
            raise ValueError(f"a top-level controller belongs in ceilings: {path_key}")
    return new_limit, ceilings, module_ceilings


def _is_top_level_controller(path_key: str) -> bool:
    return Path(path_key).parent.as_posix() == CONTROLLER_DIR.as_posix()


def _load_size_records(path: Path) -> tuple[dict[str, int], list[str]]:
    """``source_ceilings`` and ``recorded_large_files``; a file may appear in only one list of the baseline."""

    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    source_ceilings = _ceiling_map(payload.get("source_ceilings", {}), "source ceilings")
    recorded = payload.get("recorded_large_files", [])
    if not isinstance(recorded, list) or not all(isinstance(item, str) for item in recorded):
        raise ValueError("recorded_large_files must be a list of paths")
    seen = {*payload.get("ceilings", {}), *payload.get("module_ceilings", {})}
    for path_key in [*source_ceilings, *recorded]:
        if _is_top_level_controller(path_key):
            raise ValueError(f"a top-level controller belongs in ceilings: {path_key}")
        if path_key in seen:
            raise ValueError(f"listed twice in the baseline: {path_key}")
        seen.add(path_key)
    return source_ceilings, recorded


def inspect_controller_surfaces(
    root: Path | str,
    baseline_path: Path | str | None = None,
) -> list[ControllerSurfaceIssue]:
    """Return growth, stale-ratchet, and new-oversized-file failures."""

    repo_root = Path(root).resolve()
    baseline_file = (
        Path(baseline_path).resolve() if baseline_path is not None else repo_root / DEFAULT_BASELINE
    )
    new_limit, ceilings, module_ceilings = _load_baseline(baseline_file)
    source_ceilings, recorded = _load_size_records(baseline_file)
    issues: list[ControllerSurfaceIssue] = []

    def report(code: str, path_key: str, detail: str) -> None:
        issues.append(ControllerSurfaceIssue(code, path_key, detail))

    def missing(path_key: str) -> bool:
        if (repo_root / path_key).is_file():
            return False
        report(
            "RATCHET_TARGET_MISSING",
            path_key,
            "remove or revise the checked-in entry with the source change",
        )
        return True

    all_ceilings = {**ceilings, **module_ceilings, **source_ceilings}
    for relative_path, ceiling in sorted(all_ceilings.items()):
        if missing(relative_path):
            continue
        actual = _line_count(repo_root / relative_path)
        if actual > ceiling:
            report(
                "CONTROLLER_GROWTH" if relative_path in ceilings else "MODULE_GROWTH",
                relative_path,
                f"physical lines grew from ceiling {ceiling} to {actual}; "
                "extract a module instead of raising the ceiling",
            )
        elif relative_path in source_ceilings and actual <= NEW_SOURCE_LIMIT:
            report(
                "CEILING_NOT_NEEDED",
                relative_path,
                f"physical lines fell to {actual}, within the {NEW_SOURCE_LIMIT}-line limit; "
                "remove the entry (--update)",
            )
        elif actual < ceiling:
            report(
                "CEILING_NOT_LOWERED",
                relative_path,
                f"physical lines fell to {actual}; lower the checked-in ceiling from {ceiling} "
                "(--update)",
            )

    for relative_path in sorted(recorded):
        if missing(relative_path):
            continue
        actual = _line_count(repo_root / relative_path)
        if actual >= LARGE_FILE_LIMIT:
            report(
                "LARGE_FILE_GROWTH",
                relative_path,
                f"{actual} physical lines; a recorded file may not reach {LARGE_FILE_LIMIT}; "
                "extract a module",
            )
        elif actual <= NEW_SOURCE_LIMIT:
            report(
                "RECORD_NOT_NEEDED",
                relative_path,
                f"physical lines fell to {actual}, within the {NEW_SOURCE_LIMIT}-line limit; "
                "remove the entry (--update)",
            )

    listed = {*all_ceilings, *recorded}
    for source_path in sorted((repo_root / SOURCE_DIR).rglob("*.py")):
        relative_path = source_path.relative_to(repo_root).as_posix()
        if "__pycache__" in source_path.parts or relative_path in listed:
            continue
        actual = _line_count(source_path)
        if _is_top_level_controller(relative_path) and actual > new_limit:
            report(
                "NEW_OVERSIZED_CONTROLLER",
                relative_path,
                f"{actual} physical lines exceeds the new-controller limit {new_limit}; "
                "extract a module",
            )
        elif actual > NEW_SOURCE_LIMIT:
            report(
                "NEW_OVERSIZED_SOURCE",
                relative_path,
                f"{actual} physical lines exceeds the {NEW_SOURCE_LIMIT}-line limit; "
                "extract a module",
            )

    return sorted(issues)


def lock_in_improvements(root: Path | str, baseline_path: Path | str | None = None) -> None:
    """Lower ceilings to the current sizes and drop entries no longer needed. Nothing is raised or added."""

    repo_root = Path(root).resolve()
    baseline_file = (
        Path(baseline_path).resolve() if baseline_path is not None else repo_root / DEFAULT_BASELINE
    )
    _load_baseline(baseline_file)
    _load_size_records(baseline_file)
    payload: dict[str, Any] = json.loads(baseline_file.read_text(encoding="utf-8"))

    def size(path_key: str) -> int | None:
        path = repo_root / path_key
        return _line_count(path) if path.is_file() else None

    for name in ("ceilings", "module_ceilings", "source_ceilings"):
        if name not in payload:
            continue
        lowered: dict[str, int] = {}
        for path_key, ceiling in payload[name].items():
            actual = size(path_key)
            if actual is None or (name == "source_ceilings" and actual <= NEW_SOURCE_LIMIT):
                continue
            lowered[path_key] = min(ceiling, actual)
        payload[name] = lowered
    if "recorded_large_files" in payload:
        payload["recorded_large_files"] = [
            path_key
            for path_key in payload["recorded_large_files"]
            if (size(path_key) or 0) > NEW_SOURCE_LIMIT
        ]
    baseline_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="repository root")
    parser.add_argument("--baseline", help="baseline file; defaults inside the root")
    parser.add_argument(
        "--update",
        action="store_true",
        help="lower ceilings and drop entries no longer needed; never raises or adds",
    )
    args = parser.parse_args(argv)

    try:
        if args.update:
            lock_in_improvements(args.root, args.baseline)
        issues = inspect_controller_surfaces(args.root, args.baseline)
        baseline_path = (
            Path(args.baseline).resolve()
            if args.baseline
            else Path(args.root).resolve() / DEFAULT_BASELINE
        )
        new_limit, ceilings, module_ceilings = _load_baseline(baseline_path)
        source_ceilings, recorded = _load_size_records(baseline_path)
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"Controller surface ratchet failed: {exc}", file=sys.stderr)
        return 2

    if issues:
        print(f"Controller surface ratchet FAILED ({len(issues)} issue(s))", file=sys.stderr)
        for issue in issues:
            print(f"  {issue.format()}", file=sys.stderr)
        return 1

    print(
        "Controller surface ratchet OK "
        f"({len(ceilings)} controllers and {len(module_ceilings)} other modules ratcheted; "
        f"{len(source_ceilings)} more file-size ceilings, {len(recorded)} recorded large files; "
        f"new-controller limit {new_limit}, new-source limit {NEW_SOURCE_LIMIT} physical lines)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
