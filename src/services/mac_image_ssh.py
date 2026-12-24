"""SSH connector to the Mac's picture helper (MAC-PROMPTPACK-IMAGE). Off by default; built per send or read pass.

It keeps the video connector's process, strict host check, deadlines and "broken is broken" rule, and
changes what differs: another helper file, another key line, another answer format, and no port forward,
because the picture helper talks to ComfyUI itself.

``python -m src.services.mac_image_ssh key-line --settings <file>`` prints the restricted
authorized_keys line and contacts nothing. ``check`` is read-only.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.queue.serial_attempt import IMAGE_TARGET
from src.services.mac_image_consent import CHECKPOINT_FILES, MacImageApproval
from src.services.mac_image_link import MacImageObservation
from src.services.mac_image_request import MAX_ANSWER_BYTES, MAX_PICTURE_BYTES, MacCheckpoint
from src.video.mac_ssh_forward import (
    MAX_HEADER,
    MAX_OBSERVATION,
    MacSettings,
    MacSshForward,
    _Pipe,
    ssh_argv,
)
from src.video.serial_mac_forward import MacApproval, MacLinkHold, MacUnreachable
from src.video.serial_result_contract import canonical_bytes

#: The first check hashes the checkpoint of almost 7 GB on the Mac.
CHECK_SECONDS = 900.0
_UNKNOWN_ID = "Unknown prompt id"
#: The approval lines the owner accepts. The helper opens no tunnel and reports no memory, so the two
#: other values of ``MacApproval`` have no meaning here and are not asked for.
APPROVAL_LINES = (
    "peer_sha256",
    "runtime_sha256",
    "node_schema_sha256",
    "helper_sha256",
    "checkpoint_file",
    "checkpoint_sha256",
)
_SSH_FIELDS = (
    "host",
    "user",
    "ssh_port",
    "key_file",
    "known_hosts_file",
    "remote_python",
    "helper_path",
    "comfy_root",
    "comfy_port",
)
_FIELDS = frozenset({*_SSH_FIELDS, "checkpoint_file", "staging"})


class _HelperRefusal(MacLinkHold):
    """The helper said no. Its words stay in ``answer`` and are never shown, logged or stored."""

    def __init__(self, answer: str) -> None:
        super().__init__("Mac picture helper refused the request")
        self.answer = answer


@dataclass(frozen=True)
class MacImageSettings:
    """The owner's settings file for pictures. Every value is required; nothing is guessed."""

    ssh: MacSettings
    checkpoint_file: str

    def __post_init__(self) -> None:
        if self.checkpoint_file not in CHECKPOINT_FILES:
            raise ValueError("The settings name a checkpoint that is not approved for the Mac")

    @classmethod
    def load(cls, path: str | Path) -> MacImageSettings:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if type(data) is not dict or set(data) != _FIELDS:
            raise ValueError(f"Mac picture settings need exactly: {', '.join(sorted(_FIELDS))}")
        # The video settings class checks every value. Its remaining fields are not used for pictures.
        ssh = MacSettings(
            **{name: data[name] for name in _SSH_FIELDS},
            listener_port=data["comfy_port"],
            reserve_bytes=0,
            cache_path=data["staging"],
            inference_processes=(),
        )
        return cls(ssh, data["checkpoint_file"])


def _helper_command(settings: MacImageSettings, start: list[str]) -> list[str]:
    ssh = settings.ssh
    return [
        ssh.remote_python,
        ssh.helper_path,
        *start,
        "--comfy-root",
        ssh.comfy_root,
        "--comfy-port",
        str(ssh.comfy_port),
        "--checkpoint-file",
        settings.checkpoint_file,
        "--staging",
        ssh.cache_path,
    ]


def image_ssh_argv(settings: MacImageSettings, channel: str, ssh: str) -> list[str]:
    """The video connector's exact ssh options, without its forward and with the picture helper."""
    argv = ssh_argv(settings.ssh, channel, ssh)
    at = argv.index("-L")
    del argv[at : at + 2]
    argv[-1] = shlex.join(_helper_command(settings, ["serve", "--channel", channel]))
    return argv


def image_key_line(settings: MacImageSettings, public_key: str) -> str:
    """The Mac's authorized_keys line: this key can start the picture helper, and nothing else."""
    parts = public_key.split()
    if (
        len(parts) < 2
        or parts[0] != "ssh-ed25519"
        or not re.fullmatch(r"[A-Za-z0-9+/=]+", parts[1])
    ):
        raise ValueError("Expected an ssh-ed25519 public key")
    command = shlex.join(_helper_command(settings, ["forced"]))
    return f'restrict,command="{command}" {parts[0]} {parts[1]} stablenew-image'


