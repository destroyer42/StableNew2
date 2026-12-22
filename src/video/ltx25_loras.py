"""VIDEO-LORA-LTX25: one LoRA on the LTX-2.5 video workflows.

An additive option, declared beside the catalog specs so every published version stays byte-identical: a job without
a LoRA compiles exactly the graph it always did.  A slot is ``{"name": <file under a Comfy loras folder>, "strength": n}``.
Unlike Wan's pinned helpers, the owner picks any LoRA file, so the file must say it was made for LTX-2 / LTX-2.5
(embedded or sidecar metadata, the image LoRA fit check), and the choice is frozen with the file's SHA-256.  Anything
outside the policy is refused with a reason; nothing is dropped or clamped.

The graph step is one stock ``LoraLoaderModelOnly`` after the transformer loader; the text encoder is left unpatched.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any, Final

from src.image_backends.forge_klein_lora import (
    LORA_WEIGHT_MAX,
    KleinLoraDecision,
    KleinLoraStatus,
    LoraFitRule,
    RegistryLoraResolver,
    _names_family_other_than,
    _remedy,
    _squash,
    classify_lora_fit,
    normalize_evidence_value,
)
from src.video.motion_source_preparation import sha256_file

LTX_LORAS_KEY: Final = "ltx_loras"
MAX_LTX_LORA_SLOTS: Final = 1
#: A clip recipe's flat keys. The hash is the PC's own: it is no setting of a form and never sent to the phone.
LTX_LORA_RECIPE_NAME: Final = "ltx_lora"
LTX_LORA_RECIPE_STRENGTH: Final = "ltx_lora_strength"
LTX_LORA_RECIPE_SHA: Final = "ltx_lora_sha256"
LTX_LORA_RECIPE_KEYS: Final = frozenset(
    {LTX_LORA_RECIPE_NAME, LTX_LORA_RECIPE_STRENGTH, LTX_LORA_RECIPE_SHA}
)
LTX_LORA_STRENGTH_MIN: Final = 0.1
LTX_LORA_STRENGTH_MAX: Final = LORA_WEIGHT_MAX
LTX_LORA_DEFAULT_STRENGTH: Final = 1.0
#: The key a workflow version declares in ``backend_defaults`` to say it takes the slot.
LTX_LORA_SPEC_KEY: Final = "video_loras"
LTX_LORA_LICENCE_NOTE: Final = (
    "The LTX-2 licence bars sexually explicit content, and that covers clips made with a LoRA too."
)
#: (workflow id, version copied, new version): the versions that take the slot; each copies the newest published one.
LTX25_LORA_VERSIONS: Final = (
    ("ltx25_distilled_i2v_v1", "1.2.0", "1.3.0"),
    ("ltx25_distilled_i2v_audio_v1", "1.2.0", "1.3.0"),
    ("ltx25_distilled_flf_v1", "1.1.0", "1.2.0"),
)
LTX_LORA_WORKFLOWS: Final = frozenset((wid, new) for wid, _base, new in LTX25_LORA_VERSIONS)
_LOADER: Final = "LoraLoaderModelOnly"
_UNET: Final = "UNETLoader"
_NODE_ID: Final = "101"
_LTX2 = re.compile(r"^(?:lightricks/)?ltx(?:v|video)?2(?:\.\d+)?(?:[a-z0-9/]*)$")
_LTX_OTHER = re.compile(r"^(?:lightricks/)?ltx(?:v|video)?(?!2).*$")
_other_family = _names_family_other_than("LTX")


def _normalize(raw: Any) -> str:
    """``LTX-2``, ``LTXV 2.5``, ``ltx2_distilled`` and ``Lightricks/LTX-2.5`` all read ``ltx2``; the rest is squashed."""

    squashed = _squash(raw)
    return "ltx2" if _LTX2.match(squashed) else squashed


def _names_other(raw: Any) -> bool:
    squashed = _squash(raw)
    return _other_family(raw) or (bool(_LTX_OTHER.match(squashed)) and not _LTX2.match(squashed))


LTX2_RULE: Final = LoraFitRule(
    label="LTX-2 / LTX-2.5",
    values=frozenset({"ltx2"}),
    normalize=_normalize,
    names_other=_names_other,
    remedy=_remedy("LTX-2"),
)


def accepts_ltx_loras(spec: Any) -> bool:
    """True for a workflow version of the catalog list, whether given as a spec or as a workflow record."""

    identity = (getattr(spec, "workflow_id", None), getattr(spec, "workflow_version", None))
    return identity in LTX_LORA_WORKFLOWS


def ltx_lora_projection(spec: Any) -> dict[str, Any] | None:
    """What an operator form needs to offer the slot, or None for a workflow without it."""

    if not accepts_ltx_loras(spec):
        return None
    return {
        "slots": MAX_LTX_LORA_SLOTS,
        "minimum": LTX_LORA_STRENGTH_MIN,
        "maximum": LTX_LORA_STRENGTH_MAX,
        "default": LTX_LORA_DEFAULT_STRENGTH,
        "licence_note": LTX_LORA_LICENCE_NOTE,
    }


def _file_name(location: Any) -> str:
    """The name ComfyUI lists the file under: its path below the loras folder, with the extension."""

    try:
        return str(location.path.relative_to(location.root).as_posix())
    except (AttributeError, ValueError):
        return str(getattr(getattr(location, "path", None), "name", "") or "")


def available_ltx_loras(resolver: Any = None) -> list[dict[str, Any]]:
    """Every local LoRA with its fit for LTX-2, for the pickers.  ``resolver`` is a ``RegistryLoraResolver``
    (default: the cached registry snapshot, no scan).  A file that does not fit is listed with its reason."""

    from src.assets import AssetKind

    bound = resolver or RegistryLoraResolver(cache_only=True, rule=LTX2_RULE)
    registry = bound._get_registry()  # noqa: SLF001 - the resolver's own registry
    if getattr(registry, "webui_root", None) is None:
        return []
    snapshot = (
        registry.cached_snapshot()
        if bound._cache_only
        else registry.refresh(  # noqa: SLF001
            kinds={AssetKind.LORA}
        ).snapshot
    )
    rows: list[dict[str, Any]] = []
    for record in snapshot.records_for(AssetKind.LORA):
        location = next((loc for loc in record.locations if loc.kind is AssetKind.LORA), None)
        if location is None:
            continue
        decision = classify_lora_fit(LTX2_RULE, _file_name(location), record)
        rows.append(
            {
                "name": decision.name,
                "fits": decision.runnable,
                "status": decision.status.value,
                "reason": decision.reason,
            }
        )
    return sorted(rows, key=lambda row: (not row["fits"], row["name"].lower()))


_LORA_SUFFIXES = (".safetensors", ".pt", ".pth", ".ckpt", ".bin")


def _lookup_key(name: str) -> str:
    """The registry's key for a LoRA name: the path below the loras folder without its file extension."""

    lowered = name.lower()
    for suffix in _LORA_SUFFIXES:
        if lowered.endswith(suffix):
            return name[: -len(suffix)]
    return name


