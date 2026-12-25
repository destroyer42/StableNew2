"""PHONE-CONTROL P3 (CTL-PACKS): the ``packs`` and ``pack/<id>[/<page>]`` catalog sections (design 5.1).

The packs are the ones the Operator Site offers (``SitePackCatalog``: the JSON packs in the PC's pack folder, read on
the Tk thread). A pack's rows are the pack builder's own (``prompt_pack_rows``), so row N here is the row the compiler
makes for N. The phone is shown and may edit a row's **words** only: its LoRAs, embeddings and conditioning stay as the
pack has them and are counted, never named.

``packs`` lists every pack with a short start of each row; ``pack/<id>`` (then ``pack/<id>/2`` and so on) holds the
rows in full, so the pack screen also works while the PC is away. Ids are the first 16 hex of the SHA-256 of the pack's
name; the digest is the pack file's SHA-256, which a request names so an edited pack is never run by mistake. For a
gateway that lists ``pack_variations``, the first page also holds the pack's Matrix slots and how many variations a row
makes as authored, so the phone can add to them for one run (``pack_variations``). Drive and share paths in a prompt
are reduced to their last part; labels hold no ``/`` or ``\\``. Nothing here writes a pack.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import product
from operator import itemgetter
from pathlib import PureWindowsPath
from typing import Any

from src.app.phone_control.plan import ControlContext, Section, SectionSource
from src.app.review_gateway_protocol import encode_json
from src.app.site_pack_catalog import pack_digest
from src.conditioning.controlnet import convert_legacy_slot
from src.pipeline.matrix_expansion_plan import (
    MatrixExpansionPlan,
    matrix_randomizer_limit_hint,
    plan_matrix_expansion,
)
from src.pipeline.prompt_pack_parser import PackRow
from src.promptpacks.model_sections import written_for
from src.promptpacks.storage import load_prompt_pack_document, prompt_pack_rows
from src.utils import review_gateway_flags as gateway_flags
from src.utils.picker_order import in_picker_order
from src.utils.prompt_packs import PromptPackInfo

log = logging.getLogger(__name__)

#: Design 5.1 bounds: packs listed, rows per pack, and the row text each section carries.
MAX_PACKS = 100
MAX_ROWS = 200
PREVIEW_CHARS = 1000
LIMITS = {"positive": 4000, "negative": 2000}
MAX_PAGES = 999
LABEL_CHARS = 60
#: The gateway feature that lets a phone add variations to a run, and what of a pack's slots its page holds. A pack
#: with more slots than this offers none; a slot the page cannot hold as it is stored is named, counted and ``fixed``.
VARIATIONS_FEATURE = gateway_flags.PACK_VARIATIONS
#: PMF-1: the gateway feature for the ``pack_fit`` section (an older gateway would refuse the section's name).
FIT_FEATURE = gateway_flags.PACK_FIT
SIZE_OFFER_FEATURE = gateway_flags.PACK_SIZE_OFFER
MAX_SHOWN_SLOTS = 12
MAX_SHOWN_VALUES = 64
SHOWN_NAME_CHARS = 64
SHOWN_VALUE_CHARS = 200
_SHOWN_SLOT_TEXT = 8000
#: A section's room for its body inside the 60 KiB document (``sections.MAX_SECTION_BYTES``).
_BODY_BYTES = 60 * 1024 - 1024
#: The previews are cut to these, in turn, until the ``packs`` section fits.
_PREVIEW_STEPS = (PREVIEW_CHARS, 400, 160, 60, 0)
#: A drive or share path inside a prompt; a prompt's own ``\\(`` escapes are not paths and stay.
_PATH = re.compile(r"(?<!\w)[A-Za-z]:[\\/][^\s,;\"'()]*|\\\\[^\s,;\"'()\\]+\\[^\s,;\"'()]*")
_LABEL_CUT = re.compile(r"[\\/\x00-\x1f\x7f]")


#: How many times a phone request wrote a pack, or was refused because its copy of one was out of date (PMF-5).
_WRITES = [0]


def pack_written() -> None:
    """Every section that shows packs is built again at once."""

    _WRITES[0] += 1


class Changed:
    """``SectionSource.due`` of one source that shows packs: true once after each ``pack_written``."""

    def __init__(self) -> None:
        self._seen = _WRITES[0]

    def __call__(self) -> bool:
        return self._seen != _WRITES[0]

    def watch(self, build: Callable[[], list[Section]]) -> Callable[[], list[Section]]:
        def built() -> list[Section]:
            self._seen = _WRITES[0]
            return build()

        return built


def pack_id(name: str) -> str:
    """A pack's opaque id: never its name or path (as RG-140 model ids)."""

    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def has_path(text: str) -> bool:
    """Whether prompt text holds a drive or share path (never sent to the phone)."""

    return _PATH.search(text) is not None


