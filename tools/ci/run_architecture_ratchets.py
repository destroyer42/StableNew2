"""Architecture-rule ratchets as AST checks (audit P1-5b).

Rules that previously lived only as prose or as pre-commit scripts that were broken on ``main`` become checked ratchets
over ``tools/ci/architecture_baseline.json``: per-file counts may not exceed the baseline, a file absent from the baseline
must have none, and an improvement must be locked in with ``--update``.

* **daemon_threads** - ``daemon=True`` passed to a thread constructor or ``ThreadRegistry.spawn`` in ``src`` (PR-THREAD-001:
  shutdown must be able to account for every thread).
* **raw_threads** - ``threading.Thread(...)`` created in ``src`` outside ``src/utils/thread_registry.py`` instead of through
  the registry.
* **utils_upward_imports** - ``src/utils`` importing a higher layer (controller, gui, pipeline, queue, api, ...); utils must
  stay at the bottom of the dependency order.
* **controller_gui_imports** - ``src/controller`` importing ``src.gui``: controllers coordinate services and must not depend
  on Tk presentation.
* **ai_assist_forbidden_imports** - ``src/ai_assist`` importing anything under ``src`` except ``ai_assist``, ``utils`` and
  ``prompting`` (PR-AI-110): AI suggestions are advisory data, so the package may not reach the queue, repository, job
  service, runner, NJR core, backends or any GUI module. Unlike the others its baseline is zero and must stay zero.
* **non_atomic_writes** - ``open(..., "w")``, ``.write_text(`` and ``json.dump(`` in ``src`` outside
  ``src/utils/atomic_io.py`` and :data:`NON_ATOMIC_WRITE_ALLOWLIST` (STORE-ATOMIC-913): a plain truncate-then-write leaves a
  torn or empty file when the host dies mid-write, so a persisted store goes through ``atomic_io``. A site that is
  deliberately not atomic (an operator-chosen export, a file that already stages a temp file and replaces it, an
  exclusive create) is allowlisted with its reason; every other remaining site is recorded debt that may only shrink.
* **broad_excepts** - ``except Exception`` (alone or in a tuple) and bare ``except:`` handlers in ``src`` (AUDIT-03),
  counted from the syntax tree, so a ``noqa`` comment, a log call or a re-raise does not exempt one.

Pure ``ast`` (no imports of application code), so it is instant and identical on every platform.

    python tools/ci/run_architecture_ratchets.py            # check
    python tools/ci/run_architecture_ratchets.py --update   # rewrite the baseline after a deliberate improvement
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
BASELINE_PATH = ROOT / "tools" / "ci" / "architecture_baseline.json"
SCHEMA_VERSION = 1

THREAD_REGISTRY_FILE = "src/utils/thread_registry.py"
UTILS_UPWARD_PACKAGES = frozenset(
    {
        "controller",
        "gui",
        "gui_v2",
        "pipeline",
        "queue",
        "api",
        "learning",
        "video",
        "image_backends",
        "services",
        "promptpacks",
    }
)
AI_ASSIST_ALLOWED_PACKAGES = frozenset({"ai_assist", "utils", "prompting"})
ATOMIC_IO_FILE = "src/utils/atomic_io.py"
#: Files exempt from ``non_atomic_writes`` and why. Add an entry only with a reason a reviewer can check; prefer converting
#: the store to ``atomic_io`` over allowlisting it.
NON_ATOMIC_WRITE_ALLOWLIST: dict[str, str] = {
    "src/promptpacks/storage.py": "export to an operator-chosen path, not application state",
    "src/learning/learning_analytics.py": "analytics exports to an operator-chosen path, not application state",
    "src/learning/learning_record.py": "already writes a temp file and replaces it",
    "src/services/persistence_worker.py": "already writes a temp file and replaces it",
    "src/assets/registry.py": "already writes a temp file and replaces it",
    "src/learning/probe_verdict.py": "exclusive create (mode x): a file that appeared meanwhile is never replaced",
    "src/utils/cgroup_v2.py": "kernel cgroup control files, not persisted application state",
}
RULES = (
    "daemon_threads",
    "raw_threads",
    "utils_upward_imports",
    "controller_gui_imports",
    "ai_assist_forbidden_imports",
    "non_atomic_writes",
    "broad_excepts",
)
#: What a regression message tells the author to do, for the rules where one instruction fits every case.
RULE_ADVICE = {"broad_excepts": "catch a named exception"}


def _relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _is_thread_constructor(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr == "Thread":
        return isinstance(func.value, ast.Name) and func.value.id == "threading"
    return isinstance(func, ast.Name) and func.id == "Thread"


def _has_daemon_true(call: ast.Call) -> bool:
    return any(
        kw.arg == "daemon" and isinstance(kw.value, ast.Constant) and kw.value.value is True
        for kw in call.keywords
    )


def _is_write_open(call: ast.Call) -> bool:
    """``open(path, "w"...)`` / ``path.open("w"...)`` with a literal text write mode (``mode=`` or positional).

    Binary modes (``"wb"``) are payload and artifact writes (downloads, extracted archives), not state files."""

    func = call.func
    if isinstance(func, ast.Name) and func.id == "open":
        positional = call.args[1:2]
    elif isinstance(func, ast.Attribute) and func.attr == "open":
        positional = call.args[:1] if call.args and _is_str(call.args[0]) else call.args[1:2]
    else:
        return False
    candidates = list(positional) + [kw.value for kw in call.keywords if kw.arg == "mode"]
    return any(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and "w" in node.value
        and "b" not in node.value
        for node in candidates
    )


def _is_str(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _is_non_atomic_write(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Attribute):
        if func.attr == "write_text":
            return True
        if func.attr == "dump" and isinstance(func.value, ast.Name) and func.value.id == "json":
            return True
    return _is_write_open(call)


def _is_broad_except(caught: ast.expr | None) -> bool:
    """A bare ``except:``, or one that names ``Exception`` itself or inside a tuple."""

    if caught is None:
        return True
    names = caught.elts if isinstance(caught, ast.Tuple) else [caught]
    return any(
        (isinstance(name, ast.Name) and name.id == "Exception")
        or (isinstance(name, ast.Attribute) and ast.unparse(name) == "builtins.Exception")
        for name in names
    )


def _imported_src_packages(node: ast.AST) -> list[str]:
    """First package below ``src`` for each absolute ``src.<pkg>`` import in this statement."""

    names: list[str] = []
    if isinstance(node, ast.Import):
        names = [alias.name for alias in node.names]
    elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
        names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
    packages = []
    for name in names:
        parts = name.split(".")
        if len(parts) >= 2 and parts[0] == "src":
            packages.append(parts[1])
    return sorted(set(packages)) if isinstance(node, ast.ImportFrom) else packages


def scan_source(relative: str, source: str) -> dict[str, int]:
    """Rule counts for one file (relative POSIX path, source text)."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    counts = dict.fromkeys(RULES, 0)
    in_utils = relative.startswith("src/utils/")
    in_controller = relative.startswith("src/controller/")
    in_ai_assist = relative.startswith("src/ai_assist/")
    atomic_exempt = relative == ATOMIC_IO_FILE or relative in NON_ATOMIC_WRITE_ALLOWLIST
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if _has_daemon_true(node):
                counts["daemon_threads"] += 1
            if _is_thread_constructor(node) and relative != THREAD_REGISTRY_FILE:
                counts["raw_threads"] += 1
            if not atomic_exempt and _is_non_atomic_write(node):
                counts["non_atomic_writes"] += 1
        elif isinstance(node, ast.ExceptHandler):
            if _is_broad_except(node.type):
                counts["broad_excepts"] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            packages = _imported_src_packages(node)
            if in_utils and any(p in UTILS_UPWARD_PACKAGES for p in packages):
                counts["utils_upward_imports"] += 1
            if in_controller and "gui" in packages:
                counts["controller_gui_imports"] += 1
            if in_ai_assist:
                if any(p not in AI_ASSIST_ALLOWED_PACKAGES for p in packages):
                    counts["ai_assist_forbidden_imports"] += 1
                elif isinstance(node, ast.ImportFrom) and node.level > 1:
                    # A relative import that climbs out of the package cannot be proven to stay inside the allow-list.
                    counts["ai_assist_forbidden_imports"] += 1
    return {rule: n for rule, n in counts.items() if n}


