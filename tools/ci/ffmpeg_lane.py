"""The hosted FFmpeg lane: run the tests behind an FFmpeg skip guard, on a runner that has FFmpeg (AUDIT-05).

    python tools/ci/ffmpeg_lane.py --out-dir DIR

The census runners have no FFmpeg, so those tests skip there. The lane picks the files that name a guard, then (as a
pytest plugin, ``-p ffmpeg_lane``) keeps only the tests with an FFmpeg ``skipif`` mark, or whose own or fixtures'
source skips for FFmpeg. It fails if any of them still skips for want of FFmpeg. ``census_shards.py verify`` checks
that every such census skip did run here, so a guard this selection misses fails the census verdict.
"""

from __future__ import annotations

import argparse
import inspect
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import census_shards  # noqa: E402
import skip_ceiling  # noqa: E402

ROOT = census_shards.ROOT
GUARD = re.compile(
    r"\b(?:needs_ffmpeg|FFMPEG_AVAILABLE|NO_FFMPEG)\b"
    r"|(?i:[\"']ffmpeg[^\"'\n]*(?:not installed|not available|unavailable))"
    r"|resolve_ffmpeg_executable\(\) is None"
    r"|\bskipif\([^\n]*\bFFMPEG\b"
)


def lane_files(root: Path = ROOT) -> list[str]:
    return [
        path
        for path in census_shards.active_test_files(root)
        if GUARD.search((root / path).read_text(encoding="utf-8-sig"))
    ]


# A skip raised in a test or fixture body, or a fixture that asks the guard itself.
BODY_GUARD = re.compile(r"(?i:skip[(][^)\n]*ffmpeg)|if NO_FFMPEG")


def _source(function: Any) -> str:
    try:
        return inspect.getsource(function)
    except (OSError, TypeError):
        return ""


def guarded(item: Any) -> bool:
    """Whether this collected test skips when FFmpeg is missing."""

    if any(
        "ffmpeg" in str(mark.kwargs.get("reason", "")).lower()
        for mark in item.iter_markers("skipif")
    ):
        return True
    functions = [getattr(item, "function", None)]
    fixtures = getattr(item, "_fixtureinfo", None)
    if fixtures is not None:
        functions += [d.func for defs in fixtures.name2fixturedefs.values() for d in defs]
    functions = [function for function in functions if function is not None]
    # One level of helpers: a module-level function the test or fixture names may be what skips.
    for function in list(functions):
        code = getattr(function, "__code__", None)
        names = code.co_names if code else ()
        functions += [
            h
            for h in (getattr(function, "__globals__", {}).get(n) for n in names)
            if inspect.isfunction(h)
        ]
    return any(BODY_GUARD.search(_source(function)) for function in functions)


def pytest_collection_modifyitems(config: Any, items: list[Any]) -> None:
    """Loaded with ``-p ffmpeg_lane``: keep only the guarded tests."""

    dropped = [item for item in items if not guarded(item)]
    config.hook.pytest_deselected(items=dropped)
    items[:] = [item for item in items if item not in dropped]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    files = lane_files()
    if not files:
        sys.stderr.write("ffmpeg_lane: no guarded test file found\n")
        return 1
    args.out_dir.mkdir(parents=True, exist_ok=True)
    argsfile = args.out_dir / "ffmpeg-lane.args"
    argsfile.write_text("\n".join(files) + "\n", encoding="utf-8")
    xml_path = args.out_dir / "ffmpeg-lane.xml"
    command = [sys.executable, "-m", "pytest", "-p", "ffmpeg_lane", *census_shards.pytest_args()]
    command += [f"--junitxml={xml_path}", f"@{argsfile}"]
    path = os.pathsep.join(
        filter(None, [str(Path(__file__).resolve().parent), os.environ.get("PYTHONPATH")])
    )
    returncode = subprocess.run(
        command, cwd=ROOT, env={**os.environ, "PYTHONPATH": path}, check=False
    ).returncode
    if not xml_path.is_file():
        return returncode or 1
    groups = skip_ceiling.load()
    unrun = sorted(
        "::".join(key)
        for key, reason in skip_ceiling.outcomes(xml_path).items()
        if reason and skip_ceiling.group_of(reason, groups) == skip_ceiling.FFMPEG_GROUP
    )
    if unrun:
        sys.stderr.write(f"ffmpeg_lane: {len(unrun)} tests still skipped for FFmpeg: {unrun[:5]}\n")
        return returncode or 1
    return returncode


if __name__ == "__main__":
    raise SystemExit(main())
