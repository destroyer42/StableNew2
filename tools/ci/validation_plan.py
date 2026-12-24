"""Repository-owned validation policy: changed files -> a deterministic validation plan.

PR-DEVEX-CI-160. The full census is the merge gate: a change set is either documentation only (cheap path, no Python
environment, no tests) or executable (the required gate, then the sharded full census, both blocking). CI-SPEED-2 adds
per-lane routing for the three side lanes only (``phone_e2e``, ``ffmpeg_lane``, ``windows``): on a pull request a lane
whose inputs the change cannot touch is skipped (``windows`` runs only for its own files, CI-WINDOWS-POSTMERGE), and a run that skipped any lane is ``partial`` (never tree evidence).
CI-PR-AFFECTED: a pull request runs the always-run list and the affected tests
(``pr_selection``), which is ``partial`` too; main, the nightly run and manual runs run every test. A docs-only follow-up commit over an already-green head reuses that evidence, and so does
a push to main whose tree already passed on a pull request (``tree_evidence``, AUDIT-04).

The classifier is conservative: only prose/media is documentation; executable or configuration text (workflows,
scripts, JSON, ``.py``, ``requirements*.txt`` ...) never is. Standard library only (it runs before any dependency is
installed).

    python tools/ci/validation_plan.py --base <sha> --head <sha> [--event pull_request] [--github-output $GITHUB_OUTPUT]
    python tools/ci/validation_plan.py --event push --before <last tested main sha> --head <sha> [--tree-green]
    python tools/ci/validation_plan.py --files a.py b.md        # classify an explicit list (tests/local use)

TEST-OVERHAUL W1 adds one exception to "every test runs": with ``--harness`` a pull request's plan also lists the
qualification/acceptance harness tests its files cannot reach (``harness_policy``).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tools.ci.pr_selection import Selection

ROOT = Path(__file__).resolve().parents[2]

#: The test jobs of a full run. Must equal ``pr_selection.FULL_SHARDS`` (a test holds them together).
FULL_SHARDS = 5

#: Why a run executes every test (recorded in the plan artifact for the PR reader).
CENSUS_REASON = "the full census is the merge gate for every executable change"
#: The same for a pull request that runs a selection (``pr_selection``).
AFFECTED_REASON = (
    "a pull request runs the always-run list and its affected tests; main runs everything"
)

DOC_SUFFIXES = frozenset({".md", ".rst", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".pdf"})
#: ``docs/doc_budget.json`` only holds the documents' sizes, and the docs-only checks read it (``ci_truth`` runs the budget).
DOC_EXACT_PATHS = frozenset({"LICENSE", ".github/CODEOWNERS", "CODEOWNERS", "docs/doc_budget.json"})
#: Trees where a ``.md``/``.txt`` file may be data consumed by code, so it is never assumed to be documentation.
NON_DOC_TREES = (
    "src/",
    "tests/",
    "config/",
    "presets/",
    "packs/",
    "data/",
    # HELP-WIKI: the app reads these pages, and the phone's built copy must follow them.
    "help/",
    "tools/ci/",
    ".github/workflows/",
    ".github/actions/",
)


# --- CI-SPEED-2: which side lanes a pull request can affect --------------------------------------------------------
#: The gateway's static files (phone page, service workers, icons). Only the browser lane and the census read them.
GATEWAY_STATIC = "services/review_gateway/review_gateway/static/"
GATEWAY_TREE = "services/review_gateway/"
PHONE_E2E_TREE = "tests/phone_e2e/"
GATEWAY_SERVICE_TESTS = "tests/review_gateway_service/"
#: PHONE-E2E-STEADY: the phone's own files. A pull request that changes one also runs the unsteady phone tests
#: (``phone_e2e_shards.UNSTEADY``); no other pull request and no push to main does.
PHONE_OWN = (GATEWAY_TREE, PHONE_E2E_TREE, "tools/ci/phone_e2e_")
#: Must equal ``run_windows_lane.WINDOWS_LANE_TARGETS`` (a test holds them together; this file stays stdlib-only).
WINDOWS_LANE_TARGETS = (
    "tests/utils/test_job_object_isolation.py",
    "tests/utils/test_process_container_v2.py",
    "tests/utils/test_process_containment_failsafe.py",
    "tests/utils/test_managed_process.py",
    "tests/api/test_webui_containment_failsafe.py",
    "tests/api",
    "tests/safety",
    "tests/services/test_runtime_transition_service.py",
    "tests/utils/test_atomic_io.py",
    "tests/state",
    "tests/assets",
    "tests/photo_optimize",
    "tests/tools/test_diagnose_asset_registry_cache_145.py",
    "tests/queue/test_job_repository_sqlite.py",
    "tests/migrations",
    "tests/controller/test_production_wiring_startup_gate.py",
    "tests/app",
    "tests/gui_v2/test_p0_6_silent_failure_regressions.py",
    "tests/gui_v2/test_workspace_layout_resilience_v2.py",
)
# CI-WINDOWS-POSTMERGE: main, nightly and manual runs run the Windows shards for every change. A pull request runs them
# only for the lane's own files, listed here: its targets, process control, paths, SQLite, Tk start-up, and the files
# that define how the lane runs. A change that misses this list and breaks on Windows shows on main after the merge.
#: Source trees behind the lane's targets (API and WebUI process, state, assets, photo optimize, queue and migrations).
WINDOWS_OWN_TREES = (
    ".github/actions/",
    "src/api/",
    "src/assets/",
    "src/gui/view_contracts/",
    "src/migrations/",
    "src/photo_optimize/",
    "src/queue/",
    "src/state/",
)
#: Single files: the CI definition of the lane, what its runner installs and how pytest is configured there, Tk start-up,
#: and code whose Windows role its own text does not show. A test checks every one that is committed exists.
WINDOWS_OWN_FILES = frozenset(
    {
        ".github/workflows/ci.yml",
        "tools/ci/census_shards.py",
        "tools/ci/census_weights.py",
        "tools/ci/lane_imports.py",
        "tools/ci/run_collection_gate.py",
        "tools/ci/run_windows_lane.py",
        "tools/ci/validation_plan.py",
        "requirements.txt",
        "requirements-ci.txt",
        "requirements-dev.txt",
        "conftest.py",
        "tests/conftest.py",
        "pyproject.toml",
        "pytest.ini",
        "tools/diagnose_asset_registry_cache.py",
        "src/app/bootstrap.py",
        "src/app/runtime_stack.py",
        "src/app_factory.py",
        "src/gui/main_window.py",
        "src/gui/main_window_close.py",
        "src/gui/main_window_v2.py",
        "src/gui/theme_v2.py",
        "src/main.py",
        "src/services/runtime_transition_service.py",
        "src/utils/contention_lock.py",
        "src/utils/process_container_v2.py",
        "src/utils/process_inspector_v2.py",
        "src/utils/single_instance.py",
    }
)
#: Path helpers and Windows launch scripts, wherever they are.
WINDOWS_OWN_NAMES = re.compile(r"(?:.*/)?(?:[^/]*_)?paths\.py|.*\.(?:bat|cmd|ps1)")
#: A changed ``src`` module that names one of these does process control, paths, SQLite or Tk start-up itself.
WINDOWS_GUARD = (
    r"(?m)^\s*(?:import|from)\s+(?:sqlite3|subprocess|ctypes|msvcrt|winreg|psutil)\b"
    r"|\bsys\.platform\b|\bos\.name\b|\bos\.replace\(|\bTk\(\)"
)
#: Must equal ``ffmpeg_lane.GUARD.pattern`` (a test holds them together): a test file naming this belongs to the lane.
FFMPEG_GUARD = (
    r"\b(?:needs_ffmpeg|FFMPEG_AVAILABLE|NO_FFMPEG)\b"
    r"|(?i:[\"']ffmpeg[^\"'\n]*(?:not installed|not available|unavailable))"
    r"|resolve_ffmpeg_executable\(\) is None"
    r"|\bskipif\([^\n]*\bFFMPEG\b"
)
#: A change under any of these always runs every lane.
FAIL_SAFE_PREFIXES = (".github/", "tools/ci/", "constraints/")
#: Ratchet numbers, checked by the ``required`` job. Must equal ``pr_selection.BASELINE`` (a test holds them together).
BASELINE = re.compile(r"tools/ci/[^/]+_baseline\.json")
FAIL_SAFE_NAMES = frozenset(
    {
        "conftest.py",
        "pyproject.toml",
        "pytest.ini",
        "setup.cfg",
        "setup.py",
        "tox.ini",
        "ruff.toml",
        "mypy.ini",
        ".coveragerc",
    }
)
#: Why a pull request that skipped a lane is never tree evidence.
PARTIAL_REASON = (
    "tests or a lane were left out by scope: this run is not full evidence for its tree"
)

LANES = ("phone_e2e", "ffmpeg_lane", "windows")


def _all_lanes() -> dict[str, bool]:
    return dict.fromkeys(LANES, True)


def _is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith("tests/") and name.startswith("test_") and name.endswith(".py")


def _windows_covers(path: str) -> bool:
    return any(path == t or path.startswith(t + "/") for t in WINDOWS_LANE_TARGETS)


def _windows_owns(path: str, root: Path) -> bool:
    """One of the Windows lane's own files. A deleted or unreadable ``src`` module counts as yes."""

    if (
        _windows_covers(path)
        or path in WINDOWS_OWN_FILES
        or path.startswith(WINDOWS_OWN_TREES)
        or WINDOWS_OWN_NAMES.fullmatch(path)
    ):
        return True
    if not (path.startswith("src/") and path.endswith(".py")):
        return False
    try:
        text = (root / path).read_text(encoding="utf-8-sig")
    except OSError:
        return True
    return re.search(WINDOWS_GUARD, text) is not None


