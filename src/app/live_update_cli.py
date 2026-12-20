"""LAUNCH-UPDATE-CLI: update the live checkout from a terminal while StableNew is closed.

``python -m src.app.live_update_cli update`` (run with the checkout's ``.venv`` Python) does what the Update button does,
minus the parts that need a running app:

1. Refuses while a StableNew holds the single-instance lock (``app_running``): the button is the way then.
2. Runs the same :func:`live_update.preflight` and writes the same ``intent.json`` through
   :class:`LiveUpdateService`, so the updater's ``update_id`` handshake is the one the app uses.
3. Starts the same ``update_and_restart.ps1``, with ``-OldPid 0`` (no app to wait for), and waits for this attempt's
   result. The updater fast-forwards, starts the app and waits for the app's ``started.json`` (written by the app itself
   on start, from the intent). No marker within the updater's deadline means the same local rollback as for the button.

Exit codes of ``update``: 0 the new build reported in (or already current), 1 it did not come back as requested
(refused by the updater, rolled back, updater stopped), 2 refused before anything started, 3 still unknown when
``--wait-seconds`` ran out (the updater goes on by itself).

``status`` prints the pending intent, the updater's progress and result and the last receipt; the app collects the
result on its next start, as after a button update. ``update`` leaves the queue alone: the app is closed, so there is no
job to drain.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from src.app import live_update as lu
from src.app.live_update_service import LiveUpdateService

APP_RUNNING = "app_running"
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
EXIT_UNKNOWN = 3
EXIT_USAGE = 64
#: Longer than the updater's own deadlines for a new build, ending it and relaunching the old code.
WAIT_SECONDS = 1500.0
_POLL_SECONDS = 2.0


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
    updater_alive: Callable[[str], bool] = lu.updater_alive,
) -> LiveUpdateService:
    return LiveUpdateService(
        updater_alive=updater_alive,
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
    wait_seconds: float = 0.0,
    updater_alive: Callable[[str], bool] = lu.updater_alive,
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
        updater_alive=updater_alive,
    )
    outcome = service.update(source="desktop", expected_sha=expected_sha)
    if outcome.status == "restarting":
        intent = store.read("intent.json") or {}
        out(
            f"updating {outcome.old_sha[:12]} -> {outcome.target_sha[:12]}: the updater is running; "
            "StableNew starts by itself. Check with: python -m src.app.live_update_cli status"
        )
        if wait_seconds <= 0:
            return EXIT_OK
        return _await_result(service, str(intent.get("update_id")), wait_seconds, out)
    out(f"{outcome.status}: {outcome.reason}" + (f": {outcome.detail}" if outcome.detail else ""))
    return EXIT_OK if outcome.status == "already_current" else EXIT_REFUSED


def _await_result(
    service: LiveUpdateService, update_id: str, wait_seconds: float, out: Callable[[str], None]
) -> int:
    """Report how this attempt ended. Only this attempt's records count, and the started app collects them."""

    store = service.store
    deadline = time.monotonic() + wait_seconds
    while True:
        for name in ("result.json", "last_result.json"):
            record = store.read(name)
            if record is None or record.get("update_id") != update_id:
                continue
            status, reason = record.get("status"), str(record.get("reason") or "")
            health = record.get("health")
            if status == "applied" and health == "confirmed":
                out(f"applied: StableNew is back on {str(record.get('new_sha'))[:12]}")
                return EXIT_OK
            out(
                f"failed: {status} {reason} (start: {health or 'not reported'}). "
                f"{lu.REASON_TEXT.get(reason, '')} {record.get('detail') or ''}".rstrip()
            )
            return EXIT_FAILED
        # No app runs to collect a dead updater's attempt, so this does: it writes the updater_lost receipt.
        if service.collect_result() is not None:
            continue
        if time.monotonic() >= deadline:
            out(
                f"unknown: no result after {wait_seconds:.0f} s; the updater may still be working. "
                "Check with: python -m src.app.live_update_cli status"
            )
            return EXIT_UNKNOWN
        time.sleep(_POLL_SECONDS)


def run_status(store: lu.LiveUpdateStore, out: Callable[[str], None] = print) -> int:
    shown: dict[str, Any] = {}
    for name in (
        "intent.json",
        "progress.json",
        "result.json",
        "started.json",
        "last_result.json",
    ):
        value = store.read(name)
        if value is not None:
            shown[name] = value
    pending, last = shown.get("intent.json"), shown.get("last_result.json")
    if pending and last and last.get("update_id") != pending.get("update_id"):
        shown["receipt of an earlier attempt, not the pending one"] = shown.pop("last_result.json")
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
    update.add_argument(
        "--wait-seconds",
        type=float,
        default=WAIT_SECONDS,
        help="how long to wait for the result (0: start the updater and return)",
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
        pid=0,  # nothing to wait for: the app is closed, and this process stays to report the result
        wait_seconds=args.wait_seconds,
        app_running=app_running or app_is_running,
        out=out,
    )


if __name__ == "__main__":
    raise SystemExit(main())
