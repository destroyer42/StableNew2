"""TEMPORARY diagnostic: which tests leave file descriptors open (Linux)."""

import collections
import gc
import os
import re
import socket

_OUT = os.environ.get("STABLENEW_FD_PROBE", "")
_state = {"fds": {}, "next": 200}


def _scan():
    found = {}
    for name in os.listdir("/proc/self/fd"):
        try:
            found[int(name)] = os.readlink(f"/proc/self/fd/{name}")
        except OSError:
            pass
    return found


def _write(line):
    with open(_OUT, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def _kind(target):
    return re.sub(r"\d+", "N", target)


def after_test(nodeid, module_changed):
    if not _OUT:
        return
    if not _state["fds"]:
        import resource

        _write(f"limit {resource.getrlimit(resource.RLIMIT_NOFILE)}")
    now = _scan()
    before = _state["fds"]
    new = [f"{fd}={t}" for fd, t in sorted(now.items()) if before.get(fd) != t]
    if len(now) > len(before):
        _write(f"TEST {len(before)}->{len(now)} max={max(now)} {nodeid} :: {' '.join(new[:8])}")
    if module_changed:
        kinds = collections.Counter(_kind(t) for t in now.values()).most_common(8)
        _write(f"MODULE {len(now)} max={max(now)} {nodeid.split('::')[0]} :: {kinds}")
    if len(now) >= _state["next"]:
        _state["next"] += 200
        types = collections.Counter()
        socks = collections.Counter()
        for obj in gc.get_objects():
            name = f"{type(obj).__module__}.{type(obj).__qualname__}"
            if re.search(
                r"socket|EventLoop|FileIO|FileHandler|Connection|Popen|Selector|tkapp|TkttType",
                name,
            ):
                types[name] += 1
            if type(obj) is socket.socket:
                socks[repr(obj)[:160]] += 1
        _write(f"OBJECTS at {len(now)} {types.most_common(25)}")
        _write(f"SOCKETS {socks.most_common(12)}")
        _write("ALL " + " ".join(f"{fd}={t}" for fd, t in sorted(now.items())))
    _state["fds"] = now
