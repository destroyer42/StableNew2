"""Unwired Windows collector and read-only PublicationReader for the exact 5B pilot."""

from __future__ import annotations

import io
import json
import stat
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image

from src.pipeline.artifact_contract import build_artifact_record
from src.queue.serial_attempt import AttemptReceipt, AttemptState, SerialAttempt
from src.utils.atomic_io import atomic_replace, atomic_write_bytes, atomic_write_json
from src.utils.managed_process import run_bounded
from src.video.container_metadata import resolve_ffprobe_executable
from src.video.frames_out import FramesOutRecord, encode_frames_out, reconcile_frame_count
from src.video.serial_result_contract import (
    MAX_FRAME_BYTES,
    MAX_MANIFEST_BYTES,
    MAX_TOTAL_FRAME_BYTES,
    MAX_VIDEO_BYTES,
    PilotResultContract,
    ReadOnlyFrameSource,
    canonical_bytes,
    sha256,
    validate_frame_receipt,
)
from src.video.video_artifact_helpers import build_video_artifact_bundle

_SCHEMA = "stablenew.serial-pilot-publication.v1"
_MANIFEST = Path("manifests/clip.json")


def _no_links(path: Path) -> None:
    """Reject existing symlinks, junctions and other Windows reparse points."""
    for item in (path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Owned publication paths must not traverse links or reparse points")


def _bounded_file(path: Path, limit: int) -> bytes:
    _no_links(path)
    if not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("Missing, empty or oversized publication file")
    with path.open("rb") as handle:
        body = handle.read(limit + 1)
    if not body or len(body) > limit:
        raise ValueError("Publication read bound exceeded")
    return body


def _verify_png(body: bytes, contract: PilotResultContract) -> None:
    with Image.open(io.BytesIO(body)) as image:
        if (
            image.format != "PNG"
            or image.size != (contract.width, contract.height)
            or image.mode not in {"RGB", "RGBA"}
            or getattr(image, "n_frames", 1) != 1
        ):
            raise ValueError("Frame format, geometry or animation mismatch")
        image.verify()
    with Image.open(io.BytesIO(body)) as image:
        image.load()


class PublicationProbeUnavailable(RuntimeError):
    """Local FFprobe is required before the publication can be trusted."""


def verify_encoded_video(path: Path, contract: PilotResultContract) -> None:
    """Count decoded frames with bounded, contained FFprobe; fail on decode errors."""
    executable = resolve_ffprobe_executable()
    if executable is None:
        raise PublicationProbeUnavailable("FFprobe is required to validate the pilot publication")
    outcome = run_bounded(
        [
            str(executable),
            "-v",
            "error",
            "-hide_banner",
            "-protocol_whitelist",
            "file",
            "-count_frames",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,pix_fmt,avg_frame_rate,r_frame_rate,"
            "nb_read_frames,color_space,color_transfer,color_primaries:format=format_name",
            "-of",
            "json",
            "-i",
            str(path),
        ],
        timeout_seconds=30,
        max_stdout_bytes=16 * 1024,
        max_stderr_bytes=2048,
    )
    if (
        outcome.returncode != 0
        or outcome.launch_error
        or outcome.timed_out
        or outcome.cancelled
        or outcome.output_truncated
        or outcome.stderr.strip()
    ):
        raise ValueError("Encoded pilot video could not be decoded cleanly within bounds")
    data = json.loads(outcome.stdout)
    streams = data.get("streams")
    if not isinstance(streams, list) or len(streams) != 1:
        raise ValueError("Expected exactly one video stream")
    stream = streams[0]
    expected = {
        "codec_type": "video",
        "codec_name": "h264",
        "width": contract.width,
        "height": contract.height,
        "pix_fmt": "yuv420p",
        "avg_frame_rate": "24/1",
        "r_frame_rate": "24/1",
        "nb_read_frames": str(contract.frame_count),
        "color_space": "bt709",
        "color_transfer": "bt709",
        "color_primaries": "bt709",
    }
    if any(stream.get(key) != value for key, value in expected.items()):
        raise ValueError("Encoded pilot video count, geometry, timing or codec mismatch")
    if "mp4" not in data.get("format", {}).get("format_name", "").split(","):
        raise ValueError("Expected an MP4 container")


class SerialResultCollector:
    """Explicit caller only. Never writes repository, History, settings or remote state.

    Roots are private, caller-owned, local directories on one volume. Staging is
    outside the output tree so gallery recursion cannot observe partial media.
    Interrupted staging is retained privately; it is never resumed or discovered
    as a publication. No cleanup authority is added by this class.
    """

    def __init__(
        self, contract: PilotResultContract, *, staging_root: Path, output_root: Path
    ) -> None:
        self.contract = contract
        roots = (Path(staging_root), Path(output_root))
        for root in roots:
            if not root.is_absolute() or root.drive.startswith("\\\\"):
                raise ValueError("Expected absolute local publication roots")
            _no_links(root)
        self._staging, self._output = (root.resolve() for root in roots)
        if self._staging.is_relative_to(self._output) or self._output.is_relative_to(self._staging):
            raise ValueError("Staging and output roots must be disjoint")
        if self._staging.drive != self._output.drive:
            raise ValueError("Atomic directory publication requires one volume")
        key = sha256(canonical_bytes(contract.to_dict()))
        self.publication_path = self._output / f"serial-{key}"

    def _frame_names(self) -> list[Path]:
        return [Path("frames") / f"frame_{index:05d}.png" for index in range(1, 18)]

    def _frames_record(self, hashes: list[str]) -> dict[str, Any]:
        paths = [str(self.publication_path / name) for name in self._frame_names()]
        return FramesOutRecord(
            video_path=str(self.publication_path / "clip.mp4"),
            fps=self.contract.fps,
            frame_count=self.contract.frame_count,
            expected_frame_count=self.contract.frame_count,
            first_frame_path=paths[0],
            last_frame_path=paths[-1],
            last_frame_sha256=hashes[-1],
            frame_paths=paths,
            frame_sha256=hashes,
            reconciliation=reconcile_frame_count(paths, self.contract.frame_count),
            encoder={"crf": 16, "preset": "slow", "pix_fmt": "yuv420p"},
        ).to_dict()

    def _read_set(self, directory: Path, receipt: AttemptReceipt) -> dict[str, Any]:
        _no_links(directory)
        raw = _bounded_file(directory / _MANIFEST, MAX_MANIFEST_BYTES)
        manifest: dict[str, Any] = json.loads(raw)
        if not isinstance(manifest, dict) or set(manifest) != {
            "schema",
            "contract",
            "receipt",
            "evidence",
            "frames_out",
            "video_sha256",
            "artifact",
        }:
            raise ValueError("Invalid pilot publication manifest shape")
        if (
            manifest["schema"] != _SCHEMA
            or manifest["contract"] != self.contract.to_dict()
            or manifest["receipt"] != receipt.to_dict()
        ):
            raise ValueError("Publication identity or frozen contract mismatch")
        sequence = validate_frame_receipt(self.contract, receipt, manifest["evidence"])
        allowed = {"frames", "manifests", "clip.mp4", _MANIFEST.as_posix()}
        allowed.update(name.as_posix() for name in self._frame_names())
        actual = set()
        for path in directory.rglob("*"):
            _no_links(path)
            actual.add(path.relative_to(directory).as_posix())
        if actual != allowed:
            raise ValueError("Unexpected or incomplete published file set")
        hashes = []
        total = 0
        for name, source_name in zip(self._frame_names(), sequence.paths, strict=True):
            body = _bounded_file(
                directory / name, min(MAX_FRAME_BYTES, MAX_TOTAL_FRAME_BYTES - total)
            )
            total += len(body)
            digest = sha256(body)
            if digest != manifest["evidence"]["sha256"][source_name]:
                raise ValueError("Published frame digest mismatch")
            _verify_png(body, self.contract)
            hashes.append(digest)
        if manifest["frames_out"] != self._frames_record(hashes):
            raise ValueError("Canonical frames-out record mismatch")
        if manifest["artifact"] != self._artifact():
            raise ValueError("Canonical artifact record mismatch")
        video = directory / "clip.mp4"
        if sha256(_bounded_file(video, MAX_VIDEO_BYTES)) != manifest["video_sha256"]:
            raise ValueError("Published video digest mismatch")
        verify_encoded_video(video, self.contract)
        return manifest

    def _artifact(self) -> dict[str, Any]:
        return build_artifact_record(
            stage="video_workflow",
            artifact_type="video",
            job_id=self.contract.acknowledgement.identity.job_id,
            primary_path=str(self.publication_path / "clip.mp4"),
            manifest_path=str(self.publication_path / _MANIFEST),
        )

    def _result(self, manifest: dict[str, Any], receipt: AttemptReceipt) -> dict[str, Any]:
        frames = manifest["frames_out"]
        identity = receipt.acknowledgement.identity
        artifact = self._artifact()
        bundle = build_video_artifact_bundle(
            stage="video_workflow",
            backend_id="comfy",
            primary_path=artifact["primary_path"],
            output_paths=artifact["output_paths"],
            video_paths=[frames["video_path"]],
            frame_paths=frames["frame_paths"],
            manifest_path=artifact["manifest_path"],
            artifact_records=[artifact],
        )
        return {
            "success": True,
            "run_id": identity.job_id,
            "serial_attempt": receipt.to_dict(),
            "video_path": frames["video_path"],
            "frame_paths": frames["frame_paths"],
            "frames_out": frames,
            "artifact": artifact,
            "artifacts": [artifact],
            "output_paths": artifact["output_paths"],
            "manifest_path": artifact["manifest_path"],
            "video_bundle": bundle,
        }

    def read_validated_publication(self, receipt: AttemptReceipt) -> dict[str, Any] | None:
        """150A PublicationReader: read/validate only, including after rename-before-History."""
        if receipt.acknowledgement != self.contract.acknowledgement:
            raise ValueError("Receipt belongs to another acknowledged attempt")
        _no_links(self.publication_path)
        if not self.publication_path.exists():
            return None
        return self._result(self._read_set(self.publication_path, receipt), receipt)

    def collect(
        self,
        attempt: SerialAttempt,
        receipt: AttemptReceipt,
        evidence: dict[str, Any],
        source: ReadOnlyFrameSource,
    ) -> dict[str, Any]:
        """Read once per explicit call, encode privately, validate, atomically publish.

        A caller must retain 150A ownership while this runs. Exceptions leave it
        unresolved. Reopen an existing publication before attempting any new read.
        """
        if (
            attempt.state not in {AttemptState.ACKNOWLEDGED, AttemptState.RECEIPT_READY}
            or attempt.acknowledgement != self.contract.acknowledgement
            or (attempt.receipt is not None and attempt.receipt != receipt)
        ):
            raise ValueError("Collection requires the exact acknowledged attempt")
        # Snapshot mutable adapter data once, so later adapter mutations cannot alter the manifest.
        evidence = json.loads(canonical_bytes(evidence))
        sequence = validate_frame_receipt(self.contract, receipt, evidence)
        existing = self.read_validated_publication(receipt)
        if existing is not None:
            return existing
        for root in (self._staging, self._output):
            _no_links(root)
            root.mkdir(parents=True, exist_ok=True)
        if self._staging.stat().st_dev != self._output.stat().st_dev:
            raise ValueError("Atomic directory publication requires one volume")
        stage = Path(tempfile.mkdtemp(prefix="serial-", dir=self._staging))
        total = 0
        paths = []
        for name, local in zip(sequence.paths, self._frame_names(), strict=True):
            limit = min(MAX_FRAME_BYTES, MAX_TOTAL_FRAME_BYTES - total)
            if limit <= 0:
                raise ValueError("Total frame byte bound exceeded")
            body = source.read_frame(self.contract.acknowledgement, name, max_bytes=limit)
            if not isinstance(body, bytes) or not 0 < len(body) <= limit:
                raise ValueError("Frame read bound exceeded")
            total += len(body)
            if sha256(body) != evidence["sha256"][name]:
                raise ValueError("Frame digest mismatch")
            _verify_png(body, self.contract)
            _no_links(stage / local)
            paths.append(atomic_write_bytes(stage / local, body))
        record = encode_frames_out(
            frame_paths=paths,
            output_dir=stage,
            stem="clip",
            fps=self.contract.fps,
            expected_frame_count=self.contract.frame_count,
        )
        canonical_record = self._frames_record(record.frame_sha256)
        # The existing encoder is the authority; ensure it encoded this exact ordered set.
        staged_record = record.to_dict()
        for key in ("video_path", "first_frame_path", "last_frame_path", "frame_paths"):
            staged_record[key] = canonical_record[key]
        if staged_record != canonical_record:
            raise ValueError("Encoder did not preserve the frozen frames-out contract")
        video = stage / "clip.mp4"
        video_body = _bounded_file(video, MAX_VIDEO_BYTES)
        # Encoder writes privately; reuse the fsynced atomic writer before directory publication.
        atomic_write_bytes(video, video_body)
        manifest = {
            "schema": _SCHEMA,
            "contract": self.contract.to_dict(),
            "receipt": receipt.to_dict(),
            "evidence": evidence,
            "frames_out": canonical_record,
            "video_sha256": sha256(video_body),
            "artifact": self._artifact(),
        }
        if len(canonical_bytes(manifest)) > MAX_MANIFEST_BYTES:
            raise ValueError("Publication manifest exceeds bound")
        atomic_write_json(stage / _MANIFEST, manifest, sort_keys=True)
        self._read_set(stage, receipt)
        _no_links(self.publication_path)
        if self.publication_path.exists():
            # Another explicit collector won. Validate it; never replace a published directory.
            return self._result(self._read_set(self.publication_path, receipt), receipt)
        atomic_replace(stage, self.publication_path)
        result = self.read_validated_publication(receipt)
        assert result is not None
        return result
