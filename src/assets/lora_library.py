"""The operator's own LoRAs for the Wan2.2 helper slots (V64-LORA-LIBRARY): the pin rule, done at import, not in code.

``inspect_lora`` reads only the file's safetensors header and refuses, in plain words, whatever the two-expert Wan2.2
A14B graphs could not use in full. ``import_lora`` then records the file's name, size and SHA-256 with the expert the
operator chose, in one local JSON file written atomically. A LoRA already in a ComfyUI ``loras`` folder is used where it
is; any other is linked (or copied) into one. No model file is ever deleted or overwritten here: ``remove`` forgets the
record only.

``imported_helpers`` gives the records in the built-in pins' own shape, so the slots, the phone, recipes and the compiler
treat both alike. ``file_problem`` is the admission check of an imported file: at submit and again when the job runs.
Its words may be shown on the phone, so they name the file and never its folder.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Final

from src.assets.checkpoint_structure import read_tensor_table
from src.assets.wan_helper_lora_pins import WAN_HELPER_LORAS, WanHelperFile, WanHelperLora
from src.utils.atomic_io import atomic_write_json
from src.utils.settings_storage import resolve_settings_dir

logger = logging.getLogger(__name__)

LIBRARY_FILENAME: Final = "lora_library.json"
SCHEMA: Final = "stablenew.lora-library.v1"
EXPERTS: Final = ("high", "low", "both")
ID_PREFIX: Final = "own-"
#: The phone's helper list holds 32; the built-in ones keep room to grow.
MAX_IMPORTED: Final = 24
MAX_LABEL: Final = 60
DEFAULT_STRENGTH: Final = 0.8
#: Defaults the slots and the phone's steps can both show.
STRENGTH_CHOICES: Final = tuple(n / 10 for n in range(2, 11))
#: Kept free on the drive a LoRA is copied to.
_SPARE_BYTES: Final = 2 * 1024**3
_CHUNK: Final = 4 * 1024 * 1024

_DIM: Final = 5120
_FFN: Final = 13824
_BLOCKS: Final = 40
_ATTENTION: Final = {
    f"{kind}_attn.{part}": (_DIM, _DIM) for kind in ("self", "cross") for part in "qkvo"
}
#: ``(inputs, outputs)`` of every linear layer of a Wan2.2 A14B expert that a plain LoRA may change.
_BLOCK_LAYERS: Final = {**_ATTENTION, "ffn.0": (_DIM, _FFN), "ffn.2": (_FFN, _DIM)}
_OTHER_LAYERS: Final = {
    "text_embedding.0": (4096, _DIM),
    "text_embedding.2": (_DIM, _DIM),
    "time_embedding.0": (256, _DIM),
    "time_embedding.2": (_DIM, _DIM),
    "time_projection.1": (_DIM, 6 * _DIM),
    "head.head": (_DIM, 64),
}
_LAYERS: Final = {
    **{f"blocks.{n}.{name}": size for n in range(_BLOCKS) for name, size in _BLOCK_LAYERS.items()},
    **_OTHER_LAYERS,
}
#: ComfyUI reads both spellings: ``diffusion_model.blocks.0.ffn.0`` and ``lora_unet_blocks_0_ffn_0``.
_MODULES: Final = {
    **{f"diffusion_model.{name}": name for name in _LAYERS},
    **{f"lora_unet_{name.replace('.', '_')}": name for name in _LAYERS},
}
#: ComfyUI rewrites this doubled prefix only for a file that holds the marker key.
_DOUBLED: Final = "lora_unet__"
_DOUBLED_MARKER: Final = "lora_unet__blocks_0_cross_attn_k.lora_down.weight"
_KEY: Final = re.compile(
    r"^(?P<module>.+?)\.(?:(?P<down>lora_down|lora_A(?:\.default)?)\.weight"
    r"|(?P<up>lora_up|lora_B(?:\.default)?)\.weight|(?P<alpha>alpha))$"
)
_PAIRS: Final = {"lora_down": "lora_up", "lora_A": "lora_B", "lora_A.default": "lora_B.default"}
#: What an unusable file's keys say it is, tried in order.
_FAMILIES: Final = (
    (r"cross_attn[._](?:k|v)_img", "It is a Wan 2.1 image-to-video LoRA"),
    (r"double_blocks|single_blocks", "It looks like a FLUX or HunyuanVideo LoRA"),
    (
        r"input_blocks|output_blocks|down_blocks|up_blocks|lora_te",
        "It looks like a Stable Diffusion LoRA",
    ),
    (r"transformer_blocks", "It looks like an LTX or Qwen LoRA"),
)
_WIDTHS: Final = {
    1536: "It is made for the small Wan 1.3B model",
    3072: "It is made for the Wan 2.2 5B model",
}
_NEEDED: Final = "These slots take LoRAs for Wan 2.2 14B (A14B) only."
_NAME_TOKENS: Final = {
    "high": {"high", "highnoise", "hn", "h"},
    "low": {"low", "lownoise", "ln", "l"},
}


class LoraLibraryError(ValueError):
    """Why a LoRA cannot be imported, renamed, removed or used, in words for the operator."""


@dataclass(frozen=True)
class LoraInspection:
    """What the header of a usable file says."""

    path: Path
    label: str
    #: ``high`` or ``low`` when the name says so, else ``""``. A suggestion only: the operator chooses.
    suggested: str
    rank: int
    layers: int
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ImportedLora:
    id: str
    label: str
    expert: str
    default_strength: float
    name: str
    #: The file ComfyUI serves. Local only: never sent to the phone.
    path: str
    size_bytes: int
    sha256: str
    mtime_ns: int

    def helper(self) -> WanHelperLora:
        """The record in the built-in pins' shape."""

        file = WanHelperFile(self.name, self.size_bytes, self.sha256, "")
        return WanHelperLora(
            self.id,
            self.label,
            "",
            self.default_strength,
            file if self.expert != "low" else None,
            file if self.expert != "high" else None,
        )