#: Fits already read from the registry, by (WebUI root, name): the files' stat, when, the decision and the file name.
_KNOWN: dict[tuple[str, str], tuple[tuple[Any, ...], float, KleinLoraDecision, str]] = {}
_KNOWN_SECONDS: Final = 600.0


def _files_stat(paths: Sequence[Path]) -> tuple[Any, ...] | None:
    try:
        return tuple((str(p), (found := p.stat()).st_size, found.st_mtime_ns) for p in paths)
    except OSError:
        return None


def _decide_shared(key: str, name: str) -> tuple[KleinLoraDecision, str]:
    """The registry's answer, asked once: Preview and build of one submit share it, on any thread.

    Only a LoRA that fits is remembered, and only while its files keep their size and time, so a file that is gone or
    was replaced is always looked up again.  A remembered answer also ends after ten minutes."""

    bound = RegistryLoraResolver(rule=LTX2_RULE)
    root = str(getattr(bound._get_registry(), "webui_root", None) or "")  # noqa: SLF001
    known = _KNOWN.get((root, key))
    if (
        known is not None
        and time.monotonic() - known[1] < _KNOWN_SECONDS
        and _files_stat([Path(item[0]) for item in known[0]]) == known[0]
    ):
        return known[2], known[3]
    _KNOWN.pop((root, key), None)
    decision, record = bound.decide(key)
    file_name = _record_file_name(record) or name
    paths = [
        Path(loc.path)
        for loc in getattr(record, "locations", ()) or ()
        if getattr(loc, "path", None)
    ]
    stat = _files_stat(paths)
    if decision.status is KleinLoraStatus.COMPATIBLE and stat:
        _KNOWN[(root, key)] = (stat, time.monotonic(), decision, file_name)
    return decision, file_name


