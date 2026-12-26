"""Run the census test files a change is likely to break, the way the hosted runner would (CI-LEAN parity step).

    python tools/ci/affected_tests.py                 # changes since the merge base with origin/main
    python tools/ci/affected_tests.py --base HEAD~1
    python tools/ci/affected_tests.py --list          # print the selection and its cost, run nothing

Selected, from the committed, staged, unstaged and untracked changes:

- changed test files, and every test file under a changed folder ``conftest.py``;
- test files that import a changed module, directly or through a ``tests`` helper module or another test file;
- the same for a module that such a file only names in a string (``patch("src.x.y.name")``, ``import_module``);
- test files that import a name of a changed module from its package (``from src.video import Backend``);
- test files that import the facade of a changed module (``workflow_catalog`` for ``workflow_catalog_wan_animate2``);
- test files that name a changed file (a tool loaded by path, a schema, a pinned workflow or manifest);
- source-wide tests (``SOURCE_WIDE``, plus ``harness_policy.SOURCE_SCANS``): tests that read every file of a folder, so a
  change under it can break them without any import. Those recorded at more than ``SLOW_SCAN_SECONDS`` are not run;
  ``--list`` and the run name them and the command to run them (CI-GATE-WARN).

The tests run with ``STABLENEW_TESTS_CI_PARITY=1``: FFmpeg, RIFE and ``nvidia-smi`` are hidden as on the hosted runner.

This is a local early warning, not a gate substitute: a selection can miss a distant dependent (about one in five of
the tests recent pull requests had to edit), it cannot reproduce Linux paths or fonts, and the hosted census still runs
every file. Standard library only.
"""

from __future__ import annotations

import argparse
import ast
import functools
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import census_shards  # noqa: E402
import census_weights  # noqa: E402
import parallel_files  # noqa: E402

CI_PARITY_ENV = "STABLENEW_TESTS_CI_PARITY"  # read by tests/helpers/host_isolation.py
DEFAULT_BASE = "origin/main"
GATEWAY_STATIC = "services/review_gateway/review_gateway/static/"
SOURCE_TREES = ("src", "tools", "tests", "services", "scripts")
DOTTED_SOURCE = re.compile(rf"(?:{'|'.join(SOURCE_TREES)})(?:\.[A-Za-z_]\w*)+")
#: Changes whose blast radius no import graph describes; only the whole census answers for them.
WHOLE_SUITE_FILES = (
    "pyproject.toml",
    "requirements.txt",
    "requirements-dev.txt",
    "tests/conftest.py",
)
#: Windows-only desktop journeys (minutes each). The hosted census skips them, so they are no part of parity with it.
HOSTED_RUNNER_SKIPS = ("tests/tools/test_golden_path_journeys.py",)
#: Tests that read every file of a folder or tree (not only what they import) and are not harness tests: any change
#: under a listed prefix can break them. Harness tests of this kind are ``harness_policy.SOURCE_SCANS``.
#: ``tests/tools/test_ci_affected_tests.py`` fails on a test that walks ``src`` and is in neither list.
# Git pathspecs also match deleted or ignored paths absent in a fresh checkout.
GIT_PATH_SCANS = {
    "tests/safety/test_runtime_state_hygiene.py": ("state/", "src/state/", "data/", "presets/"),
}

