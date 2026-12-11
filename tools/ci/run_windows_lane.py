"""Run the Windows platform-contract lane (audit P1-3).

StableNew is a Windows desktop application, but the census runs on Linux. This lane runs, on a Windows runner, the tests
whose behavior depends on the operating system: process containment and ownership, atomic file replacement and sharing
violations, Windows paths and path escaping in JSON, SQLite persistence, the Photo Optimize Windows migration recovery,
and Tk construction and desktop pixel/DPI geometry. It is a platform contract, not a substitute for GPU/Forge/SVD hardware qualification, which
stays opt-in and local.

Targets are explicit (a positive list, like the required smoke) so a new test never joins the lane by accident; the
policy test checks every entry still exists. Reuses the isolated, pollution-detecting pytest runner of the other gates.

    python tools/ci/run_windows_lane.py                      # the whole lane, one pytest process
    python tools/ci/run_windows_lane.py --shards 3 --index 0  # one timing-weighted shard of the lane (CI runs one job each)

Sharding reuses the census partition (``census_shards`` / ``census_weights``): the targets expand to concrete test files,
whole files are assigned longest-processing-time-first by the recorded timing manifest, and shard I runs only its files.
Each shard stays a separate, isolated pytest process (no in-process parallelism: the containment and Tk tests need it).
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

import census_shards
import census_weights
from run_collection_gate import ROOT, repository_test_target, run_pytest_gate

WINDOWS_LANE_TARGETS = (
    # process ownership and containment (anonymous job objects; stopping one manager never reaches another's processes)
    "tests/utils/test_job_object_isolation.py",
    "tests/utils/test_process_container_v2.py",
    # fail-closed child containment: suspended start, job-object attach, tree kill, owner death (needs a real job object)
    "tests/utils/test_process_containment_failsafe.py",
    "tests/utils/test_managed_process.py",
    # fail-closed WebUI launch containment: suspended start, anonymous kill-on-close job, unwind, external isolation
    "tests/api/test_webui_containment_failsafe.py",
    "tests/api",
    "tests/safety",
    "tests/services/test_runtime_transition_service.py",
    # crash-safe state writes, sharing violations on os.replace, Windows paths, JSON-escaped backslashes
    "tests/utils/test_atomic_io.py",
    "tests/state",
    "tests/assets",
    "tests/photo_optimize",
    "tests/tools/test_diagnose_asset_registry_cache_145.py",
    # SQLite persistence and legacy migration on NTFS
    "tests/queue/test_job_repository_sqlite.py",
    "tests/migrations",
    # production construction path (startup gate, NJR strictness) and application bootstrap
    "tests/controller/test_production_wiring_startup_gate.py",
    "tests/app",
    # Tk construction and desktop pixel/DPI geometry on a real Windows desktop session
    "tests/gui_v2/test_p0_6_silent_failure_regressions.py",
    "tests/gui_v2/test_workspace_layout_resilience_v2.py",
)


def lane_files(root: Path = ROOT) -> list[str]:
    """Every test file the lane's targets select (repo-relative POSIX paths), as pytest would collect them.

    A file target is itself; a directory target is every ``test_*.py`` below it that pytest's ``norecursedirs`` keeps.
    The census ``--ignore`` list is deliberately not applied: the lane never passed it, so it selects what it always did.
    """

    active = census_shards.active_test_files(root, excludes=())
    selected: set[str] = set()
    for target in WINDOWS_LANE_TARGETS:
        path = target.partition("::")[0].rstrip("/")
        if (root / path).is_file():
            selected.add(path)
        else:
            selected.update(f for f in active if f.startswith(path + "/"))
    return sorted(selected)


def shard_files(shard_count: int, index: int, root: Path = ROOT) -> list[str]:
    """The files of shard ``index`` of ``shard_count`` under the committed census timing manifest."""

    census_shards.check_index(shard_count, index)
    timings = census_weights.load_timings(census_shards.timings_path(root))
    return census_weights.weighted_partition(lane_files(root), shard_count, timings)[index]


def build_command(shard_count: int = 1, index: int = 0) -> list[str]:
    """The pytest arguments: the original targets for the whole lane, or the explicit files of one shard."""

    census_shards.check_index(shard_count, index)
    targets = WINDOWS_LANE_TARGETS if shard_count == 1 else tuple(shard_files(shard_count, index))
    return [
        "-q",
        "-rfE",
        "--tb=short",
        "--timeout=300",
        "--durations=15",
        *(repository_test_target(t) for t in targets),
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the Windows platform-contract lane (or one shard of it)."
    )
    parser.add_argument(
        "--shards",
        type=int,
        default=1,
        help="split the lane into N timing-weighted shards (default 1)",
    )
    parser.add_argument("--index", type=int, default=0, help="the shard to run, 0..N-1 (default 0)")
    args = parser.parse_args(argv)
    try:
        command = build_command(args.shards, args.index)
    except ValueError as exc:
        parser.error(str(exc))
    if args.shards > 1:
        count = len(command) - command.index("--durations=15") - 1
        print(f"windows lane shard {args.index}/{args.shards}: {count} test files")
    return run_pytest_gate(command)


if __name__ == "__main__":
    raise SystemExit(main())