def plain(text: str) -> str:
    """Prompt text as the phone sees it: one line, no drive or share path."""

    reduced = _PATH.sub(lambda found: PureWindowsPath(found.group(0)).name, text)
    return " ".join(reduced.split())


def row_words(row: PackRow) -> tuple[str, str]:
    """``(positive words, negative words)`` of a row, without its LoRA and embedding references."""

    positive = " ".join(part for part in (row.quality_line, row.subject_template) if part)
    return plain(positive), plain(", ".join(row.negative_phrases))


def _label(text: str, fallback: str) -> str:
    words = _LABEL_CUT.sub(" ", text)
    words = " ".join(words.split())
    if len(words) > LABEL_CHARS:
        words = words[: LABEL_CHARS - 1].rsplit(" ", 1)[0].rstrip(",;") + "…"
    return words or fallback


@dataclass(frozen=True)
class Pack:
    """One visible pack as it is on disk now."""

    id: str
    label: str
    info: PromptPackInfo
    digest: str
    rows: tuple[PackRow, ...]
    #: The pack's stored Matrix declaration, as written.
    matrix: Any = None
    #: The desktop's "max variants": the compiler's limit for a stored Matrix that has none.
    limit_hint: int = 0
    #: PMF-1: the family the basic wording was written for, and the pack's saved settings (its size).
    written_for: str = ""
    preset: Any = None

    @cached_property
    def plan(self) -> MatrixExpansionPlan:
        return plan_matrix_expansion(self.matrix, randomizer_limit=self.limit_hint)

    @property
    def plain_count(self) -> int:
        """The jobs one batch run of a row makes as the pack has it."""

        return self.plan.selected_count if self.plan.expands else 1

    @property
    def slots(self) -> tuple[tuple[str, tuple[Any, ...]], ...]:
        """The slots that expand a row, as the planner reads them."""

        return tuple((item.name, item.values) for item in self.plan.dimensions)

    @cached_property
    def words(self) -> tuple[tuple[str, str], ...]:
        """``row_words`` of each row a section can carry, worked out once: a build reads them many times over, and
        their path and space cleanup is most of what it costs."""

        return tuple(row_words(row) for row in self.rows[:MAX_ROWS])

    @cached_property
    def labels(self) -> tuple[str, ...]:
        return tuple(
            _label(positive, f"Row {index}") for index, (positive, _) in enumerate(self.words, 1)
        )


def read_pack(info: PromptPackInfo, limit_hint: int = 0) -> Pack | None:
    """The pack's rows, or ``None`` when it cannot be read whole (changed while reading, too large, invalid)."""

    try:
        digest = pack_digest(info.path)
        document = load_prompt_pack_document(info.path)
        rows = tuple(prompt_pack_rows(document))
        data = document.get("pack_data")
        matrix = data.get("matrix") if isinstance(data, dict) else None
        family = written_for(document)
        preset = document.get("preset_data")
        if pack_digest(info.path) != digest or not rows:
            return None
    except (OSError, ValueError, TypeError, KeyError) as error:
        log.debug("A pack was left out of the phone's list (%s)", type(error).__name__)
        return None
    label = _label(info.name, "Pack")
    return Pack(pack_id(info.name), label, info, digest, rows, matrix, limit_hint, family, preset)


