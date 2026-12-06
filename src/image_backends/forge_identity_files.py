"""Pre-dispatch verification of the files an identity unit needs (CL-0): refuse, never trust Forge to fetch.

Forge Neo's IP-Adapter extension downloads a missing CLIP vision encoder (``CLIP-ViT-H-14.safetensors``) and the
``antelopev2`` face models from the internet at first use, and insightface fetches ``buffalo_l`` itself. StableNew never lets
that happen: before any request is built, every file the frozen identity units need is checked by exact size and SHA-256
against ``assets.controlnet_identity`` (the pins). A missing, short, altered or ambiguous file refuses the whole job with a
message that names the file and where it belongs. Only safetensors adapters are admitted (a pickle ``.bin`` is not in the
pin table and so can never be selected); the converted files carry both hashes in the catalog.

The adapter weights are looked for in the A1111-home ``models/ControlNet`` folder the Forge serves; the encoder and the
insightface packs live in the managed Forge's own ``--data-dir`` (``models/ControlNetPreprocessor``,
``models/insightface/models``). Reading only: nothing is installed, moved or hashed outside these exact names. A verified file is
remembered by its stat identity (path, size, mtime, ctime, inode, device), so a 2.5 GB encoder is hashed on first use and again
only after it changes.
"""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import Any

from src.assets.controlnet_identity import (
    FORGE_DATA_SUBDIRS,
    IDENTITY_MODALITIES,
    ROOT_CONTROLNET_DIR,
    PinnedFile,
    identity_model,
)
from src.assets.controlnet_structure import locate_controlnet_file
from src.conditioning.controlnet import FrozenControlNet
from src.image_backends.forge_controlnet import OpenPoseDispatchError

CODE_IDENTITY_FILE = "identity_file"

_VERIFIED: dict[tuple[Any, ...], str] = {}
_LOCK = threading.Lock()


def clear_verified_cache() -> None:
    with _LOCK:
        _VERIFIED.clear()


def required_files(frozen: FrozenControlNet) -> tuple[PinnedFile, ...]:
    """The pinned files the identity units of ``frozen`` need, deduplicated, in first-use order (empty without identity)."""

    seen: dict[tuple[str, str], PinnedFile] = {}
    for unit in frozen.units:
        if unit.modality not in IDENTITY_MODALITIES:
            continue
        known = identity_model(unit.image.model)
        if known is None:
            raise OpenPoseDispatchError(
                CODE_IDENTITY_FILE,
                f"'{unit.image.model}' is not a documented identity model; no generation was dispatched.",
            )
        for pinned in known.files:
            seen.setdefault((pinned.root, pinned.relative), pinned)
    return tuple(seen.values())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _where(pinned: PinnedFile) -> str:
    if pinned.root == ROOT_CONTROLNET_DIR:
        return f"models/ControlNet/{pinned.relative}"
    return "/".join((*FORGE_DATA_SUBDIRS[pinned.root], pinned.relative))


def _locate(
    pinned: PinnedFile, controlnet_root: Path | None, forge_data_dir: Path | None
) -> Path | None:
    if pinned.root == ROOT_CONTROLNET_DIR:
        # ``locate_controlnet_file`` is ``None`` for an absent file *and* for two same-stem files: Forge keys models by stem,
        # so an ambiguous name could load either one and is refused like a missing file.
        found = locate_controlnet_file(controlnet_root, pinned.relative)
        return (
            found
            if found is not None and found.name.casefold() == pinned.relative.casefold()
            else None
        )
    if forge_data_dir is None:
        return None
    path = Path(forge_data_dir).joinpath(
        *FORGE_DATA_SUBDIRS[pinned.root], *pinned.relative.split("/")
    )
    return path if path.is_file() else None


def _check(pinned: PinnedFile, path: Path) -> str | None:
    """A refusal reason for ``path`` against ``pinned`` (``None`` when its exact bytes are the pinned ones)."""

    stat = path.stat()
    if stat.st_size != pinned.size:
        return f"has {stat.st_size} bytes, expected {pinned.size}"
    key = (str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino, stat.st_dev)
    with _LOCK:
        cached = _VERIFIED.get(key)
    if cached == pinned.sha256:
        return None
    actual = _sha256(path)
    if actual != pinned.sha256:
        return f"has SHA-256 {actual}, expected {pinned.sha256}"
    after = path.stat()
    if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
        return "changed while it was being verified"
    with _LOCK:
        _VERIFIED[key] = actual
    return None


def verify_identity_files(
    frozen: FrozenControlNet, *, controlnet_root: Path | None, forge_data_dir: Path | None
) -> dict[str, Any]:
    """Refuse the job unless every pinned file its identity units need is present with the exact bytes (content-free evidence)."""

    needed = required_files(frozen)
    if not needed:
        return {}
    problems: list[str] = []
    verified: list[dict[str, Any]] = []
    for pinned in needed:
        path = _locate(pinned, controlnet_root, forge_data_dir)
        if path is None:
            problems.append(
                f"{_where(pinned)} is missing (or ambiguous); place the pinned file there. StableNew does not let Forge download it"
            )
            continue
        try:
            reason = _check(pinned, path)
        except OSError:
            reason = "cannot be read"
        if reason:
            problems.append(f"{_where(pinned)} {reason}")
            continue
        verified.append({"file": _where(pinned), "size": pinned.size, "sha256": pinned.sha256})
    if problems:
        raise OpenPoseDispatchError(
            CODE_IDENTITY_FILE,
            "Identity conditioning needs pinned files that are not all in place, so this job was not dispatched: "
            + "; ".join(problems)
            + ". See the identity entries of the curated asset catalog for sources and hashes.",
        )
    return {"files_verified": verified}


def verify_for_backend(
    frozen: FrozenControlNet, *, controlnet_root: Path | None, data_dir_resolver: Any
) -> dict[str, Any]:
    """``verify_identity_files`` with the owned Forge's data dir resolved lazily (only a job with identity units needs it)."""

    if not required_files(frozen):
        return {}
    forge_data_dir: Path | None = None
    try:
        forge_data_dir = Path(data_dir_resolver())
    except Exception as exc:  # noqa: BLE001 - an unestablished data dir is a refusal, never a guess
        raise OpenPoseDispatchError(
            CODE_IDENTITY_FILE,
            "Identity conditioning needs the StableNew-managed Forge so its encoder and face-model files can be "
            f"verified in place; this job was not dispatched ({exc}).",
        ) from exc
    return verify_identity_files(
        frozen, controlnet_root=controlnet_root, forge_data_dir=forge_data_dir
    )


__all__ = [
    "CODE_IDENTITY_FILE",
    "clear_verified_cache",
    "required_files",
    "verify_for_backend",
    "verify_identity_files",
]
