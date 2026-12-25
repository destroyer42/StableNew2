"""LORA-SCAN-NEW: which model a LoRA was made for, as its side file says it, and how that label is written.

The label is ``baseModel`` in ``<name>.civitai.info``, the field every LoRA rule here already reads. ``stablenewLabel`` in
the same file records where the label came from, so that one set by hand is never overwritten by a lookup. The LoRA file
itself is only ever read.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from src.assets.adapter_evidence import classify_lora
from src.assets.compatibility import (
    EMBEDDED_BASE_MODEL_KEYS,
    SIDECAR_BASE_MODEL_KEYS,
    CompatibilityStatus,
)
from src.image_backends.comfy_qwen_image_lora import QWEN_IMAGE_21_RULE, _header_shapes
from src.image_backends.forge_klein_lora import KLEIN_4B_RULE, _squash, classify_lora_fit
from src.utils.atomic_io import atomic_write_text

MARK: Final = "stablenewLabel"
LOOKED_UP: Final = "looked_up"
FROM_FILE: Final = "file"
BY_HAND: Final = "hand"
SIDE_FILE: Final = "side_file"
SOURCE_WORDS: Final[Mapping[str, str]] = {
    LOOKED_UP: "looked up online",
    FROM_FILE: "read from the file",
    BY_HAND: "set by hand",
    SIDE_FILE: "from the info file next to it",
}
MAX_SIDE_FILE: Final = 8 * 1024 * 1024
MAX_WORDS: Final = 50


class LabelError(ValueError):
    """The label was not written; the text is one plain sentence without a path."""


class LabelKept(LabelError):
    """A lookup met a label that is already there, so it wrote nothing."""


@dataclass(frozen=True, slots=True)
class LoraFamily:
    id: str
    name: str
    base_model: str  # what is written as ``baseModel``; each model's own rule accepts it
    group: str  # the asset registry's family where it has one


FAMILIES: Final = (
    LoraFamily("sdxl", "SDXL", "SDXL 1.0", "sdxl"),
    LoraFamily("pony", "Pony (SDXL)", "Pony", "sdxl"),
    LoraFamily("illustrious", "Illustrious (SDXL)", "Illustrious", "sdxl"),
    LoraFamily("sd1", "Stable Diffusion 1.5", "SD 1.5", "sd1"),
    LoraFamily("sd2", "Stable Diffusion 2", "SD 2.1", "sd2"),
    LoraFamily("sd3", "Stable Diffusion 3", "SD 3.5", "sd3"),
    LoraFamily("flux1", "FLUX.1", "Flux.1 D", "flux"),
    LoraFamily("klein_4b", "FLUX.2 Klein 4B", "FLUX.2 Klein 4B", "flux"),
    LoraFamily("klein_9b", "FLUX.2 Klein 9B", "FLUX.2 Klein 9B", "flux"),
    LoraFamily("zimage_turbo", "Z-Image Turbo", "Z-Image-Turbo", "z_image"),
    LoraFamily("zimage_base", "Z-Image (base)", "Z-Image", "z_image"),
    LoraFamily("qwen_image", "Qwen-Image", "Qwen-Image", "qwen_image"),
    LoraFamily("qwen_image_21", "Qwen-Image 2.1", "Qwen-Image-2.1", "qwen_image"),
    LoraFamily("ideogram_4", "Ideogram 4", "Ideogram 4", "ideogram"),
    LoraFamily("ideogram_46", "Ideogram 4.6", "Ideogram 4.6", "ideogram"),
    LoraFamily("wan", "Wan (clips)", "Wan Video 2.2", "wan"),
    LoraFamily("ltx", "LTX (clips)", "LTX Video 2.5", "ltx"),
)
_BY_ID: Final = {family.id: family for family in FAMILIES}

#: Tested in order on ``_squash``ed values without the publisher; anchored, so another word never counts.
_SPELLINGS: Final = tuple(
    (family, re.compile(pattern))
    for family, pattern in (
        ("zimage_turbo", r"^zimageturbo"),
        ("zimage_base", r"^zimage(?:base)?$"),
        ("qwen_image_21", r"^qwen(?:image)?21"),
        ("qwen_image", r"^qwenimage(?:20b)?$"),
        ("ideogram_46", r"^ideogram46"),
        ("ideogram_4", r"^ideogram4(?!\d)"),
        ("klein_4b", r"^flux2klein(?:base)?4b$"),
        ("klein_9b", r"^flux2klein(?:base)?9b"),
        ("flux1", r"^flux1"),
        ("pony", r"^pony"),
        ("illustrious", r"^illustrious"),
        ("sdxl", r"^noobai|^sdxl|^stablediffusionxl"),
        ("sd3", r"^(?:sd|stablediffusion)v?3"),
        ("sd2", r"^(?:sd|stablediffusion)v?2"),
        ("sd1", r"^(?:sd|stablediffusion)v?1"),
        ("wan", r"^wan(?:video|ai)?\d"),
        ("ltx", r"^ltx"),
    )
)


def family_by_id(family_id: str) -> LoraFamily | None:
    return _BY_ID.get(family_id)


def family_of(raw: Any) -> LoraFamily | None:
    """The family a base-model label names, or None when it names none or does not decide (``FLUX.2``)."""

    value = _squash(raw).rsplit("/", 1)[-1]
    return next((_BY_ID[key] for key, pattern in _SPELLINGS if pattern.search(value)), None)


@dataclass(frozen=True, slots=True)
class LoraLabel:
    text: str = ""
    family: LoraFamily | None = None
    source: str = ""

    @property
    def missing(self) -> bool:
        return not self.text

    @property
    def words(self) -> str:
        if self.missing:
            return "No label yet"
        return f"{self.family.name if self.family else self.text} ({SOURCE_WORDS[self.source]})"


def _side_label(data: Mapping[str, Any]) -> str:
    return next(
        (
            str(data[key]).strip()
            for key in SIDECAR_BASE_MODEL_KEYS
            if str(data.get(key) or "").strip()
        ),
        "",
    )


def _mark_of(data: Mapping[str, Any]) -> str:
    mark = data.get(MARK)
    source = mark.get("source") if isinstance(mark, Mapping) else None
    return str(source) if source in SOURCE_WORDS else SIDE_FILE


def label_of(record: Any, path: Path | None = None) -> LoraLabel:
    """What an ``AssetRecord`` is labelled for. An own header that settles nothing is no label."""

    for location in getattr(record, "locations", ()) or ():
        side = getattr(location, "sidecar_metadata", None)
        if (
            path is not None
            and getattr(location, "path", path) != path
            or not isinstance(side, Mapping)
        ):
            continue
        text = _side_label(side)
        if text:
            return LoraLabel(text, family_of(text), _mark_of(side))
    embedded = getattr(record, "embedded_metadata", None)
    stated = [
        str(embedded[key]).strip()
        for key in EMBEDDED_BASE_MODEL_KEYS
        if isinstance(embedded, Mapping) and str(embedded.get(key) or "").strip()
    ]
    for text in stated:
        family = family_of(text)
        if family is not None:
            return LoraLabel(text, family, FROM_FILE)
    if (
        stated
    ):  # "FLUX.2" or "Qwen", settled by the layers' width: those models already take the file
        for key, rule in (("klein_4b", KLEIN_4B_RULE), ("qwen_image_21", QWEN_IMAGE_21_RULE)):
            if classify_lora_fit(rule, "", record).runnable:
                return LoraLabel(stated[0], _BY_ID[key], FROM_FILE)
    return LoraLabel()


def file_names(record: Any) -> LoraFamily | None:
    """The family the file's own metadata names, whatever its info file says."""

    embedded = getattr(record, "embedded_metadata", None)
    if not isinstance(embedded, Mapping):
        return None
    found = (family_of(embedded.get(key)) for key in EMBEDDED_BASE_MODEL_KEYS if embedded.get(key))
    return next((family for family in found if family is not None), None)