#: The pack last read from each file, for the sections: they are built every minute, and a pack rarely changes.
_KEPT: dict[tuple[str, str], Pack] = {}


def kept_pack(info: PromptPackInfo, limit_hint: int = 0) -> Pack | None:
    """``read_pack``, parsed again only when the file's bytes (or the limit) changed. The file is read each time."""

    key = (info.name, str(info.path))
    held = _KEPT.get(key)
    if held is not None and (held.info, held.limit_hint) == (info, limit_hint):
        try:
            if pack_digest(info.path) == held.digest:
                return held
        except (OSError, ValueError):
            pass  # read_pack says what is wrong with the file
    pack = read_pack(info, limit_hint)
    if pack is None:
        _KEPT.pop(key, None)
    else:
        if len(_KEPT) >= 2 * MAX_PACKS:
            _KEPT.clear()
        _KEPT[key] = pack
    return pack


def _limit_hint(app: Any) -> int:
    """As the Site's compile takes it from the desktop (``compile_pack``)."""

    read = getattr(app, "_build_randomizer_metadata", None)
    return matrix_randomizer_limit_hint(read(), None) if callable(read) else 0


def visible_packs(context: ControlContext, kept: bool = False) -> list[Pack]:
    """The packs the Operator Site offers, by name; the first ``MAX_PACKS``. ``kept``: for a section, see
    ``kept_pack``; a request reads its pack anew."""

    if context.host is None:
        return []
    listed = sorted(context.host.packs().packs.values(), key=lambda info: info.name.casefold())
    found: dict[str, Pack] = {}
    hint = _limit_hint(context.app)
    for info in listed:
        pack = kept_pack(info, hint) if kept else read_pack(info, hint)
        if pack is not None and pack.id not in found:
            found[pack.id] = pack
        if len(found) >= MAX_PACKS:
            break
    return list(found.values())


def find_pack(context: ControlContext, wanted: str) -> Pack | None:
    return next((pack for pack in visible_packs(context) if pack.id == wanted), None)


def _shown(text: str, limit: int) -> tuple[str, bool]:
    return text[:limit].rstrip(), len(text) > limit


def page_row(index: int, row: PackRow, words: tuple[str, str]) -> dict[str, Any]:
    """One row in full (as far as the bounds allow), numbered from 1; ``words`` are its ``row_words``."""

    positive, negative = words
    shown_positive, cut_positive = _shown(positive, LIMITS["positive"])
    shown_negative, cut_negative = _shown(negative, LIMITS["negative"])
    found: dict[str, Any] = {
        "index": index,
        "positive": shown_positive,
        "negative": shown_negative,
        "loras": len(row.lora_tags),
        "embeddings": len(row.embeddings) + len(row.negative_embeddings),
    }
    if cut_positive or cut_negative:
        found["cut"] = True
    shown = unit_lines(row)
    if shown:  # REFPACK-PHONE: the row's ControlNet units, read only
        found["units"] = shown
    return found


def unit_lines(row: PackRow) -> list[dict[str, Any]]:
    """The row's ControlNet units as the phone shows them read only: type, model, weight and the picture's file name."""

    # POSE-UI-ONE-PICKER: the PC editor turns a legacy OpenPose value into a pose unit; the phone shows the same list.
    declaration, _converted = convert_legacy_slot(row.conditioning, row.controlnet_units)
    raw: list[Any] = list(declaration.get("units") or []) if isinstance(declaration, dict) else []
    found: list[dict[str, Any]] = []
    for unit in raw[:3]:
        if not isinstance(unit, dict):
            continue
        weight = unit.get("weight")
        usable = isinstance(weight, int | float) and 0 <= weight <= 2
        found.append(
            {
                "type": str(unit.get("modality") or "openpose")[:24],
                "model": str(unit.get("model") or "")[:120],
                "weight": float(weight) if usable and weight is not None else 1.0,
                "picture": str(unit.get("asset") or "").replace("\\", "/").rsplit("/", 1)[-1][:120],
            }
        )
    return found


