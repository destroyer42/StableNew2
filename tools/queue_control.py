"""Control the running StableNew app's queue from a script on this PC (QUEUE-API).

    python tools/queue_control.py status [--json]
    python tools/queue_control.py pause | resume
    python tools/queue_control.py move JOB_ID up|down|front|back
    python tools/queue_control.py wait-idle --running-only --timeout SECONDS
    python tools/queue_control.py wait-idle --timeout SECONDS
    python tools/queue_control.py hold --timeout SECONDS -- COMMAND [ARGS...]
    python tools/queue_control.py close --timeout SECONDS

``wait-idle --running-only`` returns once no job is running, whatever waits in the queue. Use that form after ``pause``:
a paused queue that still holds jobs is never idle, so plain ``wait-idle`` (nothing running and nothing queued) would
wait until its timeout.

A job may run on this PC or on the Mac. ``wait-idle``, ``hold`` and ``close`` wait for every one. ``--pc-only`` (for
``wait-idle`` and ``hold``) looks at this PC's jobs alone, for work that needs only its graphics card. An app from before
the flag names no computer, so there it waits for every job.

``hold`` is for a GPU job: it pauses the queue, waits for the running job to end, runs the command and then resumes
the queue, also when the command fails or is interrupted. A queue that was already paused stays paused.

``close`` (APP-CLOSE-CLI) asks the app to exit through its own graceful exit and returns 0 only once the app's process
(the pid in the endpoint file, recognised by its start time so that a reused pid is not mistaken for it) has really
ended; still up at the timeout is exit 3. The app refuses, and stays as it is, while a job runs or stops, while the queue
is not paused and jobs wait, while a draft cannot be saved or a dialog is open. There is no force option and nothing is
ever killed. An app without the operation answers that it needs its update. The order for a GPU test: ``pause``,
``wait-idle --running-only``, ``close``, the work, start the app, ``resume``.

Add ``--caller NAME`` (before or after the command) so the app log shows who called. Exit codes: 0 done, 1 refused or
failed, 2 the app cannot be reached (no control file, a stale one, or no answer; it may still be running), 3 ``wait-idle``, ``hold`` or ``close`` timed out.
``hold`` gives the command's own exit code once the command has run.
It uses only the standard library and never starts or kills anything and contacts only the app's local endpoint.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

EXIT_OK, EXIT_FAILED, EXIT_NOT_RUNNING, EXIT_TIMEOUT = 0, 1, 2, 3
STATE_DIR_ENV = "STABLENEW_QUEUE_CONTROL_DIR"
REQUEST_TIMEOUT = 15.0  # the app waits up to 8 s for its window
RESUME_TRIES, RESUME_WAIT = 5, 3.0  # the app may be busy or restarting when a held command ends
INTERRUPT_GRACE = 60.0  # seconds an interrupted command gets to stop by itself


class NotRunning(Exception):
    pass


def state_dir() -> Path:
    override = os.environ.get(STATE_DIR_ENV)
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA", "")) / "StableNew" / "queue-control"


def read_endpoint(directory: Path | None = None) -> dict[str, Any]:
    path = (directory or state_dir()) / "endpoint.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        pid = data.get("pid")
        return {
            "port": int(data["port"]),
            "token": str(data["token"]),
            "host": str(data["host"]),
            "pid": int(pid) if isinstance(pid, int) and pid > 0 else None,
        }
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise NotRunning(
            f"no control file; the app may still be running (no usable {path})"
        ) from error


def process_start(pid: int) -> int | None:
    """An identity for the process: its start time. ``None`` once it has ended (or never existed)."""

    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x1000 | 0x100000, False, pid)  # QUERY_LIMITED | SYNCHRONIZE
        if not handle:
            return None
        try:
            if kernel.WaitForSingleObject(handle, 0) == 0:  # signalled: it has ended
                return None
            created, a, b, c = (wintypes.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(
                handle, ctypes.byref(created), ctypes.byref(a), ctypes.byref(b), ctypes.byref(c)
            ):
                return None
            return (created.dwHighDateTime << 32) | created.dwLowDateTime
        finally:
            kernel.CloseHandle(handle)
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return 0 if fields[0] == "Z" else int(fields[19])
    except (OSError, IndexError, ValueError):
        return None


#: What the app answers to a refused ``close`` (the ``error`` of the 409), in plain words.
CLOSE_REFUSALS = {
    "job_running": "a job is running",
    "job_stopping": "a job is stopping",
    "queue_not_paused": "the queue is not paused and jobs are waiting (pause it first)",
    "draft_not_saved": "an ADetailer draft could not be saved",
    "dialog_open": "a dialog is open in the app",
    "already_closing": "the app is already closing",
    "app_shutting_down": "the app is already closing",
    "close_unavailable": "this app cannot close itself",
}


def close_app(
    request: Callable[..., tuple[int, dict[str, Any]]],
    pid: int | None,
    *,
    timeout: float,
    interval: float,
    out: Any,
) -> int:
    """Ask for the close, then wait until that very process has ended. Never kills anything."""

    started = process_start(pid) if pid else None
    if started is None:
        print(
            "refused: the app's process cannot be identified (no pid in the endpoint file)",
            file=out,
        )
        return EXIT_FAILED
    code, reply = request("POST", "close")
    if code == 404:
        print("refused: this app has no close command yet; it needs its update", file=out)
        return EXIT_FAILED
    if code != 200:
        error = str(reply.get("error"))
        jobs = ", ".join(
            f"{job['id']} {WORKERS.get(job['worker'], job['worker'])}"
            for job in reply.get("running_jobs", [])
        )
        print(
            f"refused: {CLOSE_REFUSALS.get(error, error)}{f' ({jobs})' if jobs else ''} (HTTP {code}); "
            "the app is untouched",
            file=out,
        )
        return EXIT_FAILED
    print("closing: waiting for the app to end", file=out, flush=True)
    deadline = time.monotonic() + timeout
    while process_start(pid) == started:
        if time.monotonic() >= deadline:
            print(f"timeout: the app (pid {pid}) is still running; nothing was killed", file=out)
            return EXIT_TIMEOUT
        time.sleep(max(0.0, min(interval, deadline - time.monotonic())))
    print("closed: the app has ended", file=out)
    return EXIT_OK


def call(
    method: str,
    op: str,
    body: dict[str, Any] | None = None,
    *,
    caller: str,
    directory: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    endpoint = read_endpoint(directory)
    payload = json.dumps({**(body or {}), "caller": caller}).encode("utf-8")
    request = urllib.request.Request(
        f"http://{endpoint['host']}:{endpoint['port']}/v1/{op}",
        data=payload if method == "POST" else None,
        method=method,
        headers={
            "Authorization": f"Bearer {endpoint['token']}",
            "Content-Type": "application/json",
            "X-Caller": caller,
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read())
        except ValueError:
            return error.code, {"error": "bad_reply"}
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        raise NotRunning(
            f"no answer from 127.0.0.1:{endpoint['port']}; the app may still be running"
        ) from error


#: The computer of a running job; ``running_jobs`` names it by ``worker``.
WORKERS = {"local": "on this PC", "mac": "on the Mac", "unreadable": "on an unreadable worker"}


def running_jobs(status: dict[str, Any], *, pc_only: bool = False) -> list[dict[str, Any]]:
    """The running jobs. An older app sends only ``running``, which counts as this PC's."""

    jobs = status.get("running_jobs")
    if jobs is None:
        jobs = [] if status["running"] is None else [status["running"]]
    return [job for job in jobs if not pc_only or job.get("worker", "local") == "local"]


