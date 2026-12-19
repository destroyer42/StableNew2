"""StableNew's own ComfyUI nodes: the contract's allow-list and the copy made at launch (VIDEO-04).

``config/managed_comfy_runtime.json`` (``custom_nodes``) lists every owned file with its SHA-256; the files live in
``comfy_nodes/stablenew/``.  ``ComfyProcessManager`` calls ``install_owned_nodes`` immediately before it launches
ComfyUI, and keeps the returned hashes as evidence of what that process could load.  ``ComfyDependencyProbe`` compares
them with the contract when a workflow declares an ``owned_node``.

Only a listed file is ever written, only under its own name, and only into an install the StableNew bootstrap created
(its marker file).  A file that cannot be installed is logged and left out: the launch goes on, and only a job whose
workflow declares that node is refused.  The one thing removed is a file this module itself installed earlier (recorded in ``OWNED_LEDGER``) that the list no
longer names, and only while it still has the recorded bytes; ``tools/runtime/verify_managed_comfy.py`` reports any
other unlisted file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.video.managed_comfy_runtime import MANAGED_COMFY_MANIFEST_PATH, ManagedComfyContractError

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
OWNED_NODE_POLICY = "owned_only"
OWNED_NODE_KIND = "owned_node"
OWNED_NODE_SOURCE_DIR = "comfy_nodes/stablenew"
INSTALL_MARKER = ".stablenew-managed-comfy.json"
OWNED_LEDGER = (
    ".stablenew-owned-nodes.json"  # beside ``source``: what we installed, ``{name: SHA-256}``
)
_MARKER_AUTHOR = "bootstrap_managed_comfy_windows.ps1"
_NAME = re.compile(r"stablenew_[a-z0-9_]+\.py")
_SHA256 = re.compile(r"[0-9a-f]{64}")


def load_owned_nodes(path: Path = MANAGED_COMFY_MANIFEST_PATH) -> dict[str, str]:
    """The contract's owned files, ``{file name: SHA-256}``; a malformed list is refused whole."""

    try:
        section: Any = json.loads(Path(path).read_text(encoding="utf-8"))["custom_nodes"]
        policy, source_dir, owned = section["policy"], section["source_dir"], section["owned_files"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ManagedComfyContractError(
            f"cannot read the owned-node list in {path}: {exc}"
        ) from exc
    if (
        policy != OWNED_NODE_POLICY
        or source_dir != OWNED_NODE_SOURCE_DIR
        or not isinstance(owned, Mapping)
        or not all(_NAME.fullmatch(str(n)) and _SHA256.fullmatch(str(h)) for n, h in owned.items())
    ):
        raise ManagedComfyContractError(f"the owned-node list in {path} is not valid")
    return {str(name): str(digest) for name, digest in owned.items()}


def repository_node_bytes(path: Path) -> bytes:
    """A node's source with LF line endings, so a checkout's line endings do not change its hash."""

    return path.read_bytes().replace(b"\r\n", b"\n")


def managed_source_dir(command: Sequence[str], workdir: str | None) -> Path | None:
    """The ``source`` folder ``command`` launches, when it belongs to an install our bootstrap created."""

    main = next((Path(part) for part in command if Path(part).name.lower() == "main.py"), None)
    if main is None:
        return None
    if not main.is_absolute():
        main = Path(workdir or ".") / main
    source = main.resolve().parent
    try:
        marker = json.loads((source.parent / INSTALL_MARKER).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    ours = isinstance(marker, Mapping) and marker.get("created_by") == _MARKER_AUTHOR
    return source if ours and source.name == "source" and main.is_file() else None


def _is_exact(path: Path, digest: str) -> bool:
    return (
        path.is_file()
        and not path.is_symlink()
        and hashlib.sha256(path.read_bytes()).hexdigest() == digest
    )


def _install_one(name: str, digest: str, *, origin: Path, source: Path) -> None:
    target = source / "custom_nodes" / name
    if _is_exact(target, digest):
        return
    content = repository_node_bytes(origin / name)
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError("the repository file does not match the contract's SHA-256")
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError("something that is not a regular file has this name")
    # Written beside ``source``, not in ``custom_nodes``: an interrupted copy leaves nothing ComfyUI could load.
    partial = source.parent / f".{name}.{os.getpid()}.partial"
    try:
        partial.write_bytes(content)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    if not _is_exact(target, digest):
        target.unlink(missing_ok=True)  # a copy that is not the listed bytes must not stay loadable
        raise ValueError("the installed copy does not match the contract's SHA-256")


def _read_ledger(source: Path) -> dict[str, str]:
    try:
        data = json.loads((source.parent / OWNED_LEDGER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, Mapping):
        return {}
    return {
        str(n): str(h)
        for n, h in data.items()
        if _NAME.fullmatch(str(n)) and _SHA256.fullmatch(str(h))
    }


def _write_ledger(source: Path, entries: Mapping[str, str]) -> None:
    ledger = source.parent / OWNED_LEDGER
    partial = source.parent / f".{OWNED_LEDGER}.{os.getpid()}.partial"
    try:
        partial.write_bytes(json.dumps(dict(sorted(entries.items())), indent=2).encode("utf-8"))
        os.replace(partial, ledger)
    except OSError as exc:
        logger.warning("StableNew node record not written (%s); delisted nodes may stay", exc)
    finally:
        partial.unlink(missing_ok=True)


def _remove_delisted(source: Path, owned: Mapping[str, str]) -> dict[str, str]:
    """Remove files we installed that the list no longer names; return the ledger entries still to keep."""

    nodes = source / "custom_nodes"
    keep: dict[str, str] = {}
    for name, digest in _read_ledger(source).items():
        if name in owned:
            continue
        target = nodes / name
        try:
            if _is_exact(target, digest):  # an edited or replaced file is not ours to delete
                target.unlink()
                for stale in (nodes / "__pycache__").glob(f"{target.stem}.*.pyc"):
                    stale.unlink(missing_ok=True)
                logger.info(
                    "StableNew node %s is no longer owned; removed from the managed install", name
                )
            elif os.path.lexists(target):
                logger.warning(
                    "StableNew node %s is no longer owned but was changed; left in place", name
                )
        except OSError as exc:
            logger.warning(
                "StableNew node %s is no longer owned but could not be removed (%s)", name, exc
            )
            keep[name] = digest
    return keep


def install_owned_nodes(
    command: Sequence[str],
    workdir: str | None,
    *,
    manifest: Path = MANAGED_COMFY_MANIFEST_PATH,
    root: Path = ROOT,
) -> dict[str, str]:
    """Copy the listed files into the install ``command`` launches; return those present at their listed hash."""

    source = managed_source_dir(command, workdir)
    if source is None:
        return {}
    nodes = source / "custom_nodes"
    # ``resolve`` also sees a Windows junction, which could lead into another ComfyUI.
    if not nodes.is_dir() or nodes.resolve() != nodes:
        logger.warning("StableNew nodes not installed: %s is not a folder of this install", nodes)
        return {}
    try:
        owned = load_owned_nodes(manifest)
    except ManagedComfyContractError as exc:
        logger.warning("StableNew nodes not installed: %s", exc)
        return {}
    keep = _remove_delisted(source, owned)
    previous = _read_ledger(source)
    installed: dict[str, str] = {}
    for name, digest in sorted(owned.items()):
        try:
            _install_one(name, digest, origin=root / OWNED_NODE_SOURCE_DIR, source=source)
        except (OSError, ValueError) as exc:
            logger.warning(
                "StableNew node %s not installed (%s); only workflows that need it are refused",
                name,
                exc,
            )
        else:
            installed[name] = digest
            continue
        # A failed install is not listed.  An older copy of ours that is still on disk stays recorded
        # (so a later delisting can remove it); a failed one leaves no record.
        old = previous.get(name)
        if old and _is_exact(source / "custom_nodes" / name, old):
            keep[name] = old
    _write_ledger(source, {**keep, **installed})
    return installed


def owned_node_problem(
    object_info: Mapping[str, Any],
    class_name: str,
    file_name: str,
    launched: Mapping[str, str],
    owned: Mapping[str, str],
) -> str:
    """Why the running ComfyUI does not serve the listed ``file_name`` as ``class_name``; empty when it does.

    ``launched`` is what ``ComfyProcessManager`` verified when it started the running process (empty when StableNew did
    not start it), ``owned`` the contract's current list.
    """

    if file_name not in owned:
        return f"{file_name or 'its file'} is not in the managed runtime's owned-node list"
    if file_name not in launched:
        return f"{file_name} was not installed when ComfyUI started (or StableNew did not start this ComfyUI)"
    if launched[file_name] != owned[file_name]:
        return f"the running ComfyUI loaded an older {file_name}; restart ComfyUI"
    node = object_info.get(class_name)
    if not isinstance(node, Mapping):
        return f"the running ComfyUI does not offer it; {file_name} may have failed to load"
    if node.get("python_module") != f"custom_nodes.{Path(file_name).stem}":
        return f"another node file provides this class, not {file_name}"
    return ""


__all__ = [
    "OWNED_NODE_KIND",
    "OWNED_NODE_POLICY",
    "OWNED_LEDGER",
    "OWNED_NODE_SOURCE_DIR",
    "install_owned_nodes",
    "load_owned_nodes",
    "managed_source_dir",
    "owned_node_problem",
    "repository_node_bytes",
]
