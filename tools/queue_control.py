"""Control the running StableNew app's queue from a script on this PC (QUEUE-API).

    python tools/queue_control.py status [--json]
    python tools/queue_control.py pause | resume
    python tools/queue_control.py move JOB_ID up|down|front|back
    python tools/queue_control.py wait-idle --timeout SECONDS

Add ``--caller NAME`` (before or after the command) so the app log shows who called. Exit codes: 0 done, 1 refused or
failed, 2 app not running (no endpoint file, a stale one, or no answer), 3 ``wait-idle`` timed out.
It uses only the standard library and never starts, stops or contacts anything but the app's local endpoint.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

EXIT_OK, EXIT_FAILED, EXIT_NOT_RUNNING, EXIT_TIMEOUT = 0, 1, 2, 3
STATE_DIR_ENV = "STABLENEW_QUEUE_CONTROL_DIR"
REQUEST_TIMEOUT = 15.0  # the app waits up to 8 s for its window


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
    return parser


def run(argv: list[str], *, directory: Path | None = None, out: Any = None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    caller = getattr(args, "caller", None) or "cli"

    def request(
        method: str, op: str, body: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        return call(method, op, body, caller=caller, directory=directory)

    try:
        if args.command == "wait-idle":
            deadline = time.monotonic() + args.timeout
            while True:
                code, status = request("GET", "status")
                if code != 200:
                    print(f"refused: {status.get('error')}", file=out)
                    return EXIT_FAILED
                if status["idle"]:
                    print("idle", file=out)
                    return EXIT_OK
                if time.monotonic() >= deadline:
                    print("timeout: queue not idle\n" + describe(status), file=out)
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