def describe(status: dict[str, Any]) -> str:
    jobs = running_jobs(status)
    lines = [
        f"paused: {'yes' if status['paused'] else 'no'}"
        + (
            f" (by {status['paused_by']} since {status.get('paused_since', '?')})"
            if status.get("paused_by")
            else ""
        ),
        *([] if jobs else ["running: none"]),
        *(
            f"running: {job['id']} ({job['kind']})"
            + (f" {WORKERS.get(job['worker'], job['worker'])}" if len(jobs) > 1 else "")
            + (" stopping" if job.get("stopping") else "")
            for job in jobs
        ),
        f"queued: {status['queued_count']}"
        + (": " + " ".join(status["queued_ids"]) if status["queued_ids"] else ""),
        f"idle: {'yes' if status['idle'] else 'no'}",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--caller", default=argparse.SUPPRESS, help="who is calling (shown in the app log)"
    )
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, parents=[common]
    )
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", parents=[common])
    status.add_argument("--json", action="store_true")
    sub.add_parser("pause", parents=[common])
    sub.add_parser("resume", parents=[common])
    move = sub.add_parser("move", parents=[common])
    move.add_argument("job_id")
    move.add_argument("direction", choices=["up", "down", "front", "back"])
    wait = sub.add_parser("wait-idle", parents=[common])
    wait.add_argument("--timeout", type=float, required=True, help="seconds to wait")
    wait.add_argument("--interval", type=float, default=5.0)
    wait.add_argument(
        "--running-only",
        action="store_true",
        help="done once no job is running, even if jobs are queued (use after pause)",
    )
    pc_only = "look at this PC's jobs only; a job on the Mac does not count"
    wait.add_argument("--pc-only", action="store_true", help=pc_only)
    close = sub.add_parser("close", parents=[common])
    close.add_argument(
        "--timeout", type=float, required=True, help="seconds to wait for the app to end"
    )
    close.add_argument("--interval", type=float, default=1.0)
    hold = sub.add_parser("hold", parents=[common])
    hold.add_argument(
        "--timeout", type=float, required=True, help="seconds to wait for the running job"
    )
    hold.add_argument("--interval", type=float, default=5.0)
    hold.add_argument("--pc-only", action="store_true", help=pc_only)
    hold.add_argument("argv", nargs=argparse.REMAINDER, help="-- the command to run")
    return parser


