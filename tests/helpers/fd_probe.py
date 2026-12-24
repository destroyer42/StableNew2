"""TEMPORARY diagnostic: which tests leave file descriptors open (Linux)."""

import collections
import gc
import os
import re
import socket
import sys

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
        refs_of_leftovers()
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


def refs_of_leftovers():
    """Breadth-first referrer chains from a surviving connection to a module or a frame."""
    import sqlite3
    import types

    if not os.environ.get("STABLENEW_FD_REFS"):
        return
    alive = [o for o in gc.get_objects() if type(o) is sqlite3.Connection]
    _write(
        f"REFS connections alive {len(alive)} garbage {len(gc.garbage)} frozen {gc.get_freeze_count()}"
    )
    if not alive:
        return
    target = alive[0]
    skip = {id(alive), id(sys._getframe())}
    seen = {id(target)}
    level = [(target, "Connection")]
    found = 0
    for _depth in range(14):
        following = []
        for obj, chain in level:
            for ref in gc.get_referrers(obj):
                if (
                    id(ref) in seen
                    or id(ref) in skip
                    or ref is level
                    or ref is following
                    or ref is seen
                ):
                    continue
                if isinstance(ref, tuple) and len(ref) == 2 and ref[0] is obj:
                    continue
                if ref is sys._getframe():
                    continue
                seen.add(id(ref))
                name = f"{type(ref).__module__}.{type(ref).__qualname__}"
                if isinstance(ref, dict):
                    keys = [k for k, v in list(ref.items()) if v is obj][:2]
                    name = f"dict{keys}"
                    if "__name__" in ref and "__spec__" in ref:
                        _write(f"ROOT module {ref['__name__']}{keys} <- {chain}")
                        found += 1
                        continue
                elif isinstance(ref, types.FunctionType):
                    name = f"function {ref.__module__}.{ref.__qualname__}"
                elif isinstance(ref, types.FrameType):
                    _write(f"ROOT frame {ref.f_code.co_filename}:{ref.f_lineno} <- {chain}")
                    found += 1
                    continue
                elif isinstance(ref, types.ModuleType):
                    name = f"module {ref.__name__}"
                following.append((ref, f"{name} <- {chain}"))
        if not following:
            _write("END no more referrers; last: " + " || ".join(c for _, c in level[:6]))
            return
        level = following[:400]
        _write(f"DEPTH {_depth} {len(following)}: " + " || ".join(c for _, c in following[:3]))
        if found >= 6:
            return
