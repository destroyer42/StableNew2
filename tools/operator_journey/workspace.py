"""Disposable, test-owned StableNew workspace for one operator journey.

Every mutable authority the journey can reach (SQLite repository, Learning
records/experiments, UI state, presets, app settings, PromptPacks, outputs, logs) is
redirected to a per-run directory through the existing path seams.  A guard
snapshots the user's real data and the tracked Git tree before the run and fails
the journey if either changes.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from src.utils.settings_storage import resolve_settings_dir

REPO_ROOT = Path(__file__).resolve().parents[2]
# Directories whose contents belong to the operator, never to a journey.
_PROTECTED_DIRS = ("state", "data", "presets", "config", "packs")
# Immutable, checked-in manifests that production code reads from the repository during a journey (exact repo-relative
# paths, read-only): the two Offline AI Assist manifests that report its installation status, the Forge runtime manifest
# the Forge image backend reads when the isolated workspace selects the Forge identity, and the managed ComfyUI runtime
# manifest that video launch-flag preflight and ``ComfyWorkflowBackend`` read through ``workflow_launch_requirements``
# whenever a Comfy launch command is configured.  Each holds installation identity and launch policy only, never operator
# data.  Nothing else under a protected directory is exempt, and a write to any of them is still a violation.
_COMMITTED_READ_ONLY = frozenset(
    {
        "config/managed_ai_runtime.json",
        "config/ai_model_registry.json",
        "config/managed_forge_runtime.json",
        "config/managed_comfy_runtime.json",
        # NAME-INFO's checked-in stage and model display names (src/pipeline/output_naming.py). The owner's untracked
        # config/output_model_names.local.json override is operator data and stays protected.
        "config/output_model_names.json",
        # The checked-in host declaration: its RAM class sets the Pose cache default (pose_cache_default.py).
        "config/declared_host.json",
    }
)
# Optional owner overrides that production code looks for by opening them (exact repo-relative paths). Looking for one that
# does not exist reads no operator data; one that exists is operator data, and reading it is a violation. Every other absent
# protected file still counts: the attempt itself shows that a path was not redirected.
_OPTIONAL_OVERRIDES = frozenset({"config/output_model_names.local.json"})
_ENV_KEYS = (
    "STABLENEW_AI_DIR",
    "STABLENEW_WEBUI_ROOT",
    "STABLENEW_OUTPUT_DIR",
    "STABLENEW_WEBUI_BASE_URL",
    "STABLENEW_PROMPTPACK_DIR",
    "STABLENEW_GLOBAL_PROMPT_DIR",
    "STABLENEW_GENERATION_PROFILE_DIR",
    "STABLENEW_SETTINGS_DIR",
    "STABLENEW_INITIAL_RESOURCE_GRACE_SEC",
    "PYTEST_CURRENT_TEST",
    "STABLENEW_TEST_MODE",
    "STABLENEW_NO_WEBUI",
)
# Test-mode switches change production behavior (in-memory queue, no WebUI); a
# journey exercises the real product configuration even when a test launched it.
_TEST_MODE_ENV = ("PYTEST_CURRENT_TEST", "STABLENEW_TEST_MODE", "STABLENEW_NO_WEBUI")


def repo_sha(repo_root: Path = REPO_ROOT) -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=repo_root, text=True, timeout=15
        ).strip()
    except Exception:
        return "unknown"


def _git_status(repo_root: Path) -> str:
    try:
        return subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=repo_root, text=True, timeout=30
        )
    except Exception as exc:  # pragma: no cover - environment specific
        return f"git-status-unavailable: {exc}"


def _tree_signature(root: Path) -> dict[str, list[int]]:
    signature: dict[str, list[int]] = {}
    if not root.exists():
        return signature
    for path in sorted(root.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        # SQLite files change whenever the operator's own StableNew has the database
        # open; the AccessSpy (which records every sqlite3.connect this process makes)
        # is the authority for whether a journey touched them.
        if path.name.endswith((".sqlite3", ".sqlite3-wal", ".sqlite3-shm")):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        signature[path.relative_to(root).as_posix()] = [stat.st_size, stat.st_mtime_ns]
    return signature


@dataclass
class UserDataGuard:
    """Detect mutation of the operator's real data or tracked repository files."""

    repo_root: Path = REPO_ROOT
    _before: dict[str, Any] = field(default_factory=dict)

    def _snapshot(self) -> dict[str, Any]:
        snapshot: dict[str, Any] = {"git_status": _git_status(self.repo_root)}
        for name in _PROTECTED_DIRS:
            snapshot[name] = _tree_signature(self.repo_root / name)
        output = self.repo_root / "output"
        snapshot["output_top_level"] = (
            sorted(entry.name for entry in output.iterdir()) if output.exists() else []
        )
        # The operator's real generation-profile store: resolved outside any activated workspace on both sides.
        from src.generation_profiles.store import resolve_generation_profile_dir

        snapshot["generation_profiles"] = _tree_signature(resolve_generation_profile_dir())
        # The operator's per-user app settings, outside the checkout.
        snapshot["app_settings"] = _tree_signature(resolve_settings_dir())
        snapshot["user_data_stores"] = _user_store_signature()
        return snapshot

    def capture(self) -> None:
        self._before = self._snapshot()

    def violations(self) -> list[str]:
        after = self._snapshot()
        problems: list[str] = []
        if after["git_status"] != self._before.get("git_status"):
            problems.append("git status changed during the journey")
        for key in (
            *_PROTECTED_DIRS,
            "output_top_level",
            "generation_profiles",
            "app_settings",
            "user_data_stores",
        ):
            if after[key] != self._before.get(key):
                changed = _diff_keys(self._before.get(key), after[key])
                problems.append(f"protected data changed in {key}/: {changed}")
        return problems