_write_lock = threading.Lock()
_cache: tuple[tuple[str, int, int], tuple[ImportedLora, ...]] | None = None
_hashes: dict[tuple[str, int, int], str] = {}


# ------------------------------------------------------------------ reading a file


def suggest_expert(filename: str) -> str:
    """``high`` or ``low`` when exactly one of them is in the file's name, else ``""``."""

    tokens = set(re.split(r"[^a-z]+", Path(filename).stem.lower()))
    said = [half for half, words in _NAME_TOKENS.items() if tokens & words]
    return said[0] if len(said) == 1 else ""


def _family_reason(keys: Iterable[str]) -> str:
    text = "\n".join(keys)
    return next((said for pattern, said in _FAMILIES if re.search(pattern, text)), "")


def _module(raw: str, doubled: bool) -> str | None:
    if doubled and raw.startswith(_DOUBLED):
        raw = "lora_unet_" + raw.removeprefix(_DOUBLED)
    return _MODULES.get(raw)


def inspect_lora(path: str | Path) -> LoraInspection:
    """Read the header of ``path`` (no weight, no hash); ``LoraLibraryError`` for anything the slots cannot use."""

    file = Path(path)
    if file.suffix.lower() != ".safetensors":
        raise LoraLibraryError("Choose a .safetensors file.")
    try:
        shapes, _dtypes, metadata = read_tensor_table(file)
    except OSError as exc:
        raise LoraLibraryError(f"{file.name} could not be read.") from exc
    except ValueError as exc:
        raise LoraLibraryError(
            f"{file.name} is not a complete .safetensors file ({exc}). Download it again."
        ) from exc
    if any("dora_scale" in key or "lora_magnitude_vector" in key for key in shapes):
        raise LoraLibraryError(
            f"{file.name} is a DoRA (it holds dora_scale). The slots take plain LoRAs only."
        )
    family = _family_reason(shapes)
    if family:
        raise LoraLibraryError(f"{family}. {_NEEDED}")

    doubled = _DOUBLED_MARKER in shapes
    downs: dict[str, tuple[str, list[int]]] = {}
    ups: dict[str, tuple[str, list[int]]] = {}
    unknown: list[str] = []
    for key, shape in shapes.items():
        match = _KEY.match(key)
        module = _module(match["module"], doubled) if match else None
        if match is None or module is None:
            unknown.append(key)
        elif match["alpha"]:
            continue
        else:
            side, kind = (downs, match["down"]) if match["down"] else (ups, match["up"])
            if module in side:
                raise LoraLibraryError(f"{file.name} changes {module} twice.")
            side[module] = (kind, shape)
    if not downs and not ups and any(key.startswith("blocks.") for key in shapes):
        raise LoraLibraryError(
            f"{file.name} names its parts in a way ComfyUI does not read. Look for its ComfyUI version."
        )
    if not downs and not ups:
        raise LoraLibraryError(f"{file.name} is not a Wan LoRA. {_NEEDED}")
    if unknown:
        raise LoraLibraryError(
            f"{file.name} holds {len(unknown)} part(s) these slots cannot use, such as {unknown[0][:80]}. "
            "Part of it would be left out, so it is not imported."
        )
    ranks = _checked_ranks(file.name, downs, ups)
    return LoraInspection(
        file,
        _clean_default_label(file.stem),
        suggest_expert(file.name),
        max(ranks),
        len(downs),
        _notes(file.name, metadata),
    )


