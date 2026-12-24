"""VIDEO-ADAPT-150H: SSH connector to the Mac pilot. Off by default; built per dispatch or read pass.

One ``MacSshForward`` is one Windows OpenSSH process: strict host-key check
against a pinned known_hosts file, one dedicated key, BatchMode, no agent,
password or config file, and exactly one loopback forward
(PC 127.0.0.1:listener -> Mac 127.0.0.1:ComfyUI). The same process starts
``tools/mac_node/stablenew_mac_node.py serve`` on the Mac, which answers
observations, acknowledgement digests, bounded receipts and frames on stdio.
Any drop, timeout, oversize or truncation breaks the channel for good: every
later call holds. It never reconnects and submits at most once.

``python -m src.video.mac_ssh_forward check --settings <file>`` is read-only;
``key-line`` prints the restricted authorized_keys line and contacts nothing.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import re
import secrets
import shlex
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.utils.thread_registry import get_thread_registry
from src.video.serial_attempt_binding import FIXTURE_WORKFLOW
from src.video.serial_mac_forward import (
    OBSERVATION_SECONDS,
    MacLinkHold,
    MacObservation,
    MacUnreachable,
)
from src.video.video_adapter_contract import ModelAsset, reviewed_models

SSH_EXE = "C:/Windows/System32/OpenSSH/ssh.exe"
HELPER_SOURCE = Path(__file__).resolve().parents[2] / "tools" / "mac_node" / "stablenew_mac_node.py"
OUTPUT_NODE = "11"
MAX_HEADER = 4096
MAX_OBSERVATION = 64 * 1024
MAX_ACK = 1024
MAX_BUFFER = 9 * 1024 * 1024
_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
_USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
_REMOTE_PATH = re.compile(r"/[A-Za-z0-9_./-]{1,400}")
_PROC = re.compile(r"[A-Za-z0-9 ._-]{1,64}")


@dataclass(frozen=True)
class MacSettings:
    """Rob's local settings file. Every value is required; nothing is guessed or defaulted."""

    host: str
    user: str
    ssh_port: int
    key_file: str
    known_hosts_file: str
    remote_python: str
    helper_path: str
    comfy_root: str
    comfy_port: int
    listener_port: int
    reserve_bytes: int
    cache_path: str
    inference_processes: tuple[str, ...]

    def __post_init__(self) -> None:
        ports = (self.ssh_port, self.comfy_port, self.listener_port)
        remote = (self.remote_python, self.helper_path, self.comfy_root, self.cache_path)
        if (
            not _HOST.fullmatch(self.host)
            or not _USER.fullmatch(self.user)
            or any(type(p) is not int or not 1 <= p <= 65535 for p in ports)
            or not all(isinstance(p, str) and _REMOTE_PATH.fullmatch(p) for p in remote)
            or any(".." in p.split("/") for p in remote)
            or type(self.reserve_bytes) is not int
            or self.reserve_bytes < 0
            or not all(isinstance(n, str) and _PROC.fullmatch(n) for n in self.inference_processes)
            or not Path(self.key_file).is_file()
            or not Path(self.known_hosts_file).is_file()
        ):
            raise ValueError("Incomplete or unsafe Mac settings")

    @classmethod
    def load(cls, path: str | Path) -> MacSettings:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        fields = set(cls.__dataclass_fields__)
        if type(data) is not dict or set(data) != fields:
            raise ValueError(f"Mac settings need exactly: {', '.join(sorted(fields))}")
        data["inference_processes"] = tuple(data["inference_processes"])
        return cls(**data)


