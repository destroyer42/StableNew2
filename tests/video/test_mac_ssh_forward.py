"""150H. SSH connector and Mac helper against a fake ssh process and a fake ComfyUI. No device."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol

import pytest

from src.video.mac_ssh_forward import (
    HELPER_SOURCE,
    MacSettings,
    MacSshForward,
    _launch_on_loopback,
    check,
    peer_sha256,
    ssh_argv,
)
from src.video.serial_attempt_binding import FIXTURE_WORKFLOW
from src.video.serial_mac_forward import MacApproval, MacLinkHold
from src.video.serial_result_contract import canonical_bytes, sha256
from src.video.video_adapter_contract import reviewed_models
from tests.helpers.serial_pilot import PNG
from tests.video.test_video_adapter_contract import GOLDEN_GRAPH
from tools.mac_node import stablenew_mac_node as node

FAKE_SSH = Path(__file__).resolve().parents[1] / "helpers" / "mac_fake_ssh.py"
FOLDERS = {"diffusion_model": "diffusion_models", "text_encoder": "text_encoders", "vae": "vae"}
VM_STAT = (
    "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
    "Pages free:                              100000.\n"
    "Pages speculative:                         5000.\n"
)
GRAPH = canonical_bytes(
    {
        "7": {"class_type": "LoadImage", "inputs": {"image": "prepared.png"}},
        "11": {"class_type": "SaveImage", "inputs": {"filename_prefix": "stablenew/wan22_x"}},
    }
)


class MacDispatchForward(Protocol):
    """Repeated from package 150F until it merges; do not import from the patch."""

    def observe(self, *, deadline: float): ...

    def open_read(self, channel_id, prompt_id, *, frame, limit, deadline): ...

    def submit(self, channel_id, *, graph, prepared, deadline) -> bytes: ...


class FakeComfy(BaseHTTPRequestHandler):
    state: dict

    def log_message(self, *_):
        pass

    def _send(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        s = self.state
        if self.path == "/system_stats":
            return self._send(s["system_stats"])
        if self.path.startswith("/object_info/"):
            name = self.path.rsplit("/", 1)[1]
            if name in s["missing_nodes"]:
                return self._send({})
            choices = []
            if name == "LoadImage":  # the real node lists the input folder
                choices = sorted(p.name for p in (s["root"] / "input").iterdir())
            return self._send({name: {"input": {"required": {"image": [choices]}}}})
        if self.path == "/queue":
            return self._send({"queue_running": s["running"], "queue_pending": s["pending"]})
        if self.path.startswith("/history/"):
            pid = self.path.rsplit("/", 1)[1]
            return self._send({pid: s["history"][pid]} if pid in s["history"] else {})
        self._send({}, 404)

    def do_POST(self):  # noqa: N802
        s = self.state
        body = self.rfile.read(int(self.headers["Content-Length"]))
        s["posts"].append(self.path)
        if self.path == "/upload/image":
            part = body.split(b'filename="prepared.png"', 1)[1].split(b"\r\n\r\n", 1)[1]
            boundary = body.split(b"\r\n", 1)[0]
            (s["root"] / "input" / "prepared.png").write_bytes(part.split(b"\r\n" + boundary)[0])
            return self._send({"name": "prepared.png", "subfolder": "", "type": "input"})
        if self.path == "/prompt":
            graph = json.loads(body)["prompt"]
            s["pending"].append([0, "p1", graph, {}, ["11"]])
            return self._send({"prompt_id": "p1", "number": 0, "node_errors": {}})
        self._send({}, 404)


def finish(env, frames=2, subfolder="stablenew"):
    item = env.comfy["pending"].pop()
    images = []
    for i in range(1, frames + 1):
        name = f"wan22_x_{i:05d}_.png"
        (env.root / "output" / "stablenew" / name).write_bytes(PNG + bytes([i]))
        images.append({"type": "output", "filename": name, "subfolder": subfolder})
    env.comfy["history"]["p1"] = {
        "prompt": item,
        "outputs": {"11": {"images": images}},
        "status": {"status_str": "success", "completed": True, "messages": []},
    }


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "comfy"
    for sub in ("input", "output/stablenew", *(f"models/{f}" for f in FOLDERS.values())):
        (root / sub).mkdir(parents=True)
    cache = tmp_path / "hash-cache.json"
    seeded = {}
    for model in reviewed_models(FIXTURE_WORKFLOW):
        path = root / "models" / FOLDERS[model.role] / model.file
        path.write_bytes(model.file.encode())
        # Trusted helper cache: the reviewed digest for exactly this path/size/mtime/inode.
        seeded[node._key(str(path))] = model.sha256
    cache.write_text(json.dumps(seeded), encoding="utf-8")
    comfy = {
        "root": root,
        "running": [],
        "pending": [],
        "history": {},
        "posts": [],
        "missing_nodes": [],
        "system_stats": {
            "system": {
                "comfyui_version": "0.3.x",
                "python_version": "3.12",
                "pytorch_version": "2.x",
                "argv": ["main.py", "--listen", "127.0.0.1", "--port", "8188"],
            },
            "devices": [{"type": "mps"}],
        },
    }
    handler = type("Handler", (FakeComfy,), {"state": comfy})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    known = tmp_path / "known_hosts"
    known.write_text(
        "macpilot.test ssh-ed25519 " + base64.b64encode(b"pinned-key").decode() + "\n",
        encoding="ascii",
    )
    key = tmp_path / "id_pilot"
    key.write_text("not a real key", encoding="ascii")
    settings = MacSettings(
        "macpilot.test",
        "pilot",
        22,
        str(key),
        str(known),
        "/usr/bin/python3",
        "/opt/stablenew/stablenew_mac_node.py",
        "/opt/comfy",
        port,
        port,
        1024,
        "/opt/stablenew/cache.json",
        ("ollama",),
    )
    state = {
        "comfy_root": str(root),
        "cache": str(cache),
        "sysctl": "1\n",
        "vm_stat": VM_STAT,
        "ps": "/sbin/launchd\n/usr/bin/zsh\n",
        "fault": None,
    }
    state_file = tmp_path / "ssh-state.json"
    spawned = []
    procs = []

    def spawn(argv):
        state_file.write_text(json.dumps(state), encoding="utf-8")
        spawned.append(argv)
        proc = subprocess.Popen(
            [sys.executable, str(FAKE_SSH), str(state_file), *argv],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        procs.append(proc)
        return proc

    clock_offset = [0.0]
    ns = SimpleNamespace(
        root=root,
        comfy=comfy,
        settings=settings,
        state=state,
        spawned=spawned,
        procs=procs,
        offset=clock_offset,
    )
    ns.new = lambda **kw: MacSshForward(
        settings, spawn=spawn, clock=lambda: time.monotonic() + clock_offset[0], **kw
    )
    yield ns
    for proc in procs:
        if proc.poll() is None:
            proc.kill()
        proc.wait(5)
    server.shutdown()
    server.server_close()


def approval(obs, minimum=1024):
    return MacApproval(
        obs.peer_sha256,
        obs.listener[1],
        obs.destination[1],
        obs.runtime_sha256,
        obs.node_schema_sha256,
        obs.sampler_sha256,
        minimum,
    )


def observe(link):
    start = link._clock()
    return start, link.observe(deadline=start + 5.0)


def test_ssh_argv_is_strict_loopback_and_quoted(env):
    argv = ssh_argv(env.settings, "chan")
    assert argv[:3] == ["C:/Windows/System32/OpenSSH/ssh.exe", "-F", "none"]
    for option in (
        "BatchMode=yes",
        "StrictHostKeyChecking=yes",
        f"UserKnownHostsFile={env.settings.known_hosts_file}",
        "IdentitiesOnly=yes",
        "IdentityAgent=none",
        "PasswordAuthentication=no",
        "ForwardAgent=no",
        "ExitOnForwardFailure=yes",
        "ProxyCommand=none",
    ):
        assert option in argv
    port = env.settings.comfy_port
    assert argv[argv.index("-L") + 1] == f"127.0.0.1:{port}:127.0.0.1:{port}"
    assert "-A" not in argv and "-R" not in argv and "-D" not in argv
    assert argv[-1].startswith("/usr/bin/python3 /opt/stablenew/stablenew_mac_node.py serve")


def test_settings_have_no_defaults_and_refuse_unsafe_values(env, tmp_path):
    with pytest.raises(ValueError):
        replace(env.settings, host="mac pilot; rm")
    with pytest.raises(ValueError):
        replace(env.settings, comfy_root="/opt/../etc")
    with pytest.raises(ValueError):
        replace(env.settings, key_file=str(tmp_path / "missing"))
    partial = tmp_path / "settings.json"
    partial.write_text(json.dumps({"host": "macpilot.test"}), encoding="utf-8")
    with pytest.raises(ValueError, match="need exactly"):
        MacSettings.load(partial)


def test_peer_pin_needs_exactly_one_key(env, tmp_path):
    assert peer_sha256(env.settings.known_hosts_file) == sha256(b"pinned-key")
    two = tmp_path / "two"
    line = Path(env.settings.known_hosts_file).read_text(encoding="ascii")
    two.write_text(line + line, encoding="ascii")
    with pytest.raises(ValueError):
        peer_sha256(two)


def test_fresh_observation_verifies_against_operator_pins(env):
    link: MacDispatchForward = env.new()
    with link:
        start, obs = observe(link)
        obs.verify(approval(obs), start, link._clock())
        assert obs.models == reviewed_models(FIXTURE_WORKFLOW)
        assert obs.available_bytes == 100000 * 16384 - 1024
        assert obs.sampler_sha256 == sha256(HELPER_SOURCE.read_bytes())
        with pytest.raises(MacLinkHold):  # Rob's minimum, not the peer's word
            obs.verify(approval(obs, obs.available_bytes + 1), start, link._clock())
        _, again = observe(link)
        assert again.channel_id == obs.channel_id
    assert len(env.spawned) == 1


def test_wrong_host_key_holds_and_never_reconnects(env):
    env.state["fault"] = "hostkey"
    link = env.new()
    for _ in range(2):
        with pytest.raises(MacLinkHold):
            observe(link)
    assert len(env.spawned) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"running": [[0, "other", {}, {}, []]]},
        {"ps": "/Applications/Ollama.app/Contents/MacOS/ollama\n"},
        {"sysctl": "2\n"},
        {"vm_stat": "garbled"},
    ],
)
def test_busy_or_unproven_mac_holds(env, change):
    with env.new() as link:
        start, obs = observe(link)
        pins = approval(obs)
    for key, value in change.items():
        (env.comfy if key == "running" else env.state)[key] = value
    with env.new() as link:
        start, obs = observe(link)
        with pytest.raises(MacLinkHold, match="busy or unified memory"):
            obs.verify(pins, start, link._clock())


def test_changed_model_file_holds_until_rehashed_and_then_still_holds(env):
    model = reviewed_models(FIXTURE_WORKFLOW)[0]
    path = env.root / "models" / FOLDERS[model.role] / model.file
    path.write_bytes(b"replaced")
    with env.new() as link:
        start, obs = observe(link)
        assert obs.models[0].sha256 == ""
        with pytest.raises(MacLinkHold, match="model files"):
            obs.verify(approval(obs), start, link._clock())
        link.hash_models(timeout=30)
        _, obs = observe(link)
        assert obs.models[0].sha256 == sha256(b"replaced") != model.sha256


def test_one_submit_with_acknowledgement_from_comfy_state(env):
    with env.new() as link:
        _, obs = observe(link)
        raw = link.submit(obs.channel_id, graph=GRAPH, prepared=PNG, deadline=link._clock() + 5)
        assert json.loads(raw) == {
            "prompt_id": "p1",
            "request_sha256": sha256(GRAPH),
            "prepared_input_sha256": sha256(PNG),
        }
        with pytest.raises(MacLinkHold, match="Second submit"):
            link.submit(obs.channel_id, graph=GRAPH, prepared=PNG, deadline=link._clock() + 5)
    assert env.comfy["posts"] == ["/upload/image", "/prompt"]


def test_own_upload_does_not_change_the_node_pin(env):
    assert set(node.NODE_CLASSES) == {n["class_type"] for n in GOLDEN_GRAPH.values()}
    with env.new() as link:
        _, before = observe(link)
        link.submit(before.channel_id, graph=GRAPH, prepared=PNG, deadline=link._clock() + 5)
        assert (env.root / "input" / "prepared.png").is_file()
        _, after = observe(link)
        assert after.node_schema_sha256 == before.node_schema_sha256
        env.comfy["missing_nodes"].append("Wan22ImageToVideoLatent")
        with pytest.raises(MacLinkHold, match="refused"):
            observe(link)


def test_submit_on_another_channel_is_refused(env):
    with env.new() as link:
        observe(link)
        with pytest.raises(MacLinkHold):
            link.submit("other", graph=GRAPH, prepared=PNG, deadline=link._clock() + 5)
    assert env.comfy["posts"] == []


def test_late_acknowledgement_holds_and_is_never_resent(env):
    link = env.new()
    original = link._http

    def slow(*args):
        result = original(*args)
        env.offset[0] += 10.0
        return result

    link._http = slow
    with link:
        _, obs = observe(link)
        with pytest.raises(MacLinkHold):
            link.submit(obs.channel_id, graph=GRAPH, prepared=PNG, deadline=link._clock() + 5)
        with pytest.raises(MacLinkHold):
            link.submit(obs.channel_id, graph=GRAPH, prepared=PNG, deadline=link._clock() + 5)
    assert env.comfy["posts"].count("/prompt") == 1


def read(link, channel, frame=None, limit=4096):
    with link.open_read(
        channel, "p1", frame=frame, limit=limit, deadline=link._clock() + 5
    ) as body:
        buffer = bytearray(limit)
        size = body.readinto(memoryview(buffer), deadline=0)
        return bytes(buffer[:size])


def test_pending_receipt_frames_and_output_only_reads(env):
    with env.new() as link:
        _, obs = observe(link)
        link.submit(obs.channel_id, graph=GRAPH, prepared=PNG, deadline=link._clock() + 5)
        assert json.loads(read(link, obs.channel_id))["status"] == "pending"
        finish(env)
        receipt = json.loads(read(link, obs.channel_id))
        assert receipt["status"] == "succeeded"
        assert set(receipt) == {
            "prompt_id",
            "request_sha256",
            "prepared_input_sha256",
            "status",
            "frames",
        }
        name = "stablenew/wan22_x_00001_.png"
        assert receipt["frames"]["sha256"][name] == sha256(PNG + b"\x01")
        assert read(link, obs.channel_id, frame=name) == PNG + b"\x01"
        with pytest.raises(MacLinkHold, match="refused"):
            read(link, obs.channel_id, frame="../models/vae/wan2.2_vae.safetensors")
        with pytest.raises(MacLinkHold, match="refused"):
            read(link, obs.channel_id, frame=name, limit=8)
        observe(link)  # a clean refusal keeps the channel
    assert len(env.spawned) == 1


def test_output_escape_in_history_is_refused(env):
    with env.new() as link:
        _, obs = observe(link)
        link.submit(obs.channel_id, graph=GRAPH, prepared=PNG, deadline=link._clock() + 5)
        finish(env, subfolder="../input")
        with pytest.raises(MacLinkHold, match="refused"):
            read(link, obs.channel_id)


@pytest.mark.parametrize("fault", ["truncate", "drop", "oversize"])
def test_dropped_truncated_or_oversized_answer_breaks_the_channel(env, fault):
    env.state.update(fault=fault, after=2)
    link = env.new()
    _, obs = observe(link)
    with pytest.raises(MacLinkHold):
        read(link, obs.channel_id)
    for _ in range(2):
        with pytest.raises(MacLinkHold):
            observe(link)
    link.close()
    assert len(env.spawned) == 1


def test_process_exit_between_calls_holds(env):
    link = env.new()
    observe(link)
    env.procs[0].kill()
    env.procs[0].wait(5)
    with pytest.raises(MacLinkHold):
        observe(link)
    with pytest.raises(MacLinkHold):
        observe(link)
    assert len(env.spawned) == 1


def test_check_prints_lines_proposes_pins_and_never_submits(env):
    lines = []
    assert check(env.settings, out=lines.append, forward=env.new()) is True
    text = "\n".join(lines)
    assert "FAIL" not in text and "PASS ComfyUI device is mps" in text
    assert f"peer_sha256={sha256(b'pinned-key')}" in text
    assert "minimum_available_bytes=<Rob chooses" in text
    assert env.comfy["posts"] == []

    env.state["fault"] = "hostkey"
    lines.clear()
    assert check(env.settings, out=lines.append, forward=env.new()) is False
    assert lines[0].startswith("FAIL connection")


def test_launch_address_and_memory_parsing():
    assert _launch_on_loopback(["main.py"])
    assert _launch_on_loopback(["main.py", "--listen", "127.0.0.1"])
    assert not _launch_on_loopback(["main.py", "--listen"])
    assert not _launch_on_loopback(["main.py", "--listen", "0.0.0.0"])
    assert not _launch_on_loopback(None)
    replies = {"sysctl": "4\n", "vm_stat": VM_STAT}
    original = node.run_command
    node.run_command = lambda argv: replies[argv[0]]
    try:
        assert node.memory() == ("critical", 100000 * 16384)
    finally:
        node.run_command = original
