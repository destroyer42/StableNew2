import gc
import importlib.util
import os
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path

import pytest

from src.utils.log_paths import TEST_LOG_DIR_ENV
from src.utils.settings_storage import resolve_settings_dir
from tests.helpers import checkout_write_guard, hidden_test_windows, host_isolation
from tests.helpers.descriptor_hygiene import (
    pytest_warning_recorded,  # noqa: F401 - pytest finds the hook here
    too_many_descriptors,
)
from tests.helpers.job_database_hygiene import (
    close_shared_job_databases,  # noqa: F401 - autouse fixture
)


# --- Quiet local runs (PR-DEVEX-QUIET-LOCAL-TESTS) ----------------------------------------
# A command-line pytest session on a local Windows machine re-runs itself through
# ``tools/ci/quiet_run.py``: a private desktop, a below-normal-priority job and, on a hybrid
# CPU, the efficiency cores, so test windows never reach the operator's screen or focus.
# It happens in ``pytest_configure`` (pytest's capture has restored the real standard
# streams there) and before collection or any Tk interpreter exists. Skipped in hosted CI,
# off Windows, inside a quiet run, with ``STABLENEW_TESTS_VISIBLE=1`` and for the physical
# desktop lane; in-process ``pytest.main()`` calls are never relaunched. Loaded by path so
# the worktree's copy is used whatever ``sys.path`` holds.
def _load_quiet_run():
    path = Path(__file__).resolve().parents[1] / "tools" / "ci" / "quiet_run.py"
    spec = importlib.util.spec_from_file_location("_stablenew_quiet_run", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(module)
    return module


_QUIET_RUN = _load_quiet_run()

# --- Test windows never show on screen (PR-TEST-HIDDEN-WINDOWS) ------------------------------------
# Every tk.Tk/tk.Toplevel a test creates is fully transparent on Windows: still mapped for
# visibility assertions, never visible or flickering, even outside the private desktop above.
# Installed at import so module-level and app-built windows are covered too. See the helper's
# docstring for the opt-outs (STABLENEW_TESTS_VISIBLE=1, the physical desktop lane).
hidden_test_windows.install()

# --- A run's verdict does not depend on this machine's runtimes (CI-LEAN) -------------------------------------------
# A live Forge/ComfyUI/Ollama is refused like an absent one. ``STABLENEW_TESTS_CI_PARITY=1`` (the PR gate's
# ``--parity``) also hides FFmpeg, RIFE and ``nvidia-smi``, which the hosted runner does not have.
host_isolation.install_network_guard()

# --- Tests never write the operator's per-user app settings ----------------------------------------------------------
# Set at import so module- and session-scoped fixtures are covered too; each test then gets its own directory below.
# The operator's directory is remembered first: ``host_isolation`` reads the configured runtime ports from it, also in
# a relaunched quiet-run child that inherits the override.
os.environ.setdefault(host_isolation.OPERATOR_SETTINGS_DIR_ENV, str(resolve_settings_dir()))
os.environ["STABLENEW_SETTINGS_DIR"] = str(
    Path(tempfile.gettempdir()) / f"stablenew-test-settings-{os.getpid()}"
)


# --- Test runs never log into a live log folder ---------------------------------------------------------------------
# Every log writer asks ``src.utils.log_paths.resolve_log_path``; with this set, a checkout's ``logs`` and the per-user
# StableNew folder are replaced by this temporary one. Set at import; child processes and the quiet-run child inherit it.
os.environ.setdefault(
    TEST_LOG_DIR_ENV, str(Path(tempfile.gettempdir()) / f"stablenew-test-logs-{os.getpid()}")
)

# Hidden for the whole session, before collection: module-level ``skipif`` checks must see what the runner would see.
_HIDDEN_TOOLS = pytest.MonkeyPatch()


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if _QUIET_RUN is not None:
        _QUIET_RUN.relaunch_pytest_session()
    checkout_write_guard.install(Path(__file__).resolve().parents[1])
    if host_isolation.ci_parity():
        host_isolation.hide_host_tools(_HIDDEN_TOOLS.setattr, _HIDDEN_TOOLS.delenv)


# --- Tests never write into the checkout's runtime folders ----------------------------------------
def _refused_checkout_writes() -> str:
    guard = checkout_write_guard.session_guard()
    writes = guard.take() if guard is not None else []
    if not writes:
        return ""
    return (
        "tests wrote into or deleted from the checkout (use tmp_path or the isolated_cwd fixture):\n  "
        + "\n  ".join(sorted(set(writes)))
    )


def pytest_sessionfinish(session, exitstatus):
    """Writes made after the last test's teardown, or during collection only."""

    message = _refused_checkout_writes()
    if message:
        print(f"\n{message}", file=sys.stderr)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture
def isolated_cwd(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch):
    """For tests whose subject resolves a relative path (``output/...``) against the working directory."""

    from src.services import persistence_worker

    cwd = tmp_path_factory.mktemp("cwd")
    monkeypatch.chdir(cwd)
    yield cwd
    # ``run_metadata.json`` is written by a background thread: finish it while the relative path still points here.
    worker = persistence_worker._global_worker
    if worker is not None and worker.active_thread() is not None:
        worker._queue.join()


# --- Garbage collection only on the main thread ---------------------------------------
# GUI tests leave Tk interpreters/variables behind. If the cyclic collector (automatic,
# or an explicit ``gc.collect()`` such as ``SDWebUIClient.free_vram``) finalizes one on a
# worker thread, Tcl aborts the whole process ("Tcl_AsyncDelete: async handler deleted by
# the wrong thread" -> ``Fatal Python error: Aborted``, seen in the CI full-suite job on
# both Python versions). Disable automatic collection for the test session, make
# ``gc.collect`` a no-op off the main thread, and collect on the main thread whenever the
# test module changes so garbage is still reclaimed.
_REAL_GC_COLLECT = gc.collect


def _main_thread_only_collect(*args, **kwargs):
    if threading.current_thread() is not threading.main_thread():
        return 0
    return _REAL_GC_COLLECT(*args, **kwargs)


_GC_WAS_ENABLED = gc.isenabled()
gc.disable()
gc.collect = _main_thread_only_collect


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):
    yield  # every fixture finalizer runs here, so writes made during teardown are counted too
    crowded = ""
    if nextitem is None or nextitem.path != item.path:
        _REAL_GC_COLLECT()
        crowded = too_many_descriptors()
    message = "\n".join(filter(None, (_refused_checkout_writes(), crowded)))
    if message:
        pytest.fail(message, pytrace=False)