def _names_ffmpeg_guard(path: str, root: Path) -> bool:
    """A changed test file the FFmpeg lane would pick. A deleted or unreadable file counts as yes."""

    try:
        text = (root / path).read_text(encoding="utf-8-sig")
    except OSError:
        return True
    return re.search(FFMPEG_GUARD, text) is not None


def lanes_for(executable: list[str], root: Path = ROOT) -> dict[str, bool]:
    """Which side lanes the executable paths of a pull request can affect. For ``phone_e2e`` and ``ffmpeg_lane``,
    unknown paths and anything that configures the build or the tests run the lane. ``windows`` runs only for its own
    files (``_windows_owns``) and for a ``tests`` module its targets import."""

    modules = [p for p in executable if p.startswith("tests/") and p.endswith(".py")]
    reached: set[str] | None = set()
    if modules:  # routed by who imports them (``lane_imports``)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import lane_imports

        reached = lane_imports.lanes_reaching(
            modules,
            root=root,
            windows_targets=WINDOWS_LANE_TARGETS,
            ffmpeg_guard=FFMPEG_GUARD,
            phone_tree=PHONE_E2E_TREE,
        )
    if reached is None:  # an import that cannot be resolved: run everything
        return _all_lanes()
    lanes = _path_lanes(executable, root)
    lanes.update(dict.fromkeys(reached - {"windows"}, True))
    lanes["windows"] = "windows" in reached or any(_windows_owns(p, root) for p in executable)
    return lanes