def _user_store_signature() -> dict[str, list[int]]:
    """The operator's real Storyboard store, Motion Library settings and Blender setting (resolved unredirected)."""

    from src.video.motion_library.config import config_path
    from src.video.storyboard_store import default_root

    signature = _tree_signature(default_root())
    signature = {f"storyboards/{key}": value for key, value in signature.items()}
    for path in (config_path(), config_path().with_name("motion_conversion.json")):
        try:
            stat = path.stat()
        except OSError:
            continue
        signature[path.name] = [stat.st_size, stat.st_mtime_ns]
    return signature


def _diff_keys(before: Any, after: Any) -> list[str]:
    if isinstance(before, dict) and isinstance(after, dict):
        keys = set(before) | set(after)
        return sorted(k for k in keys if before.get(k) != after.get(k))[:10]
    return sorted(set(before or []) ^ set(after or []))[:10]


@dataclass
class OperatorWorkspace:
    """Paths and patches for one isolated journey; use via ``activate()``."""

    root: Path
    webui_base_url: str
    repo_root: Path = REPO_ROOT
    # None keeps StableNew's production startup probe grace (the ~15-30 s it takes
    # to connect to WebUI); a number overrides it through the existing env seam.
    startup_grace_sec: float | None = None
    # Extra engine settings for this disposable workspace only (golden-path physical runs copy the operator's engine
    # settings here read-only; they never flow back to the operator's real presets).
    settings_extra: dict[str, Any] = field(default_factory=dict)

    @property
    def presets_dir(self) -> Path:
        return self.root / "presets"

    @property
    def packs_dir(self) -> Path:
        return self.root / "packs"

    @property
    def settings_dir(self) -> Path:
        """Disposable stand-in for the per-user settings directory."""

        return self.root / "settings"

    @property
    def global_prompts_dir(self) -> Path:
        return self.root / "global-prompts"

    @property
    def output_dir(self) -> Path:
        return self.root / "output"

    @property
    def ai_assist_dir(self) -> Path:
        """Disposable stand-in for the per-user Offline AI Assist directory (runtimes, models, records)."""

        return self.root / "ai-assist"

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def records_path(self) -> Path:
        return self.root / "data" / "learning" / "learning_records.jsonl"

    def prepare(self) -> None:
        for directory in (
            self.presets_dir,
            self.settings_dir,
            self.packs_dir,
            self.global_prompts_dir,
            self.ai_assist_dir,
            self.output_dir,
            self.state_dir,
            self.records_path.parent,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        settings = {
            "webui_base_url": self.webui_base_url,
            # The journey's fake backend emulates A1111; managed Forge is the product default, so the compatibility
            # runtime is selected explicitly in this isolated workspace (never in the operator's real settings).
            "webui_runtime_identity": "a1111_webui",
            "webui_autostart_enabled": False,
            "comfy_autostart_enabled": False,
            "output_dir": str(self.output_dir),
        }
        settings.update(self.settings_extra)
        (self.settings_dir / "settings.json").write_text(json.dumps(settings, indent=2), "utf-8")

    def config_manager(self) -> Any:
        from src.utils.config import ConfigManager

        return ConfigManager(
            presets_dir=self.presets_dir,
            packs_dir=self.packs_dir,
            global_prompt_dir=self.global_prompts_dir,
            settings_dir=self.settings_dir,
        )

    @contextmanager
    def activate(self) -> Iterator[OperatorWorkspace]:
        """Redirect the process-wide path authorities to this workspace."""

        from src.state.workspace_paths import workspace_paths
        from src.utils.config import ConfigManager

        self.prepare()
        saved_root = workspace_paths._root
        saved_defaults = ConfigManager.__init__.__defaults__
        saved_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        saved_cwd = os.getcwd()
        import src.pipeline.output_naming as output_naming
        import src.video.motion_library.config as motion_config
        import src.video.storyboard_store as storyboard_store

        saved_user_stores = (storyboard_store.default_root, motion_config._user_data_dir)
        # The operator's untracked display-name override sits in the checkout's config directory; the journey looks
        # for its own (absent) copy in the workspace instead.
        saved_local_names = output_naming.LOCAL_NAMES_FILE
        output_naming.LOCAL_NAMES_FILE = str(self.root / output_naming.LOCAL_NAMES_FILE)
        output_naming.model_names.cache_clear()
        # Storyboards, the Motion Library setting and the Blender setting live under the operator's
        # %LOCALAPPDATA%\StableNew with no override; redirect their resolvers (LOCALAPPDATA itself stays: FFmpeg
        # discovery reads it).
        storyboard_store.default_root = lambda: self.root / "storyboards"
        motion_config._user_data_dir = lambda *_args, **_kwargs: self.root / "user-data"
        workspace_paths._root = self.root.resolve()
        # Learning/queue jobs default their output to the cwd-relative "output"
        # directory, so the journey also runs from inside its workspace.
        os.chdir(self.root)
        # Many call sites build ``ConfigManager()``; redirect its defaults so
        # none of them can read or write the operator's real presets/packs.
        ConfigManager.__init__.__defaults__ = (str(self.presets_dir), str(self.packs_dir))
        os.environ.update(
            {
                "STABLENEW_OUTPUT_DIR": str(self.output_dir),
                "STABLENEW_WEBUI_BASE_URL": self.webui_base_url,
                "STABLENEW_PROMPTPACK_DIR": str(self.packs_dir),
                "STABLENEW_SETTINGS_DIR": str(self.settings_dir),
                "STABLENEW_GLOBAL_PROMPT_DIR": str(self.global_prompts_dir),
                "STABLENEW_AI_DIR": str(self.ai_assist_dir),
                # The per-user generation-profile store (Learning publication writes here) must never be the operator's.
                "STABLENEW_GENERATION_PROFILE_DIR": str(self.root / "generation-profiles"),
            }
        )
        if self.startup_grace_sec is not None:
            os.environ["STABLENEW_INITIAL_RESOURCE_GRACE_SEC"] = str(self.startup_grace_sec)
        else:
            os.environ.pop("STABLENEW_INITIAL_RESOURCE_GRACE_SEC", None)
        for key in _TEST_MODE_ENV:
            os.environ.pop(key, None)
        try:
            yield self
        finally:
            os.chdir(saved_cwd)
            output_naming.LOCAL_NAMES_FILE = saved_local_names
            output_naming.model_names.cache_clear()
            storyboard_store.default_root, motion_config._user_data_dir = saved_user_stores
            workspace_paths._root = saved_root
            ConfigManager.__init__.__defaults__ = saved_defaults
            for key, value in saved_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def _snapshot_repository(source: Path, target: Path) -> None:
    """Retain committed SQLite state in a standalone file safe to inspect after sealing."""

    deadline = time.monotonic() + 5

    def check_progress(status: int, _remaining: int, _total: int) -> None:
        if status != sqlite3.SQLITE_DONE and time.monotonic() >= deadline:
            raise TimeoutError("timed out retaining the journey's SQLite repository")

    # Stage next to the target so a failed backup leaves no partial database in the evidence.
    with TemporaryDirectory(prefix=".sqlite-snapshot-", dir=target.parent) as scratch:
        snapshot = Path(scratch) / target.name
        source_uri = f"{source.absolute().as_uri()}?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True)) as reader:
            with closing(sqlite3.connect(snapshot)) as writer:
                reader.backup(writer, pages=256, progress=check_progress, sleep=0.05)
                # SQLite readers can create WAL/SHM sidecars even when opened with mode=ro.
                if writer.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                    raise sqlite3.OperationalError(
                        "could not make the retained repository standalone"
                    )
        snapshot.replace(target)


def archive_workspace(
    workspace: OperatorWorkspace, evidence: Any, run_dir: Path, *, discard: bool
) -> None:
    """Copy the durable proof (short names) into the evidence dir, then optionally drop the workspace."""

    import shutil

    target = run_dir / "artifacts"
    target.mkdir(parents=True, exist_ok=True)
    for index, variant in enumerate(evidence.variants):
        for key, suffix in (("artifact", ".png"), ("manifest", ".json")):
            source = Path(str(variant.get(key) or ""))
            if source.is_file():
                shutil.copy2(
                    source,
                    target / f"v{index}_{'image' if key == 'artifact' else 'manifest'}{suffix}",
                )
    if workspace.records_path.is_file():
        shutil.copy2(workspace.records_path, target / "learning_records.jsonl")
    repository = workspace.state_dir / "jobs.sqlite3"
    if repository.is_file():
        _snapshot_repository(repository, target / repository.name)
    if discard:
        shutil.rmtree(workspace.root, ignore_errors=True)


_WRITE_MODE_CHARS = set("wax+")


class AccessSpy:
    """Record SQLite connections and file opens that touch the operator's real data.

    Installed while the app is constructed and driven, so it proves isolation was
    in place before production code could open a mutable workspace path.  It only
    observes: every call is passed through unchanged.
    """

    def __init__(self, repo_root: Path = REPO_ROOT, allowed: tuple[Path, ...] = ()) -> None:
        self.repo_root = repo_root.resolve()
        self.allowed = tuple(p.resolve() for p in allowed)
        self.sqlite_opened: list[str] = []
        self.written: list[str] = []
        self.read_protected: list[str] = []
        self.read_outputs: list[str] = []  # reads of the operator's real output tree
        self.enumerated: list[str] = []  # directory listings under protected dirs
        self._saved: dict[str, Any] = {}

    def _inside(self, path: Path, root: Path) -> bool:
        try:
            path.resolve().relative_to(root)
            return True
        except (ValueError, OSError):
            return False

    def _is_committed_read_only(self, path: Path) -> bool:
        """Exactly one of the checked-in AI manifests, addressed from this spy's repository root."""

        try:
            relative = path.resolve().relative_to(self.repo_root)
        except (ValueError, OSError):
            return False
        return relative.as_posix() in _COMMITTED_READ_ONLY

    def _is_absent_override(self, path: Path) -> bool:
        """An optional owner override that is not there: only its absence was seen."""

        if os.path.lexists(path):
            return False
        try:
            relative = path.resolve().relative_to(self.repo_root)
        except (ValueError, OSError):
            return False
        return relative.as_posix() in _OPTIONAL_OVERRIDES

    def _is_output(self, path: Path) -> bool:
        return path.resolve().relative_to(self.repo_root).parts[0] == "output"

    def _real_data(self, raw: Any) -> Path | None:
        try:
            path = Path(str(raw))
            if not path.is_absolute():
                path = Path.cwd() / path
        except (TypeError, ValueError, OSError):
            return None
        if not self._inside(path, self.repo_root) or any(
            self._inside(path, a) for a in self.allowed
        ):
            return None
        relative = path.resolve().relative_to(self.repo_root)
        return (
            path if relative.parts and relative.parts[0] in _PROTECTED_DIRS + ("output",) else None
        )

    def __enter__(self) -> AccessSpy:
        import builtins
        import io
        import sqlite3

        spy = self
        real_connect, real_open, real_io_open = sqlite3.connect, builtins.open, io.open
        self._saved = {"connect": real_connect, "open": real_open, "io_open": real_io_open}

        def connect(database: Any, *args: Any, **kwargs: Any) -> Any:
            text = str(database)
            if text != ":memory:" and not text.startswith("file::memory:"):
                target = text[len("file:") :].split("?")[0] if text.startswith("file:") else text
                if spy._real_data(target) is not None:
                    spy.sqlite_opened.append(target)
            return real_connect(database, *args, **kwargs)

        def traced(real: Any) -> Any:
            def wrapper(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
                if isinstance(file, (str, bytes, os.PathLike)):
                    target = spy._real_data(os.fsdecode(file))
                    if target is not None:
                        writing = bool(_WRITE_MODE_CHARS & set(str(mode)))
                        if writing:
                            spy.written.append(str(target))
                        elif spy._is_committed_read_only(target):
                            pass  # an immutable, checked-in manifest opened for reading
                        elif spy._is_absent_override(target):
                            pass  # looked for, not there: no operator data was read
                        elif spy._is_output(target):
                            spy.read_outputs.append(str(target))
                        else:
                            spy.read_protected.append(str(target))
                return real(file, mode, *args, **kwargs)

            return wrapper

        real_scandir, real_listdir = os.scandir, os.listdir
        self._saved.update({"scandir": real_scandir, "listdir": real_listdir})

        def listing(real: Any) -> Any:
            def wrapper(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
                if isinstance(path, (str, bytes, os.PathLike)):
                    target = spy._real_data(os.fsdecode(path))
                    if target is not None:
                        spy.enumerated.append(str(target))
                return real(path, *args, **kwargs)

            return wrapper

        os.scandir = listing(real_scandir)  # type: ignore[assignment]
        os.listdir = listing(real_listdir)  # type: ignore[assignment]
        sqlite3.connect = connect  # type: ignore[assignment]
        builtins.open = traced(real_open)  # type: ignore[assignment]
        io.open = traced(real_io_open)  # type: ignore[assignment]
        return self

    def __exit__(self, *_: object) -> None:
        import builtins
        import io
        import sqlite3

        sqlite3.connect = self._saved["connect"]  # type: ignore[assignment]
        builtins.open = self._saved["open"]  # type: ignore[assignment]
        io.open = self._saved["io_open"]  # type: ignore[assignment]
        os.scandir = self._saved["scandir"]  # type: ignore[assignment]
        os.listdir = self._saved["listdir"]  # type: ignore[assignment]

    def violations(self) -> list[str]:
        problems = [
            f"opened production SQLite database {p}" for p in sorted(set(self.sqlite_opened))
        ]
        problems += [f"wrote production file {p}" for p in sorted(set(self.written))]
        problems += [f"read operator-owned file {p}" for p in sorted(set(self.read_protected))]
        problems += [f"read production output file {p}" for p in sorted(set(self.read_outputs))]
        problems += [f"listed production directory {p}" for p in sorted(set(self.enumerated))]
        return problems