def remember_ltx_lora(name: str) -> None:
    """Look ``name`` up now (on a worker) for the check that follows on the form's thread; its answer is that one's."""

    try:
        _decide(name, None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return


def _record_file_name(record: Any) -> str:
    from src.assets import AssetKind

    location = next(
        (loc for loc in getattr(record, "locations", ()) or () if loc.kind is AssetKind.LORA), None
    )
    return _file_name(location) if location is not None else ""


def _decide(
    name: str, resolver: Callable[[str], KleinLoraDecision] | None
) -> tuple[KleinLoraDecision, str]:
    """The fit decision for the typed or picked ``name`` and the ComfyUI ``lora_name`` to run.

    The registry is asked with the name as it keys it (no extension); the file name kept is the one ComfyUI lists
    (extension and subfolder), taken from the record the lookup found.  A resolver that is only a callable (no record
    to read) keeps the name as given."""

    key = _lookup_key(name)
    if resolver is None:
        return _decide_shared(key, name)
    decide = getattr(resolver, "decide", None)
    if not callable(decide):
        return resolver(key), name
    decision, record = decide(key)
    return decision, _record_file_name(record) or name


def _strength(label: str, raw: Any) -> float:
    text = str(raw if raw is not None else "").strip()
    if not text:
        return LTX_LORA_DEFAULT_STRENGTH
    try:
        value = float(text)
    except ValueError as exc:
        raise ValueError(f"{label}: the strength must be a number.") from exc
    if not math.isfinite(value) or not LTX_LORA_STRENGTH_MIN <= value <= LTX_LORA_STRENGTH_MAX:
        raise ValueError(
            f"{label}: the strength must be between {LTX_LORA_STRENGTH_MIN:g} and {LTX_LORA_STRENGTH_MAX:g}."
        )
    return value


def resolve_ltx_loras(
    spec: Any,
    raw: Any,
    resolver: Callable[[str], KleinLoraDecision] | None = None,
) -> list[dict[str, Any]] | None:
    """Validate the operator's slot and return the frozen record, or None when no LoRA was chosen.

    ``resolver`` answers the LTX-2 fit question for a name (default: the local asset registry, asked once per submit).
    A slot that carries a ``sha256`` (from an earlier clip or a recipe) must still name that exact file."""

    if (
        raw is None
        or raw == ""
        or (isinstance(raw, Sequence) and not isinstance(raw, str) and not len(raw))
    ):
        return None
    name = str(getattr(spec, "display_name", None) or getattr(spec, "workflow_id", "workflow"))
    if not accepts_ltx_loras(spec):
        raise ValueError(f"'{name}' does not take a LoRA.")
    if not isinstance(raw, (list, tuple)) or not all(isinstance(slot, Mapping) for slot in raw):
        raise ValueError("The LoRA choice must be a list of slots.")
    if len(raw) > MAX_LTX_LORA_SLOTS:
        raise ValueError(f"At most {MAX_LTX_LORA_SLOTS} LoRA can be added to an LTX-2.5 clip.")
    frozen: list[dict[str, Any]] = []
    for slot in raw:
        unknown = sorted(
            set(slot) - {"name", "strength", "sha256", "evidence_source", "evidence_raw_value"}
        )
        if unknown:
            raise ValueError(f"Unknown LoRA setting: {', '.join(unknown)}.")
        lora = str(slot.get("name") or "").strip().replace("\\", "/")
        if not lora:
            raise ValueError("Choose a LoRA file.")
        strength = _strength(lora, slot.get("strength"))
        decision, file_name = _decide(lora, resolver)
        if decision.status is not KleinLoraStatus.COMPATIBLE:
            raise ValueError(
                f"LoRA '{lora}' is not used: {decision.reason}. Only LoRAs made for LTX-2 or LTX-2.5 are "
                "accepted here."
            )
        wanted = str(slot.get("sha256") or "").strip().lower()
        if wanted and wanted != str(decision.sha256 or "").lower():
            raise ValueError(
                f"The file of LoRA '{lora}' has changed since it was chosen for this clip. Choose the LoRA again "
                "to use the file as it is now."
            )
        frozen.append(
            {
                "name": file_name,
                "strength": strength,
                "sha256": decision.sha256,
                "evidence_source": decision.evidence_source,
                "evidence_raw_value": decision.evidence_raw_value,
            }
        )
    return frozen


def verified_ltx_record(spec: Any, frozen: Any) -> list[dict[str, Any]]:
    """The frozen record of a queued job, shape-checked.  Its fit was decided at admission and is not re-asked here
    (the compiler is pure); the backend checks the file's presence and hash before dispatch."""

    if not accepts_ltx_loras(spec):
        raise ValueError("This workflow version does not take a LoRA; make the clip again.")
    slots = [dict(slot) for slot in frozen or ()]
    if len(slots) > MAX_LTX_LORA_SLOTS or any(
        not str(slot.get("name") or "").strip() or not slot.get("sha256") for slot in slots
    ):
        raise ValueError("This job's LoRA record is incomplete; make the clip again.")
    for slot in slots:
        _strength(str(slot["name"]), slot.get("strength"))
    return slots


def ltx_lora_slots(frozen: Any) -> list[dict[str, Any]]:
    """A frozen record back in the form's own terms (what a re-run restores), held to the file it ran with."""

    return [
        {key: slot[key] for key in ("name", "strength", "sha256") if slot.get(key) is not None}
        for slot in frozen or ()
        if isinstance(slot, Mapping)
    ]


def carry_ltx_loras(spec: Any, record: Any) -> tuple[list[dict[str, Any]], str]:
    """``(slots, why none)``: what a clip made from another keeps of its LoRA on ``spec``.

    Never a refusal: a workflow without the slot, or a file that is gone or changed, gives none and the reason, for the
    Preview to say."""

    slots = ltx_lora_slots(record)
    if not slots:
        return [], ""
    try:
        resolve_ltx_loras(spec, slots)
    except ValueError as wrong:
        return [], str(wrong)
    return slots, ""


def ltx_lora_text(slots: Any) -> str:
    """``style.safetensors 0.8``, for a summary line."""

    return " + ".join(
        f"{slot.get('name')} {_strength(str(slot.get('name')), slot.get('strength')):g}"
        for slot in slots or ()
    )


def apply_ltx_loras(spec: Any, graph: Mapping[str, Any], frozen: Any) -> dict[str, Any]:
    """The compiled graph with a stock ``LoraLoaderModelOnly`` between the transformer loader and its users."""

    record = verified_ltx_record(spec, frozen)
    result = deepcopy(dict(graph))
    if not record:
        return result
    loaders = [nid for nid, node in result.items() if node.get("class_type") == _UNET]
    if len(loaders) != 1:
        raise ValueError("The graph has no single transformer loader to put a LoRA after.")
    base = loaders[0]
    consumers = [
        (nid, key)
        for nid, node in result.items()
        for key, value in node.get("inputs", {}).items()
        if value == [base, 0]
    ]
    tail = base
    for position, slot in enumerate(record):
        node_id = str(int(_NODE_ID) + position)
        if node_id in result:
            raise ValueError(f"LoRA node id {node_id} is already used by the graph.")
        result[node_id] = {
            "class_type": _LOADER,
            "inputs": {
                "model": [tail, 0],
                "lora_name": slot["name"],
                "strength_model": float(slot["strength"]),
            },
        }
        tail = node_id
    for nid, key in consumers:
        result[nid]["inputs"][key] = [tail, 0]
    return result


def ltx_lora_file_issues(frozen: Any, folders: Sequence[Path]) -> tuple[str, ...]:
    """Why the file ComfyUI would serve is not the one admitted (empty when it is).

    Every same-named file in every configured LoRA folder must hold the admitted bytes."""

    issues: list[str] = []
    for slot in frozen or ():
        filename = slot["name"]
        found = [p for p in dict.fromkeys(root / filename for root in folders) if p.is_file()]
        if not found:
            issues.append(f"LoRA missing: {filename} (put it in a ComfyUI 'loras' folder).")
        for path in found:
            try:
                if sha256_file(path) != slot["sha256"]:
                    issues.append(f"LoRA SHA-256 differs from the one admitted: {path}")
            except OSError as exc:
                issues.append(f"LoRA could not be verified: {path}: {exc}")
    return tuple(issues)


def loras_folders(config: Any, label: str) -> Any:
    """The ComfyUI ``loras`` folders for ``config`` (None: the default launch config); ValueError naming ``label``."""

    from src.video.workflow_asset_integrity import model_folders

    if config is None:
        from src.video.comfy_process_manager import build_default_comfy_process_config

        config = build_default_comfy_process_config()
    try:
        return model_folders(
            tuple(getattr(config, "command", ()) or ()),
            getattr(config, "working_dir", None),
            extra_kinds=("loras",),
        )["loras"]
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} files cannot be verified: {exc}") from exc