def _path_lanes(executable: list[str], root: Path) -> dict[str, bool]:
    """``phone_e2e`` and ``ffmpeg_lane`` from the paths themselves."""

    every = {"phone_e2e": True, "ffmpeg_lane": True}
    lanes = dict.fromkeys(every, False)
    for path in executable:
        name = path.rsplit("/", 1)[-1]
        if BASELINE.fullmatch(path):
            continue
        if (
            path.startswith(FAIL_SAFE_PREFIXES)
            or name in FAIL_SAFE_NAMES
            # The phone journeys' hash-pinned lock (and its ``.in``) is installed by that lane alone, so it stays in
            # that lane; every other dependency file is global.
            or (
                not path.startswith(PHONE_E2E_TREE)
                and (
                    name.startswith(("requirements", "constraints"))
                    or name.endswith((".lock", ".in"))
                )
            )
        ):
            return every
        if path.startswith("tests/") and name.endswith(".py"):
            if path.startswith(PHONE_E2E_TREE):
                lanes["phone_e2e"] = True
            elif _is_test_file(path):
                lanes["ffmpeg_lane"] |= _names_ffmpeg_guard(path, root)
        elif path.startswith(PHONE_E2E_TREE):
            lanes["phone_e2e"] = (
                True  # its data and its own lock; no other lane installs or reads them
            )
        elif path.startswith(GATEWAY_STATIC):
            lanes["phone_e2e"] = (
                True  # the page itself; tests/app and the FFmpeg tests never read static files
            )
        elif path.startswith(GATEWAY_TREE):
            # Gateway code: the journeys run it, and the FFmpeg-guarded tests import it.
            lanes.update(phone_e2e=True, ffmpeg_lane=True)
        elif path.startswith(".claude/hooks/"):
            pass  # session hooks: neither lane's tests run or read them
        elif path.startswith(("src/", "tools/", "comfy_nodes/")):
            lanes["ffmpeg_lane"] = True  # the gateway never imports src: no browser lane
        elif path.startswith(GATEWAY_SERVICE_TESTS) and path.endswith(".json"):
            pass  # a baseline only that directory's own tests read (no module imports it); the census runs it
        else:
            # An unknown path (launch scripts, config, presets) or test data, which no import graph describes.
            return every
    return lanes