def peer_sha256(known_hosts_file: str | Path) -> str:
    """Digest of the single pinned host key blob. Exactly one key line is allowed."""
    lines = [
        line.split()
        for line in Path(known_hosts_file).read_text(encoding="ascii").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if len(lines) != 1 or len(lines[0]) < 3 or lines[0][0].startswith("@"):
        raise ValueError("Expected exactly one pinned host key")
    return hashlib.sha256(base64.b64decode(lines[0][2], validate=True)).hexdigest()


def ssh_argv(settings: MacSettings, channel: str, ssh: str = SSH_EXE) -> list[str]:
    options = {
        "BatchMode": "yes",
        "StrictHostKeyChecking": "yes",
        "UserKnownHostsFile": settings.known_hosts_file,
        "GlobalKnownHostsFile": settings.known_hosts_file,
        "CheckHostIP": "no",
        "UpdateHostKeys": "no",
        "IdentitiesOnly": "yes",
        "IdentityAgent": "none",
        "PubkeyAuthentication": "yes",
        "PasswordAuthentication": "no",
        "KbdInteractiveAuthentication": "no",
        "ForwardAgent": "no",
        "ForwardX11": "no",
        "ProxyCommand": "none",
        "ProxyJump": "none",
        "ControlMaster": "no",
        "ControlPath": "none",
        "ExitOnForwardFailure": "yes",
        "ConnectTimeout": "5",
        "ServerAliveInterval": "2",
        "ServerAliveCountMax": "2",
        "LogLevel": "ERROR",
    }
    remote = _helper_command(settings, ["serve", "--channel", channel])
    argv = [ssh, "-F", "none", "-T", "-i", settings.key_file, "-p", str(settings.ssh_port)]
    for key, value in options.items():
        argv += ["-o", f"{key}={value}"]
    forward = f"127.0.0.1:{settings.listener_port}:127.0.0.1:{settings.comfy_port}"
    argv += ["-L", forward, "-l", settings.user, settings.host, shlex.join(remote)]
    return argv


def authorized_key_line(settings: MacSettings, public_key: str) -> str:
    """The Mac's authorized_keys line: this key can start the helper and open one forward, no more."""
    parts = public_key.split()
    if (
        len(parts) < 2
        or parts[0] != "ssh-ed25519"
        or not re.fullmatch(r"[A-Za-z0-9+/=]+", parts[1])
    ):
        raise ValueError("Expected an ssh-ed25519 public key")
    command = shlex.join(_helper_command(settings, ["forced"]))
    return (
        f'restrict,port-forwarding,permitopen="127.0.0.1:{settings.comfy_port}",'
        f'permitlisten="127.0.0.1:1",command="{command}" {parts[0]} {parts[1]} stablenew-pilot'
    )


def _helper_command(settings: MacSettings, start: list[str]) -> list[str]:
    remote = [
        settings.remote_python,
        settings.helper_path,
        *start,
        "--comfy-root",
        settings.comfy_root,
        "--comfy-port",
        str(settings.comfy_port),
        "--reserve-bytes",
        str(settings.reserve_bytes),
        "--cache",
        settings.cache_path,
    ]
    for name in settings.inference_processes:
        remote += ["--inference-process", name]
    return remote


class _Pipe:
    """Bounded reader for the helper's stdout with deadlines (Windows pipes cannot poll)."""

    def __init__(self, stream: Any) -> None:
        self._data = bytearray()
        self._eof = False
        self._cond = threading.Condition()
        # Not a daemon: it ends at EOF, which close() forces by ending the ssh process.
        get_thread_registry().spawn(
            self._pump, args=(stream,), name="MacSshPipe", purpose="Mac pilot helper stdout"
        )

    def _pump(self, stream: Any) -> None:
        try:
            while True:
                chunk = stream.read1(65536)
                with self._cond:
                    if not chunk or len(self._data) + len(chunk) > MAX_BUFFER:
                        break
                    self._data += chunk
                    self._cond.notify_all()
        except (OSError, ValueError):
            pass
        with self._cond:
            self._eof = True
            self._cond.notify_all()

    def _wait(self, ready: Callable[[], bool], deadline: float, clock: Callable[[], float]) -> None:
        with self._cond:
            while not ready():
                if self._eof:
                    raise EOFError("Mac channel closed")
                left = deadline - clock()
                if left <= 0:
                    raise TimeoutError("Mac channel timed out")
                self._cond.wait(min(left, 0.25))

    def line(self, limit: int, deadline: float, clock: Callable[[], float]) -> bytes:
        def ready() -> bool:
            if len(self._data) > limit and b"\n" not in self._data[: limit + 1]:
                raise ValueError("Mac header too long")
            return b"\n" in self._data

        self._wait(ready, deadline, clock)
        with self._cond:
            end = self._data.index(b"\n") + 1
            out = bytes(self._data[:end])
            del self._data[:end]
            return out

    def exact(self, size: int, deadline: float, clock: Callable[[], float]) -> bytes:
        self._wait(lambda: len(self._data) >= size, deadline, clock)
        with self._cond:
            out = bytes(self._data[:size])
            del self._data[:size]
            return out


class _Body:
    def __init__(self, body: bytes) -> None:
        self._body = memoryview(body)

    def readinto(self, buffer: memoryview, *, deadline: float) -> int:
        size = min(len(buffer), len(self._body))
        buffer[:size] = self._body[:size]
        self._body = self._body[size:]
        return size


def _loopback_http(port: int) -> Callable[..., tuple[int, bytes]]:
    """http.client never follows redirects or reads proxy settings."""

    def request(
        method: str, path: str, body: bytes, headers: dict[str, str], timeout: float, limit: int
    ) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=max(timeout, 0.05))
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError("ComfyUI answer exceeded bound")
            return response.status, data
        finally:
            conn.close()

    return request