def label_for_another(record: Any, family: str) -> LoraLabel | None:
    """The label, when it names a model outside ``family`` that the registry has no family for (Klein, Wan)."""

    status = getattr(getattr(record, "compatibility", None), "status", None)
    if status is not CompatibilityStatus.UNKNOWN:
        return None
    label = label_of(record)
    return label if label.family is not None and label.family.group != family else None


# -- writing -------------------------------------------------------------------------------------------------------


def side_file(path: Path) -> Path:
    """The info file the registry reads for this LoRA, or the one to make."""

    first = path.with_name(f"{path.name}.civitai.info")
    return first if first.exists() else path.with_name(f"{path.stem}.civitai.info")


def _read_side_file(target: Path) -> dict[str, Any]:
    try:
        with target.open("rb") as stream:
            raw = stream.read(MAX_SIDE_FILE + 1)
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise LabelError(
            "The info file next to this LoRA cannot be read, so it was left as it is."
        ) from error
    try:
        data = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_SIDE_FILE else None
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise LabelError("The info file next to this LoRA is damaged, so it was left as it is.")
    return data


def write_label(
    path: Path, base_model: str, source: str, *, trigger_words: Sequence[str] = ()
) -> Path:
    """Write or merge the label into the side file; every other key stays. A failed write leaves the old file.

    Only a label set by hand, or a suggestion the owner confirmed, replaces one that is there.
    """

    if source not in (LOOKED_UP, FROM_FILE, BY_HAND) or not base_model.strip():
        raise ValueError("A label needs a base model and a source")
    if not path.is_file():
        raise LabelError("This LoRA is not on the PC now.")
    target = side_file(path)
    if not target.resolve().is_relative_to(path.parent.resolve()):
        raise LabelError(
            "The info file next to this LoRA points to another folder, so it was left as it is."
        )
    data = _read_side_file(target)
    if source == LOOKED_UP and _side_label(data):
        raise LabelKept("This LoRA already has a label, so the lookup left it as it is.")
    data["baseModel"] = base_model.strip()
    if (
        "base_model" in data
    ):  # the other spelling the rules read: two different answers would refuse the LoRA
        data["base_model"] = data["baseModel"]
    data[MARK] = {"source": source}
    model = data.get("model")
    has_words = data.get("trainedWords") or (isinstance(model, dict) and model.get("trainedWords"))
    words = [word for word in trigger_words if word][:MAX_WORDS]
    if words and not has_words:
        data["trainedWords"] = words
    try:
        atomic_write_text(target, json.dumps(data, indent=2, ensure_ascii=False))
    except (OSError, ValueError) as error:
        raise LabelError("The label could not be saved. The files are as they were.") from error
    return target


