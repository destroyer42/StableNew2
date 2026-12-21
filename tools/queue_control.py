"""Control the running StableNew app's queue from a script on this PC (QUEUE-API).

    python tools/queue_control.py status [--json]
    python tools/queue_control.py pause | resume
    python tools/queue_control.py move JOB_ID up|down|front|back
    python tools/queue_control.py wait-idle --running-only --timeout SECONDS
    python tools/queue_control.py wait-idle --timeout SECONDS
    python tools/queue_control.py hold --timeout SECONDS -- COMMAND [ARGS...]

``wait-idle --running-only`` returns once no job is running, whatever waits in the queue. Use that form after ``pause``:
a paused queue that still holds jobs is never idle, so plain ``wait-idle`` (nothing running and nothing queued) would
wait until its timeout.

``hold`` is for a GPU job: it pauses the queue, waits for the running job to end, runs the command and then resumes
the queue, also when the command fails or is interrupted. A queue that was already paused stays paused.

Add ``--caller NAME`` (before or after the command) so the app log shows who called. Exit codes: 0 done, 1 refused or
failed, 2 app not running (no endpoint file, a stale one, or no answer), 3 ``wait-idle`` or ``hold`` timed out.
``hold`` gives the command's own exit code once the command has run.
It uses only the standard library and never starts, stops or contacts anything but the app's local endpoint.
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
        return {"port": int(data["port"]), "token": str(data["token"]), "host": str(data["host"])}
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise NotRunning(f"app not running (no usable {path})") from error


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
            f"app not running (no answer from 127.0.0.1:{endpoint['port']})"
        ) from error


def describe(status: dict[str, Any]) -> str:
    running = status["running"]
    lines = [
        f"paused: {'yes' if status['paused'] else 'no'}",
        "running: "
        + (
            "none"
            if running is None
            else f"{running['id']} ({running['kind']})"
            + (" stopping" if running.get("stopping") else "")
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
    hold = sub.add_parser("hold", parents=[common])
    hold.add_argument(
        "--timeout", type=float, required=True, help="seconds to wait for the running job"
    )
    hold.add_argument("--interval", type=float, default=5.0)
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
) -> int:
    """Pause, wait for the running job, run ``argv``, resume. Only a queue this call paused is resumed."""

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
        while status["running"] is not None:
            if time.monotonic() >= deadline:
                print("timeout: a job is still running\n" + describe(status), file=out)
                return EXIT_TIMEOUT
            time.sleep(max(0.0, min(interval, deadline - time.monotonic())))
            code, status = request("GET", "status")
            if code != 200:
                print(f"refused: {status.get('error')} (HTTP {code})", file=out)
                return EXIT_FAILED
        print("queue paused, nothing running: starting the command", file=out, flush=True)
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
            return hold(request, command, timeout=args.timeout, interval=args.interval, out=out)
        if args.command == "wait-idle":
            deadline = time.monotonic() + args.timeout
            while True:
                code, status = request("GET", "status")
                if code != 200:
                    print(f"refused: {status.get('error')}", file=out)
                    return EXIT_FAILED
                if args.running_only:
                    done = status["running"] is None
                else:
                    done = status["idle"]
                if done:
                    print("nothing running" if args.running_only else "idle", file=out)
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