class MacSshForward:
    """MacDispatchForward over one SSH process. Construct only from Rob's settings."""

    def __init__(
        self,
        settings: MacSettings,
        *,
        spawn: Callable[[list[str]], Any] | None = None,
        http: Callable[..., tuple[int, bytes]] | None = None,
        clock: Callable[[], float] = time.monotonic,
        ssh: str = SSH_EXE,
    ) -> None:
        self._settings = settings
        self._peer = peer_sha256(settings.known_hosts_file)
        self._spawn = spawn or (
            lambda argv: subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            )
        )
        self._http = http or _loopback_http(settings.listener_port)
        self._clock = clock
        self._ssh = ssh
        self._channel = secrets.token_hex(16)
        self._proc: Any = None
        self._pipe: Any = None
        self._opened = False
        self._broken = False
        self._submitted = False
        self._lock = threading.Lock()
        self.last_raw: dict[str, Any] | None = None

    # Channel lifecycle -------------------------------------------------
    def _fail(self, reason: str, kind: type[MacLinkHold] = MacLinkHold) -> MacLinkHold:
        self._broken = True
        self.close()
        return kind(reason)

    def _ensure(self, deadline: float) -> None:
        if self._broken:
            raise MacLinkHold("Mac channel lost; no reconnection within an attempt")
        if self._opened:
            if self._proc.poll() is not None:
                raise self._fail("Mac channel dropped", MacUnreachable)
            return
        self._opened = True
        try:
            self._proc = self._spawn(ssh_argv(self._settings, self._channel, self._ssh))
            self._pipe = _Pipe(self._proc.stdout)
            hello = json.loads(self._pipe.line(MAX_HEADER, deadline, self._clock))
        except (OSError, ValueError, EOFError, TimeoutError):
            raise self._fail(
                "Mac connection refused, host key mismatch or timeout", MacUnreachable
            ) from None
        if hello != {"channel": self._channel, "ok": True, "length": 0, "hello": True}:
            raise self._fail("Unexpected Mac helper greeting")

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if self._opened:
            self._broken = True

    def __enter__(self) -> MacSshForward:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _call(self, request: dict[str, Any], limit: int, deadline: float) -> bytes:
        with self._lock:
            self._ensure(deadline)
            try:
                line = json.dumps({**request, "channel": self._channel, "limit": limit})
                self._proc.stdin.write(line.encode("utf-8") + b"\n")
                self._proc.stdin.flush()
                header = json.loads(self._pipe.line(MAX_HEADER, deadline, self._clock))
                if type(header) is not dict or header.get("channel") != self._channel:
                    raise ValueError("channel")
                if header.get("ok") is not True:
                    # A clean helper refusal: the stream is still aligned, but this call holds.
                    raise MacLinkHold("Mac helper refused the request")
                size = header.get("length")
                if (
                    type(size) is not int
                    or not 0 <= size <= limit
                    or set(header)
                    != {
                        "channel",
                        "ok",
                        "length",
                    }
                ):
                    raise ValueError("bound")
                body: bytes = self._pipe.exact(size, deadline, self._clock)
            except MacLinkHold:
                raise
            except (OSError, ValueError, EOFError, TimeoutError):
                raise self._fail(
                    "Mac channel dropped, truncated or oversized", MacUnreachable
                ) from None
            if self._clock() >= deadline:
                raise self._fail("Mac answer arrived after its deadline", MacUnreachable)
            return body

    # MacForward ---------------------------------------------------------
    def observe(self, *, deadline: float) -> MacObservation:
        started = self._clock()
        wanted = [[m.role, m.file] for m in reviewed_models(FIXTURE_WORKFLOW)]
        raw = self._call({"op": "observe", "models": wanted}, MAX_OBSERVATION, deadline)
        try:
            data = json.loads(raw)
            self.last_raw = data
            models = tuple(
                ModelAsset(role, name, value or "") for role, name, value in data["models"]
            )
            return MacObservation(
                started,
                self._channel,
                "mac_pilot",
                self._peer,
                True,  # StrictHostKeyChecking=yes, pinned file, BatchMode: no other way to connect
                ("127.0.0.1", self._settings.listener_port),
                ("127.0.0.1", self._settings.comfy_port),
                data["runtime_sha256"],
                data["device"],
                models,
                data["node_schema_sha256"],
                data["sampler_sha256"],
                data["pressure"],
                data["available_bytes"],
                data["render_idle"] is True,
                data["inference_idle"] is True,
            )
        except (ValueError, TypeError, KeyError):
            raise self._fail("Malformed Mac observation") from None

    def _own(self, channel_id: str) -> None:
        if channel_id != self._channel or self._broken:
            raise MacLinkHold("Mac forward changed")

    @contextmanager
    def open_read(
        self, channel_id: str, prompt_id: str, *, frame: str | None, limit: int, deadline: float
    ) -> Iterator[_Body]:
        self._own(channel_id)
        request: dict[str, Any] = {"prompt_id": prompt_id, "node_id": OUTPUT_NODE}
        if frame is None:
            request["op"] = "receipt"
        else:
            request.update(op="frame", name=frame)
        yield _Body(self._call(request, limit, deadline))

    # MacDispatchForward -------------------------------------------------
    def submit(self, channel_id: str, *, graph: bytes, prepared: bytes, deadline: float) -> bytes:
        self._own(channel_id)
        if self._submitted:
            raise MacLinkHold("Second submit refused")
        self._submitted = True
        with self._lock:
            self._ensure(deadline)
        try:
            if self._post_upload(prepared, deadline) != {
                "name": "prepared.png",
                "subfolder": "",
                "type": "input",
            }:
                raise ValueError("upload")
            body = b'{"client_id":"' + self._channel.encode() + b'","prompt":' + graph + b"}"
            status, raw = self._http(
                "POST",
                "/prompt",
                body,
                {"Content-Type": "application/json"},
                deadline - self._clock(),
                MAX_ACK * 16,
            )
            answer = json.loads(raw)
            prompt_id = answer["prompt_id"]
            if status != 200 or answer.get("node_errors") or not isinstance(prompt_id, str):
                raise ValueError("prompt")
        except (OSError, ValueError, TypeError, KeyError):
            # Outcome unknown after the POST began: the attempt stays pending, never resent.
            raise self._fail("Mac submission outcome unknown") from None
        self._own(channel_id)
        return self._call({"op": "entry", "prompt_id": prompt_id}, MAX_ACK, deadline)

    def _post_upload(self, prepared: bytes, deadline: float) -> Any:
        boundary = secrets.token_hex(16)
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="prepared.png"'
            "\r\nContent-Type: image/png\r\n\r\n".encode()
            + prepared
            + b"\r\n",
            f'--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n'.encode(),
            f'--{boundary}\r\nContent-Disposition: form-data; name="type"\r\n\r\ninput\r\n'.encode(),
            f"--{boundary}--\r\n".encode(),
        ]
        status, raw = self._http(
            "POST",
            "/upload/image",
            b"".join(parts),
            {"Content-Type": f"multipart/form-data; boundary={boundary}"},
            deadline - self._clock(),
            MAX_ACK,
        )
        if status != 200:
            raise ValueError("upload")
        return json.loads(raw)

    # Setup only ---------------------------------------------------------
    def hash_models(self, *, timeout: float) -> None:
        """Slow first-time hashing on the Mac, outside any observation window."""
        wanted = [[m.role, m.file] for m in reviewed_models(FIXTURE_WORKFLOW)]
        self._call({"op": "hash_models", "models": wanted}, MAX_ACK, self._clock() + timeout)