def run_command(argv: list[str]) -> int:
    """Run the command to its end. Ctrl-C reaches it too; it has really stopped before this returns."""

    process = subprocess.Popen(argv)
    try:
        return process.wait()
    except KeyboardInterrupt:
        try:
            process.wait(timeout=INTERRUPT_GRACE)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            process.kill()
            process.wait()
        raise


def _resume(request: Callable[..., tuple[int, dict[str, Any]]], out: Any) -> bool:
    problem = ""
    for attempt in range(RESUME_TRIES):
        if attempt:
            time.sleep(RESUME_WAIT)
        try:
            code, reply = request("POST", "resume")
        except NotRunning as error:
            problem = str(error)
            continue
        if code == 200:
            print("queue resumed", file=out)
            return True
        problem = f"refused: {reply.get('error')} (HTTP {code})"
    print(f"THE QUEUE IS STILL PAUSED, resume it by hand: {problem}", file=out)
    return False


def hold(
    request: Callable[..., tuple[int, dict[str, Any]]],
    argv: list[str],
    *,
    timeout: float,
    interval: float,
    out: Any,
    pc_only: bool = False,
) -> int:
    """Pause, wait for the running jobs, run ``argv``, resume. Only a queue this call paused is resumed."""

    code, status = request("GET", "status")
    if code != 200:
        print(f"refused: {status.get('error')}", file=out)
        return EXIT_FAILED
    ours = not status["paused"]
    result = EXIT_FAILED
    resumed = True
    try:
        if ours:
            code, status = request("POST", "pause")
            if code != 200:
                print(f"refused: {status.get('error')} (HTTP {code})", file=out)
                return EXIT_FAILED
        else:
            print("queue was already paused; it will stay paused", file=out)
        deadline = time.monotonic() + timeout
        while running_jobs(status, pc_only=pc_only):
            if time.monotonic() >= deadline:
                print("timeout: a job is still running\n" + describe(status), file=out)
                return EXIT_TIMEOUT
            time.sleep(max(0.0, min(interval, deadline - time.monotonic())))
            code, status = request("GET", "status")
            if code != 200:
                print(f"refused: {status.get('error')} (HTTP {code})", file=out)
                return EXIT_FAILED
        where = " on this PC" if pc_only else ""
        print(f"queue paused, nothing running{where}: starting the command", file=out, flush=True)
        try:
            result = run_command(argv)
        except OSError as error:
            print(f"the command could not start: {error}", file=out)
    finally:
        if ours:
            resumed = _resume(request, out)
    return result if resumed or result else EXIT_FAILED


def run(argv: list[str], *, directory: Path | None = None, out: Any = None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    caller = getattr(args, "caller", None) or "cli"

    def request(
        method: str, op: str, body: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        return call(method, op, body, caller=caller, directory=directory)

    try:
        if args.command == "hold":
            command = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
            if not command:
                print("hold needs a command after --", file=out)
                return EXIT_FAILED
            return hold(
                request,
                command,
                timeout=args.timeout,
                interval=args.interval,
                out=out,
                pc_only=args.pc_only,
            )
        if args.command == "close":
            pid = read_endpoint(directory)["pid"]
            return close_app(request, pid, timeout=args.timeout, interval=args.interval, out=out)
        if args.command == "wait-idle":
            deadline = time.monotonic() + args.timeout
            while True:
                code, status = request("GET", "status")
                if code != 200:
                    print(f"refused: {status.get('error')}", file=out)
                    return EXIT_FAILED
                if args.running_only:
                    done = not running_jobs(status, pc_only=args.pc_only)
                else:
                    done = status.get("pc_idle", status["idle"]) if args.pc_only else status["idle"]
                if done:
                    where = " on this PC" if args.pc_only else ""
                    print(("nothing running" if args.running_only else "idle") + where, file=out)
                    return EXIT_OK
                if time.monotonic() >= deadline:
                    what = "a job is still running" if args.running_only else "queue not idle"
                    print(f"timeout: {what}\n" + describe(status), file=out)
                    return EXIT_TIMEOUT
                time.sleep(max(0.0, min(args.interval, deadline - time.monotonic())))
        if args.command == "status":
            code, result = request("GET", "status")
        elif args.command == "move":
            code, result = request(
                "POST", "move", {"job_id": args.job_id, "direction": args.direction}
            )
        else:
            code, result = request("POST", args.command)
    except NotRunning as error:
        print(str(error), file=out)
        return EXIT_NOT_RUNNING
    if code != 200:
        print(f"refused: {result.get('error')} (HTTP {code})", file=out)
        return EXIT_FAILED
    if args.command == "status" and getattr(args, "json", False):
        print(json.dumps(result), file=out)
    else:
        print(describe(result), file=out)
        if args.command == "move":
            print(f"moved: {'yes' if result.get('moved') else 'no change'}", file=out)
    return EXIT_OK


def main() -> int:
    return run(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