def verify_ltx_lora_files(spec: Any, stage_config: Mapping[str, Any], config: Any) -> None:
    """Before dispatch: the frozen LoRA is in a ComfyUI loras folder (from ``config``) and holds the admitted bytes."""

    frozen = stage_config.get(LTX_LORAS_KEY)
    if not frozen:
        return
    record = verified_ltx_record(spec, frozen)
    folders = loras_folders(config, "LoRA")
    issues = ltx_lora_file_issues(record, folders)
    if issues:
        raise ValueError("; ".join(issues))


def unlisted_ltx_lora_files(frozen: Any, object_info: Mapping[str, Any]) -> tuple[str, ...]:
    """Chosen file names the running ComfyUI does not offer to ``LoraLoaderModelOnly``."""

    if not frozen:
        return ()
    loader = (object_info or {}).get(_LOADER) or {}
    entry = ((loader.get("input") or {}).get("required") or {}).get("lora_name") or []
    offered: Any = entry[0] if entry else []
    if offered == "COMBO" and len(entry) > 1:
        offered = (entry[1] or {}).get("options") or []
    names = set(offered) if isinstance(offered, (list, tuple)) else set()
    return tuple(slot["name"] for slot in frozen if slot["name"] not in names)


__all__ = [
    "LTX25_LORA_VERSIONS",
    "LTX_LORA_WORKFLOWS",
    "LTX2_RULE",
    "LTX_LORAS_KEY",
    "LTX_LORA_LICENCE_NOTE",
    "LTX_LORA_SPEC_KEY",
    "MAX_LTX_LORA_SLOTS",
    "accepts_ltx_loras",
    "apply_ltx_loras",
    "available_ltx_loras",
    "carry_ltx_loras",
    "ltx_lora_file_issues",
    "ltx_lora_projection",
    "ltx_lora_slots",
    "ltx_lora_text",
    "normalize_evidence_value",
    "resolve_ltx_loras",
    "unlisted_ltx_lora_files",
    "verify_ltx_lora_files",
    "verified_ltx_record",
]
