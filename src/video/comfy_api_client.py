"""Access local ComfyUI health, queue, history, and media endpoints through a typed client."""

from __future__ import annotations

import hashlib
import logging
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

import requests

from src.api.http_transport import (
    HttpTransport,
    HttpTransportError,
    RequestPolicy,
)
from src.utils.dispatch_marks import note_output, note_sent, same_endpoint
from src.video.comfy_progress import ComfyProgressStream

logger = logging.getLogger(__name__)

MAX_VERIFIED_UPLOAD_BYTES = 256 * 1024 * 1024
#: ComfyUI refuses a request body over 104,857,600 bytes with HTTP 413 (LIM-LONG: a 107,409,268 byte driver upload was
#: refused that way); 1 MiB is left for the multipart framing.  The prepared driver is held under this size when it is made
#: (``motion_source_preparation``) and ``upload_image`` refuses a larger file before sending a byte.
MAX_UPLOAD_BODY_BYTES = 103_809_024


class UploadTooLargeError(ValueError):
    """A file is over what ComfyUI accepts in one upload; raised before anything is sent, so it is never a raw HTTP 413."""


@contextmanager
def _upload_stream(path: Path, expected_sha256: str | None) -> Iterator[IO[bytes]]:
    with path.open("rb") as source:
        if expected_sha256 is None:
            yield source
            return
        # Send the exact bytes hashed here, even if the operator replaces the original during
        # upload. Spilling to an automatically deleted private temp file bounds resident RAM.
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as frozen:
            digest = hashlib.sha256()
            total = 0
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                total += len(chunk)
                if total > MAX_VERIFIED_UPLOAD_BYTES:
                    raise ValueError("Verified workflow input exceeds the 256 MiB upload limit")
                digest.update(chunk)
                frozen.write(chunk)
            if digest.hexdigest() != expected_sha256:
                raise ValueError(f"Workflow input SHA-256 changed before upload: {path}")
            frozen.seek(0)
            yield frozen


def _comfy_dies_with_the_app(base_url: str) -> bool:
    """True only for a live, contained ComfyUI StableNew launched that serves exactly this address."""
    from src.video.comfy_process_manager import get_global_comfy_process_manager

    manager = get_global_comfy_process_manager()
    return (
        manager is not None
        and manager.is_running()
        and manager.contained
        and same_endpoint(manager.configured_base_url, base_url)
    )


