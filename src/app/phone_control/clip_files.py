"""VIDEO-10A-PHONE: the file controls of a Make Video clip (the 1.12.0 Time-to-Move drag video and mask).

The phone cannot name PC paths and has no upload channel, so each file is a Motion Library item the PC already lists in
its ``motions`` section: the phone sends the item's id and digest (``<name>_asset``, ``<name>_sha256``), never a path.
Compiling resolves them to the library's own file and fills the form's ``operator_controls`` exactly as the PC form does,
so admission records the same SHA-256 (``resolve_operator_controls``) and dispatch rechecks it
(``verify_exact_dispatch_inputs``). A missing or changed item is refused with the closed codes ``choice_unavailable`` and
``source_changed``, and the words below; engines without file controls refuse these keys (``setting_unknown``).
Worker-safe; never Tk.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_follow import MAX_ID
from src.video.motion_library.store import LibraryError
from src.video.workflow_controls import file_sha256, operator_controls

ASSET_SUFFIX: Final = "_asset"
SHA_SUFFIX: Final = "_sha256"
#: The engine entry's ``supports`` token: the clip form then asks for the drag video and the mask.
SUPPORTS_TOKEN: Final = "clip_files"
_ID: Final = re.compile(rf"[A-Za-z0-9_.-]{{1,{MAX_ID}}}")
_SHA256: Final = re.compile(r"[0-9a-f]{64}")

GONE: Final = "{label}: that item is not in the PC's Motion Library any more. Choose another. Nothing was queued."
CHANGED: Final = (
    "{label}: that file changed on the PC since you chose it. Choose it again. Nothing was queued."
)
NEEDED: Final = "{label} is required: choose one."


def file_controls(spec: Any) -> list[dict[str, str]]:
    """``[{key, label, help}]`` of the engine's required video-file controls (empty for every other engine)."""

    return [
        {"key": c["name"], "label": c["label"], "help": c.get("help", "")}
        for c in operator_controls(spec)
        if c.get("file")
    ]


def keys(spec: Any) -> frozenset[str]:
    return frozenset(
        f"{item['key']}{suffix}"
        for item in file_controls(spec)
        for suffix in (ASSET_SUFFIX, SHA_SUFFIX)
    )


def split(asked: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(the other settings, the file picks)``: the picks are every ``*_asset`` / ``*_sha256`` pair the phone sent."""

    picks = {
        k: v
        for k, v in asked.items()
        if k.endswith((ASSET_SUFFIX, SHA_SUFFIX)) and k.startswith("ttm_")
    }
    return {k: v for k, v in asked.items() if k not in picks}, picks


def resolve(video: Any, spec: Any, picks: Mapping[str, Any]) -> dict[str, str]:
    """``{control name: PC path}`` for the engine's file controls, each held to the digest the phone saw."""

    controls = file_controls(spec)
    if not controls:
        if picks:
            raise ActionRefused("setting_unknown")
        return {}
    unknown = set(picks) - keys(spec)
    if unknown:
        raise ActionRefused("setting_unknown")
    try:
        store = video.motion_library()
    except (
        LibraryError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:  # no library configured, or one that cannot be read
        raise ActionRefused("video_unavailable") from exc
    found: dict[str, str] = {}
    for item in controls:
        name, label = item["key"], item["label"]
        asset_id, digest = picks.get(f"{name}{ASSET_SUFFIX}"), picks.get(f"{name}{SHA_SUFFIX}")
        if asset_id in (None, "") or digest in (None, ""):
            raise ActionRefused(
                "setting_invalid", result={"clip_files": {"why": NEEDED.format(label=label)}}
            )
        if not (
            isinstance(asset_id, str)
            and _ID.fullmatch(asset_id)
            and isinstance(digest, str)
            and _SHA256.fullmatch(digest)
        ):
            raise ActionRefused("setting_invalid")
        found[name] = _path(store, asset_id, digest, label)
    return found


def _path(store: Any, asset_id: str, digest: str, label: str) -> str:
    gone = ActionRefused(
        "choice_unavailable", result={"clip_files": {"why": GONE.format(label=label)}}
    )
    changed = ActionRefused(
        "source_changed", result={"clip_files": {"why": CHANGED.format(label=label)}}
    )
    try:
        asset = store.get(asset_id)
    except (LibraryError, OSError, KeyError, ValueError) as exc:
        raise gone from exc
    if asset is None:
        raise gone
    if asset.sha256 != digest:
        raise changed
    try:
        path = store.asset_path(asset)
        if not path.is_file():
            raise gone
        if file_sha256(path) != digest:
            raise changed
    except OSError as exc:
        raise gone from exc
    return str(path)