# -- a suggestion from the file itself -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Suggestion:
    family: LoraFamily
    why: str


_DOUBLE = re.compile(r"(?:^|[._])double_blocks[._](\d+)[._]")
_SINGLE = re.compile(r"(?:^|[._])single_(?:transformer_)?blocks[._](\d+)[._]")
_JOINT = re.compile(r"(?:^|[._])(?<!single_)transformer_blocks[._](\d+)[._]")
_INPUT = re.compile(
    r"(?:qkv|to_[qkv]|to_qkv_mlp_proj|linear1)\.(?:lora_down|lora_A)(?:\.default)?\.weight$"
)
_ZIMAGE = re.compile(r"(?:^|[._])layers[._]\d+[._](?:attention|adaLN_modulation)[._]")
_WAN = re.compile(r"(?:^|[._])blocks[._]\d+[._](?:cross_attn|self_attn)[._]")


def _last(pattern: re.Pattern[str], names: Sequence[str]) -> int:
    return max(
        (int(found.group(1)) for name in names if (found := pattern.search(name))), default=-1
    )


def suggest_from_header(
    shapes: Mapping[str, Sequence[int]], metadata: Mapping[str, Any]
) -> Suggestion | None:
    """The family the tensor names and sizes point to; None when they fit more than one."""

    evidence = classify_lora({key: list(shape) for key, shape in shapes.items()}, {}, metadata)
    if evidence.conflicts:
        return None
    if evidence.tensor_family in ("sd1", "sd2", "sdxl"):
        return Suggestion(_BY_ID[evidence.tensor_family], "its layers have that model's sizes")
    names = list(shapes)
    widths = {int(shape[-1]) for key, shape in shapes.items() if shape and _INPUT.search(key)}
    double = max(_last(_DOUBLE, names), _last(_JOINT, names))
    single = _last(_SINGLE, names)
    if single >= 0:
        if widths == {4096}:
            return Suggestion(_BY_ID["klein_9b"], "its layers are as wide as that model's")
        # Both are 3072 wide: FLUX.1 has 19 and 38 blocks, Klein 4B has 5 and 20.
        if widths == {3072} and (double >= 5 or single >= 20):
            return Suggestion(_BY_ID["flux1"], "it has that model's number of layers")
        if widths == {3072} and (double, single) == (4, 19):
            return Suggestion(_BY_ID["klein_4b"], "it has that model's number of layers")
        return None
    if any(_ZIMAGE.search(name) for name in names):
        return Suggestion(
            _BY_ID["zimage_turbo"], "it has Z-Image's layers; the file does not say Turbo or base"
        )
    if _last(_JOINT, names) >= 19 and widths == {3072}:
        return Suggestion(_BY_ID["qwen_image"], "it has that model's number of layers")
    if any(_WAN.search(name) for name in names):
        return Suggestion(_BY_ID["wan"], "it has that model's layers")
    return None


@lru_cache(maxsize=512)
def _suggest(
    path: str, size: int, mtime_ns: int, stated: tuple[tuple[str, str], ...]
) -> Suggestion | None:
    del size, mtime_ns
    try:
        return suggest_from_header(_header_shapes(path), dict(stated))
    except (ValueError, IndexError):
        return None


def suggest_family(path: Path, record: Any) -> Suggestion | None:
    """Reads the file's header once per version of the file. Never a label by itself: the owner confirms it."""

    embedded = getattr(record, "embedded_metadata", None)
    stated = tuple(
        (key, str(embedded[key])[:80])
        for key in EMBEDDED_BASE_MODEL_KEYS
        if isinstance(embedded, Mapping) and embedded.get(key)
    )
    try:
        stat = path.stat()
    except OSError:
        return None
    return _suggest(str(path), stat.st_size, stat.st_mtime_ns, stated)