class ComfyApiClient:
    """Typed client for a local ComfyUI.

    Every failure is an ``HttpTransportError`` subclass (``src.api.http_transport``).  In particular ``queue_prompt`` is
    never retried and raises ``DispatchOutcomeUnknown`` when the server may already have accepted the prompt: callers must
    treat that as "possibly running", not as "not started"."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8188",
        session: requests.Session | None = None,
        direct: bool = False,
    ) -> None:
        if direct:
            session = session or requests.Session()
            session.trust_env = False
        self._request_options = {"allow_redirects": False} if direct else {}
        self._transport = HttpTransport(base_url, session)
        self.base_url = self._transport.base_url

    @property
    def session(self) -> requests.Session:
        return self._transport.session

    def close(self) -> None:
        self._transport.close()

    def get_system_stats(self, *, timeout: float = 5.0) -> dict[str, Any]:
        return self._get_json("/system_stats", timeout=timeout)

    def get_object_info(self, *, timeout: float = 60.0) -> dict[str, Any]:
        return self._get_json("/object_info", timeout=timeout)

    def get_queue(self, *, timeout: float | tuple[float, float] = 5.0) -> dict[str, Any]:
        return self._get_json("/queue", timeout=timeout)

    def get_history(
        self,
        prompt_id: str | None = None,
        *,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        normalized_prompt_id = str(prompt_id or "").strip()
        path = f"/history/{normalized_prompt_id}" if normalized_prompt_id else "/history"
        payload = self._get_json(path, timeout=timeout)
        if normalized_prompt_id and payload:
            note_output()  # ComfyUI lists a prompt only once it has ended
        return payload

    def queue_prompt(self, payload: dict[str, Any], *, timeout: float = 30.0) -> dict[str, Any]:
        """Start a generation.  Not idempotent: never retried (see the class docstring)."""

        note_sent(lambda: _comfy_dies_with_the_app(self.base_url))
        return self._transport.request_json(
            "POST",
            "/prompt",
            policy=RequestPolicy(timeout=timeout, idempotent=False),
            json=dict(payload or {}),
            **self._request_options,
        )

    def interrupt(
        self, prompt_id: str | None = None, *, timeout: float | tuple[float, float] = 5.0
    ) -> None:
        """Ask Comfy to stop the prompt it is executing.

        With ``prompt_id`` the request names the prompt (current Comfy interrupts only that prompt if it is the one
        running).  Idempotent: stopping twice is the same as once."""

        body = {"prompt_id": str(prompt_id)} if prompt_id else {}
        self._transport.send(
            "POST",
            "/interrupt",
            policy=RequestPolicy(timeout=timeout, idempotent=True),
            json=body,
            **self._request_options,
        )

    def delete_from_queue(
        self, prompt_ids: list[str], *, timeout: float | tuple[float, float] = 5.0
    ) -> None:
        """Remove still-pending prompts from Comfy's queue (a running prompt is not affected)."""

        self._transport.send(
            "POST",
            "/queue",
            policy=RequestPolicy(timeout=timeout, idempotent=True),
            json={"delete": [str(item) for item in prompt_ids]},
            **self._request_options,
        )

    def free_memory(self, *, timeout: float = 10.0) -> None:
        """Ask Comfy to unload the models it holds; its worker does so as soon as it is idle.  Idempotent."""

        self._transport.send(
            "POST",
            "/free",
            policy=RequestPolicy(timeout=timeout, idempotent=True),
            json={"unload_models": True, "free_memory": True},
            **self._request_options,
        )

    def upload_image(
        self,
        image_path: str | Path,
        *,
        image_type: str = "input",
        overwrite: bool = True,
        timeout: float = 30.0,
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        path = Path(image_path).expanduser()
        try:
            size = path.stat().st_size
        except OSError:
            size = 0  # a missing or unreadable file fails on open, as it always has
        if size > MAX_UPLOAD_BODY_BYTES:
            raise UploadTooLargeError(
                f"{path.name} is {size / (1024 * 1024):.0f} MB, more than ComfyUI accepts in one upload "
                f"({MAX_UPLOAD_BODY_BYTES // (1024 * 1024)} MB). Use a shorter or lower-resolution clip."
            )
        with _upload_stream(path, expected_sha256) as handle:
            return self._transport.request_json(
                "POST",
                "/upload/image",
                policy=RequestPolicy(timeout=timeout, idempotent=True),
                files={"image": (path.name, handle, "application/octet-stream")},
                **self._request_options,
                data={
                    "type": str(image_type or "input"),
                    "overwrite": "true" if overwrite else "false",
                },
            )

    def download_view(
        self,
        filename: str,
        destination: str | Path,
        *,
        subfolder: str = "",
        file_type: str = "output",
        timeout: float = 300.0,
        check_cancelled: Callable[[], None] | None = None,
    ) -> Path:
        """Fetch one produced file through Comfy's ``/view`` endpoint into ``destination``."""

        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        response = self._transport.send(
            "GET",
            "/view",
            policy=RequestPolicy(timeout=timeout, idempotent=True),
            params={"filename": filename, "subfolder": subfolder, "type": file_type},
            stream=True,
            **self._request_options,
        )
        try:
            with target.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1 << 20):
                    if check_cancelled is not None:
                        check_cancelled()
                    if chunk:
                        handle.write(chunk)
        except requests.exceptions.RequestException as exc:
            raise HttpTransportError(
                f"GET /view: the download of {filename!r} was interrupted ({exc})",
                method="GET",
                path="/view",
            ) from exc
        finally:
            response.close()
        return target

    def open_progress_socket(
        self, client_id: str, *, timeout: float = 1.0
    ) -> ComfyProgressStream | None:
        """The websocket that reports the progress of prompts queued as ``client_id``, or ``None`` (display only)."""

        try:
            return ComfyProgressStream.connect(self.base_url, client_id, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - progress is optional; the job runs without it
            logger.info("ComfyUI progress is not available, showing the counter: %s", exc)
            return None

    def _get_json(self, path: str, *, timeout: float | tuple[float, float]) -> dict[str, Any]:
        return self._transport.request_json(
            "GET",
            path,
            policy=RequestPolicy(timeout=timeout, idempotent=True),
            **self._request_options,
        )


__all__ = ["MAX_UPLOAD_BODY_BYTES", "ComfyApiClient", "UploadTooLargeError"]