def _room(empty: dict[str, Any]) -> int:
    """The bytes a section body has for the entries of its one list, ``empty`` being the body without any: each entry
    then adds its own encoding, and a comma after the first."""

    return _BODY_BYTES - len(encode_json(empty))


def shown_slots(pack: Pack) -> list[dict[str, Any]] | None:
    """The pack's slots as a page holds them, or ``None`` when there are too many to offer."""

    if len(pack.slots) > MAX_SHOWN_SLOTS:
        return None
    found: list[dict[str, Any]] = []
    left = _SHOWN_SLOT_TEXT
    for name, values in pack.slots:
        texts = [str(value) for value in values]
        size = sum(map(len, texts))
        shown = plain(name)[:SHOWN_NAME_CHARS]
        entry: dict[str, Any] = {"name": shown or "slot", "count": len(texts), "values": texts}
        if (
            shown != name
            or len(texts) > MAX_SHOWN_VALUES
            or size > left
            or any(not v or len(v) > SHOWN_VALUE_CHARS or plain(v) != v for v in texts)
        ):
            entry.update(values=[], fixed=True)
        else:
            left -= size
        found.append(entry)
    return found


def pack_pages(pack: Pack, slots: bool = False) -> list[list[dict[str, Any]]]:
    """The rows in pages that each fit one section."""

    pages: list[list[dict[str, Any]]] = [[]]
    room = left = _room(_page_body(pack, [], 1, 1, slots))
    for index, (row, words) in enumerate(zip(pack.rows, pack.words, strict=False), 1):
        entry = page_row(index, row, words)
        size = len(encode_json(entry))
        if not pages[-1]:  # a page takes its first row whatever its size
            pages[-1].append(entry)
            left -= size
        elif size + 1 <= left:
            pages[-1].append(entry)
            left -= size + 1
        elif len(pages) < MAX_PAGES:
            pages.append([entry])
            left = room - size
        else:
            break
    return pages


def page_name(pack: str, page: int) -> str:
    return f"pack/{pack}" if page == 1 else f"pack/{pack}/{page}"


def _page_body(
    pack: Pack, rows: list[dict[str, Any]], page: int, pages: int, slots: bool = False
) -> dict[str, Any]:
    body = {"pack": pack.id, "digest": pack.digest, "page": page, "pages": pages, "rows": rows}
    found = shown_slots(pack) if slots and page == 1 else None
    if found is not None:
        body["slots"] = found
        body["plain_variations"] = pack.plain_count
    return body


def page_sections(
    pack: Pack, pages: list[list[dict[str, Any]]], slots: bool = False
) -> list[Section]:
    total = len(pages)
    truncated = len(pack.rows) > sum(len(rows) for rows in pages)
    return [
        Section(page_name(pack.id, number), _page_body(pack, rows, number, total, slots), truncated)
        for number, rows in enumerate(pages, 1)
    ]


def _listing(pack: Pack, pages: int, preview: int, rows: int) -> dict[str, Any]:
    """One pack in the ``packs`` section: its first ``rows`` rows, each with ``preview`` characters of its words."""

    shown = []
    for index, ((positive, negative), label) in enumerate(
        zip(pack.words[:rows], pack.labels, strict=False), 1
    ):
        text, cut = _shown(positive, preview)
        entry: dict[str, Any] = {
            "index": index,
            "label": label,
            "positive": text,
            "has_negative": bool(negative),
        }
        if cut:
            entry["cut"] = True
        shown.append(entry)
    return {
        "id": pack.id,
        "label": pack.label,
        "digest": pack.digest,
        "row_count": len(pack.rows),
        "pages": pages,
        "rows": shown,
    }


