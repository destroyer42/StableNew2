"""Read-only verification of catalog-pinned assets in the configured Comfy model folders.

No install, download, subprocess or Comfy import. Ambiguous search paths are accepted only
when every matching file has the same pinned bytes. Existing workflows opt in explicitly.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.video.motion_source_preparation import sha256_file


def model_folders(
    command: Sequence[str], working_dir: str | None, *, extra_kinds: Sequence[str] = ()
) -> dict[str, list[Path]]:
    """Read Comfy's standard local roots and explicit extra-model-path files, without executing them.

    ``extra_kinds`` adds further model folder kinds (``checkpoints``, ``loras``) beside the video workflow kinds; the
    default returns exactly the video kinds, unchanged.
    """
    if not working_dir:
        raise ValueError(
            "Managed Comfy source directory is unknown; local model identity cannot be verified."
        )
    import yaml

    source = Path(working_dir).expanduser().resolve()
    model_base = source
    if "--base-directory" in command:
        index = command.index("--base-directory")
        if index + 1 == len(command):
            raise ValueError("Comfy --base-directory is incomplete")
        model_base = Path(command[index + 1]).expanduser()
        if not model_base.is_absolute():
            model_base = source / model_base
    if any(
        part.startswith(("--base-directory=", "--extra-model-paths-config=")) for part in command
    ):
        raise ValueError(
            "Use separate arguments for Comfy model-path flags so model identity can be verified."
        )
    roots = {
        key: [model_base / "models" / key]
        for key in ("diffusion_models", "text_encoders", "vae", *extra_kinds)
    }
    roots["diffusion_models"].append(model_base / "models" / "unet")
    roots["text_encoders"].append(model_base / "models" / "clip")
    configs = [source / "extra_model_paths.yaml"]
    for index, part in enumerate(command):
        if part == "--extra-model-paths-config":
            for value in command[index + 1 :]:
                if value.startswith("--"):
                    break
                candidate = Path(value).expanduser()
                configs.append(candidate if candidate.is_absolute() else source / candidate)
    for config in dict.fromkeys(configs):
        if not config.is_file():
            continue
        if config.stat().st_size > 1024 * 1024:
            raise ValueError(f"Comfy model-path configuration is too large: {config}")
        try:
            data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ValueError(f"Comfy model-path configuration is invalid: {config}") from exc
        if not isinstance(data, Mapping):
            raise ValueError(f"Comfy model-path configuration is invalid: {config}")
        for entry in data.values():
            if not isinstance(entry, Mapping):
                continue
            base = Path(str(entry.get("base_path") or config.parent)).expanduser()
            if not base.is_absolute():
                base = config.parent / base
            for key, values in roots.items():
                aliases = {"text_encoders": (key, "clip"), "diffusion_models": (key, "unet")}.get(
                    key, (key,)
                )
                for alias in aliases:
                    for raw in str(entry.get(alias) or "").splitlines():
                        if raw.strip():
                            path = Path(raw.strip()).expanduser()
                            values.append(path if path.is_absolute() else base / path)
    return roots


#: ComfyUI folder kinds the workflows load from beside the pinned ones (most workflow specs name a file, not its folder).
UNPINNED_FOLDER_KINDS = (
    "checkpoints",
    "clip_vision",
    "latent_upscale_models",
    "loras",
    "model_patches",
)


_UNKNOWN_REVISION = "Model asset upstream revision is unknown or differs from the pinned workflow."
_VIDEO_KINDS = frozenset({"diffusion_models", "text_encoders", "vae"})


def _verify_source(
    folders: Mapping[str, Sequence[Path]],
    *,
    revision: str,
    repository: str,
    files: Mapping[str, Any],
    pinned_revision: Any,
    pinned_repository: Any,
    pinned_files: Mapping[str, Any],
) -> list[str]:
    """Check one upstream repository's files against the provenance the catalog pins for it."""
    # Catalog versions own immutable provenance; no 'main'/unknown revision or ad hoc replacement.
    if (
        len(revision) != 40
        or any(c not in "0123456789abcdef" for c in revision)
        or revision != pinned_revision
        or repository != pinned_repository
    ):
        return [_UNKNOWN_REVISION]
    issues: list[str] = []
    for filename, asset in files.items():
        if Path(filename).name != filename or asset["sha256"] != pinned_files.get(filename):
            issues.append(f"Model manifest identity mismatch: {filename}")
            continue
        candidates = [root / filename for root in folders.get(asset["folder"], ())]
        found = list(dict.fromkeys(path for path in candidates if path.is_file()))
        if not found:
            issues.append(
                f"Model missing: {filename} (Comfy models/{asset['folder']}; no automatic download)"
            )
        for path in found:
            try:
                if path.stat().st_size != asset["size"]:
                    issues.append(f"Model size mismatch (truncated or different file): {path}")
                elif sha256_file(path) != asset["sha256"]:
                    issues.append(f"Model SHA-256 mismatch: {path}")
            except OSError as exc:
                issues.append(f"Model could not be verified: {path}: {exc}")
    return issues


def verify_assets(spec: Any, folders: Mapping[str, Sequence[Path]]) -> tuple[str, ...]:
    """Return precise missing/size/digest/identity failures; stream hashes, never load weights.

    A policy may also list ``additional_sources`` (FUN-POSE): further upstream repositories whose files the
    graph needs, each pinned by its own repository, revision and digests in the provenance's
    ``additional_sources`` block.  A policy without them is checked exactly as before."""
    policy = spec.backend_defaults.get("asset_integrity")
    if not policy:
        return ()
    provenance = spec.backend_defaults.get("provenance") or {}
    issues = _verify_source(
        folders,
        revision=str(policy.get("revision") or ""),
        repository=policy.get("repository"),
        files=policy["files"],
        pinned_revision=provenance.get("upstream_revision"),
        pinned_repository=provenance.get("upstream_repo"),
        pinned_files=provenance.get("files", {}),
    )
    pinned_extra = {
        str(item.get("repository")): item for item in provenance.get("additional_sources") or ()
    }
    for source in policy.get("additional_sources") or ():
        pinned = pinned_extra.get(str(source.get("repository"))) or {}
        issues.extend(
            _verify_source(
                folders,
                revision=str(source.get("revision") or ""),
                repository=source.get("repository"),
                files=source["files"],
                pinned_revision=pinned.get("revision"),
                pinned_repository=pinned.get("repository"),
                pinned_files=pinned.get("files", {}),
            )
        )
    return tuple(issues)


def _asset_kinds(spec: Any) -> tuple[str, ...]:
    """Model folder kinds the policy's files live in beyond the three video workflows always search."""
    policy = spec.backend_defaults.get("asset_integrity") or {}
    kinds = {
        str(asset.get("folder"))
        for source in (policy, *(policy.get("additional_sources") or ()))
        for asset in (source.get("files") or {}).values()
    }
    return tuple(sorted(kinds - _VIDEO_KINDS))


def configured_asset_issues(spec: Any, config: Any) -> tuple[str, ...]:
    if not spec.backend_defaults.get("asset_integrity"):
        return ()
    try:
        folders = model_folders(
            tuple(getattr(config, "command", ()) or ()),
            getattr(config, "working_dir", None),
            extra_kinds=_asset_kinds(spec),
        )
        return verify_assets(spec, folders)
    except (OSError, ValueError) as exc:
        return (f"Local model identity cannot be verified: {exc}",)
