"""One writer for a stage's output and its records (CODE-HEALTH slice 2).

The executor's stages used to repeat "free file name -> provenance -> save -> manifest" inline. Those steps live here
once. Per-run identity is passed in; nothing here reaches back into the pipeline. Where the stages really differ (which
run folder, which path is recorded, whether a failing artifact record stops the stage) the caller says so.

The Comfy and Diffusers backends still carry their own copies.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from src.pipeline.artifact_contract import artifact_manifest_payload
from src.pipeline.output_naming import PACK_BLOCK
from src.prompting.contracts import PromptOptimizerAnalysisBundle
from src.prompting.prompt_optimizer_config import PromptOptimizerConfig
from src.prompting.prompt_optimizer_registry import (
    build_prompt_optimizer_v3_record,
    write_prompt_optimization_record,
    write_prompt_optimizer_v3_payload,
)
from src.prompting.prompt_types import PromptOptimizationPairResult
from src.utils.file_io import get_unique_output_path

logger = logging.getLogger(__name__)


def unique_image_path(directory: Path, name: str) -> Path:
    """``<directory>/<name>.png``, or its ``_copyN`` form: an existing picture is never overwritten."""

    return get_unique_output_path(directory / f"{name}.png")


def record_image_seeds(
    manifest: dict[str, Any],
    gen_info: Mapping[str, Any],
    index: int,
    request: dict[str, Any],
    build_seeds: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]],
) -> None:
    """Give picture ``index`` of a batch its own resolved seed, in the ``seeds`` block its embedded identity reads."""

    for key, listed in (("actual_seed", "all_seeds"), ("actual_subseed", "all_subseeds")):
        values = gen_info.get(listed)
        if isinstance(values, list) and index < len(values):
            manifest[key] = values[index]
    resolved = {"seed": manifest.get("actual_seed"), "subseed": manifest.get("actual_subseed")}
    manifest["seeds"] = build_seeds(request, resolved)


def extract_stage_history(input_image_path: Path) -> list[dict[str, Any]]:
    """The input image's embedded stage history plus its own stage manifest, oldest first.

    Each entry carries the full config, model, VAE and seeds, so the chain is reproducible. Empty when the image has
    no readable provenance.
    """

    try:
        from src.utils.image_metadata import extract_embedded_metadata

        result = extract_embedded_metadata(input_image_path)
        if result.status == "ok" and result.payload:
            stage_history: list[dict[str, Any]] = result.payload.get("stage_history", [])
            stage_manifest = result.payload.get("stage_manifest", {})
            if stage_manifest:
                current_manifest = {
                    "stage": stage_manifest.get("stage", "unknown"),
                    "timestamp": stage_manifest.get("timestamp", ""),
                    "name": stage_manifest.get("name", ""),
                    "config": stage_manifest.get("config", {}),
                    "model": stage_manifest.get("model", "Unknown"),
                    "vae": stage_manifest.get("vae", "Automatic"),
                    "seeds": stage_manifest.get("seeds", {}),
                    "prompt": stage_manifest.get("prompt", ""),
                    "negative_prompt": stage_manifest.get("negative_prompt", ""),
                }
                # As authored, before the optimizer: what a re-work or a clip of the result starts from.
                for field in ("original_prompt", "original_negative_prompt"):
                    if stage_manifest.get(field):
                        current_manifest[field] = stage_manifest[field]
                return stage_history + [current_manifest]
            return stage_history
    except Exception as exc:  # noqa: BLE001 - history is optional; the stage goes on
        logger.debug(f"Could not extract stage history from {input_image_path.name}: {exc}")
    return []


def build_image_metadata_payload(
    *,
    image_path: Path,
    stage: str,
    run_dir: Path,
    manifest: dict[str, Any],
    image_size: tuple[int, int] | None,
    job_id: str | None,
    njr_sha256: str | None,
    pack_block: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """The provenance payload embedded in a saved picture."""

    from src.utils.image_metadata import build_payload_from_manifest

    payload = build_payload_from_manifest(
        image_path=image_path,
        run_dir=run_dir,
        stage=stage,
        manifest=manifest,
        image_size=image_size,
        njr_sha256=njr_sha256,
    )
    if not payload.get("job_id"):
        payload["job_id"] = job_id or ""
    # NAME-INFO: carried to later reprocesses and clips.
    if pack_block:
        payload.setdefault(PACK_BLOCK, dict(pack_block))
    return payload


def image_metadata_builder(
    *,
    image_path: Path,
    stage: str,
    run_dir: Path,
    manifest: dict[str, Any],
    build_payload: Callable[..., dict[str, Any]],
    job_id: str | None,
    njr_sha256: str | None,
    provenance_incomplete: list[dict[str, Any]],
) -> Callable[[Image.Image], dict[str, str] | None]:
    """The callback ``save_image_from_base64`` uses to embed provenance.

    A failure never stops the save, and is never silent: it is logged and added to ``provenance_incomplete``.
    """

    from src.utils.image_metadata import build_contract_kv

    def _builder(image: Image.Image) -> dict[str, str] | None:
        try:
            payload = build_payload(
                image_path=image_path,
                stage=stage,
                run_dir=run_dir,
                manifest=manifest,
                image_size=image.size if image else None,
            )
            created_utc = datetime.now(UTC).isoformat()
            return build_contract_kv(
                payload,
                job_id=str(manifest.get("job_id") or job_id or ""),
                run_id=run_dir.name,
                stage=stage,
                created_utc=created_utc,
                njr_sha256=njr_sha256,
            )
        except Exception as exc:  # noqa: BLE001 - the image is still saved, but never silently without provenance
            logger.warning(
                "Image provenance could not be built for %s (stage=%s); saving without it: %s",
                image_path.name,
                stage,
                exc,
                exc_info=True,
            )
            provenance_incomplete.append(
                {
                    "stage": stage,
                    "image": image_path.name,
                    "reason": "metadata_build_failed",
                    "error": f"{type(exc).__name__}: {exc}"[:300],
                }
            )
            return None

    return _builder


def attach_manifest_artifact(
    metadata: dict[str, Any],
    *,
    stage: str,
    primary_path: Path | str,
    manifest_path: Path | str | None,
    job_id: str | None,
    output_paths: list[str] | None = None,
    thumbnail_path: Path | str | None = None,
    input_image_path: Path | str | None = None,
    artifact_type: str | None = None,
) -> dict[str, Any]:
    """A copy of ``metadata`` with the canonical ``artifact`` record."""

    payload = dict(metadata or {})
    payload["artifact"] = artifact_manifest_payload(
        stage=stage,
        image_or_output_path=primary_path,
        manifest_path=manifest_path,
        output_paths=output_paths,
        thumbnail_path=thumbnail_path,
        input_image_path=input_image_path,
        artifact_type=artifact_type,
        job_id=job_id,
    )
    return payload


def write_manifest_file(
    *,
    manifest_path: Path,
    metadata: dict[str, Any],
    write_json: Callable[..., Any],
    prompt_optimizer_result: PromptOptimizationPairResult | None = None,
    prompt_optimizer_config: PromptOptimizerConfig | None = None,
    prompt_optimizer_analysis: PromptOptimizerAnalysisBundle | None = None,
    prompt_optimizer_v3: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """Write the manifest, then its prompt-optimizer sidecars (a failing sidecar never fails the manifest).

    ``extra`` is merged over the metadata at the top level (PHONE-REWORK-KNOBS: a phone job's adjusted settings).
    """

    v3_payload = dict(prompt_optimizer_v3 or {})
    if (
        not v3_payload
        and prompt_optimizer_result is not None
        and prompt_optimizer_analysis is not None
    ):
        v3_payload = build_prompt_optimizer_v3_record(
            prompt_optimizer_result, prompt_optimizer_analysis
        )
    if v3_payload:
        metadata["prompt_optimizer_v3"] = dict(v3_payload)
    if extra:
        metadata = metadata | extra
    manifest_path.parent.mkdir(exist_ok=True, parents=True)
    write_json(manifest_path, metadata, indent=2, ensure_ascii=False)
    if v3_payload:
        sidecar = manifest_path.with_name(f"{manifest_path.stem}.prompt_optimizer_v3.json")
        try:
            write_prompt_optimizer_v3_payload(sidecar, v3_payload)
        except Exception as exc:  # noqa: BLE001 - a sidecar never fails the manifest
            logger.debug("Failed to write prompt optimizer v3 sidecar %s: %s", sidecar, exc)
    config = prompt_optimizer_config
    if prompt_optimizer_result is None or config is None:
        return
    if not (config.log_before_after or config.log_bucket_assignments):
        return
    sidecar = manifest_path.with_name(f"{manifest_path.stem}.prompt_optimization.json")
    try:
        write_prompt_optimization_record(sidecar, prompt_optimizer_result)
    except Exception as exc:  # noqa: BLE001 - a sidecar never fails the manifest
        logger.debug("Failed to write prompt optimization sidecar %s: %s", sidecar, exc)


@dataclass(frozen=True)
class StageArtifactWriter:
    """The save step and the record step of one stage, over the caller's file and provenance functions."""

    save_image: Callable[..., Any]
    metadata_builder: Callable[..., Any]
    attach_artifact: Callable[..., dict[str, Any]]
    write_manifest: Callable[..., None]

    def save(
        self,
        image_b64: str,
        image_path: Path,
        *,
        stage: str,
        run_dir: Path,
        manifest: dict[str, Any],
    ) -> Path | None:
        """Save one picture with its provenance; the path it was saved to, or ``None``."""

        builder = self.metadata_builder(
            image_path=image_path, stage=stage, run_dir=run_dir, manifest=manifest
        )
        saved = self.save_image(image_b64, image_path, metadata_builder=builder)
        if not saved:
            return None
        return saved if isinstance(saved, Path) else image_path

    def record(
        self,
        metadata: dict[str, Any],
        *,
        stage: str,
        primary_path: Path | str,
        manifest_path: Path,
        input_image_path: Path | str | None = None,
        attach_errors_raise: bool = False,
        failure_message: str = "Error writing manifest file",
        saved_message: str = "",
        **prompt_records: Any,
    ) -> dict[str, Any]:
        """Attach the artifact record to ``metadata`` and write the manifest. A failed write is logged, not raised.

        ``attach_errors_raise`` lets a failing artifact record reach the caller (txt2img fails its stage); otherwise
        it is logged like a failed write and ``metadata`` comes back without the record.
        """

        try:
            metadata = self.attach_artifact(
                metadata=metadata,
                stage=stage,
                primary_path=primary_path,
                manifest_path=manifest_path,
                output_paths=[str(primary_path)],
                input_image_path=input_image_path,
            )
        except Exception as exc:  # noqa: BLE001 - see attach_errors_raise
            if attach_errors_raise:
                raise
            logger.error(f"{failure_message} {manifest_path}: {exc}")
            return metadata
        try:
            self.write_manifest(manifest_path=manifest_path, metadata=metadata, **prompt_records)
            if saved_message:
                logger.debug(f"{saved_message}: {manifest_path.name}")
        except Exception as exc:  # noqa: BLE001 - the picture is already saved; the manifest is not critical
            logger.error(f"{failure_message} {manifest_path}: {exc}")
        return metadata
