"""Put one small fault at a time into the source and see which faults no test notices (CI-FAULT-TRIAL).

    python tools/ci/fault_trial.py --list --seed 2027-01      # only names the faults; the one use on a developer PC
    python tools/ci/fault_trial.py --shard 0 --shards 4       # GitHub Actions only: run a share of them
    python tools/ci/fault_trial.py --merge DIR --shards 4     # one table and one JSON from the shares

The seed (default: this year and month) picks a fixed number of places in ``TARGETS``, the kinds taking turns. The
source is copied to a temporary folder and only the copy is changed. A file's tests are those ``affected_tests``
selects for it, direct importers first, up to ``--test-seconds`` of recorded time; they run once without a fault first.
It gates nothing: it exits 1 only when the trial itself breaks, never because a fault went unnoticed. Standard library
only.
"""

from __future__ import annotations

import argparse
import ast
import copy
import dataclasses
import datetime
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_tests  # noqa: E402
import census_shards  # noqa: E402
import census_weights  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TARGETS = (
    "src/queue",
    "src/pipeline",
    "src/image_backends",
    "src/video",
    "services/review_gateway/review_gateway",
)
KINDS = ("compare", "boolop", "number", "return_bool", "raise", "default_branch")

NOTICED = "noticed"
NOT_NOTICED = "not noticed"
TIMED_OUT = "timed out"
NO_TEST = "no test found"
NO_SENSE = "fault made no sense"
SKIPPED = "skipped: tests fail without a fault"
OUT_OF_TIME = "not run: out of time"
#: Table order: what to act on comes first.
VERDICTS = (NOT_NOTICED, NO_TEST, TIMED_OUT, SKIPPED, NO_SENSE, OUT_OF_TIME, NOTICED)

DEFAULT_NUMBER = 40
TEST_SECONDS = 120.0  # recorded hosted test time given to one file's tests
RUN_LIMIT = 420.0  # wall seconds for one test run
BUDGET_MINUTES = 36.0  # stop starting runs, so that a 45 minute job still reports
SHORTEST_RUN = 60.0
RESULT_FILE = "fault-trial-shard-{index}.json"

_OPPOSITE = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.GtE,
    ast.GtE: ast.Lt,
    ast.Gt: ast.LtE,
    ast.LtE: ast.Gt,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}
_LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log", "warn"}
_BOM = b"\xef\xbb\xbf"

Runner = Callable[[Path, list[str], float], "int | None"]


@dataclasses.dataclass(frozen=True)
class Fault:
    path: str
    kind: str
    line: int
    #: Byte range of the file (after any BOM) that ``replacement`` takes the place of.
    start: int
    end: int
    replacement: str
    before: str

    @property
    def change(self) -> str:
        def short(text: str) -> str:
            flat = " ".join(text.split())
            return flat if len(flat) <= 60 else flat[:57] + "..."

        return f"{short(self.before)} -> {short(self.replacement)}"


# --- finding the places --------------------------------------------------------------------------------------------


def _is_logging(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id == "print"
    if not isinstance(func, ast.Attribute) or func.attr not in _LOG_METHODS:
        return False
    owner = ast.unparse(func.value).lower()
    return "log" in owner or owner == "warnings"


def _is_import_guard(test: ast.expr) -> bool:
    text = ast.unparse(test)
    return "TYPE_CHECKING" in text or "__name__" in text


def _walk(node: ast.AST) -> Iterator[ast.AST]:
    """Every node that can hold a fault: no text, logging, type hints or import-time guards."""

    if isinstance(node, ast.JoinedStr):
        return
    if isinstance(node, ast.Call) and _is_logging(node):
        return
    if isinstance(node, ast.If) and _is_import_guard(node.test):
        return
    yield node
    for name, value in ast.iter_fields(node):
        if name in {"annotation", "returns"}:
            continue
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ast.AST):
                yield from _walk(child)