class _PicturePipe(_Pipe):
    """The same bounded reader, with room for one whole picture."""

    def _pump(self, stream: Any) -> None:
        try:
            while chunk := stream.read1(65536):
                with self._cond:
                    if len(self._data) + len(chunk) > MAX_PICTURE_BYTES + MAX_HEADER:
                        break
                    self._data += chunk
                    self._cond.notify_all()
        except (OSError, ValueError):
            pass
        with self._cond:
            self._eof = True
            self._cond.notify_all()


class MacImageSsh(MacSshForward):
    """``MacImageConnector`` over one SSH process. It never reconnects and submits at most once."""

    def __init__(self, settings: MacImageSettings, **options: Any) -> None:
        super().__init__(settings.ssh, **options)
        self._image = settings

    def _ensure(self, deadline: float) -> None:
        if self._broken or self._opened:
            super()._ensure(deadline)  # the shared "lost is lost" and "still running" checks
            return
        self._opened = True
        try:
            self._proc = self._spawn(image_ssh_argv(self._image, self._channel, self._ssh))
            self._pipe = _PicturePipe(self._proc.stdout)
            hello = json.loads(self._pipe.line(MAX_HEADER, deadline, self._clock))
        except (OSError, ValueError, EOFError, TimeoutError):
            raise self._fail(
                "Mac connection refused, host key mismatch or timeout", MacUnreachable
            ) from None
        if hello != {"channel": self._channel, "ok": True, "answer": "hello", "length": 0}:
            raise self._fail("Unexpected Mac picture helper greeting")

    def _ask(
        self, op: str, answers: tuple[str, ...], limit: int, deadline: float, **values: Any
    ) -> tuple[str, bytes]:
        """One request, one bounded answer. The size is checked before the body is read."""
        with self._lock:
            self._ensure(deadline)
            try:
                line = canonical_bytes({"channel": self._channel, "op": op, **values})
                self._proc.stdin.write(line + b"\n")
                self._proc.stdin.flush()
                header = json.loads(self._pipe.line(MAX_HEADER, deadline, self._clock))
                if type(header) is not dict or header.get("channel") != self._channel:
                    raise ValueError("channel")
                if header.get("ok") is False and isinstance(header.get("error"), str):
                    raise _HelperRefusal(header["error"])  # the stream is still aligned
                size = header.get("length")
                if (
                    header.get("ok") is not True
                    or set(header) != {"channel", "ok", "answer", "length"}
                    or header["answer"] not in answers
                    or type(size) is not int
                    or not 0 < size <= limit
                ):
                    raise ValueError("bound")
                body: bytes = self._pipe.exact(size, deadline, self._clock)
            except MacLinkHold:
                raise
            except (OSError, ValueError, TypeError, EOFError, TimeoutError):
                raise self._fail(
                    "Mac channel dropped, truncated or oversized", MacUnreachable
                ) from None
            if self._clock() >= deadline:
                raise self._fail("Mac answer arrived after its deadline", MacUnreachable)
            return header["answer"], body

    def _call(self, request: dict[str, Any], limit: int, deadline: float) -> bytes:
        raise MacLinkHold("The picture helper has no video requests")

    # MacImageConnector --------------------------------------------------
    def observe(self, *, deadline: float) -> MacImageObservation:  # type: ignore[override]
        started = self._clock()
        _, raw = self._ask("describe", ("description",), MAX_OBSERVATION, deadline)
        try:
            data = json.loads(raw)
            self.last_raw = data
            return MacImageObservation(
                started_at=started,
                channel_id=self._channel,
                target_id=IMAGE_TARGET,
                peer_sha256=self._peer,
                strict_host_check=True,  # pinned file, BatchMode: no other way to connect
                listener=None,
                destination=("127.0.0.1", self._settings.comfy_port),
                runtime_sha256=data["runtime_sha256"],
                device=data["device"],
                node_schema_sha256=data["node_schema_sha256"],
                helper_sha256=data["helper_sha256"],
                checkpoint_file=data["checkpoint"]["file"],
                checkpoint_sha256=data["checkpoint"]["sha256"],
                pressure=None,
                available_bytes=None,
                render_idle=data["render_idle"] is True,
                inference_idle=None,
            )
        except (ValueError, TypeError, KeyError):
            raise self._fail("Malformed Mac picture observation") from None

    def submit(  # type: ignore[override]
        self, channel_id: str, *, prompt_id: str, graph: bytes, deadline: float
    ) -> bytes:
        self._own(channel_id)
        if self._submitted:
            raise MacLinkHold("Second submit refused")
        self._submitted = True
        nodes = json.loads(graph)
        kind, raw = self._ask(
            "submit",
            ("acknowledgement", "receipt"),
            MAX_ANSWER_BYTES,
            deadline,
            prompt_id=prompt_id,
            output_prefix=nodes["9"]["inputs"]["filename_prefix"],
            graph=nodes,
        )
        return raw if kind == "acknowledgement" else self._known(raw)

    def _known(self, raw: bytes) -> bytes:
        """The Mac's receipt for an id it already holds, as the acknowledgement of that id."""
        try:
            data = json.loads(raw)
            return canonical_bytes({key: data[key] for key in ("prompt_id", "request_sha256")})
        except (ValueError, TypeError, KeyError):
            raise self._fail("Malformed Mac receipt") from None

    def lookup(self, channel_id: str, prompt_id: str, *, deadline: float) -> bytes | None:
        try:
            return self._known(self.receipt(channel_id, prompt_id, deadline=deadline))
        except _HelperRefusal as refusal:
            if refusal.answer.startswith(_UNKNOWN_ID):
                return None
            raise

    def receipt(self, channel_id: str, prompt_id: str, *, deadline: float) -> bytes:
        self._own(channel_id)
        return self._ask("lookup", ("receipt",), MAX_ANSWER_BYTES, deadline, prompt_id=prompt_id)[1]

    def picture(
        self, channel_id: str, prompt_id: str, name: str, *, limit: int, deadline: float
    ) -> bytes:
        """The helper finds the file by the id alone. The caller checks the bytes against the receipt."""
        self._own(channel_id)
        limit = min(limit, MAX_PICTURE_BYTES)
        return self._ask("fetch", ("picture",), limit, deadline, prompt_id=prompt_id)[1]