def pytest_unconfigure(config):
    _HIDDEN_TOOLS.undo()
    gc.collect = _REAL_GC_COLLECT
    if _GC_WAS_ENABLED:
        gc.enable()


@pytest.fixture
def tk_root():
    """Fixture to provide a Tk root window for GUI tests, skips if Tk is not available or no display."""
    try:
        root = tk.Tk()
        root.withdraw()
        yield root
        try:
            root.update_idletasks()
            root.update()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
    except tk.TclError:
        pytest.skip("No display available for Tkinter tests")


@pytest.fixture
def tk_pump(tk_root):
    """Pump Tk events without blocking the main thread."""

    def pump(duration=0.2, step=0.01):
        end = time.monotonic() + duration
        while time.monotonic() < end:
            try:
                tk_root.update()
            except Exception:
                break
            time.sleep(step)

    return pump


"""Global test configuration and monkeypatches"""


@pytest.fixture(autouse=True)
def _no_video_hold_recheck_outlives_its_test():
    """A held video backend schedules re-checks on a timer; left running, it calls ``ensure_running`` on whatever
    ComfyUI manager a later, unrelated test has registered. Close the coordinator that placed the hold.

    Autouse, so it is torn down after the test's own fixtures have closed what they opened.
    """
    yield
    from src.controller.video_backend_hold import RECHECK_THREAD_NAME

    leaked = [
        thread
        for thread in threading.enumerate()
        if thread.name == RECHECK_THREAD_NAME and not thread.finished.is_set()
    ]
    for timer in leaked:
        timer.cancel()
    assert not leaked, "this test left a video-backend hold re-check running; close its coordinator"


@pytest.fixture(autouse=True)
def _no_lora_folder_of_this_machine(monkeypatch):
    """Whether a LoRA's file is on the PC must not depend on the machine: a test that asks gives its own folders."""

    from src.pipeline import lora_presence

    monkeypatch.setattr(lora_presence, "lora_folders", lambda: ())