@dataclass(frozen=True)
class ValidationPlan:
    docs_only: bool
    full_census: bool
    full_census_reasons: tuple[str, ...]
    changed_files: tuple[str, ...]
    #: A docs-only follow-up commit on a head whose evidence is already green: the executable evidence is reused, not
    #: re-earned. The base-to-head classification above is deliberately left untouched (a docs commit never
    #: downgrades it); only what this run executes changes.
    reuse_previous_evidence: bool = False
    #: A push to main whose exact tree passed required, full-suite and windows on a pull request run: nothing is
    #: re-earned. Only ``tree_evidence.py`` may set it, and only for a push.
    reuse_tested_tree: bool = False
    #: Harness test files this change cannot reach (``harness_policy``); the census reports them ``skipped_by_policy``.
    harness_skip: tuple[str, ...] = ()
    #: Marked tool tests this run leaves to the nightly run (``nightly_policy``).
    nightly_skip: tuple[str, ...] = ()
    #: CI-SPEED-2: the side lanes this change can affect (pull requests only; every other event runs all three).
    phone_e2e: bool = True
    ffmpeg_lane: bool = True
    windows: bool = True
    #: PHONE-E2E-STEADY: whether the ``phone-e2e`` lane, when it runs, includes the unsteady tests. The nightly run and
    #: pull requests that change the phone's own files do. It never makes a run ``partial``: a push to main leaves the
    #: same tests out.
    phone_unsteady: bool = True
    #: CI-PR-AFFECTED: the test files a pull request runs; None (every other event) means every test.
    selection: Selection | None = None

    @property
    def all_tests(self) -> bool:
        return self.selection is None or self.selection.scope == "full"

    @property
    def partial(self) -> bool:
        """This run leaves out tests or a side lane by scope: never evidence for its tree."""

        return self.full_census and not (
            self.all_tests and self.phone_e2e and self.ffmpeg_lane and self.windows
        )

    @property
    def shards(self) -> int:
        """How many jobs the test files are split over."""

        return FULL_SHARDS if self.selection is None else self.selection.shards

    def jobs(self) -> list[str]:
        """The jobs this run starts."""

        if self.cheap_path:
            return ["required"]
        name = "full-suite-shard" if self.all_tests else "pr-tests"
        return [
            "required",
            *(f"{name} ({index})" for index in range(self.shards)),
            *(["phone-e2e"] if self.phone_e2e else []),
            *(["ffmpeg-lane"] if self.ffmpeg_lane else []),
            *([f"windows-shard ({index})" for index in range(3)] if self.windows else []),
            "full-suite",
            "windows",
        ]

    @property
    def harness_tests(self) -> bool:
        """Every harness test runs."""

        return not self.harness_skip

    @property
    def cheap_path(self) -> bool:
        """Docs-only change, a docs-only delta over green evidence, or an already tested tree: no tests."""

        return self.docs_only or self.reuse_previous_evidence or self.reuse_tested_tree

    def as_dict(self) -> dict[str, object]:
        return {
            "docs_only": self.docs_only,
            "cheap_path": self.cheap_path,
            "reuse_previous_evidence": self.reuse_previous_evidence,
            "reuse_tested_tree": self.reuse_tested_tree,
            "full_census": self.full_census,
            "full_census_reasons": list(self.full_census_reasons),
            "changed_files": list(self.changed_files),
            "harness_tests": self.harness_tests,
            "harness_skip": list(self.harness_skip),
            "nightly_skip": list(self.nightly_skip),
            "lanes": {
                "phone_e2e": self.phone_e2e,
                "ffmpeg_lane": self.ffmpeg_lane,
                "windows": self.windows,
            },
            "phone_unsteady": self.phone_unsteady,
            "partial": self.partial,
            "jobs": self.jobs(),
            "tests": self.selection.as_dict()
            if self.selection
            else {
                "scope": "full",
                "reason": "only a pull request runs a selection",
                "shards": self.shards,
                "always_run_count": 0,
                "affected_count": 0,
                "files": [],
            },
        }