def parse_image_approval(text: str, comfy_port: int) -> MacImageApproval:
    """The ``name=value`` lines that the check proposes and the owner accepted."""
    values: dict[str, str] = {}
    for line in filter(None, (raw.strip() for raw in text.splitlines())):
        name, _, value = (part.strip() for part in line.partition("="))
        if name not in APPROVAL_LINES or name in values:
            raise ValueError(f"Unexpected or repeated approval line: {name}")
        values[name] = value
    if set(values) != set(APPROVAL_LINES):
        missing = sorted(set(APPROVAL_LINES) - set(values))
        raise ValueError(f"Missing approval values: {', '.join(missing)}")
    pins = MacApproval(
        peer_sha256=values["peer_sha256"],
        listener_port=comfy_port,  # no tunnel: there is no listener on this PC
        destination_port=comfy_port,
        runtime_sha256=values["runtime_sha256"],
        node_schema_sha256=values["node_schema_sha256"],
        sampler_sha256=values["helper_sha256"],
        minimum_available_bytes=1,  # the helper reports no memory, so nothing is compared with it
    )
    return MacImageApproval(
        pins, MacCheckpoint(values["checkpoint_file"], values["checkpoint_sha256"])
    )


def check_image(
    settings: MacImageSettings,
    *,
    out: Callable[[str], None] = print,
    forward: MacImageSsh | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Ask the helper to describe itself, once. Sends no picture. It proposes values, never accepts them."""
    link = forward or MacImageSsh(settings)
    try:
        seen = link.observe(deadline=clock() + CHECK_SECONDS)
    except MacLinkHold as hold:
        out(f"FAIL: {hold}")
        return False
    finally:
        link.close()
    good = seen.device == "mps"
    out(f"{'PASS' if good else 'FAIL'}: ComfyUI uses the Mac's graphics processor")
    out("PASS: ComfyUI is idle" if seen.render_idle else "NOTE: ComfyUI is busy")
    out("NOTE: the helper does not report free memory or other AI programs")
    out("Proposed approval values. Compare them yourself before you accept them:")
    for name in APPROVAL_LINES:
        out(f"{name}={getattr(seen, name)}")
    return good


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mac picture helper: read-only setup commands")
    parser.add_argument("command", choices=["check", "key-line"])
    parser.add_argument("--settings", required=True)
    args = parser.parse_args(argv)
    settings = MacImageSettings.load(args.settings)
    if args.command == "check":
        return 0 if check_image(settings) else 1
    public = Path(settings.ssh.key_file + ".pub").read_text(encoding="ascii")
    print(image_key_line(settings, public))
    return 0


if __name__ == "__main__":
    sys.exit(main())