def _checked_ranks(
    name: str,
    downs: Mapping[str, tuple[str, list[int]]],
    ups: Mapping[str, tuple[str, list[int]]],
) -> set[int]:
    if downs.keys() != ups.keys():
        odd = sorted(downs.keys() ^ ups.keys())[0]
        raise LoraLibraryError(f"{name} is incomplete: half of {odd} is missing.")
    ranks = set()
    for module, (kind, down) in downs.items():
        up_kind, up = ups[module]
        inputs, outputs = _LAYERS[module]
        if _PAIRS[kind] != up_kind or len(down) != 2 or len(up) != 2 or down[0] != up[1]:
            raise LoraLibraryError(f"{name}: the two halves of {module} do not belong together.")
        if (down[1], up[0]) != (inputs, outputs):
            width = down[1] if module.endswith(("attn.q", "attn.k", "attn.v", "attn.o")) else 0
            said = _WIDTHS.get(width, f"{module} has the wrong size for this model")
            raise LoraLibraryError(f"{said}. {_NEEDED}")
        ranks.add(down[0])
    return ranks


def _notes(name: str, metadata: Mapping[str, Any]) -> tuple[str, ...]:
    """What the header cannot settle: Wan 2.1 and 2.2 14B text-to-video LoRAs have the same shapes."""

    said = " ".join(
        [
            name,
            *(str(metadata.get(key) or "") for key in ("ss_base_model_version", "ss_output_name")),
        ]
    ).lower()
    notes = []
    if not re.search(r"wan[ ._-]?2[ ._-]?2|(?<!\d)22(?!\d)", said):
        notes.append(
            "The file does not say it was made for Wan 2.2; a Wan 2.1 LoRA looks the same here."
        )
    if "t2v" in said and "i2v" not in said:
        notes.append("It says text-to-video; the slots are used for clips from a picture.")
    return tuple(notes)


# ------------------------------------------------------------------ the library file


def library_path() -> Path:
    return resolve_settings_dir() / LIBRARY_FILENAME


def _record(raw: Any) -> ImportedLora:
    if not isinstance(raw, Mapping):
        raise ValueError("a record is not an object")
    item = ImportedLora(**raw)
    texts = (item.id, item.label, item.name, item.path, item.sha256)
    if (
        not all(isinstance(value, str) and value for value in texts)
        or item.expert not in EXPERTS
        or item.default_strength not in STRENGTH_CHOICES
        or type(item.size_bytes) is not int
        or type(item.mtime_ns) is not int
        or item.name != Path(item.name).name
        or item.id != _record_id(item.sha256, item.expert)
    ):
        raise ValueError(f"record {item.id!r} is not valid")
    return item


def load_library() -> tuple[ImportedLora, ...]:
    """Every imported LoRA, oldest first. ``LoraLibraryError`` when the file exists but cannot be read."""

    global _cache
    path = library_path()
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        held = _cache
        if held is not None and held[0] == key:
            return held[1]
        body = json.loads(path.read_text(encoding="utf-8"))
        if body["schema"] != SCHEMA:
            raise ValueError("unknown schema")
        records = tuple(_record(raw) for raw in body["loras"])
    except FileNotFoundError:
        return ()
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise LoraLibraryError(
            f"The LoRA library file cannot be read ({exc}). It was left as it is."
        ) from exc
    _cache = (key, records)
    return records


def _save(records: Sequence[ImportedLora]) -> None:
    global _cache
    path = library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        path, {"schema": SCHEMA, "loras": [asdict(item) for item in records]}, indent=2
    )
    _cache = None


