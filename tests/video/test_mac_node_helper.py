"""Mac helper file on its own: cache key, memory reading, file bytes. No device, no network."""

from __future__ import annotations

import json
import os
import subprocess
from types import SimpleNamespace

import pytest

from src.video.mac_ssh_forward import HELPER_SOURCE
from src.video.serial_result_contract import sha256
from tools.mac_node import stablenew_mac_node as node

ROLE, NAME = "vae", "model.safetensors"
BODY = bytes(range(256)) * 1024


class Comfy:
    def get(self, path: str) -> object:
        if path == "/system_stats":
            return {"system": {}, "devices": [{"type": "mps"}]}
        if path == "/queue":
            return {"queue_running": [], "queue_pending": []}
        name = path.rsplit("/", 1)[1]
        return {name: {"input": {"required": {}}}}


@pytest.fixture
def mac(tmp_path, monkeypatch):
    path = tmp_path / "models" / "vae" / NAME
    path.parent.mkdir(parents=True)
    path.write_bytes(BODY)
    args = SimpleNamespace(
        comfy_root=str(tmp_path),
        cache=str(tmp_path / "cache.json"),
        reserve_bytes=0,
        inference_process=[],
    )
    monkeypatch.setattr(node, "run_command", lambda argv: "")
    change: dict[str, int] = {}

    def faked(real):
        def call(target):
            st = real(target)
            fields = ("st_size", "st_mtime_ns", "st_ino", "st_dev", "st_mode")
            return SimpleNamespace(**{**{f: getattr(st, f) for f in fields}, **change})

        return call

    # Only the helper's own view of the file changes; the interpreter keeps the real os module.
    fake = {**vars(os), "stat": faked(os.stat), "fstat": faked(os.fstat)}
    monkeypatch.setattr(node, "os", SimpleNamespace(**fake))
    return SimpleNamespace(
        path=path,
        args=args,
        change=change,
        hash=lambda: node.hash_models(args, [[ROLE, NAME]]),
        seen=lambda: node.observe(args, Comfy(), [[ROLE, NAME]])["models"][0][2],
        cache=lambda: json.loads((tmp_path / "cache.json").read_text(encoding="utf-8")),
        write=lambda text: (tmp_path / "cache.json").write_text(text, encoding="utf-8"),
    )


def poison(mac) -> None:
    """Mark the stored value, so a trusted entry and a fresh hash can be told apart."""
    mac.write(json.dumps(dict.fromkeys(mac.cache(), "e" * 64)))


def test_changed_device_number_keeps_the_hash(mac):
    mac.hash()
    assert mac.seen() == sha256(BODY)
    poison(mac)
    mac.change["st_dev"] = 987654321
    assert mac.seen() == "e" * 64
    mac.hash()
    assert mac.seen() == "e" * 64  # looked up, not read again


@pytest.mark.parametrize("field", ["st_size", "st_mtime_ns", "st_ino"])
def test_changed_size_time_or_inode_misses_and_is_hashed_again(mac, field):
    mac.hash()
    poison(mac)
    mac.change[field] = 12345
    assert mac.seen() is None
    mac.hash()
    assert mac.seen() == sha256(BODY)


def test_other_path_with_the_same_metadata_misses(mac):
    mac.hash()
    moved = mac.path.with_name("other.safetensors")
    os.replace(mac.path, moved)
    assert node.observe(mac.args, Comfy(), [[ROLE, moved.name]])["models"][0][2] is None


def test_replaced_file_misses_and_missing_file_is_unknown(mac):
    mac.hash()
    new = mac.path.with_name("new")
    new.write_bytes(BODY[::-1])
    os.replace(new, mac.path)
    assert mac.seen() is None
    mac.hash()
    assert mac.seen() == sha256(BODY[::-1])
    mac.path.unlink()
    assert mac.seen() is None