def _launch_on_loopback(argv: object) -> bool:
    if not isinstance(argv, list) or "--listen" not in argv:
        return isinstance(argv, list)  # ComfyUI's default listen address is 127.0.0.1
    index = argv.index("--listen")
    return index + 1 < len(argv) and argv[index + 1] == "127.0.0.1"


def check(
    settings: MacSettings,
    *,
    out: Callable[[str], None] = print,
    forward: MacSshForward | None = None,
    hash_timeout: float = 1800.0,
) -> bool:
    """Read-only: connect, print one PASS/FAIL line per requirement, propose pins. Never submits."""
    link = forward or MacSshForward(settings)
    lines: list[tuple[bool, str]] = []
    try:
        try:
            link.hash_models(timeout=hash_timeout)
            start = link._clock()
            obs = link.observe(deadline=start + OBSERVATION_SECONDS)
            elapsed = link._clock() - start
        except MacLinkHold as exc:
            out(f"FAIL connection: {exc}")
            return False
        raw = link.last_raw or {}
        reviewed = {m.role: m for m in reviewed_models(FIXTURE_WORKFLOW)}
        helper_ok = (
            HELPER_SOURCE.is_file()
            and obs.sampler_sha256 == hashlib.sha256(HELPER_SOURCE.read_bytes()).hexdigest()
        )
        lines += [
            (True, "ssh: connected with the pinned host key and the key file only"),
            (helper_ok, "helper on the Mac is the same file as tools/mac_node in this checkout"),
            (elapsed < OBSERVATION_SECONDS, f"observation took {elapsed:.2f} s (limit 5 s)"),
            (obs.device == "mps", f"ComfyUI device is mps (saw {obs.device!r})"),
            (
                _launch_on_loopback((raw.get("runtime") or {}).get("argv")),
                "ComfyUI listens on 127.0.0.1 only",
            ),
        ]
        for model in obs.models:
            good = model == reviewed.get(model.role)
            lines.append((good, f"model {model.role} {model.file} matches the reviewed hash"))
        lines += [
            (obs.pressure == "normal", f"memory pressure is normal (saw {obs.pressure})"),
            (
                type(obs.available_bytes) is int,
                f"free memory now: {obs.available_bytes} bytes (macOS 'Pages free' minus your "
                "reserve; macOS keeps this low on purpose, most of all right after hashing)",
            ),
            (obs.render_idle, "ComfyUI queue is empty"),
            (obs.inference_idle, "no listed local AI model process is running"),
        ]
        for good, text in lines:
            out(f"{'PASS' if good else 'FAIL'} {text}")
        out("Proposed MacApproval values (Rob confirms them; the Mac never approves itself):")
        out(f"  peer_sha256={obs.peer_sha256}")
        out(f"  listener_port={settings.listener_port}")
        out(f"  destination_port={settings.comfy_port}")
        out(f"  runtime_sha256={obs.runtime_sha256}")
        out(f"  node_schema_sha256={obs.node_schema_sha256}")
        out(f"  sampler_sha256={obs.sampler_sha256}")
        out(f"  minimum_available_bytes=<Rob chooses; available now {obs.available_bytes}>")
        return all(good for good, _ in lines)
    finally:
        link.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Mac pilot connection check")
    parser.add_argument("command", choices=["check", "key-line"])
    parser.add_argument("--settings", required=True)
    args = parser.parse_args(argv)
    try:
        settings = MacSettings.load(args.settings)
    except (OSError, ValueError, TypeError) as exc:
        print(f"FAIL settings: {exc}")
        return 2
    if args.command == "key-line":
        try:
            public = Path(settings.key_file + ".pub").read_text(encoding="ascii")
            print(authorized_key_line(settings, public))
        except (OSError, ValueError) as exc:
            print(f"FAIL key: {exc}")
            return 2
        return 0
    return 0 if check(settings) else 1


if __name__ == "__main__":
    sys.exit(main())