def _fitting(packs: Sequence[tuple[Pack, int]], preview: int, rows: int) -> list[dict[str, Any]]:
    """The listings of as many packs, from the first, as fit one section together at this preview and row count."""

    left = _room({"packs": []})
    found: list[dict[str, Any]] = []
    for pack, pages in packs:
        entry = _listing(pack, pages, preview, rows)
        left -= len(encode_json(entry)) + bool(found)
        if left < 0:
            break
        found.append(entry)
    return found


def packs_section(packs: Sequence[tuple[Pack, int]]) -> Section:
    """Every pack with the start of each row, fitted into one section: previews shorten first, then fewer rows are
    listed, then packs go from the end (``truncated``)."""

    best: list[dict[str, Any]] = []
    whole = False
    # The first choice that lists the most packs. Every choice is tried: a shorter preview is not always smaller,
    # because it marks more rows as cut.
    choices = product((MAX_ROWS, 50, 20), _PREVIEW_STEPS)
    for number, (rows, preview) in enumerate(choices):
        listed = _fitting(packs, preview, rows)
        if not number or len(listed) > len(best):
            best, whole = listed, preview == PREVIEW_CHARS and rows == MAX_ROWS
        if len(listed) == len(packs):
            break
    best = in_picker_order(best, key=itemgetter("label"))  # cut first, by the packs' own order
    whole = whole and all(len(pack.rows) <= MAX_ROWS for pack, _pages in packs)
    return Section("packs", {"packs": best}, not whole or len(best) < len(packs))


def build_sections(context: ControlContext, slots: bool = False) -> list[Section]:
    """``packs`` and every pack's pages (with the pack's slots when ``slots``)."""

    found: list[Section] = []
    listed: list[tuple[Pack, int]] = []
    for pack in visible_packs(context, kept=True):
        pages = pack_pages(pack, slots)
        found.extend(page_sections(pack, pages, slots))
        listed.append((pack, len(pages)))
    return [packs_section(listed), *found]


def fit_section(context: ControlContext, sizes: bool = False) -> Section:
    """PMF-1: the ``pack_fit`` section, each pack's mark for each model family the PC has. ``sizes``: with the size
    offers, which an older gateway's schema refuses."""

    from src.app.phone_control.pack_fit import fit_body, without_size_offers

    body, truncated = fit_body(context, visible_packs(context, kept=True))
    if not sizes:
        body = without_size_offers(body)
    return Section("pack_fit", body, truncated)


def section_sources(context: ControlContext) -> tuple[SectionSource, ...]:
    """Read once a minute: the pack files are small and only sent again when they change. One source for a gateway
    that takes variations and one for an older one, whose schema holds no slots."""

    older, newer, fit, sized = Changed(), Changed(), Changed(), Changed()
    return (
        SectionSource(
            older.watch(lambda: build_sections(context)),
            build_every=60.0,
            due=older,
            without=VARIATIONS_FEATURE,
        ),
        SectionSource(
            newer.watch(lambda: build_sections(context, slots=True)),
            build_every=60.0,
            due=newer,
            feature=VARIATIONS_FEATURE,
        ),
        SectionSource(
            fit.watch(lambda: [fit_section(context)]),
            build_every=60.0,
            due=fit,
            feature=FIT_FEATURE,
            without=SIZE_OFFER_FEATURE,
        ),
        SectionSource(
            sized.watch(lambda: [fit_section(context, sizes=True)]),
            build_every=60.0,
            due=sized,
            feature=SIZE_OFFER_FEATURE,
        ),
    )


__all__ = [
    "FIT_FEATURE",
    "LIMITS",
    "MAX_PACKS",
    "MAX_ROWS",
    "Changed",
    "VARIATIONS_FEATURE",
    "Pack",
    "build_sections",
    "find_pack",
    "has_path",
    "pack_id",
    "pack_pages",
    "pack_written",
    "packs_section",
    "page_name",
    "plain",
    "read_pack",
    "row_words",
    "section_sources",
    "shown_slots",
    "visible_packs",
]