@pytest.fixture(autouse=True)
def _isolate_process_global_runtime_state():
    """Give each test a clean process-global thread registry and watchdog slot.

    ``ThreadRegistry`` and ``SystemWatchdogV2`` keep process-wide state. A test that
    builds an ``AppController`` without shutting it down leaves a registered thread
    or a live single-flight watchdog, which then makes unrelated lifecycle tests
    (shutdown counts, watchdog start/stall) fail only in a whole-suite run. This
    forgets bookkeeping for threads leaked by earlier tests; it does not stop them.

    ``AppController`` also chains ``sys.excepthook``/``threading.excepthook`` at
    construction. Controllers that are never shut down stack those hooks, and a later
    thread exception then recurses through every leaked controller (each building a
    diagnostics bundle) until the interpreter overflows its stack. Restore both hooks
    after every test.
    """

    import sys
    import threading

    original_sys_hook = sys.excepthook
    original_thread_hook = threading.excepthook
    try:
        from tests.helpers.process_state import reset_process_global_runtime_state

        reset_process_global_runtime_state()
    except Exception:  # pragma: no cover - isolation must never break collection
        pass
    try:
        yield
    finally:
        sys.excepthook = original_sys_hook
        threading.excepthook = original_thread_hook


@pytest.fixture(autouse=True)
def _retire_the_shared_persistence_worker():
    """The persistence worker is one per process and remembers every failed write.

    Left in place, one test's fake data makes a later application shutdown report "not drained" and leave the job
    repository open. Drain and drop it while this test's temporary directory still exists.
    """

    yield
    module = sys.modules.get("src.services.persistence_worker")
    if module is not None and module._global_worker is not None:
        module.shutdown_persistence_worker(timeout=5.0)
        module._global_worker = None  # also when it did not stop in time


@pytest.fixture(autouse=True)
def _pin_host_runtime_autostart_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deterministic pytest never launches, adopts, or probes the owner's A1111/Comfy.

    The app settings and WebUI detection carry machine-local values
    (install paths, ``comfy_autostart_enabled``), and ``get_webui_autostart_enabled``
    defaults to *enabled* whenever an install is detected and caches the answer
    process-wide. A test that builds the real application would then try to start the
    host's WebUI/Comfy. Pin both off through the same environment switches production
    honors, and reset the cached WebUI answer. Tests that exercise autostart or
    process-manager behavior override this with their own ``monkeypatch.setenv`` /
    ``set_webui_autostart_enabled`` or injected fakes (they run after this fixture).
    """

    monkeypatch.setenv("STABLENEW_WEBUI_AUTOSTART", "0")
    monkeypatch.setenv("STABLENEW_COMFY_AUTOSTART", "0")
    # PR-QUEUE-GPU-180: the queue's GPU device-loss assessment never runs the host's ``nvidia-smi`` under pytest.
    monkeypatch.setenv("STABLENEW_GPU_HOST_PROBE", "0")
    # AUDIT-14: a shutdown that overruns here would end the whole test run. The hard-exit tests opt back in.
    monkeypatch.setenv("STABLENEW_HARD_EXIT_ON_SHUTDOWN_HANG", "0")
    # The app-session GPU recorder (a sampling thread that runs the host's ``nvidia-smi``) is off under pytest.
    monkeypatch.setenv("STABLENEW_GPU_SESSION_TELEMETRY", "0")
    try:
        import src.config.app_config as app_config

        monkeypatch.setattr(app_config, "_webui_autostart_enabled", None)
    except Exception:  # pragma: no cover - isolation must never break collection
        pass


@pytest.fixture(autouse=True)
def _configure_job_watchdog_explicitly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ordinary tests disable job resource monitoring via its production config seam.

    Enforcement tests supply enabled WatchdogConfig instances and safe process/clock
    providers. No implicit pytest shortcut exists in the production run loop.
    Restore the cached config through monkeypatch, rather than leaking it to later tests.
    """
    from src.config import app_config

    monkeypatch.setenv("STABLENEW_WATCHDOG_ENABLED", "0")
    monkeypatch.setattr(app_config, "_watchdog_config", None)