def imported_helpers() -> tuple[WanHelperLora, ...]:
    """The library in the pins' shape; an unreadable library offers none (it is logged, and managing it says why)."""

    try:
        return tuple(item.helper() for item in load_library())
    except LoraLibraryError as exc:
        logger.warning("Imported LoRAs are not offered: %s", exc)
        return ()


def is_imported_id(helper_id: Any) -> bool:
    return isinstance(helper_id, str) and helper_id.startswith(ID_PREFIX)


# ------------------------------------------------------------------ admission


def file_problem(helper_id: str) -> str:
    """Why an imported LoRA's file is not the one that was imported, or ``""`` when it is.

    An untouched file (same size and time) is not read again; a touched one is hashed, once per change."""

    item = next((entry for entry in load_library() if entry.id == helper_id), None)
    if item is None:
        return "This LoRA is no longer in the LoRA library. Import it again or choose another."
    path = Path(item.path)
    try:
        stat = path.stat()
        if stat.st_size == item.size_bytes and stat.st_mtime_ns == item.mtime_ns:
            return ""
        same = stat.st_size == item.size_bytes and _hash(path, stat) == item.sha256
    except FileNotFoundError:
        return f"{item.label}: the file {item.name} is missing."
    except OSError:
        return f"{item.label}: the file {item.name} cannot be read."
    if same:
        return ""
    return f"{item.label}: the file {item.name} changed since it was imported."


def _hash(path: Path, stat: os.stat_result) -> str:
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _hashes:
        _hashes[key] = _sha256(path)
    return _hashes[key]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ------------------------------------------------------------------ changing the library


def _record_id(sha256: str, expert: str) -> str:
    return f"{ID_PREFIX}{sha256[:16]}-{expert}"


def _clean_default_label(stem: str) -> str:
    return " ".join(re.sub(r"[\\/_\s]+", " ", stem).split())[:MAX_LABEL].strip() or "My LoRA"


def _checked_label(raw: Any, records: Iterable[ImportedLora]) -> str:
    label = " ".join(str(raw or "").split())
    if not label:
        raise LoraLibraryError("Give the LoRA a name.")
    if len(label) > MAX_LABEL:
        raise LoraLibraryError(f"The name can have at most {MAX_LABEL} characters.")
    if re.search(r"[\\/]", label) or not label.isprintable():
        raise LoraLibraryError("The name cannot hold a slash or a control character.")
    taken = [*(item.label for item in WAN_HELPER_LORAS), *(item.label for item in records), "None"]
    if label.casefold() in {name.casefold() for name in taken}:
        raise LoraLibraryError(f"“{label}” is already used. Choose another name.")
    return label


def _checked_digest(sha256: str, records: Iterable[ImportedLora]) -> None:
    for pin in WAN_HELPER_LORAS:
        if any(file is not None and file.sha256 == sha256 for file in (pin.high, pin.low)):
            raise LoraLibraryError(f"This file is already built in, as {pin.label}.")
    for item in records:
        if item.sha256 == sha256:
            raise LoraLibraryError(f"This file is already in the library, as {item.label}.")


def import_lora(
    path: str | Path,
    *,
    label: str,
    expert: str,
    folders: Sequence[Path],
    default_strength: float = DEFAULT_STRENGTH,
) -> ImportedLora:
    """Add ``path`` for ``expert``. ``folders``: ComfyUI's ``loras`` folders, in its own search order.

    Slow (it hashes the file and may copy it): run it off the GUI thread."""

    if expert not in EXPERTS:
        raise LoraLibraryError("Choose the expert it is for: high noise, low noise or both.")
    if default_strength not in STRENGTH_CHOICES:
        raise LoraLibraryError("The strength must be from 0.2 to 1.0, in steps of 0.1.")
    source = inspect_lora(path).path.absolute()
    with _write_lock:
        records = load_library()
        if len(records) >= MAX_IMPORTED:
            raise LoraLibraryError(
                f"The library is full ({MAX_IMPORTED} LoRAs). Remove one you no longer use."
            )
        name = _checked_label(label, records)
        try:
            before = source.stat()
            sha256 = _sha256(source)
            _checked_digest(sha256, records)
            placed = _placed(source, sha256, before.st_size, folders)
            after = placed.stat()
        except OSError as exc:
            raise LoraLibraryError(
                f"{source.name} could not be imported: {exc.strerror or exc}."
            ) from exc
        if after.st_size != before.st_size or source.stat().st_mtime_ns != before.st_mtime_ns:
            raise LoraLibraryError(f"{source.name} changed while it was being imported. Try again.")
        item = ImportedLora(
            _record_id(sha256, expert),
            name,
            expert,
            float(default_strength),
            placed.name,
            str(placed),
            after.st_size,
            sha256,
            after.st_mtime_ns,
        )
        _save([*records, item])
    return item


