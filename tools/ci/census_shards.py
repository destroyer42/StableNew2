"""PR-DEVEX-CENSUS-140/150: deterministic file-level sharding of the full deterministic census.

The full census runs the same pytest surface as before; only its execution is split. The partition is a pure function
of ``(active test files, tools/ci/census_timings.json, shard count)``: whole files are assigned longest-processing-time
first by integer-millisecond weight (``census_weights``), so shards finish together instead of being balanced only by
file count. A new test file is assigned automatically (median weight), a missing timing file degrades to uniform
weights, a corrupt one fails closed, the result is identical on Linux and Windows, and any shard count >= 1 works.
Whole files are never split, so test-order/fixture behavior inside a file is unchanged. Standard library only (it runs
before and after the application environment exists).

Subcommands::

    plan            --shards N --index I [--out FILE]   print/write the files of one shard (pytest @argsfile)
    run-shard       --shards N --index I --out-dir DIR  run ordinary pytest for one shard, write xml/manifest/result json
    verify          --shards N --results-dir DIR        aggregate gate: partition + artifacts + exit codes + merged census
    simulate        [--max-shards N]                    predicted makespan/imbalance per shard count (no tests run)
    check-timings                                       validate the committed timing manifest and report its coverage
    refresh-timings --shards N --results-dir DIR --source TEXT [--out FILE]
                                                        rewrite the manifest from a clean, complete census run
    report-timings  --shards N --results-dir DIR --source TEXT --out FILE
                                                        how far the manifest is from a run; refreshed copy to FILE
    prune-timings                                       drop manifest records whose test file no longer exists

``run-shard`` and ``verify`` take ``--skip-harness PLAN_JSON`` (TEST-OVERHAUL W1): the harness test files the
validation plan lists are left out of the partition and reported as ``skipped_by_policy``.

``run-shard --workers N`` (CI-CENSUS-XDIST) runs a shard in two groups: the files ``parallel_files`` calls free with
pytest-xdist in N processes, then the others in one ordinary process. With the default, 1, nothing is split and pytest-xdist is not
used. ``verify`` derives the groups again and fails when a file is in neither or in both.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import census_summary  # noqa: E402
import census_weights  # noqa: E402
import parallel_files  # noqa: E402
import skip_ceiling  # noqa: E402
from census_weights import Timings, TimingsError, normalize_path  # noqa: E402,F401
from run_collection_gate import DEFAULT_COLLECTION_EXCLUDES  # noqa: E402

TEST_GLOB = "test_*.py"
PYTEST_ARGS = (
    "-q",
    "-rfE",
    "--tb=short",
    "--timeout=300",
    "-o",
    "junit_family=xunit2",
    "-o",
    "junit_duration_report=total",
)


def pytest_args() -> list[str]:
    """The census flags; ``--timeout`` needs pytest-timeout (installed in CI, optional on a developer machine)."""

    import importlib.util

    has_timeout = importlib.util.find_spec("pytest_timeout") is not None
    return [a for a in PYTEST_ARGS if has_timeout or not a.startswith("--timeout")]


# --- the active census surface ------------------------------------------------------------------------------------


def _norecursedirs(root: Path) -> frozenset[str]:
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return frozenset(config["tool"]["pytest"]["ini_options"].get("norecursedirs", ()))


def _testpaths(root: Path) -> tuple[str, ...]:
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return tuple(config["tool"]["pytest"]["ini_options"].get("testpaths", ("tests",)))


def active_test_files(
    root: Path = ROOT, excludes: Iterable[str] = DEFAULT_COLLECTION_EXCLUDES
) -> list[str]:
    """Every default-census test file (repo-relative POSIX paths), including files that yield no runnable node.

    Mirrors pytest's own selection (``testpaths``, ``python_files = test_*.py``, ``norecursedirs`` and the
    ``--ignore`` list that ``run_collection_gate.DEFAULT_COLLECTION_EXCLUDES`` already owns) instead of defining a
    second test universe. Files whose only JUnit record is a collection-time skip are therefore still assigned.
    """

    skip_dirs = _norecursedirs(root)
    excluded = tuple(Path(e).as_posix().rstrip("/") for e in excludes)
    found: set[str] = set()
    for testpath in _testpaths(root):
        base = root / testpath
        for path in base.rglob(TEST_GLOB):
            if not path.is_file():
                continue
            rel = path.relative_to(root)
            parts = rel.parts[:-1]
            if any(
                part in skip_dirs or part == "__pycache__" or part.startswith(".") for part in parts
            ):
                continue
            posix = rel.as_posix()
            if any(posix == ex or posix.startswith(ex + "/") for ex in excluded):
                continue
            found.add(posix)
    return sorted(found)


# --- the partition -------------------------------------------------------------------------------------------------

_LOAD = (
    object()
)  # "read the timing manifest from the repository" (None means "no manifest": uniform weights)


def timings_path(root: Path = ROOT) -> Path:
    return root / census_weights.TIMINGS_RELATIVE_PATH


def partition(
    files: Iterable[str], shard_count: int, timings: Timings | None = None
) -> list[list[str]]:
    """Whole-file weighted partition (``timings=None`` means uniform weights); see ``census_weights``."""

    return census_weights.weighted_partition(files, shard_count, timings)


class CensusPlan(NamedTuple):
    """The complete, reproducible shard assignment plus what it was derived from."""

    shard_count: int
    shards: list[list[str]]
    weights_source: str  # "timings" or "uniform"
    timing_digest: str | None
    unmeasured: tuple[str, ...]
    stale: tuple[str, ...]
    predicted_ms: list[int]
    digest: str


def build_plan(
    shard_count: int,
    *,
    root: Path = ROOT,
    active: Iterable[str] | None = None,
    timings: Any = _LOAD,
) -> CensusPlan:
    """The plan every shard job and the aggregate verifier derive independently from the same checkout."""

    files = sorted(active) if active is not None else active_test_files(root)
    resolved: Timings | None = (
        census_weights.load_timings(timings_path(root)) if timings is _LOAD else timings
    )
    report = census_weights.weigh(files, resolved)
    shards = census_weights.weighted_partition(files, shard_count, resolved)
    return CensusPlan(
        shard_count=shard_count,
        shards=shards,
        weights_source="timings" if resolved is not None else "uniform",
        timing_digest=resolved.digest if resolved is not None else None,
        unmeasured=report.unmeasured,
        stale=report.stale,
        predicted_ms=census_weights.shard_loads(shards, report.weights),
        digest=census_weights.plan_digest(shards),
    )


def partition_problems(active: Iterable[str], shards: Sequence[Sequence[str]]) -> list[str]:
    """Fail-closed invariants: complete, disjoint, and nothing outside the active census."""

    problems: list[str] = []
    active_set = {normalize_path(f) for f in active}
    seen: dict[str, int] = {}
    for index, files in enumerate(shards):
        for file in files:
            norm = normalize_path(file)
            if norm in seen:
                problems.append(f"{norm} is assigned to shards {seen[norm]} and {index}")
            seen[norm] = index
            if norm not in active_set:
                problems.append(
                    f"shard {index} contains {norm}, which is outside the active census"
                )
    for file in sorted(active_set - set(seen)):
        problems.append(f"{file} is in the active census but assigned to no shard")
    return problems


# --- running one shard ---------------------------------------------------------------------------------------------


def run_shard(
    shard_count: int,
    index: int,
    out_dir: Path,
    *,
    root: Path = ROOT,
    extra_pytest_args: Sequence[str] = (),
    skip: Sequence[str] = (),
    only: Sequence[str] | None = None,
    nightly: Sequence[str] = (),
    workers: int = 1,
) -> int:
    """Run ordinary pytest for one shard's whole files; always write xml, manifest and a result record.

    ``skip`` are the harness test files the validation plan leaves out: they are not partitioned, and every manifest
    lists all of them as ``skipped_by_policy``. ``only`` is a pull request's selection (``pr_selection``): exactly those
    files are partitioned. ``workers`` above 1 runs the shard's free files in that many processes (``parallel_files``).
    """

    check_index(shard_count, index)
    if workers < 1:
        raise ValueError(f"--workers must be >= 1, got {workers}")
    out_dir.mkdir(parents=True, exist_ok=True)
    skipped = sorted(set(skip))
    left = sorted(set(nightly))
    out = {*skipped, *left}
    active = [f for f in _scoped(active_test_files(root), only) if f not in out]
    if left:
        sys.stdout.write(f"{len(left)} tool test files left_to_nightly\n")
        sys.stdout.flush()
    if skipped:
        sys.stdout.write(f"{len(skipped)} harness test files skipped_by_policy\n")
        sys.stdout.flush()
    plan = build_plan(shard_count, root=root, active=active)
    files = plan.shards[index]
    argsfile = out_dir / f"census-shard-{index}.args"
    argsfile.write_text("\n".join(files) + "\n", encoding="utf-8")
    groups: dict[str, list[str]] = {}
    if workers > 1:
        groups = shard_groups(files, root)
    manifest = out_dir / f"census-shard-{index}.manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "index": index,
                "shards": shard_count,
                "files": files,
                "plan_digest": plan.digest,
                "weights_source": plan.weights_source,
                "timing_digest": plan.timing_digest,
                "predicted_seconds": round(plan.predicted_ms[index] / 1000, 1),
                "skipped_by_policy": skipped,
                "left_to_nightly": left,
                "scope": "full" if only is None else "affected",
                "workers": workers,
                **({"groups": groups} if groups else {}),
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    xml_path = out_dir / f"census-shard-{index}.xml"
    started = time.monotonic()
    group_results: dict[str, dict[str, Any]] = {}
    if files and groups:
        returncode, group_results = _run_groups(
            groups, index, out_dir, root=root, workers=workers, extra_pytest_args=extra_pytest_args
        )
    elif files:
        xml_path.unlink(
            missing_ok=True
        )  # an earlier attempt's result must not stand in for this one
        returncode = _run_pytest(argsfile, xml_path, root, extra_pytest_args)
        if returncode in (0, NO_TESTS_COLLECTED) and not xml_path.is_file():
            returncode = 1
    else:
        # More shards than active files: an empty shard must run nothing. An empty @argsfile would make pytest fall
        # back to ``testpaths`` and execute the entire suite in this shard.
        xml_path.write_text(EMPTY_JUNIT, encoding="utf-8")
        returncode = 0
    wall = time.monotonic() - started
    (out_dir / f"census-shard-{index}.result.json").write_text(
        json.dumps(
            {
                "index": index,
                "shards": shard_count,
                "files": len(files),
                "exit_code": returncode,
                "pytest_wall_seconds": round(wall, 1),
                **({"groups": group_results} if group_results else {}),
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    return returncode


def pytest_environment(root: Path, *first: str) -> dict[str, str]:
    """The environment with the repository root on ``PYTHONPATH`` (after ``first``), as ``run_collection_gate`` sets it.

    ``python -m pytest`` finds the root by itself; a Python process that a test starts in another folder does not.
    """

    paths = [*first, str(root), os.environ.get("PYTHONPATH", "")]
    return {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, paths))}


def _run_pytest(argsfile: Path, xml_path: Path, root: Path, extra: Sequence[str]) -> int:
    command = [
        sys.executable,
        "-m",
        "pytest",
        *pytest_args(),
        f"--junitxml={xml_path}",
        *extra,
        *_display_args(extra),
        f"@{argsfile}",
    ]
    return subprocess.run(command, cwd=root, env=pytest_environment(root), check=False).returncode


def _display_args(extra: Sequence[str]) -> list[str]:
    """Keep a one-process run on the display it was given.

    pytest-xvfb starts a second X server even under ``xvfb-run`` and stops it in a Python atexit hook, before Tk
    closes its connection: the process then dies with "XIO: fatal IO error" and exit 1 after every test passed.
    Without ``DISPLAY`` the plugin stays on (it is the only server), and ``-n`` workers keep one screen each.
    """

    if "-n" in extra or not os.environ.get("DISPLAY"):
        return []
    return ["-p", "no:xvfb"]


#: The two groups of a shard with workers, in the order they run.
PARALLEL, ALONE = "parallel", "alone"
NO_TESTS_COLLECTED = 5


def shard_groups(files: Sequence[str], root: Path) -> dict[str, list[str]]:
    free, alone = parallel_files.split(files, root)
    return {PARALLEL: free, ALONE: list(alone)}


def group_xml(out_dir: Path, index: int, group: str) -> Path:
    return out_dir / f"census-shard-{index}.{group}.xml"


def _run_groups(
    groups: dict[str, list[str]],
    index: int,
    out_dir: Path,
    *,
    root: Path,
    workers: int,
    extra_pytest_args: Sequence[str],
) -> tuple[int, dict[str, dict[str, Any]]]:
    """Run both groups one after the other and merge their JUnit into the shard's own file.

    The second group runs also when the first failed, as one process would have run every test. A group without a
    JUnit file fails the shard whatever pytest returned.
    """

    results: dict[str, dict[str, Any]] = {}
    for group, files in groups.items():
        xml_path = group_xml(out_dir, index, group)
        xml_path.unlink(
            missing_ok=True
        )  # an earlier attempt's result must not stand in for this one
        if not files:
            continue
        argsfile = out_dir / f"census-shard-{index}.{group}.args"
        argsfile.write_text("\n".join(files) + "\n", encoding="utf-8")
        extra = list(extra_pytest_args)
        if group == PARALLEL:
            extra += ["-n", str(workers), "--dist", "loadfile"]
        sys.stdout.write(f"shard {index}: {len(files)} files {group}\n")
        sys.stdout.flush()
        started = time.monotonic()
        returncode = _run_pytest(argsfile, xml_path, root, extra)
        if returncode in (0, NO_TESTS_COLLECTED) and not xml_path.is_file():
            returncode = 1
        results[group] = {
            "files": len(files),
            "exit_code": returncode,
            "pytest_wall_seconds": round(time.monotonic() - started, 1),
        }
    written = [
        group_xml(out_dir, index, g) for g in results if group_xml(out_dir, index, g).is_file()
    ]
    if written:
        merge_junit(written, out_dir / f"census-shard-{index}.xml")
    return combined_exit_code([r["exit_code"] for r in results.values()]), results


def combined_exit_code(codes: Sequence[int]) -> int:
    """What one process would have returned: the first failure, and "no tests" only when no group had a test."""

    failed = [code for code in codes if code not in (0, NO_TESTS_COLLECTED)]
    if failed:
        return failed[0]
    return 0 if 0 in codes else NO_TESTS_COLLECTED


EMPTY_JUNIT = '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest" tests="0" time="0"/></testsuites>\n'


def nightly_list(plan_path: Path | None) -> list[str]:
    """``nightly_skip`` of a ``validation_plan.py`` plan; no plan means every test runs."""

    if plan_path is None:
        return []
    data = json.loads(plan_path.read_text(encoding="utf-8"))
    return sorted(normalize_path(path) for path in data.get("nightly_skip", []))


def skip_list(plan_path: Path | None) -> list[str]:
    """``harness_skip`` of a ``validation_plan.py`` plan; no plan means nothing is skipped."""

    if plan_path is None:
        return []
    data = json.loads(plan_path.read_text(encoding="utf-8"))
    return sorted(normalize_path(path) for path in data["harness_skip"])


def _scoped(active: Sequence[str], only: Sequence[str] | None) -> list[str]:
    """The files this run splits. A selection must be a non-empty part of the active census."""

    if only is None:
        return list(active)
    stray = sorted(set(only) - set(active))
    if stray or not only:
        raise ValueError(f"the selection is empty or names files outside the census: {stray[:5]}")
    return sorted(set(only))


def check_index(shard_count: int, index: int) -> None:
    """Fail closed on a nonsensical selection (a negative index would otherwise silently pick from the end)."""

    if shard_count < 1:
        raise ValueError(f"--shards must be >= 1, got {shard_count}")
    if not 0 <= index < shard_count:
        raise ValueError(f"--index must be in 0..{shard_count - 1}, got {index}")


# --- aggregation ---------------------------------------------------------------------------------------------------


def merge_junit(xml_paths: Sequence[Path], out_path: Path) -> None:
    """One synthetic JUnit (all testcases) so census_summary stays the single summarizer."""

    merged = ET.Element("testsuites")
    suite = ET.SubElement(merged, "testsuite", name="pytest-sharded-census")
    total_time = 0.0
    count = 0
    for path in xml_paths:
        root = ET.parse(path).getroot()
        suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
        for source in suites:
            for case in source.iter("testcase"):
                suite.append(case)
                count += 1
        total_time += sum(float(s.get("time") or 0.0) for s in suites)
    suite.set("tests", str(count))
    suite.set("time", f"{total_time:.3f}")
    ET.ElementTree(merged).write(out_path, encoding="utf-8", xml_declaration=True)


def junit_files(xml_path: Path) -> set[str]:
    summary = census_summary.summarize(xml_path, top=0)
    return {row["file"] for row in summary["by_file"]}


def group_problems(
    index: int, manifest: dict[str, Any], result: dict[str, Any], results_dir: Path, root: Path
) -> list[str]:
    """A shard with workers: every file in exactly one group, each group finished, and each result in its own group."""

    groups = manifest.get("groups") or {}
    if groups != shard_groups(manifest["files"], root):
        return [f"shard {index}: its parallel and alone files differ from the split of this tree"]
    problems: list[str] = []
    ran = result.get("groups") or {}
    cases = 0
    for group, files in groups.items():
        if not files:
            continue
        xml_path = group_xml(results_dir, index, group)
        if group not in ran or not xml_path.is_file():
            problems.append(f"shard {index}: the {group} group has no result")
            continue
        code = ran[group].get("exit_code")
        if code not in (0, NO_TESTS_COLLECTED):
            problems.append(f"shard {index}: pytest exited with {code} in the {group} group")
        cases += _case_count(xml_path)
        stray = sorted(junit_files(xml_path) - set(files))
        if stray:
            problems.append(f"shard {index}: the {group} group ran files outside it: {stray[:5]}")
    merged = _case_count(results_dir / f"census-shard-{index}.xml")
    if not problems and merged != cases:
        problems.append(f"shard {index}: {cases} results in its groups, {merged} in its JUnit")
    return problems


def _case_count(xml_path: Path) -> int:
    return sum(1 for _ in ET.parse(xml_path).getroot().iter("testcase"))


def verify_results(
    shard_count: int,
    results_dir: Path,
    *,
    root: Path = ROOT,
    active: Iterable[str] | None = None,
    timings: Any = _LOAD,
    skip: Sequence[str] = (),
    skip_baseline: Path | None = None,
    ffmpeg_lane: Path | None = None,
    only: Sequence[str] | None = None,
    nightly: Sequence[str] = (),
) -> tuple[list[str], dict[str, Any]]:
    """Aggregate gate. Returns (problems, evidence). ``problems`` empty means the census is complete and consistent.

    ``skip`` is the validation plan's harness skip list. Every shard must report exactly it, and it may name only files
    the harness policy is allowed to skip. ``skip_baseline`` applies the skip ceilings and ``ffmpeg_lane`` is the
    FFmpeg lane's JUnit, which must hold every test skipped here for FFmpeg (hosted CI passes both). ``only`` is a pull
    request's selection: the shards must have run exactly that.
    """

    all_files = sorted(active) if active is not None else active_test_files(root)
    problems: list[str] = []
    scope = "full" if only is None else "affected"
    try:
        all_files = _scoped(all_files, only)
    except ValueError as exc:
        return [str(exc)], {"shards": shard_count, "active_files": 0, "shard_results": []}
    skipped = sorted(set(skip))
    if skipped:
        import harness_policy  # imports this module, so not at the top

        refused = sorted(set(skipped) - set(harness_policy.skippable(all_files, root=root)))
        if refused:
            problems.append(f"skipped_by_policy names files the policy may not skip: {refused[:5]}")
    left = sorted(set(nightly))
    if left:
        import nightly_policy  # imports this module, so not at the top

        # Checked against the whole census: a pull request's selection does not hold the files left out.
        census = sorted(active) if active is not None else active_test_files(root)
        unmarked = nightly_policy.refused(left, census, root=root)
        if unmarked:
            problems.append(f"left_to_nightly names files that must run: {unmarked[:5]}")
    out = {*skipped, *left}
    active_files = [f for f in all_files if f not in out]
    try:
        plan = build_plan(shard_count, root=root, active=active_files, timings=timings)
    except (TimingsError, ValueError) as exc:
        return [*problems, f"cannot derive the shard plan: {exc}"], {
            "shards": shard_count,
            "active_files": len(active_files),
            "shard_results": [],
        }
    expected = plan.shards
    problems += partition_problems(active_files, expected)

    manifests: list[list[str]] = []
    results: list[dict[str, Any]] = []
    xmls: list[Path] = []
    for index in range(shard_count):
        manifest_path = results_dir / f"census-shard-{index}.manifest.json"
        result_path = results_dir / f"census-shard-{index}.result.json"
        xml_path = results_dir / f"census-shard-{index}.xml"
        if not (manifest_path.is_file() and result_path.is_file() and xml_path.is_file()):
            problems.append(f"shard {index}: manifest/result/xml artifact is missing")
            manifests.append([])
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        result = json.loads(result_path.read_text(encoding="utf-8"))
        manifests.append(list(manifest["files"]))
        results.append({**result, "predicted_seconds": manifest.get("predicted_seconds")})
        xmls.append(xml_path)
        if manifest.get("index") != index or manifest.get("shards") != shard_count:
            problems.append(
                f"shard {index}: manifest identifies itself as shard {manifest.get('index')} of {manifest.get('shards')}, "
                f"expected {index} of {shard_count}"
            )
        if manifest.get("plan_digest") != plan.digest:
            problems.append(
                f"shard {index}: plan digest differs from the plan of the current tree (different checkout or timing manifest)"
            )
        if manifest["files"] != expected[index]:
            problems.append(
                f"shard {index}: executed manifest differs from the partition of the current active census"
            )
        if result.get("exit_code") != 0:
            problems.append(f"shard {index}: pytest exited with {result.get('exit_code')}")
        if manifest.get("workers", 1) != 1:
            problems += group_problems(index, manifest, result, results_dir, root)
        if manifest.get("skipped_by_policy", []) != skipped:
            problems.append(f"shard {index}: skipped_by_policy differs from the validation plan")
        if manifest.get("left_to_nightly", []) != left:
            problems.append(f"shard {index}: left_to_nightly differs from the validation plan")
        if manifest.get("scope", "full") != scope:
            problems.append(
                f"shard {index}: ran scope {manifest.get('scope')}, the plan says {scope}"
            )
        stray = sorted(junit_files(xml_path) - set(manifest["files"]))
        if stray:
            problems.append(
                f"shard {index}: JUnit records for files outside its manifest: {stray[:5]}"
            )

    problems += [f"manifests: {p}" for p in partition_problems(active_files, manifests)]

    evidence: dict[str, Any] = {
        "shards": shard_count,
        "active_files": len(active_files),
        "shard_results": results,
        "weights_source": plan.weights_source,
        "timing_digest": plan.timing_digest,
        "unmeasured_files": list(plan.unmeasured),
        # A selection leaves most timing records unused; that does not make them stale.
        "stale_timing_records": [f for f in plan.stale if only is None and f not in out],
        "skipped_by_policy": skipped,
        "left_to_nightly": left,
        "predicted_seconds": [round(ms / 1000, 1) for ms in plan.predicted_ms],
    }
    if xmls:
        merged = results_dir / "census.xml"
        merge_junit(xmls, merged)
        summary = census_summary.summarize(merged)
        walls = [r["pytest_wall_seconds"] for r in results]
        no_record = sorted(set(active_files) - junit_files(merged))
        if skip_baseline is not None:
            groups = skip_ceiling.load(skip_baseline)
            for key, reasons in skip_ceiling.reasons_by_kind(merged, root).items():
                problems += skip_ceiling.ceiling_problems(
                    reasons, skip_ceiling.load(skip_baseline, key), key
                )
            if ffmpeg_lane is not None:
                problems += skip_ceiling.lane_problems(merged, ffmpeg_lane, groups)
        evidence.update(
            {
                "summary": summary,
                "parallel_wall_seconds": max(walls) if walls else None,
                "fastest_shard_wall_seconds": min(walls) if walls else None,
                "sum_shard_wall_seconds": round(sum(walls), 1),
                "imbalance_ratio": round(max(walls) / min(walls), 2)
                if walls and min(walls) > 0
                else None,
                "files_without_junit_records": no_record,
            }
        )
    return problems, evidence


def render_aggregate(
    problems: Sequence[str], evidence: dict[str, Any], title: str = "Sharded full census"
) -> str:
    lines = [f"## {title}", ""]
    summary = evidence.get("summary")
    if summary:
        lines.append(
            f"{summary['collected']} JUnit records: {summary['passed']} passed, {summary['failed']} failed, "
            f"{summary['errors']} errors, {summary['skipped']} skipped across {evidence['shards']} shards "
            f"({evidence['active_files']} active test files)."
        )
        lines.append(
            f"Parallel census wall (slowest shard pytest wall): **{evidence['parallel_wall_seconds']} s**; fastest "
            f"{evidence['fastest_shard_wall_seconds']} s; imbalance {evidence['imbalance_ratio']}; summed shard wall "
            f"{evidence['sum_shard_wall_seconds']} s; summed test durations {summary['sum_test_seconds']} s."
        )
        lines += [
            "",
            "| shard | files | exit | pytest wall s | predicted s |",
            "|---:|---:|---:|---:|---:|",
        ]
        for result in evidence["shard_results"]:
            lines.append(
                f"| {result['index']} | {result['files']} | {result['exit_code']} | {result['pytest_wall_seconds']} "
                f"| {result.get('predicted_seconds')} |"
            )
        split = [r for r in evidence["shard_results"] if r.get("groups")]
        if split:
            lines += [
                "",
                "| shard | group | files | exit | pytest wall s |",
                "|---:|---|---:|---:|---:|",
            ]
            lines += [
                f"| {r['index']} | {name} | {g['files']} | {g['exit_code']} | {g['pytest_wall_seconds']} |"
                for r in split
                for name, g in r["groups"].items()
            ]
        unmeasured = evidence.get("unmeasured_files") or []
        stale = evidence.get("stale_timing_records") or []
        lines += [
            "",
            f"Shard weights: {evidence.get('weights_source')}; {len(unmeasured)} active files without a recorded duration "
            f"(median assumed), {len(stale)} stale timing records. Refresh with "
            "`python tools/ci/census_shards.py refresh-timings` when these grow.",
        ]
        none_recorded = evidence.get("files_without_junit_records") or []
        if none_recorded:
            lines += [
                "",
                f"Active files with no JUnit record (zero collected tests): {len(none_recorded)}",
            ]
    skipped = evidence.get("skipped_by_policy") or []
    if skipped:
        lines += [
            "",
            f"<details><summary>skipped_by_policy: {len(skipped)} harness test files this change cannot reach "
            "(a push to main runs them)</summary>",
            "",
            *(f"- {path}" for path in skipped),
            "",
            "</details>",
        ]
    left = evidence.get("left_to_nightly") or []
    if left:
        lines += [
            "",
            f"<details><summary>left_to_nightly: {len(left)} tool test files not run here and not counted as passed "
            "(the nightly and manual runs run them)</summary>",
            "",
            *(f"- {path}" for path in left),
            "",
            "</details>",
        ]
    lines += ["", "**Census completeness gate:** " + ("PASS" if not problems else "FAIL")]
    lines += [f"- {p}" for p in problems]
    if summary:
        lines += ["", census_summary.render_markdown(summary)]
    return "\n".join(lines) + "\n"


# --- timing manifest maintenance and prediction ---------------------------------------------------------------------


def file_milliseconds(xml_path: Path) -> dict[str, int]:
    """Summed JUnit testcase time (setup and teardown included) per test file, in whole milliseconds."""

    seconds: dict[str, float] = {}
    root = ET.parse(xml_path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    for suite in suites:
        for case in suite.iter("testcase"):
            file = census_summary.module_file_from_classname(
                case.get("classname") or case.get("name") or ""
            )
            seconds[file] = seconds.get(file, 0.0) + float(case.get("time") or 0.0)
    return {file: round(value * 1000) for file, value in seconds.items()}


def refresh_timings(
    shard_count: int, results_dir: Path, source: str, *, root: Path = ROOT
) -> tuple[dict[str, object] | None, list[str]]:
    """Build a new manifest from a complete, green census run; refuses (fail closed) anything else.

    Every shard artifact must exist, identify itself as shard i of ``shard_count`` and have exited 0, so a partial,
    failed or mis-sized run can never become the balance reference. Active files with no JUnit record (they collect no
    test) are recorded as 0 ms; records for files that are no longer active are dropped.
    """

    problems: list[str] = []
    measured: dict[str, int] = {}
    in_a_manifest: set[str] = set()
    for index in range(shard_count):
        manifest_path = results_dir / f"census-shard-{index}.manifest.json"
        result_path = results_dir / f"census-shard-{index}.result.json"
        xml_path = results_dir / f"census-shard-{index}.xml"
        if not (manifest_path.is_file() and result_path.is_file() and xml_path.is_file()):
            problems.append(f"shard {index}: manifest/result/xml artifact is missing")
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        result = json.loads(result_path.read_text(encoding="utf-8"))
        if manifest.get("index") != index or manifest.get("shards") != shard_count:
            problems.append(
                f"shard {index}: artifact is shard {manifest.get('index')} of {manifest.get('shards')}"
            )
        if result.get("exit_code") != 0:
            problems.append(
                f"shard {index}: pytest exited with {result.get('exit_code')}; timings come only from green runs"
            )
        if manifest.get("scope", "full") != "full":
            problems.append(f"shard {index}: ran a pull request's selection, not the whole census")
        if manifest.get("workers", 1) != 1:
            problems.append(
                f"shard {index}: tests ran beside each other, which stretches their durations; use a run with one worker"
            )
        if manifest.get("left_to_nightly"):
            problems.append(
                f"shard {index}: tool tests were left_to_nightly; use a run of the whole census (nightly or manual)"
            )
        if manifest.get("skipped_by_policy"):
            problems.append(
                f"shard {index}: harness tests were skipped_by_policy; use a run of the whole census (nightly or manual)"
            )
        in_a_manifest.update(normalize_path(f) for f in manifest.get("files", ()))
        for file, millis in file_milliseconds(xml_path).items():
            measured[file] = measured.get(file, 0) + millis
    if problems:
        return None, problems
    active = active_test_files(root)
    files_ms = {file: measured.get(file, 0) for file in active if file in in_a_manifest}
    if not files_ms:
        return None, [
            "no active test file appears in the shard manifests; refusing to write an empty timing manifest"
        ]
    return census_weights.build_manifest(files_ms, source), []


#: A record is far off when the measured time differs from it by this factor and by at least this much.
FAR_OFF_FACTOR = 2
FAR_OFF_MS = 5_000
TIMINGS_LISTED = 20


def report_timings(
    shard_count: int, results_dir: Path, source: str, out: Path, *, root: Path = ROOT
) -> str:
    """Markdown on how well the committed timings fit this run; writes the refreshed manifest to ``out`` when the run
    is good enough for ``refresh_timings``. It never touches the committed file."""

    committed = census_weights.load_timings(timings_path(root))
    recorded = dict(committed.files) if committed else {}
    unmeasured = census_weights.weigh(active_test_files(root), committed).unmeasured
    manifest, problems = refresh_timings(shard_count, results_dir, source, root=root)
    measured: dict[str, int] = {}
    for index in range(shard_count):
        xml_path = results_dir / f"census-shard-{index}.xml"
        if xml_path.is_file():
            for file, millis in file_milliseconds(xml_path).items():
                measured[file] = measured.get(file, 0) + millis
    far = []
    for file, millis in measured.items():
        if file in recorded:
            low, high = sorted((millis, recorded[file]))
            if high - low >= FAR_OFF_MS and high >= low * FAR_OFF_FACTOR:
                far.append((high - low, file, recorded[file], millis))
    far.sort(key=lambda row: (-row[0], row[1]))
    lines = [
        "## Census timings",
        "",
        f"- Committed file: {len(recorded)} records; {len(unmeasured)} active test files are unmeasured.",
        f"- Far off (at least {FAR_OFF_FACTOR}x and {FAR_OFF_MS // 1000} s): {len(far)} files.",
    ]
    if manifest is None:
        lines.append("- No refreshed file, because this run cannot be the reference:")
        lines += [f"  - {problem}" for problem in problems]
    else:
        _write_manifest(out, manifest)
        lines.append(
            f"- Refreshed file: `{out.name}` in this run's artifacts. To use it, commit it as "
            f"`{census_weights.TIMINGS_RELATIVE_PATH}` in a pull request."
        )
    if far:
        lines += ["", "| far off file | recorded s | measured s |", "|---|---:|---:|"]
        lines += [
            f"| {file} | {old / 1000:.1f} | {new / 1000:.1f} |"
            for _, file, old, new in far[:TIMINGS_LISTED]
        ]
    if unmeasured:
        lines += ["", "Unmeasured:", ""]
        lines += [f"- {file}" for file in unmeasured[:TIMINGS_LISTED]]
        if len(unmeasured) > TIMINGS_LISTED:
            lines.append(f"- and {len(unmeasured) - TIMINGS_LISTED} more")
    return "\n".join(lines) + "\n"


def prune_timings(root: Path = ROOT) -> list[str]:
    """Drop the manifest records whose file no longer exists and return them; every other value and the source stay.

    The digest follows the content. Nothing is written when no record is missing its file.
    """

    path = timings_path(root)
    timings = census_weights.load_timings(path)
    if timings is None:
        raise ValueError(f"no timing manifest at {path}")
    gone = sorted(file for file in timings.files if not (root / file).is_file())
    if gone:
        kept = {file: ms for file, ms in timings.files.items() if file not in gone}
        _write_manifest(path, census_weights.build_manifest(kept, timings.source))
    return gone


def _write_manifest(path: Path, manifest: dict[str, object]) -> None:
    path.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")


def simulate(max_shards: int, *, root: Path = ROOT) -> list[dict[str, Any]]:
    """Predicted balance for shard counts 1..``max_shards`` under the committed timing manifest (no tests run)."""

    active = active_test_files(root)
    timings = census_weights.load_timings(timings_path(root))
    report = census_weights.weigh(active, timings)
    total = sum(report.weights.values())
    largest = max(report.weights.values(), default=0)
    rows = []
    for count in range(1, max_shards + 1):
        shards = census_weights.weighted_partition(active, count, timings)
        loads = census_weights.shard_loads(shards, report.weights)
        slowest = max(loads)
        floor = max(
            largest, -(-total // count)
        )  # no partition of whole files can beat max(largest file, total/N)
        rows.append(
            {
                "shards": count,
                "slowest_s": round(slowest / 1000, 1),
                "fastest_s": round(min(loads) / 1000, 1),
                "lower_bound_s": round(floor / 1000, 1),
                "vs_bound": round(slowest / floor, 3) if floor else None,
                "empty_shards": sum(1 for s in shards if not s),
            }
        )
    return rows


def render_simulation(rows: Sequence[dict[str, Any]]) -> str:
    lines = [
        "| shards | slowest s | fastest s | lower bound s | slowest / bound | empty |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    lines += [
        f"| {r['shards']} | {r['slowest_s']} | {r['fastest_s']} | {r['lower_bound_s']} | {r['vs_bound']} | {r['empty_shards']} |"
        for r in rows
    ]
    return "\n".join(lines) + "\n"


# --- CLI -----------------------------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan")
    plan.add_argument("--shards", type=int, required=True)
    plan.add_argument("--index", type=int, required=True)
    plan.add_argument("--out", type=Path, default=None)

    run = sub.add_parser("run-shard")
    run.add_argument("--shards", type=int, required=True)
    run.add_argument("--index", type=int, required=True)
    run.add_argument("--out-dir", type=Path, required=True)
    run.add_argument(
        "--workers",
        type=int,
        default=1,
        help="processes for the files that may run beside others (parallel_files.py; needs pytest-xdist); 1: no split",
    )
    run.add_argument("pytest_args", nargs="*", help="extra pytest arguments (after --)")

    verify = sub.add_parser("verify")
    verify.add_argument("--shards", type=int, required=True)
    verify.add_argument("--results-dir", type=Path, required=True)
    verify.add_argument("--json", type=Path, default=None)
    for command in (run, verify):
        command.add_argument(
            "--skip-harness",
            type=Path,
            default=None,
            metavar="PLAN_JSON",
            help="validation plan whose harness_skip files are left out (skipped_by_policy)",
        )
        command.add_argument(
            "--plan",
            type=Path,
            default=None,
            metavar="PLAN_JSON",
            help="validation plan whose test selection this run uses (hosted CI always passes it)",
        )
    verify.add_argument(
        "--event", default="", help="the GitHub event; only pull_request may run a selection"
    )

    verify.add_argument(
        "--skip-baseline",
        type=Path,
        default=None,
        help="skip ceilings (tools/ci/skip_baseline.json)",
    )
    verify.add_argument(
        "--ffmpeg-lane",
        type=Path,
        default=None,
        help="the FFmpeg lane's JUnit (needs --skip-baseline)",
    )

    sim = sub.add_parser("simulate")
    sim.add_argument("--max-shards", type=int, default=8)

    sub.add_parser("check-timings")

    sub.add_parser("prune-timings")

    refresh = sub.add_parser("refresh-timings")
    refresh.add_argument("--shards", type=int, required=True)
    refresh.add_argument("--results-dir", type=Path, required=True)
    refresh.add_argument(
        "--source", required=True, help="where the run came from, e.g. hosted CI run <id> at <sha>"
    )
    refresh.add_argument(
        "--out", type=Path, default=None, help=f"default: {census_weights.TIMINGS_RELATIVE_PATH}"
    )

    report = sub.add_parser("report-timings")
    report.add_argument("--shards", type=int, required=True)
    report.add_argument("--results-dir", type=Path, required=True)
    report.add_argument("--source", required=True)
    report.add_argument("--out", type=Path, required=True, help="where a refreshed manifest goes")

    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except (TimingsError, ValueError) as exc:
        sys.stderr.write(f"census_shards: {exc}\n")
        return 2


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "plan":
        check_index(args.shards, args.index)
        files = build_plan(args.shards).shards[args.index]
        text = "\n".join(files) + "\n" if files else ""
        if args.out:
            args.out.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return 0
    only: tuple[str, ...] | None = None
    if args.command in {"run-shard", "verify"} and args.plan is not None:
        import pr_selection  # imports this module, so not at the top

        selection = pr_selection.read_plan(args.plan)
        if selection.shards != args.shards:
            raise ValueError(f"the plan has {selection.shards} shards, not {args.shards}")
        only = selection.files if selection.scope == pr_selection.AFFECTED else None
    if args.command == "run-shard":
        return run_shard(
            args.shards,
            args.index,
            args.out_dir,
            extra_pytest_args=args.pytest_args,
            skip=skip_list(args.skip_harness),
            only=only,
            nightly=nightly_list(args.plan),
            workers=args.workers,
        )
    if args.command == "simulate":
        sys.stdout.write(render_simulation(simulate(args.max_shards)))
        return 0
    if args.command == "check-timings":
        timings = census_weights.load_timings(timings_path())
        if timings is None:
            sys.stdout.write("no timing manifest: shards use uniform weights\n")
            return 1
        report = census_weights.weigh(active_test_files(), timings)
        sys.stdout.write(
            f"timing manifest valid (digest {timings.digest[:12]}, {len(timings.files)} records, source: {timings.source}); "
            f"{len(report.unmeasured)} active files unmeasured, {len(report.stale)} stale records\n"
        )
        return 0
    if args.command == "prune-timings":
        gone = prune_timings()
        sys.stdout.write("".join(f"removed {file}\n" for file in gone))
        sys.stdout.write(f"{len(gone)} records pruned\n")
        return 0
    if args.command == "report-timings":
        text = report_timings(args.shards, args.results_dir, args.source, args.out)
        sys.stdout.write(text)
        return 0
    if args.command == "refresh-timings":
        manifest, problems = refresh_timings(args.shards, args.results_dir, args.source)
        if manifest is None:
            sys.stderr.write("refresh refused:\n" + "".join(f"- {p}\n" for p in problems))
            return 1
        out = args.out or timings_path()
        _write_manifest(out, manifest)
        sys.stdout.write(
            f"wrote {out} ({len(manifest['files'])} files, digest {str(manifest['digest'])[:12]})\n"
        )  # type: ignore[arg-type]
        return 0
    problems, evidence = verify_results(
        args.shards,
        args.results_dir,
        skip=skip_list(args.skip_harness),
        skip_baseline=args.skip_baseline,
        ffmpeg_lane=args.ffmpeg_lane,
        only=only,
        nightly=nightly_list(args.plan),
    )
    title = "Sharded full census"
    if only is not None:
        title = "Pull request tests (always-run list and affected tests)"
        changed = json.loads(args.plan.read_text(encoding="utf-8"))["changed_files"]
        problems += pr_selection.selection_problems(
            selection, changed, event=args.event, root=ROOT, active=active_test_files()
        )
    sys.stdout.write(render_aggregate(problems, evidence, title))
    if args.json:
        args.json.write_text(
            json.dumps({"problems": problems, **evidence}, indent=1, default=str), encoding="utf-8"
        )
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
