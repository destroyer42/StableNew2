"""Thread and layering rules as ratchets (audit P1-5b): existing violations may shrink, never grow."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import run_architecture_ratchets as arch  # noqa: E402

pytestmark = pytest.mark.tool_nightly


@pytest.fixture(scope="module")
def each_file_scanned_once() -> Iterator[None]:
    """``collect`` parses all of ``src``. A file's counts depend only on its name and text, so the collects here
    share them; a probe file a test adds is new text and is scanned."""

    scan = arch.scan_source
    seen: dict[tuple[str, str], dict[str, int]] = {}

    def remembered(relative: str, source: str) -> dict[str, int]:
        if (relative, source) not in seen:
            seen[relative, source] = scan(relative, source)
        return dict(seen[relative, source])

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(arch, "scan_source", remembered)
        yield


def test_a_daemon_thread_is_counted_whether_it_is_a_raw_thread_or_a_registry_spawn() -> None:
    source = (
        "import threading\n"
        "from src.utils.thread_registry import get_thread_registry\n"
        "t = threading.Thread(target=f, daemon=True)\n"
        "get_thread_registry().spawn(target=f, name='x', daemon=True)\n"
        "ok = threading.Thread(target=f)\n"
    )
    counts = arch.scan_source("src/services/x.py", source)
    assert counts == {"daemon_threads": 2, "raw_threads": 2}


def test_the_thread_registry_itself_may_create_threads() -> None:
    assert (
        arch.scan_source(
            arch.THREAD_REGISTRY_FILE, "import threading\nthreading.Thread(target=f)\n"
        )
        == {}
    )


def test_a_bare_thread_name_imported_from_threading_is_also_a_raw_thread() -> None:
    assert arch.scan_source(
        "src/services/x.py", "from threading import Thread\nThread(target=f)\n"
    ) == {"raw_threads": 1}


def test_utils_importing_a_higher_layer_is_counted_in_every_import_form() -> None:
    source = (
        "from src.controller.job_service import JobService\n"
        "import src.pipeline.executor\n"
        "from src import queue\n"
        "from src.utils.logger import get_logger\n"  # same layer: fine
        "def late():\n"
        "    from src.api.client import SDWebUIClient\n"  # a function-level import is still a dependency
    )
    assert arch.scan_source("src/utils/x.py", source) == {"utils_upward_imports": 4}


def test_other_packages_are_not_subject_to_the_utils_rule() -> None:
    assert (
        arch.scan_source("src/pipeline/x.py", "from src.controller.job_service import JobService\n")
        == {}
    )


def test_a_controller_importing_the_gui_package_is_counted() -> None:
    source = "from src.gui.klein_lora_selection_dialog import open_dialog\nfrom src import gui\nfrom src.pipeline import x\n"
    assert arch.scan_source("src/controller/x.py", source) == {"controller_gui_imports": 2}


def test_an_unparseable_file_is_skipped_not_fatal() -> None:
    assert arch.scan_source("src/x.py", "def (:\n") == {}


def test_more_than_the_baseline_is_a_regression_and_an_improvement_must_be_locked_in() -> None:
    problems = arch.compare(
        {"src/a.py": {"daemon_threads": 2}, "src/b.py": {"raw_threads": 1}},
        {"src/a.py": {"daemon_threads": 1}, "src/b.py": {"raw_threads": 3}},
    )
    assert any(p.startswith("daemon_threads REGRESSION: src/a.py") for p in problems)
    assert any(p.startswith("raw_threads IMPROVED: src/b.py") and "--update" in p for p in problems)


def test_a_new_violation_in_a_clean_file_is_a_regression() -> None:
    assert arch.compare({"src/new.py": {"controller_gui_imports": 1}}, {})[0].startswith(
        "controller_gui_imports REGRESSION"
    )


@pytest.mark.usefixtures("each_file_scanned_once")
def test_the_checked_in_baseline_is_current_well_formed_and_refers_to_real_files() -> None:
    baseline = arch.load_baseline()
    assert baseline and all((ROOT / path).is_file() for path in baseline)
    assert all(n > 0 for per in baseline.values() for n in per.values())
    assert arch.compare(arch.collect(), baseline) == []  # the repository satisfies its own ratchet


@pytest.mark.usefixtures("each_file_scanned_once")
def test_end_to_end_a_new_daemon_thread_in_a_clean_module_fails_the_real_check() -> None:
    probe = ROOT / "src" / "_p1_5b_probe_thread.py"
    probe.write_text(
        "import threading\nthreading.Thread(target=print, daemon=True).start()\n", encoding="utf-8"
    )
    try:
        problems = arch.compare(arch.collect(), arch.load_baseline())
        joined = "\n".join(problems)
        assert "daemon_threads REGRESSION: src/_p1_5b_probe_thread.py" in joined
        assert "raw_threads REGRESSION: src/_p1_5b_probe_thread.py" in joined
    finally:
        probe.unlink()


def test_the_ratchet_is_wired_into_the_local_gate_and_the_required_ci_job() -> None:
    assert "run_architecture_ratchets.py" in (ROOT / "tools" / "ci" / "run_pr_gate.py").read_text(
        encoding="utf-8"
    )
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    required = workflow[workflow.index("  required:") : workflow.index("  full-suite-shard:")]
    assert (
        "python tools/ci/run_architecture_ratchets.py" in required
        and "cheap_path != 'true'" in required
    )


def test_the_broken_precommit_scripts_and_the_second_formatter_are_gone() -> None:
    config = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert "check_daemon_threads" not in config and "check_thread_registry_usage" not in config
    assert "psf/black" not in config  # ruff-format is the one formatter
    assert not (ROOT / "scripts" / "check_daemon_threads.py").exists()
    assert not (ROOT / "scripts" / "check_thread_registry_usage.py").exists()


def test_ai_assist_may_import_only_itself_utils_and_prompting() -> None:
    allowed = "from src.utils.atomic_io import atomic_write_json\nfrom src.prompting.prompt_compatibility import X\nfrom src.ai_assist.contracts import Y\n"
    assert arch.scan_source("src/ai_assist/x.py", allowed) == {}
    for forbidden in (
        "from src.queue.job_queue import JobQueue\n",
        "from src.controller.job_service import JobService\n",
        "import src.pipeline.pipeline_runner\n",
        "from src.pipeline.njr_core_v26 import NormalizedJobRecord\n",
        "from src.gui.main_window_v2 import MainWindow\n",
        "from src.image_backends.model_policy import ModelPolicy\n",
        "from src import queue\n",
    ):
        assert arch.scan_source("src/ai_assist/x.py", forbidden) == {
            "ai_assist_forbidden_imports": 1
        }, forbidden


def test_ai_assist_relative_imports_that_leave_the_package_are_counted() -> None:
    assert arch.scan_source("src/ai_assist/x.py", "from . import contracts\n") == {}
    assert arch.scan_source("src/ai_assist/x.py", "from ..queue import job_queue\n") == {
        "ai_assist_forbidden_imports": 1
    }


@pytest.mark.usefixtures("each_file_scanned_once")
def test_the_ai_assist_rule_applies_only_to_ai_assist_and_the_package_is_clean() -> None:
    assert arch.scan_source("src/services/x.py", "from src.queue.job_queue import JobQueue\n") == {}
    assert not [
        path
        for path, per in arch.collect().items()
        if path.startswith("src/ai_assist/") and "ai_assist_forbidden_imports" in per
    ]
    assert "ai_assist_forbidden_imports" in arch.RULES


def test_a_truncating_text_write_is_counted_in_every_form() -> None:
    source = (
        "import json\n"
        "from pathlib import Path\n"
        "def f(path, data):\n"
        "    with open(path, 'w', encoding='utf-8') as fh:\n"
        "        json.dump(data, fh)\n"
        "    with path.open('w') as fh:\n"
        "        fh.write('x')\n"
        "    with open(path, mode='w') as fh:\n"
        "        fh.write('x')\n"
        "    Path(path).write_text('x')\n"
    )
    assert arch.scan_source("src/services/x.py", source) == {"non_atomic_writes": 5}


def test_reads_appends_binary_payloads_and_exclusive_creates_are_not_counted() -> None:
    source = (
        "def f(path, info, bundle):\n"
        "    open(path)\n"
        "    open(path, 'r')\n"
        "    open(path, 'a')\n"
        "    open(path, 'wb')\n"
        "    path.open('wb')\n"
        "    path.open('x')\n"
        "    bundle.open(info)\n"
        "    path.read_text()\n"
        "    json.dumps({})\n"
    )
    assert arch.scan_source("src/services/x.py", source) == {}


def test_atomic_io_and_the_allowlist_are_exempt_and_every_allowlist_entry_has_a_reason() -> None:
    source = "def f(p):\n    p.write_text('x')\n"
    assert arch.scan_source(arch.ATOMIC_IO_FILE, source) == {}
    assert arch.NON_ATOMIC_WRITE_ALLOWLIST
    for path, reason in arch.NON_ATOMIC_WRITE_ALLOWLIST.items():
        assert (ROOT / path).is_file(), f"allowlisted file is gone: {path}"
        assert reason.strip()
        assert arch.scan_source(path, source) == {}


@pytest.mark.usefixtures("each_file_scanned_once")
def test_end_to_end_a_new_non_atomic_write_in_a_clean_module_fails_the_real_check() -> None:
    probe = ROOT / "src" / "_store_atomic_913_probe.py"
    probe.write_text(
        "import json\n"
        "def save(path, data):\n"
        "    with open(path, 'w', encoding='utf-8') as handle:\n"
        "        json.dump(data, handle)\n",
        encoding="utf-8",
    )
    try:
        problems = arch.compare(arch.collect(), arch.load_baseline())
        assert any(
            p.startswith("non_atomic_writes REGRESSION: src/_store_atomic_913_probe.py: 2 ")
            for p in problems
        ), problems
    finally:
        probe.unlink()


def test_the_converted_stores_no_longer_contain_a_truncating_write() -> None:
    converted = (
        "src/utils/config.py",
        "src/pipeline/last_run_store_v2_5.py",
        "src/pipeline/executor.py",
        "src/gui/prompt_pack_list_manager.py",
        "src/video/svd_registry.py",
        "src/video/comfy_workflow_backend.py",
        "src/api/webui_process_manager.py",
        "src/utils/image_metadata.py",
    )
    baseline = arch.load_baseline()
    for path in converted:
        assert "non_atomic_writes" not in baseline.get(path, {}), path


@pytest.mark.parametrize(
    "clause",
    [
        "except:",
        "except Exception:",
        "except Exception as exc:  # noqa: BLE001",
        "except (ValueError, Exception):",
        "except builtins.Exception:",
    ],
)
def test_a_broad_handler_is_counted_from_the_syntax_tree(clause: str) -> None:
    source = f"try:\n    f()\n{clause}\n    raise\n"
    assert arch.scan_source("src/services/x.py", source) == {"broad_excepts": 1}


def test_named_handlers_are_not_broad() -> None:
    source = (
        "try:\n    f()\nexcept ValueError:\n    pass\nexcept (OSError, mod.Exception):\n    pass\n"
        "except BaseException:\n    raise\n"
    )
    assert arch.scan_source("src/services/x.py", source) == {}


def test_broad_handlers_are_ratcheted_in_both_directions() -> None:
    problems = arch.compare(
        {"src/a.py": {"broad_excepts": 2}}, {"src/a.py": {"broad_excepts": 1}}
    ) + arch.compare({"src/a.py": {"broad_excepts": 1}}, {"src/a.py": {"broad_excepts": 2}})
    assert problems[0].startswith("broad_excepts REGRESSION: src/a.py")
    assert "catch a named exception" in problems[0]
    assert problems[1].startswith("broad_excepts IMPROVED: src/a.py") and "--update" in problems[1]


@pytest.mark.usefixtures("each_file_scanned_once")
def test_end_to_end_a_new_broad_handler_in_a_clean_module_fails_the_real_check() -> None:
    probe = ROOT / "src" / "_audit_03_probe_except.py"
    probe.write_text(
        "try:\n    print()\nexcept Exception:  # noqa: BLE001\n    raise\n", encoding="utf-8"
    )
    try:
        problems = arch.compare(arch.collect(), arch.load_baseline())
        assert len(problems) == 1
        assert problems[0].startswith("broad_excepts REGRESSION: src/_audit_03_probe_except.py: 1 ")
    finally:
        probe.unlink()