@pytest.mark.parametrize("where", [0, len(BODY) // 2, len(BODY) - 1])
def test_other_content_behind_identical_metadata_misses(mac, where):
    """Another volume mounted at the same path: same inode, size and time, other model."""
    st = os.stat(mac.path)
    mac.change.update(st_ino=st.st_ino, st_mtime_ns=st.st_mtime_ns, st_dev=1)
    mac.hash()
    other = bytearray(BODY)
    other[where] ^= 1
    mac.path.write_bytes(other)
    mac.change["st_dev"] = 2
    assert mac.seen() is None
    mac.hash()
    assert mac.seen() == sha256(bytes(other))


def test_old_five_part_entries_are_dropped_not_trusted(mac):
    st = os.stat(mac.path)
    old = f"{mac.path}|{st.st_size}|{st.st_mtime_ns}|{st.st_ino}|{st.st_dev}"
    mac.write(json.dumps({old: "e" * 64}))
    assert mac.seen() is None
    mac.hash()
    assert mac.seen() == sha256(BODY)
    assert old not in mac.cache()


@pytest.mark.parametrize("text", ["", "{", "[]", "null", '"x"', '{"a": 1}', '{"a|b": null}'])
def test_unreadable_or_unknown_cache_is_no_hash_and_no_crash(mac, text):
    mac.write(text)
    assert mac.seen() is None
    mac.hash()
    assert mac.seen() == sha256(BODY)


@pytest.mark.parametrize("value", [None, 1, "", "e" * 63, "E" * 64, ["e" * 64]])
def test_cached_value_that_is_no_digest_is_no_hash(mac, value):
    mac.hash()
    mac.write(json.dumps(dict.fromkeys(mac.cache(), value)))
    assert mac.seen() is None
    mac.hash()
    assert mac.seen() == sha256(BODY)


def test_small_and_empty_files_have_a_key(mac):
    for body in (b"", b"x", b"y" * 5000):
        mac.path.write_bytes(body)
        mac.hash()
        assert mac.seen() == sha256(body)


def test_file_changed_while_hashing_is_refused(mac, monkeypatch):
    keys = iter(["before", "after"])
    monkeypatch.setattr(node, "_key", lambda path: next(keys))
    with pytest.raises(node.HelperError, match="changed while hashing"):
        mac.hash()
    assert not os.path.exists(mac.args.cache)


# Written from the documented vm_stat format (Apple silicon, 16 KB pages); not from a real Mac.
VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               {free}.
Pages active:                            402113.
Pages inactive:                          398220.
Pages speculative:                       120345.
Pages throttled:                              0.
Pages wired down:                        151002.
Pages purgeable:                           9120.
"Translation faults":                 912345678.
Pages copy-on-write:                   22334455.
Pages zero filled:                    412345678.
Pages reactivated:                      1234567.
Pages purged:                            345678.
File-backed pages:                       610234.
Anonymous pages:                         310444.
Pages stored in compressor:              210345.
Pages occupied by compressor:             80123.
Decompressions:                         1234567.
Compressions:                           2345678.
Pageins:                               34567890.
Pageouts:                                 12345.
Swapins:                                      0.
Swapouts:                                     0.
"""


@pytest.mark.parametrize(
    ("level", "text", "expected"),
    [
        ("1\n", VM_STAT.format(free=500000), ("normal", 500000 * 16384)),
        # Just after a large read: low free pages, a full file cache. Cache is never counted.
        ("1\n", VM_STAT.format(free=4100), ("normal", 4100 * 16384)),
        ("2\n", VM_STAT.format(free=4100), ("warn", 4100 * 16384)),
        ("4\n", VM_STAT.format(free=4100), ("critical", 4100 * 16384)),
        ("3\n", VM_STAT.format(free=4100), ("unknown", None)),
        ("x\n", VM_STAT.format(free=4100), ("unknown", None)),
        ("1\n", VM_STAT.replace("Pages free", "Pages idle"), ("unknown", None)),
        ("1\n", VM_STAT.format(free="n/a"), ("unknown", None)),
        ("1\n", VM_STAT.format(free=4100).split("\n", 1)[1], ("unknown", None)),
        ("1\n", "", ("unknown", None)),
    ],
)
def test_memory_counts_free_pages_only(monkeypatch, level, text, expected):
    replies = {"sysctl": level, "vm_stat": text}
    monkeypatch.setattr(node, "run_command", lambda argv: replies[argv[0]])
    assert node.memory() == expected


def test_reserve_is_subtracted_and_never_goes_below_zero(mac, monkeypatch):
    replies = {"sysctl": "1\n", "vm_stat": VM_STAT.format(free=4100), "ps": ""}
    monkeypatch.setattr(node, "run_command", lambda argv: replies[argv[0]])
    for reserve, expected in ((1000, 4100 * 16384 - 1000), (4100 * 16384 + 1, 0)):
        mac.args.reserve_bytes = reserve
        assert node.observe(mac.args, Comfy(), [])["available_bytes"] == expected


def test_helper_is_pinned_by_its_lf_bytes():
    """The Mac's copy is pinned by SHA-256, so a Windows checkout must not add CR bytes."""
    root = HELPER_SOURCE.parents[2]
    name = HELPER_SOURCE.relative_to(root).as_posix()

    def git(*argv: str) -> bytes:
        return subprocess.run(["git", *argv], cwd=root, capture_output=True, check=True).stdout

    blob = git("cat-file", "blob", f":{name}")
    assert blob and b"\r" not in blob
    attributes = git("check-attr", "text", "eol", "--", name).decode().splitlines()
    assert attributes == [f"{name}: text: set", f"{name}: eol: lf"]
    body = HELPER_SOURCE.read_bytes()
    assert b"\r" not in body
    assert node.self_sha256() == sha256(body)