@pytest.fixture
def forbid_host_runtime_access(monkeypatch: pytest.MonkeyPatch):
    """Opt-in tripwire for fake-client tests; owned HTTP-server tests do not use it.

    Record even swallowed failures, so a background dependency cannot silently
    escape to the host and then turn the refusal into an apparently valid result.
    Workers must be quiescent before fixture teardown.
    """
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append((args, kwargs))
        pytest.fail("fake-client test reached an ambient runtime dependency")

    for target in (
        "requests.sessions.Session.request",
        "src.api.healthcheck.probe_webui_endpoint",
        "src.api.webui_runtime_identity.probe_endpoint_runtime_identity",
        "src.video.comfy_healthcheck.probe_comfy_endpoint",
        "src.api.webui_process_manager.get_global_webui_process_manager",
        "src.video.comfy_process_manager.get_global_comfy_process_manager",
    ):
        monkeypatch.setattr(target, forbidden)
    yield
    assert attempts == [], "fake-client test attempted ambient runtime access"


@pytest.fixture
def healthy_runtime_admission(monkeypatch: pytest.MonkeyPatch):
    """Opt-in: the executor's runtime admission reports healthy, for fake WebUI clients with no connection probe.

    Admission itself is covered by ``tests/pipeline/test_stage_admission_control_v2.py`` and the per-stage tests.
    """
    from src.pipeline.executor import Pipeline

    monkeypatch.setattr(
        Pipeline,
        "_ensure_runtime_admissible",
        lambda *_args, **_kwargs: {
            "schema": "stablenew.runtime-admission.v1",
            "status": "healthy",
            "reasons": [],
        },
    )


@pytest.fixture(autouse=True)
def _never_create_real_process_containers_for_webui_managers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A test-built ``WebUIProcessManager`` must never own a real OS job object / cgroup.

    ``stop_webui()`` terminates every process in its container. Tests that mark a fake process as owned and stop
    the manager therefore exercise a real ``TerminateJobObject``/cgroup kill unless the container is a double.
    The double is an explicit *successful* container (the OS accepts the pid and the resume, and nothing is touched):
    a managed WebUI launch is fail-closed on Windows, so a no-op ``NullProcessContainer`` would make every test launch
    fail, and production checks are never weakened to suit tests. Container behavior itself is covered by
    ``tests/utils/test_job_object_isolation.py``, ``tests/utils/test_process_container_v2.py`` and
    ``tests/api/test_webui_containment_failsafe.py``. Tests that need a specific container (refusing, raising, real)
    still replace this with their own ``monkeypatch.setattr`` (they run after this fixture).
    """

    try:
        import src.api.webui_process_manager as webui_process_manager
        from tests.helpers.webui_mocks import RecordingContainer

        monkeypatch.setattr(
            webui_process_manager,
            "build_process_container",
            lambda job_id, config: RecordingContainer(job_id, config),
        )
    except Exception:  # pragma: no cover - isolation must never break collection
        pass


@pytest.fixture(autouse=True)
def _managed_runtime_logs_never_touch_the_operators_log_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Managed-runtime output logs (and their retention pruning) go to a per-test directory under pytest.

    ``WebUIProcessManager`` prunes old per-launch logs and ``build_default_comfy_process_config`` points at a rotating
    Comfy log; both live under the repository's ``logs/`` in production. A test must never rotate or delete the
    operator's real logs.
    """

    try:
        import src.api.webui_process_manager as webui_process_manager
        import src.video.comfy_process_manager as comfy_process_manager

        monkeypatch.setattr(webui_process_manager, "_WEBUI_LOG_DIR", tmp_path / "webui_logs")
        monkeypatch.setattr(
            comfy_process_manager, "_MANAGED_COMFY_LOG_PATH", tmp_path / "comfy_logs" / "comfy.log"
        )
        # The readiness probes report the registered launcher's command as active; one test's launcher is not another's.
        monkeypatch.setattr(comfy_process_manager, "_LAST_LAUNCH_CONFIG", None)
        monkeypatch.setattr(comfy_process_manager, "_GLOBAL_COMFY_PROCESS_MANAGER", None)
        monkeypatch.setattr(comfy_process_manager, "_LAST_COMFY_PROCESS_MANAGER", None)
        # A constructed WebUI manager registers itself; the executor asks it which launch profiles exist.
        monkeypatch.setattr(webui_process_manager, "_GLOBAL_WEBUI_PROCESS_MANAGER", None)
    except Exception:  # pragma: no cover - isolation must never break collection
        pass


