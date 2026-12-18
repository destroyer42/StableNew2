"""LAUNCH-UPDATE-CLI: update the live checkout from a terminal while StableNew is closed.

``python -m src.app.live_update_cli update`` (run with the checkout's ``.venv`` Python) does what the Update button does,
minus the parts that need a running app:

1. Refuses while a StableNew holds the single-instance lock (``app_running``): the button is the way then.
2. Runs the same :func:`live_update.preflight` and writes the same ``intent.json`` through
   :class:`LiveUpdateService`, so the updater's ``update_id`` handshake is the one the app uses.
3. Starts the unchanged ``update_and_restart.ps1`` detached, with this process as ``-OldPid``, and exits. The updater
   waits for this process to end, fast-forwards, starts the app and waits for the app's ``started.json`` (written by the
   app itself on start, from the intent). No marker within the updater's deadline means the same local rollback as for
   the button. The updater script is not changed, so the button and phone paths behave exactly as before.

``status`` prints the pending intent, the updater's result or the last receipt; the app collects the result on its next
start, as after a button update. ``update`` leaves the queue alone: the app is closed, so there is no job to drain.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from src.app import live_update as lu
from src.app.live_update_service import LiveUpdateService

APP_RUNNING = "app_running"
EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_USAGE = 64


class _NoQueue:
    """The app is closed: nothing runs, so holding and releasing the queue are no-ops."""

    def hold_dispatch_for_update(self, *, reason: str) -> bool:
        return True

    def release_update_hold(self) -> bool:
        return True


def app_is_running() -> bool:
    """True while a StableNew holds the single-instance lock (the lock is taken and dropped at once)."""

    from src.utils.instance_guard import DEFAULT_PORT, OsInstanceLock, os_lock_name

    lock = OsInstanceLock(os_lock_name(DEFAULT_PORT))
    if not lock.acquire():
        return True
    lock.release()
    return False


def build_service(
    *,
    store: lu.LiveUpdateStore,
    preflight: Callable[[str | None], lu.Preflight],
    launch_updater: Callable[[lu.UpdaterLaunch], None],
    repo_root: Path,
    pid: int,
) -> LiveUpdateService:
    return LiveUpdateService(
        store=store,
        preflight=preflight,
        queue=_NoQueue(),
        busy=lambda: False,
        launch_updater=launch_updater,
        repo_root=repo_root,
        pid=pid,
    )


def _default_preflight(root: Path) -> Callable[[str | None], lu.Preflight]:
    git = lu.subprocess_git(root)
    env_check = lu.environment_check(
        root,
        python=Path(sys.executable),
        read_file=lambda sha, path: lu.read_target_file(git, sha, path),
    )
    signature_check = lu.github_signature_check()

    def preflight(expected_sha: str | None) -> lu.Preflight:
        return lu.preflight(
            git,
            expected_sha=expected_sha,
            expected_origin=lu.EXPECTED_ORIGIN,
            env_check=env_check,
            signature_check=signature_check,
        )

    return preflight


def run_update(
    *,
    expected_sha: str | None,
    store: lu.LiveUpdateStore,
    preflight: Callable[[str | None], lu.Preflight],
    launch_updater: Callable[[lu.UpdaterLaunch], None],
    repo_root: Path,
    pid: int,
    app_running: Callable[[], bool],
    out: Callable[[str], None] = print,
) -> int:
    if app_running():
        out(
            f"refused: {APP_RUNNING}: StableNew is running; use its Update button, or close it first."
        )
        return EXIT_REFUSED
    service = build_service(
        store=store,
        preflight=preflight,
        launch_updater=launch_updater,
        repo_root=repo_root,
        pid=pid,
    )
    outcome = service.update(source="desktop", expected_sha=expected_sha)
    if outcome.status == "restarting":
        out(
            f"updating {outcome.old_sha[:12]} -> {outcome.target_sha[:12]}: the updater runs detached; "
            "StableNew starts by itself. Check with: python -m src.app.live_update_cli status"
        )
        return EXIT_OK
    out(f"{outcome.status}: {outcome.reason}")
    return EXIT_OK if outcome.status == "already_current" else EXIT_REFUSED


def run_status(store: lu.LiveUpdateStore, out: Callable[[str], None] = print) -> int:
    shown: dict[str, Any] = {}
    for name in ("intent.json", "result.json", "started.json", "last_result.json"):
        value = store.read(name)
        if value is not None:
            shown[name] = value
    out(json.dumps(shown or {"state": "no update pending and no receipt"}, indent=2))
    return EXIT_OK


def main(
    argv: Sequence[str] | None = None,
    *,
    store: lu.LiveUpdateStore | None = None,
    preflight: Callable[[str | None], lu.Preflight] | None = None,
    launch_updater: Callable[[lu.UpdaterLaunch], None] | None = None,
    app_running: Callable[[], bool] | None = None,
    repo_root: Path | None = None,
    out: Callable[[str], None] = print,
) -> int:
    parser = argparse.ArgumentParser(prog="live_update_cli", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    update = sub.add_parser("update", help="fast-forward to origin/main while StableNew is closed")
    update.add_argument(
        "--expect-sha", default=None, help="refuse unless origin/main is this commit"
    )
    sub.add_parser("status", help="show the pending update, result and last receipt")
    args = parser.parse_args(argv)

    root = repo_root or lu.REPO_ROOT
    the_store = store or lu.LiveUpdateStore(lu.default_state_dir())
    if args.command == "status":
        return run_status(the_store, out)
    return run_update(
        expected_sha=args.expect_sha,
        store=the_store,
        preflight=preflight or _default_preflight(root),
        launch_updater=launch_updater or lu.launch_updater_process,
        repo_root=root,
        pid=os.getpid(),
        app_running=app_running or app_is_running,
        out=out,
    )


if __name__ == "__main__":
    raise SystemExit(main())