def _changes(node: ast.AST) -> Iterator[tuple[str, ast.AST, str]]:
    """(kind, the node whose text is replaced, the replacement) for one node."""

    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        turned = copy.copy(node)
        turned.ops = [_OPPOSITE[type(node.ops[0])]()]
        yield "compare", node, f"({ast.unparse(turned)})"
    elif isinstance(node, ast.BoolOp):
        other = copy.copy(node)
        other.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        yield "boolop", node, f"({ast.unparse(other)})"
    elif isinstance(node, ast.Constant) and type(node.value) in (int, float):
        yield "number", node, f"({node.value + 1!r})"
    elif isinstance(node, ast.Return):
        value = node.value
        if isinstance(value, ast.Constant) and isinstance(value.value, bool):
            yield "return_bool", value, repr(not value.value)
    elif isinstance(node, ast.Raise):
        yield "raise", node, "pass"
    elif isinstance(node, ast.If | ast.IfExp):
        # A plain ``else``: turning the test round swaps the two branches.
        other = node.orelse
        elif_chain = isinstance(other, list) and len(other) == 1 and isinstance(other[0], ast.If)
        if other and not elif_chain:
            turned = ast.UnaryOp(ast.Not(), node.test)
            yield "default_branch", node.test, f"({ast.unparse(turned)})"


def _source_files(root: Path, targets: Sequence[str]) -> list[str]:
    found: list[str] = []
    for target in targets:
        for path in (root / target).rglob("*.py"):
            relative = path.relative_to(root)
            if (
                "tests" in relative.parts
                or path.name.startswith("test_")
                or path.name == "conftest.py"
            ):
                continue
            found.append(relative.as_posix())
    return sorted(found)


def _is_generated(source: bytes) -> bool:
    head = b"\n".join(source.split(b"\n", 5)[:5]).lower()
    return b"@generated" in head or (b"generated" in head and b"do not edit" in head)


def faults_in(source: bytes, path: str) -> list[Fault]:
    body = source.removeprefix(_BOM)
    if _is_generated(body):
        return []
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError):
        return []  # the collection gate reports a file that does not parse
    starts = [0]
    for line in body.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    found = []
    for node in _walk(tree):
        for kind, target, replacement in _changes(node):
            start = starts[target.lineno - 1] + target.col_offset
            end = starts[target.end_lineno - 1] + target.end_col_offset
            before = body[start:end].decode("utf-8", errors="replace")
            found.append(Fault(path, kind, target.lineno, start, end, replacement, before))
    return sorted(found, key=lambda f: (f.start, f.end, f.kind))


def find_faults(root: Path, targets: Sequence[str] = TARGETS) -> list[Fault]:
    return [
        fault
        for path in _source_files(root, targets)
        for fault in faults_in((root / path).read_bytes(), path)
    ]


def pick(faults: Sequence[Fault], seed: str, number: int) -> list[Fault]:
    """``number`` faults for ``seed``, the kinds taking turns so that a common kind does not crowd out the rest."""

    rng = random.Random(seed)
    queues = [[f for f in faults if f.kind == kind] for kind in KINDS]
    for queue in queues:
        rng.shuffle(queue)
    chosen: list[Fault] = []
    while len(chosen) < number and any(queues):
        for queue in queues:
            if queue and len(chosen) < number:
                chosen.append(queue.pop())
    return sorted(chosen, key=lambda f: (f.path, f.start, f.kind))


def apply(source: bytes, fault: Fault) -> bytes:
    bom = _BOM if source.startswith(_BOM) else b""
    body = source.removeprefix(_BOM)
    return bom + body[: fault.start] + fault.replacement.encode() + body[fault.end :]


# --- running -------------------------------------------------------------------------------------------------------


def copy_source(root: Path, destination: Path) -> None:
    """The checkout's files, not its history, as a new repository (the test selection and some tests ask git)."""

    def git(where: Path, *args: str) -> bytes:
        return subprocess.run(["git", *args], cwd=where, capture_output=True, check=True).stdout

    if (root / ".git").exists():
        listed = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        names = [os.fsdecode(name) for name in listed.split(b"\0") if name]
    else:
        names = [
            path.relative_to(root).as_posix()
            for path in root.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        ]
    for name in names:
        if not (root / name).is_file():
            continue
        (destination / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, destination / name)
    git(destination, "init", "-q")
    git(destination, "add", "-A")
    settings = ("user.name=fault-trial", "user.email=fault-trial@invalid", "commit.gpgsign=false")
    git(
        destination,
        *[part for item in settings for part in ("-c", item)],
        "commit",
        "-q",
        "-m",
        "copy",
    )