@pytest.fixture(autouse=True)
def _isolate_site_library_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    cache = tmp_path.with_name(tmp_path.name + "-SiteLibraryCache")
    monkeypatch.setenv("STABLENEW_SITE_LIBRARY_CACHE_DIR", str(cache))
    yield
    # Test fixtures can let a grant go out of scope without running app shutdown.
    module = sys.modules.get("src.app.site_library_index")
    if module is not None:
        with module._SHARED_LOCK:
            stores = [store for store in module._SHARED.values() if store.cache_dir == cache]
        for store in stores:
            with store.worker_lock:
                if store.cancel:
                    store.cancel.set()
                    store.wake.set()
                thread = store.thread
            if thread is not None:
                # It stops between two clips, and one clip can take more than 4 s on a loaded CI runner.
                thread.join(30)
                assert not thread.is_alive()


@pytest.fixture(autouse=True)
def _jsonl_log_never_touches_the_operators_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """``AppController`` attaches the JSONL handler on ``logs/stablenew.log.jsonl``, relative to the working directory.

    In the owner's checkout that is the live log (N11). Each test gets its own file in a sibling of ``tmp_path`` (not
    created here), the environment carries it to any child process, and a handler a test leaves on the root logger is
    closed so it cannot hold the file open for the next test.
    """

    import logging

    try:
        from src.config import app_config
        from src.utils.logger import JsonlFileHandler
    except Exception:  # pragma: no cover - isolation must never break collection
        yield
        return
    log_path = tmp_path.with_name(tmp_path.name + "-logs") / "stablenew.log.jsonl"
    monkeypatch.setenv("STABLENEW_JSONL_LOG_PATH", str(log_path))
    monkeypatch.setattr(
        app_config, "_jsonl_log_config", app_config.JsonlFileLogConfig(enabled=True, path=log_path)
    )
    root = logging.getLogger()
    before = set(root.handlers)
    yield
    for handler in [
        h for h in root.handlers if isinstance(h, JsonlFileHandler) and h not in before
    ]:
        root.removeHandler(handler)
        handler.close()


@pytest.fixture(autouse=True)
def _isolate_photo_optimize_workspace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Building the app opens the Photo Optimize workspace, by default under the checkout's ``output/``.

    An injected ``PHOTO_OPTIMIZE_ROOT`` is what ``get_photo_optimize_store`` honours without migrating operator data.
    The directory is a sibling of ``tmp_path`` and is not created here.
    """

    try:
        from src.photo_optimize import store
    except Exception:  # pragma: no cover - isolation must never break collection
        return
    monkeypatch.setattr(
        store, "PHOTO_OPTIMIZE_ROOT", tmp_path.with_name(tmp_path.name + "-PhotoOptimize")
    )
    monkeypatch.setattr(store, "_global_store", None)


@pytest.fixture(autouse=True)
def _isolate_global_prompt_user_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Pytest never reads or writes the operator's per-user Global Prompt store.

    Many production call sites build a default ``ConfigManager()`` (``SidebarPanelV2``, the executor's legacy
    fallback), which would resolve to ``%LOCALAPPDATA%\\StableNew\\GlobalPrompts`` and lazily create its files.
    Redirect it through the production-supported override to a per-test directory (not created here). A test that
    sets ``STABLENEW_GLOBAL_PROMPT_DIR`` itself, or injects ``global_prompt_dir``, still wins.
    """

    monkeypatch.setenv("STABLENEW_GLOBAL_PROMPT_DIR", str(tmp_path / "GlobalPrompts"))


@pytest.fixture(autouse=True)
def _isolate_remake_pairs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Pytest never reads or writes the desktop's saved remake pairs under the checkout's ``state/``."""

    from src.state import remake_pairs

    monkeypatch.setattr(
        remake_pairs, "DEFAULT_PATH", tmp_path.with_name(tmp_path.name + "-RemakePairs") / "p.json"
    )


@pytest.fixture(autouse=True)
def _isolate_app_settings_user_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Pytest never reads or writes the operator's per-user ``settings.json`` (or its two companion files).

    A default ``ConfigManager()`` would resolve to ``%LOCALAPPDATA%\\StableNew\\Settings``, and saving or migrating there
    would change the operator's application. Redirect it through the production override to a per-test directory (not
    created here). A test that sets ``STABLENEW_SETTINGS_DIR`` itself, or injects ``settings_dir``, still wins.
    """

    monkeypatch.setenv("STABLENEW_SETTINGS_DIR", str(tmp_path / "AppSettings"))