def _norm(path: str) -> str:
    cleaned = path.replace("\\", "/")
    return cleaned[2:] if cleaned.startswith("./") else cleaned


def is_documentation(path: str) -> bool:
    """Prose/media only. Executable or configuration text (workflows, scripts, JSON, .py ...) is never documentation."""

    if path in DOC_EXACT_PATHS:
        return True
    suffix = os.path.splitext(path)[1].lower()
    if suffix not in DOC_SUFFIXES:
        return False
    if path.startswith(NON_DOC_TREES):
        return False
    if suffix == ".txt" and not path.startswith("docs/"):
        return False  # only docs/ text notes are prose; requirements*.txt, constraints and version files are configuration
    return True


def _harness_skip(changed: list[str], root: Path) -> tuple[str, ...]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import census_shards
    import harness_policy

    active = census_shards.active_test_files(root)
    return tuple(harness_policy.skipped_tests(changed, active, root=root))


def _select_tests(executable: list[str], root: Path) -> Selection:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import pr_selection

    return pr_selection.choose(executable, root=root)


def leave_to_nightly(plan: ValidationPlan, event: str, root: Path = ROOT) -> ValidationPlan:
    """Leave the unaffected tool tests to the nightly run, and add the affected ones to a pull request's selection."""

    if plan.docs_only:
        return plan
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import census_shards
    import nightly_policy
    import pr_selection

    executable = [path for path in plan.changed_files if not is_documentation(path)]
    try:
        active = census_shards.active_test_files(root)
        skip = nightly_policy.left_out(executable, active, event=event, root=root)
        selection = plan.selection
        if selection and selection.scope == pr_selection.AFFECTED:
            reached = set(nightly_policy.marked(active, root=root)) - set(skip)
            selection = dataclasses.replace(
                selection, files=tuple(sorted(set(selection.files) | reached))
            )
    except pr_selection.BAD_INPUT as exc:
        sys.stderr.write(f"nightly policy: every test runs ({type(exc).__name__}: {exc})\n")
        return plan
    return dataclasses.replace(plan, nightly_skip=tuple(skip), selection=selection)


def classify(
    changed_files: list[str],
    *,
    harness_root: Path | None = None,
    lane_root: Path | None = None,
    tests_root: Path | None = None,
) -> ValidationPlan:
    """The plan for a change set. With ``harness_root`` (the checked-out pull request) the harness-path rule also
    names the harness tests the change cannot reach; without it nothing is skipped. With ``lane_root`` the side lanes the
    change cannot affect are switched off (pull requests only); without it every lane runs. With ``tests_root`` only the
    always-run list and the affected tests run (pull requests only); without it every test does."""

    files = tuple(sorted({_norm(f) for f in changed_files if f}))
    executable = [path for path in files if not is_documentation(path)]
    if not executable:
        return ValidationPlan(
            docs_only=True, full_census=False, full_census_reasons=(), changed_files=files
        )
    lanes = lanes_for(executable, lane_root) if lane_root else _all_lanes()
    selection = _select_tests(executable, tests_root) if tests_root else None
    all_tests = selection is None or selection.scope == "full"
    return ValidationPlan(
        docs_only=False,
        full_census=True,
        full_census_reasons=(CENSUS_REASON if all_tests else AFFECTED_REASON,),
        changed_files=files,
        harness_skip=_harness_skip(executable, harness_root) if harness_root else (),
        selection=selection,
        phone_unsteady=lane_root is None or any(p.startswith(PHONE_OWN) for p in executable),
        **lanes,
    )


def apply_evidence_reuse(
    plan: ValidationPlan, delta_files: list[str], *, previous_green: bool
) -> ValidationPlan:
    """Reuse green evidence for a docs-only delta over an already-validated head (never over an unvalidated one).

    ``delta_files`` are the paths changed since the previous PR head. Reuse needs: the previous head's required gate and
    census green, and a delta that is documentation only. A docs-only delta over unvalidated, failed or in-flight
    executable changes gets the normal full validation.
    """

    if plan.docs_only or not previous_green or not delta_files:
        return plan
    if classify(delta_files).docs_only:
        return dataclasses.replace(plan, reuse_previous_evidence=True)
    return plan