def tests_for(root: Path, path: str, max_seconds: float = TEST_SECONDS) -> tuple[list[str], int]:
    """(the test files to run for ``path``, how many were selected). Direct importers come first; tests that only
    read the source as text are left out, they do not check what the code does."""

    active = census_shards.active_test_files(root)
    selected = affected_tests.select([path], root=root, active=active)
    targets = set(affected_tests.module_names(path))
    targets |= affected_tests.facades(path, root=root) | affected_tests.package_exports(
        path, root=root
    )
    direct = [
        test
        for test in selected
        if affected_tests.imported_names(root / test, affected_tests.module_names(test)[0])
        & targets
    ]
    scans = set(affected_tests.source_wide_triggers([path], active))
    ordered = direct + [test for test in selected if test not in direct and test not in scans]
    if not ordered:
        return [], 0
    timings = census_weights.load_timings(census_shards.timings_path(root))
    weights = census_weights.weigh(ordered, timings).weights
    chosen: list[str] = []
    seconds = 0.0
    for test in ordered:
        cost = weights[test] / 1000
        if not chosen or seconds + cost <= max_seconds:
            chosen.append(test)
            seconds += cost
    return chosen, len(ordered)


def run_pytest(root: Path, tests: list[str], limit: float) -> int | None:
    """pytest's exit code for ``tests`` in ``root``, stopping at the first failure; None when ``limit`` ran out."""

    with tempfile.TemporaryDirectory(prefix="fault-run-", ignore_cleanup_errors=True) as temp:
        argsfile = Path(temp) / "tests.args"
        argsfile.write_text("\n".join(tests) + "\n", encoding="utf-8")
        environment = census_shards.pytest_environment(root)
        # A test under a fault must not write the job's summary or outputs.
        for name in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_PATH"):
            environment.pop(name, None)
        environment[affected_tests.CI_PARITY_ENV] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"  # a stale .pyc would hide the fault
        command = [
            sys.executable,
            "-m",
            "pytest",
            *census_shards.pytest_args(),
            "-x",
            "-p",
            "no:cacheprovider",
            *census_shards._display_args([]),
            f"--basetemp={Path(temp) / 'base'}",
            f"@{argsfile}",
        ]
        log = Path(temp) / "pytest.log"
        with log.open("wb") as output:
            process = subprocess.Popen(
                command,
                cwd=root,
                env=environment,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                code = process.wait(timeout=limit)
            except subprocess.TimeoutExpired:
                return None
            finally:
                if process.poll() is None:  # the test's own child processes go too
                    if hasattr(os, "killpg"):
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()
        if code not in (0, affected_tests.NO_TESTS_COLLECTED):
            # The log of a failing run: the reason for a skipped file is in the job's output.
            tail = log.read_bytes().decode("utf-8", errors="replace").splitlines()[-15:]
            print("\n".join(tail), file=sys.stderr, flush=True)
        return code


def run_trial(
    root: Path,
    faults: Sequence[Fault],
    *,
    runner: Runner | None = None,
    test_seconds: float = TEST_SECONDS,
    limit: float = RUN_LIMIT,
    budget: float = BUDGET_MINUTES * 60,
    clock: Callable[[], float] = time.monotonic,
) -> list[dict[str, object]]:
    """One row per fault. ``root`` is a throwaway copy: each fault is written into it and taken out again."""

    run = runner or run_pytest
    deadline = clock() + budget
    baselines: dict[str, str] = {}
    selections: dict[str, tuple[list[str], int]] = {}
    rows: list[dict[str, object]] = []

    def timed(tests: list[str]) -> tuple[int | None, str]:
        """(exit code, "") or (None, why there is none)."""

        left = deadline - clock()
        if left < SHORTEST_RUN:
            return None, OUT_OF_TIME
        code = run(root, tests, min(limit, left))
        if code is None:
            return None, TIMED_OUT if left >= limit else OUT_OF_TIME
        return code, ""

    def verdict(fault: Fault) -> str:
        target = root / fault.path
        original = target.read_bytes()
        changed = apply(original, fault)
        try:
            compile(changed.removeprefix(_BOM), fault.path, "exec", dont_inherit=True)
        except (SyntaxError, ValueError):
            return NO_SENSE
        tests, _ = selections[fault.path]
        if not tests:
            return NO_TEST
        if fault.path not in baselines:
            code, why = timed(tests)
            if why:
                baselines[fault.path] = why
            elif code == affected_tests.NO_TESTS_COLLECTED:
                baselines[fault.path] = NO_TEST
            else:
                baselines[fault.path] = "" if code == 0 else SKIPPED
        if baselines[fault.path]:
            return baselines[fault.path]
        try:
            target.write_bytes(changed)
            code, why = timed(tests)
        finally:
            target.write_bytes(original)
        return why or (NOT_NOTICED if code == 0 else NOTICED)

    for fault in faults:
        if fault.path not in selections:  # before any fault is in the file
            selections[fault.path] = tests_for(root, fault.path, test_seconds)
        tests, total = selections[fault.path]
        result = verdict(fault)
        print(f"{result}: {fault.path}:{fault.line} [{fault.kind}]", flush=True)
        rows.append(
            {
                "path": fault.path,
                "line": fault.line,
                "kind": fault.kind,
                "change": fault.change,
                "verdict": result,
                "tests_run": len(tests),
                "tests_total": total,
            }
        )
    return rows


# --- reporting -----------------------------------------------------------------------------------------------------


def render(rows: Sequence[dict[str, object]], seed: str, missing: Sequence[int] = ()) -> str:
    def cell(value: object) -> str:
        return str(value).replace("|", "\\|").replace("`", "'")

    counts = {v: sum(row["verdict"] == v for row in rows) for v in VERDICTS}
    lines = [
        f"## Fault trial, seed {seed}",
        "",
        f"{len(rows)} faults: " + ", ".join(f"{n} {v}" for v, n in counts.items() if n) + ".",
        "",
    ]
    if missing:
        lines += ["**No result from " + ", ".join(f"shard {i}" for i in missing) + ".**", ""]
    lines += ["| Verdict | Place | Kind | Change | Tests run |", "| --- | --- | --- | --- | --- |"]
    for row in sorted(
        rows, key=lambda r: (VERDICTS.index(str(r["verdict"])), r["path"], r["line"])
    ):
        lines.append(
            f"| {row['verdict']} | {cell(row['path'])}:{row['line']} | {row['kind']} | "
            f"`{cell(row['change'])}` | {row['tests_run']} of {row['tests_total']} |"
        )
    return "\n".join(lines) + "\n"


def merge(data_dir: Path, shards: int, out_dir: Path) -> int:
    rows: list[dict[str, object]] = []
    missing: list[int] = []
    seeds: set[str] = set()
    for index in range(shards):
        try:
            record = json.loads(
                (data_dir / RESULT_FILE.format(index=index)).read_text(encoding="utf-8")
            )
            rows += record["faults"]
            seeds.add(record["seed"])
        except (OSError, ValueError, KeyError):
            missing.append(index)
    seed = ", ".join(sorted(seeds)) or "unknown"
    out_dir.mkdir(parents=True, exist_ok=True)
    record = {"seed": seed, "missing_shards": missing, "faults": rows}
    (out_dir / "fault-trial.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    print(render(rows, seed, missing))
    return 1 if missing else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    month = datetime.datetime.now(datetime.UTC).strftime("%Y-%m")
    parser.add_argument("--seed", default=os.environ.get("FAULT_TRIAL_SEED") or month)
    parser.add_argument(
        "--number", type=int, default=os.environ.get("FAULT_TRIAL_NUMBER") or DEFAULT_NUMBER
    )
    parser.add_argument("--list", action="store_true", help="name the faults and run nothing")
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--merge", type=Path, help="folder with the shards' results")
    parser.add_argument("--out-dir", type=Path, default=Path("fault-trial"))
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    if args.number < 1 or not 0 <= args.shard < args.shards:
        parser.error("--number must be at least 1 and --shard below --shards")

    if args.merge:
        return merge(args.merge, args.shards, args.out_dir)
    if not args.list and os.environ.get("GITHUB_ACTIONS") != "true":
        print(
            "The faults only run on GitHub Actions; here use --list to name them.", file=sys.stderr
        )
        return 2
    root = args.root.resolve()
    faults = pick(find_faults(root), args.seed, args.number)
    if not faults:
        print(
            f"No place for a fault in {', '.join(TARGETS)}: the trial is broken.", file=sys.stderr
        )
        return 1
    if args.list:
        for fault in faults:
            print(f"{fault.path}:{fault.line} [{fault.kind}] {fault.change}")
        return 0

    paths = sorted({fault.path for fault in faults})
    share = [f for f in faults if paths.index(f.path) % args.shards == args.shard]
    with tempfile.TemporaryDirectory(prefix="fault-trial-", ignore_cleanup_errors=True) as temp:
        workspace = Path(temp) / "source"
        copy_source(root, workspace)
        rows = run_trial(workspace, share)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    result = args.out_dir / RESULT_FILE.format(index=args.shard)
    result.write_text(
        json.dumps({"seed": args.seed, "faults": rows}, indent=1) + "\n", encoding="utf-8"
    )
    ran = [row for row in rows if row["verdict"] in (NOTICED, NOT_NOTICED)]
    if not ran and any(row["verdict"] == SKIPPED for row in rows):
        print("No file's tests passed without a fault: the trial is broken.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
