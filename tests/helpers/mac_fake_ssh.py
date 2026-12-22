"""Stand-in for ssh.exe in 150H tests: runs the real Mac helper locally with faked macOS counters.

argv: <state.json> <the ssh argv the connector built...>. Never opens a network connection
except the helper's own HTTP to the fake ComfyUI on 127.0.0.1.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.mac_node import stablenew_mac_node as node  # noqa: E402


class FaultyOut:
    def __init__(self, stream, fault, after):
        self._stream, self._fault, self._after, self._writes = stream, fault, after, 0

    def write(self, data):
        self._writes += 1
        if self._fault == "truncate" and self._writes > self._after:
            self._stream.write(data[:-10])
            self._stream.flush()
            os._exit(0)
        if self._fault == "drop" and self._writes > self._after:
            os._exit(0)
        return self._stream.write(data)

    def flush(self):
        self._stream.flush()


def main() -> int:
    state = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    fault = state.get("fault")
    if fault == "hostkey":
        sys.stderr.write("Host key verification failed.\n")
        return 255
    remote = shlex.split(sys.argv[-1])
    args = node.parser().parse_args(remote[2:])
    args.comfy_root, args.cache = state["comfy_root"], state["cache"]
    replies = {"sysctl": state["sysctl"], "vm_stat": state["vm_stat"], "ps": state["ps"]}
    node.run_command = lambda argv: replies[argv[0]]
    time.sleep(state.get("slow_connect", 0))
    if state.get("slow_answer"):
        plain = node.handle
        node.handle = lambda *a: (time.sleep(state["slow_answer"]), plain(*a))[1]
    if fault == "oversize":
        real = node.handle
        node.handle = lambda a, c, request: (
            real(a, c, request) if request["op"] == "observe" else b"x" * (request["limit"] + 5)
        )
    return node.serve(args, stdout=FaultyOut(sys.stdout.buffer, fault, state.get("after", 1)))


if __name__ == "__main__":
    sys.exit(main())