SOURCE_WIDE = {
    "tests/app/test_review_gateway_sync.py": ("src/",),
    "tests/app/test_runtime_stack_negative_p3_2.py": ("src/",),
    "tests/conditioning/test_reference_map_service_230.py": ("src/conditioning/reference_map/",),
    # Broke only where packages met: a queue restart rule, and any change to a tab's widgets.
    "tests/controller/test_batch_operations_service_201.py": ("src/queue/",),
    "tests/controller/test_code_health_slice1_controller.py": ("src/",),
    "tests/controller/test_code_health_slice3_queue_owner.py": ("src/",),
    "tests/controller/test_code_health_slice4_reprocess.py": ("src/",),
    "tests/gui_v2/test_design_foundation_400.py": ("src/gui/",),
    "tests/gui_v2/test_p4_7_one_gui_pattern.py": ("src/",),
    "tests/gui_v2/test_single_composition_730.py": ("src/",),
    "tests/learning_v2/test_study_catalog_870.py": ("src/learning/",),
    "tests/pipeline/test_txt2img_path_closeout_invariants.py": ("src/", "tests/"),
    "tests/refinement/test_refinement_layer_imports.py": ("src/refinement/",),
    "tests/review/assist/test_assist_session_320.py": ("src/review/assist/",),
    "tests/review_gateway_service/test_component_kit.py": (GATEWAY_STATIC,),
    "tests/review_gateway_service/test_deploy_contract.py": ("services/review_gateway/", "src/"),
    "tests/review_gateway_service/test_design_tokens.py": (GATEWAY_STATIC,),
    "tests/review_gateway_service/test_feature_styles.py": (GATEWAY_STATIC,),
    "tests/review_gateway_service/test_labels.py": (GATEWAY_STATIC,),
    "tests/review_gateway_service/test_loader_manifest.py": (GATEWAY_STATIC,),
    "tests/review_gateway_service/test_phone_api.py": (GATEWAY_STATIC,),
    "tests/review_gateway_service/test_phone_contract_source.py": ("src/",),
    "tests/review_gateway_service/test_phone_sizes.py": ("tests/phone_e2e/",),
    "tests/review_gateway_service/test_static_rules.py": (GATEWAY_STATIC,),
    "tests/review_gateway_service/test_static_serving.py": (GATEWAY_STATIC,),
    "tests/review_gateway_service/test_wording_lookups.py": ("tests/phone_e2e/",),
    "tests/safety/test_forge_backend_isolation_safety.py": ("src/",),
    "tests/safety/test_no_archive_python_modules_under_src.py": ("src/",),
    "tests/system/test_architecture_enforcement_v2.py": ("src/",),
    "tests/system/test_ci_truth_sync_v2.py": (".github/", "tools/ci/", "docs/"),
    "tests/system/test_dev_environment_pins.py": ("src/", "tools/", ".github/", "constraints/"),
    "tests/system/test_njr_construction_guard.py": ("src/", "tools/"),
    "tests/system/test_quarantine_policy.py": ("tests/quarantine/",),
    "tests/system/test_test_taxonomy_enforcement_v26.py": ("tests/",),
    "tests/tools/test_ai_vl242_two_tier.py": ("tools/qualification/",),
    "tests/tools/test_ci_tree_evidence.py": (".github/",),
    "tests/tools/test_ci_validation_plan.py": (".github/",),
    "tests/tools/test_code_map.py": ("src/", "tools/generate_code_map.py"),
    "tests/tools/test_golden_path_video_names.py": ("src/",),
    "tests/tools/test_gpu_hang_recorder.py": ("tools/diagnostics/",),
    "tests/tools/test_img154_evidence_guard.py": ("tools/qualification/",),
    "tests/tools/test_img154b_boundary.py": ("tools/qualification/",),
    "tests/tools/test_limit_records_lim_proc.py": ("src/",),
    "tests/tools/test_review_gateway_targets.py": ("src/", "tools/"),
    "tests/tools/matrix/test_matrix_m0.py": ("src/",),
    "tests/utils/test_config_manager_global_prompts.py": ("presets/",),
    "tests/utils/test_diagnostic_redaction.py": ("src/",),
    "tests/utils/test_generation_preset_retirement_630.py": ("src/",),
    "tests/utils/test_no_gui_imports_in_utils.py": ("src/utils/",),
    "tests/video/test_owned_comfy_nodes.py": ("comfy_nodes/", "src/video/"),
    "tests/video/test_secondary_motion_layer_imports.py": ("src/video/motion/",),
    "tests/video/test_svd_restoration_readiness.py": ("src/",),
}
LIMIT_RECORD_TESTS = (
    "tests/tools/test_limit_records_lim_proc.py",
    "tests/tools/test_limits_item5_harness.py",
    "tests/tools/test_refusal_tally_lim_proc.py",
)
#: CI-SELECTOR-RULES: changes no import shows, with the tests that cover them. A key ending in ``/`` is a folder, any
#: other key a path prefix; a value ending in ``/`` means every active test file below it. A path listed here no longer
#: forces a full run. ``tests/tools/test_ci_selector_rules.py`` fails when a test that names one of them is not listed.
COVERED_BY = {
    # The gateway's own test folder is on the always-run list; these four read the schemas or what is built from them.
    "docs/schemas/phone_contract/": (
        "tests/app/test_phone_control_protocol.py",
        "tests/review_gateway_service/test_characters_schema.py",
        "tests/review_gateway_service/test_device_grants.py",
        "tests/review_gateway_service/test_phone_contract_source.py",
    ),
    "comfy_nodes/": (
        "tests/image_backends/test_comfy_seed_variation.py",
        "tests/image_backends/test_comfy_sdxl_variation_seed.py",
        "tests/pipeline/test_asked_equals_sent.py",
        "tests/system/test_managed_comfy_runtime.py",
        "tests/tools/test_cont5_identity.py",
        "tests/video/test_attention_guidance_node.py",
        "tests/video/test_comfy_request_guard.py",
        "tests/video/test_face_detail.py",
        "tests/video/test_owned_comfy_nodes.py",
        "tests/video/test_video_05a_svi_pro.py",
        "tests/video/test_video_06a_long_clip_versions.py",
        "tests/video/test_video_10a_time_to_move.py",
    ),
    "tools/matrix/spec/": ("tests/tools/matrix/",),
    ".claude/hooks/": (
        "tests/tools/test_claude_orchestrator_state.py",
        "tests/tools/test_claude_project_setup.py",
        "tests/tools/test_claude_push_guard.py",
    ),
    "src/image_backends/limit_records.json": LIMIT_RECORD_TESTS,
    "src/video/limit_records.json": LIMIT_RECORD_TESTS,
    # A tool test that compiles a job through the tool it tests (the marked ones are found by ``nightly_policy``).
    "src/pipeline/njr_compiler": ("tests/tools/test_img_forge_100_prompt_intent.py",),
}
#: A source-wide test recorded at more than this many hosted seconds is named in a warning instead of run.
SLOW_SCAN_SECONDS = 10