def _placed(source: Path, sha256: str, size: int, folders: Sequence[Path]) -> Path:
    """The file ComfyUI will serve under ``source``'s name: itself, an equal one already there, or a new link or copy."""

    present = [folder for folder in dict.fromkeys(folders) if folder.is_dir()]
    if not present:
        raise LoraLibraryError("No ComfyUI 'loras' folder was found on this PC.")
    same_name = [folder / source.name for folder in present if (folder / source.name).is_file()]
    for held in same_name:
        # Whichever same-named file ComfyUI picks must be this one: the check before every run says the same.
        if not os.path.samefile(held, source) and (
            held.stat().st_size != size or _sha256(held) != sha256
        ):
            raise LoraLibraryError(
                f"ComfyUI already has a different file named {source.name}. Rename yours, then import it."
            )
    if same_name:
        return same_name[0]
    pinned = [file.name for pin in WAN_HELPER_LORAS for file in (pin.high, pin.low) if file]
    beside = (folder for folder in present if any((folder / name).is_file() for name in pinned))
    target = next(beside, present[0]) / source.name
    try:
        os.link(source, target)  # the same drive: no second copy of the data
        return target
    except FileExistsError as exc:
        raise LoraLibraryError(f"{source.name} appeared in ComfyUI's folder. Try again.") from exc
    except OSError:
        pass  # another drive, or one without links
    return _copied(source, target, sha256, size)


def _copied(source: Path, target: Path, sha256: str, size: int) -> Path:
    if shutil.disk_usage(target.parent).free < size + _SPARE_BYTES:
        raise LoraLibraryError(
            f"There is not enough free space to copy {source.name} into ComfyUI's folder."
        )
    partial = target.with_name(f".{target.name}.{os.getpid()}.importing")
    try:
        with source.open("rb") as reader, partial.open("xb") as writer:
            shutil.copyfileobj(reader, writer, _CHUNK)
        if _sha256(partial) != sha256:
            raise LoraLibraryError(f"The copy of {source.name} is not the same file. Try again.")
        if target.exists():
            raise LoraLibraryError(f"{source.name} appeared in ComfyUI's folder. Try again.")
        try:
            os.link(partial, target)  # refuses an existing file
        except FileExistsError as exc:
            raise LoraLibraryError(
                f"{source.name} appeared in ComfyUI's folder. Try again."
            ) from exc
        except OSError:  # a drive without links; on Windows a rename refuses an existing file too
            os.rename(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def _changed(helper_id: str, change: Any) -> None:
    with _write_lock:
        records = load_library()
        if all(item.id != helper_id for item in records):
            raise LoraLibraryError("This LoRA is no longer in the library.")
        _save(change(records))


def rename_lora(helper_id: str, label: str) -> None:
    """A new name. The id stays, so queued jobs, recipes and finished clips keep their LoRA."""

    def change(records: Sequence[ImportedLora]) -> list[ImportedLora]:
        name = _checked_label(label, [item for item in records if item.id != helper_id])
        return [replace(item, label=name) if item.id == helper_id else item for item in records]

    _changed(helper_id, change)


def remove_lora(helper_id: str) -> None:
    """Forget the record. The model file stays; a queued clip that uses it is refused when it runs."""

    _changed(helper_id, lambda records: [item for item in records if item.id != helper_id])


__all__ = [
    "DEFAULT_STRENGTH",
    "EXPERTS",
    "MAX_IMPORTED",
    "STRENGTH_CHOICES",
    "ImportedLora",
    "LoraInspection",
    "LoraLibraryError",
    "file_problem",
    "import_lora",
    "imported_helpers",
    "inspect_lora",
    "is_imported_id",
    "library_path",
    "load_library",
    "remove_lora",
    "rename_lora",
    "suggest_expert",
]