# QUEUE-CONTROL-OWN-FILE: set at import, so that collection, session fixtures and child processes are covered too.
os.environ["STABLENEW_QUEUE_CONTROL_DIR"] = str(
    Path(tempfile.gettempdir()) / f"stablenew-pytest-queue-control-{os.getpid()}"
)


@pytest.fixture(autouse=True)
def _isolate_queue_control_user_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Pytest never writes or removes the running app's queue-control endpoint file (in ``%LOCALAPPDATA%``)."""

    monkeypatch.setenv("STABLENEW_QUEUE_CONTROL_DIR", str(tmp_path / "QueueControl"))


@pytest.fixture(autouse=True)
def _isolate_review_lane_index(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Pytest never writes the operator's review lane index (the sync ledger in ``%LOCALAPPDATA%``).

    LANES-E: every Review decision through ``save_disposition`` brings the index up to the evidence, at
    ``review_lanes.default_index_path()``. Redirect it to a per-test file beside ``tmp_path`` (not created here).
    """

    try:
        from src.review import review_lanes
    except Exception:  # pragma: no cover - isolation must never break collection
        return
    index = tmp_path.with_name(tmp_path.name + "-lanes") / "ledger.sqlite3"
    monkeypatch.setattr(review_lanes, "default_index_path", lambda: index)


@pytest.fixture(autouse=True)
def _isolate_generation_profile_user_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Pytest never reads or writes the operator's per-user generation-profile store or startup defaults (PR-IMG-PROFILE-630)."""

    monkeypatch.setenv("STABLENEW_GENERATION_PROFILE_DIR", str(tmp_path / "GenerationProfiles"))


@pytest.fixture(autouse=True)
def _isolate_managed_ai_user_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Default app composition must not inherit real Ollama approvals or start a host health monitor."""

    monkeypatch.setenv("STABLENEW_AI_DIR", str(tmp_path / "ManagedAi"))


@pytest.fixture(autouse=True)
def _hermetic_video_preflight_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Video Workflow tab probes runtime readiness on a worker (PR-VID-UX-311).

    Without this, any test that builds the tab or the controller would read the host's RAM, run ``nvidia-smi`` and
    poll 127.0.0.1 from a worker thread. Substitute probes that find a ready, idle machine; a test about the probes
    passes its own ``preflight_probes`` and is unaffected.
    """

    try:
        import src.controller.video_preflight_controller as controller_module
        from src.video.workflow_preflight import PreflightProbes
    except Exception:  # pragma: no cover - isolation must never break collection
        return

    def _ready_probes(**_settings: object) -> PreflightProbes:  # accepts the app's config_manager
        return PreflightProbes(
            command=("comfy-test-command",),
            base_url="http://127.0.0.1:1",
            autostart=True,
            endpoint_state=lambda _url: "free",
            fetch_object_info=lambda _url: None,
            fetch_system_stats=lambda _url: None,
            ram_probe=lambda: 64.0,
            gpu_probe=lambda _index: (12282.0, 12000.0),
        )

    monkeypatch.setattr(controller_module, "default_preflight_probes", _ready_probes)


@pytest.fixture(autouse=True)
def _hermetic_auto_fit_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    """VUX-10: no test runs the host's DWPose models or writes keypoints into the operator's Motion Library.

    The Video Workflow controller's detector then behaves as on a machine without DWPose and without a library
    folder.  A test about detection builds its own ``AutoFitDetector`` with stubbed seams.
    """

    try:
        import src.controller.video_motion_alignment_controller as alignment_controller
        from src.conditioning.reference_map.contracts import ProviderUnavailable
        from src.video.auto_fit_detection import AutoFitDetector
    except Exception:  # pragma: no cover - isolation must never break collection
        return

    def _no_dwpose(*_args: object) -> list:
        raise ProviderUnavailable("DWPose is off under pytest.", reasons=("pytest",))

    monkeypatch.setattr(
        alignment_controller,
        "AutoFitDetector",
        lambda: AutoFitDetector(keypoints=_no_dwpose, library_root=lambda: ""),
    )


@pytest.fixture(autouse=True)
def _hermetic_memory_first_aid(monkeypatch: pytest.MonkeyPatch) -> None:
    """OOM-FIRST-AID: no test unloads or restarts this PC's engines, or reads its processes for a leftover one.

    The first aid then behaves as for an engine StableNew does not own. Its own tests pass a fake ``care``.
    """

    try:
        import src.controller.memory_first_aid as first_aid_module
    except Exception:  # pragma: no cover - isolation must never break collection
        return

    class _NothingOwned:
        def __init__(self, *_args: object) -> None: ...

        def unload(self, _engine: str) -> bool:
            return False

        restart = unload

        def free_mib(self) -> None:
            return None

    monkeypatch.setattr(first_aid_module, "EngineCare", _NothingOwned)
    monkeypatch.setattr(first_aid_module, "find_stray_engine", lambda: None)


@pytest.fixture(autouse=True)
def _hermetic_forge_host_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exact Forge profiles (Klein, Z-Image, FLUX.1) warn below a 32-GB-class host, at Queue and at dispatch.

    Without this, what such a job records would depend on the RAM of the machine running the tests (a 16 GB CI runner
    warns). Substitute a qualified host; a test about the host class patches its own reading and wins.
    """

    try:
        import src.image_backends.forge_webui_backend as forge_module
        from src.image_backends.forge_klein_readiness import HostMemorySnapshot
    except Exception:  # pragma: no cover - isolation must never break collection
        return
    monkeypatch.setattr(
        forge_module,
        "read_host_memory",
        lambda: HostMemorySnapshot(total_bytes=34_359_738_368, available_bytes=17_179_869_184),
    )


@pytest.fixture(autouse=True)
def _mock_webui_discovery(monkeypatch, tmp_path: Path):
    """Prevent tests from launching or probing real WebUI services.

    This avoids background threads calling Tkinter/after() which crash on Windows CI.
    """
    monkeypatch.setenv("STABLENEW_NO_WEBUI", "1")
    monkeypatch.setenv("STABLENEW_TEST_MODE", "1")

    try:
        import src.api.webui_process_manager as webui_process_manager  # type: ignore

        monkeypatch.setattr(
            webui_process_manager,
            "_WEBUI_CACHE_FILE",
            tmp_path / "webui_cache.json",
        )
    except Exception:
        pass

    try:
        import src.api.client as api_client  # type: ignore

        current_test = os.environ.get("PYTEST_CURRENT_TEST", "")
        if (
            "tests/test_api.py" not in current_test
            and "tests/test_api_client.py" not in current_test
        ):
            monkeypatch.setattr(
                api_client.SDWebUIClient,
                "check_api_ready",
                lambda self, *args, **kwargs: False,
                raising=False,
            )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# PR-0114C-Ty: DI fixtures for JobService/Runner/History
# ---------------------------------------------------------------------------


@pytest.fixture
def stubbed_job_service():
    """Create a JobService with StubRunner and NullHistoryService.

    PR-0114C-Ty: Use this fixture in tests that should not execute real
    pipelines or hit SD/WebUI resources.
    """
    from tests.helpers.job_service_di_test_helpers import make_stubbed_job_service

    return make_stubbed_job_service()


@pytest.fixture
def stubbed_job_service_with_queue():
    """Create a JobService with stubs and return all components.

    PR-0114C-Ty: Returns (service, queue, history) for tests that need
    to inspect queue or history state.
    """
    from tests.helpers.job_service_di_test_helpers import make_stubbed_job_service_with_queue

    return make_stubbed_job_service_with_queue()


@pytest.fixture
def build_v2_app_with_stubs(stubbed_job_service):
    """Factory fixture to build V2 app with stubbed JobService.

    PR-0114C-Ty: Use this in GUI tests to avoid real pipeline execution.

    Usage:
        def test_something(build_v2_app_with_stubs):
            root, app_state, controller, window = build_v2_app_with_stubs()
            # Test GUI behavior without real execution
    """
    from src.app_factory import build_v2_app

    created_roots = []

    def _factory(**kwargs):
        # Default to stubbed job_service unless explicitly overridden
        if "job_service" not in kwargs:
            kwargs["job_service"] = stubbed_job_service
        result = build_v2_app(**kwargs)
        created_roots.append(result[0])  # Track root for cleanup
        return result

    yield _factory

    # Cleanup all created roots
    for root in created_roots:
        try:
            root.destroy()
        except Exception:
            pass