#: Package sessions share the PC with GPU work: never more processes than this.
MAX_WORKERS = 2
#: Recorded hosted seconds of free files below which a second process is not worth its start.
SPLIT_SECONDS = 30
NO_TESTS_COLLECTED = 5
#: A file name shorter than this (``main.py``) says too little to count as a test naming that file.
MIN_MENTION_LENGTH = 8


def _git(root: Path, *args: str) -> list[str]:
    result = subprocess.run(["git", *args, "-z"], cwd=root, capture_output=True, check=True).stdout
    return [os.fsdecode(item) for item in result.split(b"\0") if item]


def covering_tests(path: str, tests: Iterable[str], *, strict: bool = False) -> set[str]:
    """The ``tests`` that ``COVERED_BY`` names for ``path``. ``strict``: ``ValueError`` when a named one is not there."""

    found: set[str] = set()
    for prefix, named in COVERED_BY.items():
        if not path.startswith(prefix):
            continue
        for entry in named:
            matches = {t for t in tests if t == entry or (entry[-1] == "/" and t.startswith(entry))}
            if strict and not matches:
                raise ValueError(f"COVERED_BY names {entry}, which is no active test")
            found |= matches
    return found


def is_covered(path: str) -> bool:
    return path.startswith(tuple(COVERED_BY))


