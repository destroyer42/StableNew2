# Subsystem: Utils
# Role: Read how much graphics card memory each process holds (OOM-SNAPSHOT).

"""Per-process graphics card memory on Windows, read from the "GPU Process Memory" performance counter.

``nvidia-smi`` answers ``[N/A]`` per process under the Windows display driver. The counter's ``Dedicated Usage`` counts
far too much (measured: one desktop process at 6 GiB while the whole card held 0.9 GiB), so ``Local Usage`` is read:
what is resident on the card now. Observation only: no process is opened, signalled or changed.
"""

from __future__ import annotations

import ctypes
import re
import sys
from collections import defaultdict
from collections.abc import Iterable

_PROCESS_COUNTER = r"\GPU Process Memory(*)\Local Usage"
_ADAPTER_COUNTER = r"\GPU Adapter Memory(*)\Dedicated Usage"
_PROCESS_INSTANCE = re.compile(r"pid_(\d+)_(luid_0x[0-9a-f]+_0x[0-9a-f]+)", re.I)
_ADAPTER_INSTANCE = re.compile(r"luid_0x[0-9a-f]+_0x[0-9a-f]+", re.I)
_PDH_FMT_LARGE = 0x400
_PDH_MORE_DATA = 0x800007D2
_MIB = 1024 * 1024


def usage_by_pid(
    process_rows: Iterable[tuple[str, int]], adapter_rows: Iterable[tuple[str, int]]
) -> dict[int, int] | None:
    """MiB per process on the adapter that holds the most dedicated memory: the graphics card, not a built-in chip."""

    adapters: dict[str, int] = defaultdict(int)
    for name, size in adapter_rows:
        if match := _ADAPTER_INSTANCE.match(name):
            adapters[match[0].lower()] += size
    if not adapters:
        return None
    card = max(adapters, key=lambda adapter: adapters[adapter])
    held: dict[int, int] = defaultdict(int)
    for name, size in process_rows:
        match = _PROCESS_INSTANCE.match(name)
        if match and match[2].lower() == card:
            held[int(match[1])] += size
    return {pid: round(size / _MIB) for pid, size in held.items()} or None


def _read_counters(*paths: str) -> list[list[tuple[str, int]]] | None:
    if sys.platform != "win32":
        return None
    from ctypes import wintypes

    class Value(ctypes.Structure):
        _fields_ = [("status", wintypes.DWORD), ("large", ctypes.c_longlong)]

    class Item(ctypes.Structure):
        _fields_ = [("name", wintypes.LPWSTR), ("value", Value)]

    pdh = ctypes.WinDLL("pdh")
    query = ctypes.c_void_p()
    if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
        return None
    try:
        counters = []
        for path in paths:
            counter = ctypes.c_void_p()
            # The "English" call takes these names on a Windows in any language.
            if pdh.PdhAddEnglishCounterW(query, path, None, ctypes.byref(counter)):
                return None
            counters.append(counter)
        if pdh.PdhCollectQueryData(query):
            return None
        tables = []
        for counter in counters:
            size, count = wintypes.DWORD(0), wintypes.DWORD(0)
            args = (counter, _PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count))
            if pdh.PdhGetFormattedCounterArrayW(*args, None) & 0xFFFFFFFF != _PDH_MORE_DATA:
                return None
            buffer = ctypes.create_string_buffer(size.value)
            if pdh.PdhGetFormattedCounterArrayW(*args, buffer):
                return None
            items = ctypes.cast(buffer, ctypes.POINTER(Item))
            tables.append(
                [
                    (str(items[i].name), int(items[i].value.large))
                    for i in range(count.value)
                    if items[i].value.status in (0, 1)  # valid data, new data
                ]
            )
        return tables
    finally:
        pdh.PdhCloseQuery(query)


def card_memory_by_pid() -> dict[int, int] | None:
    """MiB of graphics card memory per process id, or ``None`` when this PC does not say."""

    tables = _read_counters(_PROCESS_COUNTER, _ADAPTER_COUNTER)
    return usage_by_pid(*tables) if tables else None


def commit_memory_mib() -> tuple[int, int] | None:
    """``(limit, free)`` of the memory Windows can still promise: PC memory plus paging file."""

    if sys.platform != "win32":
        return None
    from ctypes import wintypes

    class Status(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
            (name, ctypes.c_ulonglong)
            for name in (
                "ram",
                "ram_free",
                "commit",
                "commit_free",
                "virtual",
                "virtual_free",
                "extended",
            )
        ]

    status = Status()
    status.length = ctypes.sizeof(Status)
    if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return round(status.commit / _MIB), round(status.commit_free / _MIB)


__all__ = ["card_memory_by_pid", "commit_memory_mib", "usage_by_pid"]
