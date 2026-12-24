"""Mac helper file on its own: cache key, memory reading, file bytes. No device, no network."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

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