def collect(src: Path = SRC) -> dict[str, dict[str, int]]:
    result: dict[str, dict[str, int]] = {}
    for path in sorted(src.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        counts = scan_source(_relative(path), path.read_text(encoding="utf-8"))
        if counts:
            result[_relative(path)] = counts
    return result


def compare(current: dict[str, dict[str, int]], baseline: dict[str, dict[str, int]]) -> list[str]:
    problems = []
    for path in sorted(set(current) | set(baseline)):
        for rule in RULES:
            have, allowed = current.get(path, {}).get(rule, 0), baseline.get(path, {}).get(rule, 0)
            if have > allowed:
                problems.append(
                    f"{rule} REGRESSION: {path}: {have} (baseline {allowed}); "
                    + RULE_ADVICE.get(rule, "see the rule in tools/ci/run_architecture_ratchets.py")
                )
            elif have < allowed:
                problems.append(
                    f"{rule} IMPROVED: {path}: {have} (baseline {allowed}); run `python tools/ci/run_architecture_ratchets.py --update`"
                )
    return problems


def load_baseline(path: Path = BASELINE_PATH) -> dict[str, dict[str, int]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"{path.name}: unsupported schema_version {data.get('schema_version')!r}")
    return {p: {r: int(n) for r, n in per.items()} for p, per in data["counts"].items()}


def totals(counts: dict[str, dict[str, int]]) -> dict[str, int]:
    return {rule: sum(per.get(rule, 0) for per in counts.values()) for rule in RULES}


def write_baseline(counts: dict[str, dict[str, int]], path: Path = BASELINE_PATH) -> None:
    # Totals are printed, never stored: storing them made every pair of ratchet-lowering PRs conflict.
    payload = {"schema_version": SCHEMA_VERSION, "counts": counts}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--update", action="store_true", help="rewrite the baseline from the current state"
    )
    args = parser.parse_args(argv)

    counts = collect()
    if args.update:
        write_baseline(counts)
        print(f"architecture ratchet baseline written: {totals(counts)}")
        return 0
    if not BASELINE_PATH.is_file():
        print(
            f"architecture ratchets FAILED: {BASELINE_PATH.name} is missing; create it with --update",
            file=sys.stderr,
        )
        return 1
    problems = compare(counts, load_baseline())
    if problems:
        print(f"architecture ratchets FAILED ({len(problems)} issue(s))", file=sys.stderr)
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    print(f"architecture ratchets OK: {totals(counts)} - none beyond the baseline")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