def changed_files(base: str, *, root: Path = ROOT) -> list[str]:
    """Everything that differs from the merge base with ``base``, the uncommitted and untracked work included."""

    merge_base = subprocess.run(
        ["git", "merge-base", base, "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()
    tracked = _git(root, "diff", "--name-only", "--no-renames", merge_base)
    untracked = _git(root, "ls-files", "--others", "--exclude-standard")
    return sorted(set(tracked) | set(untracked))


def module_names(relative: str) -> list[str]:
    """The names a file can be imported by (a ``services/<x>/`` package is on ``sys.path`` without that prefix)."""

    parts = list(Path(relative).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    names = [".".join(parts)]
    if len(parts) > 2 and parts[0] == "services":
        names.append(".".join(parts[2:]))
    return names


def imported_names(path: Path, module: str, *, strict: bool = False) -> set[str]:
    """Absolute dotted names a module imports, ``from x import y`` giving both ``x`` and ``x.y``."""

    try:
        stat = path.stat()
        return set(_imports_of(path, module, stat.st_mtime_ns, stat.st_size))
    except (OSError, SyntaxError, UnicodeDecodeError):
        if strict:
            raise
        return set()  # the collection gate reports a file that does not parse


@functools.cache
def _imports_of(path: Path, module: str, modified: int, size: int) -> frozenset[str]:
    """Each version of a file is parsed once a process: every selection reads all the tests again."""

    return frozenset(names_in(ast.parse(path.read_text(encoding="utf-8-sig")), module))


def names_in(tree: ast.Module, module: str) -> set[str]:
    """``imported_names`` for an already parsed module."""

    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                package = module.split(".")[: -node.level]
                base = ".".join([*package, base] if base else package)
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def dynamic_names(path: Path, *, strict: bool = False) -> set[str]:
    """Modules a file reaches through a string, not an import: a ``patch`` target or an ``import_module`` name."""

    try:
        stat = path.stat()
        return set(_dynamic_of(path, stat.st_mtime_ns, stat.st_size))
    except (OSError, SyntaxError, UnicodeDecodeError):
        if strict:
            raise
        return set()


@functools.cache
def _dynamic_of(path: Path, modified: int, size: int) -> frozenset[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if DOTTED_SOURCE.fullmatch(node.value):
                # ``module`` or ``module.attribute``.
                found.update((node.value, node.value.rpartition(".")[0]))
    return frozenset(found)


def facades(changed: str, *, root: Path = ROOT, strict: bool = False) -> set[str]:
    """Sibling modules that import ``changed`` and whose name it extends: the split-out module's public face."""

    path = root / changed
    names: set[str] = set()
    for sibling in path.parent.glob("*.py"):
        if sibling == path or not path.stem.startswith(sibling.stem):
            continue
        relative = sibling.relative_to(root).as_posix()
        module = module_names(relative)[0]
        if module_names(changed)[0] in imported_names(sibling, module, strict=strict):
            names.update(module_names(relative))
    return names


def package_exports(changed: str, *, root: Path = ROOT, strict: bool = False) -> set[str]:
    """The names the packages above ``changed`` re-export from it: ``src.video.Backend`` for ``src/video/backend.py``.

    Exact names, not the package: ``from src.video import Other`` is no reason to run a test.
    """

    known = set(module_names(changed))
    found: set[str] = set()
    for folder in (root / changed).parents:
        if folder == root:
            break
        init = folder / "__init__.py"
        relative = init.relative_to(root).as_posix()
        if relative == changed or not init.is_file():
            continue
        try:
            tree = ast.parse(init.read_text(encoding="utf-8-sig"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            if strict:
                raise
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            # ``x.__init__`` so that a relative import counts from the package itself.
            package = module_names(relative)[0]
            single = ast.Module(body=[node], type_ignores=[])
            source = min(names_in(single, f"{package}.__init__"), key=len)
            for alias in node.names:
                if source in known or f"{source}.{alias.name}" in known:
                    found.update(
                        f"{p}.{alias.asname or alias.name}" for p in module_names(relative)
                    )
        known |= found
    return found


def select(
    changed: Iterable[str],
    *,
    root: Path = ROOT,
    active: Iterable[str] | None = None,
    strict: bool = False,
) -> list[str]:
    """The active census files to run for ``changed`` (repo-relative POSIX paths)."""

    changed = sorted(changed)
    tests = set(census_shards.active_test_files(root) if active is None else active)
    selected = {path for path in changed if path in tests}

    for path in changed:
        folder, _, name = path.rpartition("/")
        if name == "conftest.py" and folder.startswith("tests/"):
            selected.update(test for test in tests if test.startswith(folder + "/"))

    targets: set[str] = set()
    for path in changed:
        # A deleted module counts too: a test that still imports it breaks.
        if path.endswith(".py") and path.split("/")[0] in SOURCE_TREES:
            if not path.endswith("conftest.py"):
                targets.update(module_names(path))
                targets.update(facades(path, root=root, strict=strict))
                targets.update(package_exports(path, root=root, strict=strict))

    helpers = [p.relative_to(root).as_posix() for p in (root / "tests").rglob("*.py")]
    imports = {
        relative: imported_names(root / relative, module_names(relative)[0], strict=strict)
        | dynamic_names(root / relative, strict=strict)
        for relative in helpers
        if not relative.endswith("conftest.py")
    }
    frontier = set(targets)
    seen = set(targets)
    while frontier:
        reached: set[str] = set()
        for relative, names in imports.items():
            if not names & frontier:
                continue
            if relative in tests:
                selected.add(relative)
            # Follow whoever imports it: a helper, or a test file that lends its fakes to another one (#1309).
            reached.update(set(module_names(relative)) - seen)
        seen |= reached
        frontier = reached

    selected.update(_naming(changed, tests, root=root))
    selected.update(split_by_cost(source_wide_triggers(changed, tests), root=root)[0])
    return sorted(selected - set(HOSTED_RUNNER_SKIPS))


def shadow_selection(
    changed: Iterable[str],
    *,
    event: str,
    root: Path = ROOT,
    active: Iterable[str] | None = None,
) -> dict[str, object]:
    """Measure the local selector without controlling CI execution. Counts are test *files*, not nodes.

    Unknown edges conservatively select the full census. Strict parsing keeps broken test/helper/facade
    imports from silently disappearing, while the local early-warning command retains its existing behaviour.
    """

    import harness_policy

    files = sorted({path.replace("\\", "/").removeprefix("./") for path in changed})
    tests = sorted(set(census_shards.active_test_files(root) if active is None else active))
    reason = f"{event}: not a pull request" if event != "pull_request" else ""
    if not reason:
        reason = harness_policy.run_all_reason(files)
    if not reason:
        for path in files:
            name = Path(path).name
            if path.startswith("tools/ci/") or name.startswith("requirements"):
                reason = f"{path} can affect the full census"
                break
    selected = tests
    if not reason:
        try:
            for path in files:
                if path.endswith(".py") and (root / path).exists():  # a deleted file has no imports
                    imported_names(root / path, module_names(path)[0], strict=True)
            selected = select(files, root=root, active=tests, strict=True)
        except (
            OSError,
            SyntaxError,
            UnicodeDecodeError,
            ValueError,
            subprocess.CalledProcessError,
        ) as exc:
            reason = f"selector could not read or parse its inputs: {exc}"
        if not reason and not selected:
            reason = "empty selection"
    if reason:
        selected = tests
    return {
        "selected_files": selected,
        "selected_count": len(selected),
        "full_count": len(tests),
        "fallback_reason": reason,
    }


def _naming(changed: Sequence[str], tests: set[str], *, root: Path) -> set[str]:
    """Test files that mention the (unique, specific) file name of a changed non-test, non-document file."""

    counts: dict[str, int] = {}
    for tracked in _git(root, "ls-files", "--cached", "--others", "--exclude-standard"):
        counts[Path(tracked).name] = counts.get(Path(tracked).name, 0) + 1
    names = {
        Path(path).name
        for path in changed
        if not path.startswith("tests/")
        and not path.endswith(".md")
        and len(Path(path).name) >= MIN_MENTION_LENGTH
        and (
            counts.get(Path(path).name) == 1
            or (path.endswith(".py") and Path(path).name not in counts)  # deleted
        )
    }
    if not names:
        return set()
    found = set()
    for test in tests:
        text = (root / test).read_text(encoding="utf-8-sig", errors="replace")
        if any(name in text for name in names):
            found.add(test)
    return found


def source_wide_triggers(
    changed: Iterable[str], tests: Iterable[str]
) -> dict[str, tuple[str, ...]]:
    """The active source-wide tests a change reaches, each with the folders it reads (``SOURCE_WIDE`` and
    ``harness_policy.SOURCE_SCANS``)."""

    import harness_policy  # imports this module, so it cannot be imported at the top

    table = {
        **SOURCE_WIDE,
        **GIT_PATH_SCANS,
        **{t: tuple(f"{top}/" for top in tops) for t, tops in harness_policy.SOURCE_SCANS.items()},
    }
    active = set(tests)
    paths = list(changed)
    return {
        test: prefixes
        for test, prefixes in sorted(table.items())
        if test in active and any(path.startswith(prefixes) for path in paths)
    }


def split_by_cost(
    triggered: Iterable[str], *, root: Path = ROOT, limit: float = SLOW_SCAN_SECONDS
) -> tuple[list[str], list[str]]:
    """(run, warn): source-wide tests recorded under ``limit`` hosted seconds (an unrecorded one counts as cheap) run;
    the others are only named."""

    timings = census_weights.load_timings(census_shards.timings_path(root))
    recorded = timings.files if timings else {}
    ordered = sorted(triggered)
    slow = [t for t in ordered if recorded.get(t, 0) / 1000 > limit]
    return [t for t in ordered if t not in slow], slow


def skipped_source_wide(changed: Iterable[str], *, root: Path = ROOT) -> list[str]:
    """The source-wide tests this change reaches that ``select`` leaves out as slow (named in the warning)."""

    tests = census_shards.active_test_files(root)
    return split_by_cost(source_wide_triggers(changed, tests), root=root)[1]


def estimated_seconds(selected: Sequence[str], *, root: Path = ROOT) -> float:
    """Recorded hosted test time of the selection (an unrecorded file counts as the median one)."""

    timings = census_weights.load_timings(census_shards.timings_path(root))
    return sum(census_weights.weigh(selected, timings).weights.values()) / 1000 if selected else 0.0


def worker_groups(
    selected: Sequence[str], workers: int, *, root: Path = ROOT
) -> tuple[list[list[str]], list[str]]:
    """(groups that run at the same time, the files that run alone after them); together exactly ``selected``.

    Only what ``parallel_files`` calls free (CI's list) runs side by side, and only when it is worth two starts.
    """

    free, alone = parallel_files.split(selected, root) if workers > 1 else ([], {})
    if not free or estimated_seconds(free, root=root) < SPLIT_SECONDS:
        return [], list(selected)
    timings = census_weights.load_timings(census_shards.timings_path(root))
    groups = census_weights.weighted_partition(free, min(workers, MAX_WORKERS), timings)
    return [group for group in groups if group], [test for test in selected if test in alone]


def run(selected: Sequence[str], *, root: Path = ROOT, workers: int = MAX_WORKERS) -> int:
    """Ordinary pytest on the selection with the census flags and the hosted runner's missing tools hidden.

    Each group of ``worker_groups`` is a pytest process of its own (no pytest-xdist needed); the output of the ones
    that ran at the same time is printed one after the other.
    """

    side, alone = worker_groups(selected, workers, root=root)
    with tempfile.TemporaryDirectory(
        prefix="stablenew-parity-", ignore_cleanup_errors=True
    ) as temp:
        environment = {
            **census_shards.pytest_environment(root),
            CI_PARITY_ENV: "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

        def command(name: str, files: Sequence[str]) -> list[str]:
            argsfile = Path(temp) / f"{name}.args"
            argsfile.write_text("\n".join(files) + "\n", encoding="utf-8")
            return [
                sys.executable,
                "-m",
                "pytest",
                *census_shards.pytest_args(),
                "-p",
                "no:cacheprovider",
                f"--basetemp={Path(temp) / f'{name}-temp'}",
                f"@{argsfile}",
            ]

        codes: list[int] = []
        if side:
            print(
                f"{sum(map(len, side))} files run in {len(side)} processes at once, then {len(alone)} alone.",
                flush=True,
            )
            logs = [Path(temp) / f"side-{index}.log" for index in range(len(side))]
            started: list[subprocess.Popen[bytes]] = []
            try:
                for index, (files, log) in enumerate(zip(side, logs, strict=True)):
                    with log.open("wb") as output:
                        started.append(
                            subprocess.Popen(
                                command(f"side-{index}", files),
                                cwd=root,
                                env=environment,
                                stdout=output,
                                stderr=subprocess.STDOUT,
                            )
                        )
                for process, log in zip(started, logs, strict=True):
                    codes.append(process.wait())
                    print(log.read_bytes().decode("utf-8", errors="replace"), flush=True)
            finally:
                for process in started:
                    if process.poll() is None:  # interrupted: leave no test process behind
                        process.kill()
        if alone:
            result = subprocess.run(
                command("affected", alone), cwd=root, env=environment, check=False
            )
            codes.append(result.returncode)
    failed = [code for code in codes if code not in (0, NO_TESTS_COLLECTED)]
    if failed:
        return failed[0]
    return 0 if 0 in codes else NO_TESTS_COLLECTED


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--base", default=DEFAULT_BASE, help=f"compare with (default {DEFAULT_BASE})"
    )
    parser.add_argument("--list", action="store_true", help="print the selection and run nothing")
    parser.add_argument(
        "--workers",
        type=int,
        choices=range(1, MAX_WORKERS + 1),
        default=MAX_WORKERS,
        help=f"processes for the files that may run beside others (default {MAX_WORKERS})",
    )
    args = parser.parse_args(argv)

    try:
        changed = changed_files(args.base)
    except subprocess.CalledProcessError as exc:
        print(
            f"cannot compare with {args.base!r}: {exc.stderr or exc}. Fetch it or pass --base.",
            file=sys.stderr,
        )
        return 2
    selected = select(changed)
    print(
        f"{len(changed)} changed files select {len(selected)} test files, about "
        f"{estimated_seconds(selected):.0f} s of hosted test time.",
        flush=True,
    )
    broad = sorted(set(changed) & set(WHOLE_SUITE_FILES))
    if broad:
        print(
            f"NOTE: {', '.join(broad)} can affect any test; run `python tools/ci/run_pr_gate.py --full --parity`.",
            flush=True,
        )
    slow = skipped_source_wide(changed)
    if slow:
        print(
            "WARNING: source-wide tests a change under their folders can break were NOT run (each takes over "
            f"{SLOW_SCAN_SECONDS} s on the hosted runner); run them before pushing:\n"
            f"  python -m pytest {' '.join(slow)}",
            flush=True,
        )
    if args.list:
        print("\n".join(selected))
        return 0
    return run(selected, workers=args.workers) if selected else 0


if __name__ == "__main__":
    raise SystemExit(main())