def changed_files_between(base: str, head: str, root: Path = ROOT) -> list[str]:
    """Base-to-head changed paths (merge-base diff), including deletions."""

    out = subprocess.run(
        ["git", "diff", "--name-status", "--no-renames", f"{base}...{head}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    paths: list[str] = []
    for line in out.splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2:
            paths.append(parts[1].strip())
    return paths


def changed_files_direct(before: str, after: str, root: Path = ROOT) -> list[str]:
    """Paths changed between two PR heads (two-dot: what this push added), including deletions."""

    out = subprocess.run(
        ["git", "diff", "--name-status", "--no-renames", before, after],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line.split("\t", 1)[1].strip() for line in out.splitlines() if "\t" in line]


def _github_output(plan: ValidationPlan, handle) -> None:
    def kv(key: str, value: str) -> None:
        handle.write(f"{key}={value}\n")

    kv("docs_only", str(plan.docs_only).lower())
    kv("cheap_path", str(plan.cheap_path).lower())
    kv("reuse_previous_evidence", str(plan.reuse_previous_evidence).lower())
    kv("reuse_tested_tree", str(plan.reuse_tested_tree).lower())
    census = plan.full_census and not plan.cheap_path
    kv("full_census", str(census).lower())
    # Each lane output already includes the census condition, so a job's `if` is one comparison.
    kv("phone_e2e", str(census and plan.phone_e2e).lower())
    kv("phone_unsteady", str(census and plan.phone_e2e and plan.phone_unsteady).lower())
    kv("ffmpeg_lane", str(census and plan.ffmpeg_lane).lower())
    kv("windows_lane", str(census and plan.windows).lower())
    kv("partial", str(census and plan.partial).lower())
    kv("all_tests", str(plan.all_tests).lower())
    kv("test_shards", str(plan.shards))
    kv("shard_matrix", json.dumps(list(range(plan.shards))))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument(
        "--files",
        nargs="*",
        default=None,
        help="classify an explicit file list instead of a git diff",
    )
    parser.add_argument("--event", default="pull_request")
    parser.add_argument(
        "--before",
        default="",
        help="pull_request: previous head, for evidence reuse; push: last tested main commit (main_evidence.py)",
    )
    parser.add_argument(
        "--previous-green",
        action="store_true",
        help="the --before head's required gate and census succeeded",
    )
    parser.add_argument(
        "--tree-green",
        action="store_true",
        help="push only: this exact tree passed required, full-suite and windows on a pull request run",
    )
    parser.add_argument("--github-output", default="")
    parser.add_argument(
        "--harness",
        action="store_true",
        help="pull requests only: name the harness tests this change cannot reach (needs the project's Python)",
    )
    args = parser.parse_args(argv)

    if args.files is not None:
        files = list(args.files)
    elif args.event == "push":
        try:
            files = (
                changed_files_direct(args.before, args.head)
                if args.before
                else ["tools/ci/validation_plan.py"]
            )
        except subprocess.CalledProcessError:
            # An initial push or unavailable history must never look docs-only.
            files = ["tools/ci/validation_plan.py"]
    elif args.base:
        files = changed_files_between(args.base, args.head)
    else:
        parser.error("give --base/--head or --files")
    # A push to main and the scheduled or manual runs never skip a harness test of a census they run.
    harness = args.harness and args.event == "pull_request"
    # Only a pull request scopes the side lanes and the tests; a push to main and scheduled or manual runs run them all.
    plan = classify(
        files,
        harness_root=ROOT if harness else None,
        lane_root=ROOT if args.event == "pull_request" else None,
        tests_root=ROOT if args.event == "pull_request" else None,
    )
    if args.event in {"schedule", "workflow_dispatch"} and plan.docs_only:
        # Explicit periodic/manual verification covers the entire executable tree.
        plan = dataclasses.replace(
            plan,
            docs_only=False,
            full_census=True,
            full_census_reasons=(f"{args.event}: always a full census",),
        )
    if args.event == "push" and args.tree_green and not plan.docs_only:
        plan = dataclasses.replace(plan, reuse_tested_tree=True)
    if args.event == "pull_request" and args.before and args.base and args.previous_green:
        plan = apply_evidence_reuse(
            plan, changed_files_direct(args.before, args.head), previous_green=True
        )
    if args.event not in {"pull_request", "schedule"}:
        plan = dataclasses.replace(plan, phone_unsteady=False)
    plan = leave_to_nightly(plan, args.event)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import affected_tests

    record = plan.as_dict()
    record["affected_shadow"] = affected_tests.shadow_selection(files, event=args.event, root=ROOT)
    print(json.dumps(record, indent=2))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as handle:
            _github_output(plan, handle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
