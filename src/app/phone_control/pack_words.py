"""PMF-5: a pack's own words for a model family on the phone: the ``pack_words_save`` control and the ``pack_sections``
and ``pack_words/<id>[/<page>]`` catalog sections.

The save is the PC editor's save for one row and family (``section_write``). The phone names the pack by the id and
fingerprint the PC published and the row by its number; it never names a file. Everything the gateway checked is
checked again here, and nothing is written before every check has passed. The check of an open pack and the write run
on the GUI thread, where the PC's own save runs: a pack that is open on the PC with unsaved edits is refused, one that
is open without any is loaded again.

Words are published as they are stored. A part that is too long for the phone, or that holds a drive or share path, is
only named (``fixed``) and stays the PC's. LoRAs and embeddings are counted, never named. No words, file name or path
go to a log or a refusal from here.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import tkinter as tk
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.app.phone_control.learning import on_ui
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.sections_packs import (
    _BODY_BYTES,
    MAX_PAGES,
    MAX_ROWS,
    Changed,
    Pack,
    find_pack,
    has_path,
    pack_written,
    plain,
    row_words,
    visible_packs,
)
from src.app.phone_control.validate import unsafe_file_tag
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.promptpacks.model_sections import FAMILY_NAMES, KNOWN_FAMILIES, may_have_section
from src.promptpacks.section_write import PackChanged, RowGone, write_row_words
from src.utils import review_gateway_flags as gateway_flags
from src.utils.atomic_io import atomic_write_text

log = logging.getLogger(__name__)

CONTROL = "pack_words_save"
#: The gateway feature for the control and both sections.
FEATURE = gateway_flags.PACK_WORDS
#: Beside the sync ledger: one small file a finished save, by receipt id (never its words).
RESULT_FOLDER = "pack_words"
LIMITS = {"text": 4000, "negative": 2000}
MAX_ENTRIES = 2000
BUILD_SECONDS = 60.0
_PARAMS = frozenset({"row", "family", "text", "negative", "use_basic"})
_SCREEN_ERRORS = (AttributeError, OSError, RuntimeError, TypeError, ValueError, tk.TclError)
_RECEIPT = re.compile(r"[A-Za-z0-9-]{1,64}")


# -- the sections -------------------------------------------------------------------------------------------------------


def _sections_of(row: Any) -> dict[str, Mapping[str, Any]]:
    raw = row.model_sections if isinstance(row.model_sections, Mapping) else {}
    return {
        str(family): section
        for family, section in raw.items()
        if family in KNOWN_FAMILIES and isinstance(section, Mapping) and section
    }


def families_of(pack: Pack) -> list[str]:
    """The families the PC's editor offers for this pack, in its order."""

    used = {family for row in pack.rows for family in _sections_of(row)}
    return [name for name in FAMILY_NAMES if may_have_section(name, pack.written_for, used)]


def _bad_character(text: str) -> bool:
    return any(unicodedata.category(char) in ("Cc", "Cs") and char not in "\n\t" for char in text)


def _editable(part: str, text: Any) -> bool:
    return (
        isinstance(text, str)
        and len(text) <= LIMITS[part]
        and not has_path(text)
        and not unsafe_file_tag(text)
        and not _bad_character(text)
    )


def _count(value: Any) -> int:
    return min(len(value), 1000) if isinstance(value, list) else 0


def entry_of(row: int, family: str, section: Mapping[str, Any]) -> dict[str, Any]:
    """One row's own words for one family, as the phone gets them."""

    found: dict[str, Any] = {"row": row, "family": family}
    fixed = []
    for part in LIMITS:
        if part not in section:
            continue
        text = section[part]
        if text is None:
            text = ""
        if _editable(part, text):
            found[part] = text
        else:
            fixed.append(part)
    if fixed:
        found["fixed"] = fixed
    if "loras" in section:
        found["loras"] = _count(section["loras"])
    embeddings = [
        section[key] for key in ("positive_embeddings", "negative_embeddings") if key in section
    ]
    if embeddings:
        found["embeddings"] = min(sum(map(_count, embeddings)), 1000)
    return found


def _page_body(
    pack: Pack, entries: list[dict[str, Any]], page: int = 1, pages: int = 1
) -> dict[str, Any]:
    return {
        "pack": pack.id,
        "digest": pack.digest,
        "page": page,
        "pages": pages,
        "entries": entries,
    }


def word_pages(pack: Pack) -> list[list[dict[str, Any]]]:
    """Every row's own words in pages that each fit one section; none for a pack without any."""

    pages: list[list[dict[str, Any]]] = []
    room = _BODY_BYTES - len(encode_json(_page_body(pack, [], MAX_PAGES, MAX_PAGES)))
    left = 0
    for number, row in enumerate(pack.rows[:MAX_ROWS], 1):
        for family, section in _sections_of(row).items():
            entry = entry_of(number, family, section)
            size = len(encode_json(entry)) + 1
            if not pages or size > left or len(pages[-1]) >= MAX_ENTRIES:
                if len(pages) >= MAX_PAGES:
                    return pages
                pages.append([])
                left = room
            pages[-1].append(entry)
            left -= size
    return pages


def build_sections(packs: Sequence[Pack]) -> list[Section]:
    listed: list[dict[str, Any]] = []
    found: list[Section] = []
    for pack in packs:
        pages = word_pages(pack)
        listed.append(
            {
                "id": pack.id,
                "digest": pack.digest,
                "basic": pack.written_for,
                "families": families_of(pack),
                "pages": len(pages),
            }
        )
        for number, entries in enumerate(pages, 1):
            name = f"pack_words/{pack.id}" + (f"/{number}" if number > 1 else "")
            found.append(
                Section(
                    name,
                    _page_body(pack, entries, number, len(pages)),
                    len(pack.rows) > MAX_ROWS,
                )
            )
    return [Section("pack_sections", {"packs": listed}), *found]


# -- the request -------------------------------------------------------------------------------------------------------


def _code(detail: str, code: str) -> ActionRefused:
    return ActionRefused(detail, result={"code": code})


def _words(part: str, value: Any) -> str:
    """The words as the PC's editor stores them (typed text is kept as typed), or a refusal."""

    if not isinstance(value, str):
        raise ActionRefused("setting_invalid")
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > LIMITS[part] or _bad_character(text) or unsafe_file_tag(text):
        raise ActionRefused("setting_invalid")
    if part == "text" and not text.strip():
        raise ActionRefused("prompt_required")
    return text


def _asked(params: Mapping[str, Any]) -> tuple[int, str, dict[str, str], tuple[str, ...]]:
    if set(params) - _PARAMS:
        raise ActionRefused("setting_unknown")
    row, family, basic = params.get("row"), params.get("family"), params.get("use_basic", [])
    if type(row) is not int or not isinstance(family, str) or not isinstance(basic, list):
        raise ActionRefused("setting_invalid")
    if any(not isinstance(part, str) or part not in LIMITS for part in basic):
        raise ActionRefused("setting_invalid")
    own = {part: _words(part, params[part]) for part in LIMITS if part in params}
    if len(set(basic)) != len(basic) or set(basic) & set(own):
        raise ActionRefused("setting_invalid")
    if not own and not basic:
        raise ActionRefused("no_change")
    return row, family, own, tuple(basic)


def _brief(text: str) -> str:
    words = plain(text)
    return words if len(words) <= 200 else words[:199].rstrip() + "…"


def _same_file(left: Any, right: Path) -> bool:
    try:
        return bool(left) and Path(left).resolve() == right.resolve()
    except (OSError, ValueError):
        return False


def _open_in(app: Any, path: Path) -> Any:
    """The Prompt tab's working state when this pack is the one it has open, else ``None``."""

    state = getattr(app, "app_state", None)
    workspace = getattr(state, "prompt_workspace_state", None)
    if workspace is None or not _same_file(workspace.get_current_path(), path):
        return None
    return workspace


def _open_with_edits(app: Any, path: Path) -> bool:
    workspace = _open_in(app, path)
    return workspace is not None and bool(
        workspace.dirty or getattr(workspace, "words_window_open", False)
    )


class PackWordsHandler(ControlHandler):
    # -- the receipt ---------------------------------------------------------------------------------------------------

    @staticmethod
    def _result_file(context: ControlContext, receipt_id: str) -> Path | None:
        if context.ledger is None or not _RECEIPT.fullmatch(receipt_id):
            return None
        return Path(context.ledger.path).parent / RESULT_FOLDER / f"{receipt_id}.json"

    def done_before(self, context: ControlContext, receipt_id: str) -> Mapping[str, Any] | None:
        path = self._result_file(context, receipt_id)
        if path is None:
            return None
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return found if isinstance(found, dict) and found.get("digest") else None

    # -- the request ---------------------------------------------------------------------------------------------------

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if context.host is None or context.ledger is None:
            raise ActionRefused("control_unavailable")
        if request.settings or request.recipe is not None or request.suggestion:
            raise ActionRefused("setting_unknown")
        row, family, own, basic = _asked(request.params)
        target = dict(request.target)
        pack = find_pack(context, str(target.get("pack") or ""))
        if pack is None:
            raise ActionRefused("choice_unavailable")
        if pack.digest != target.get("digest"):
            pack_written()  # the phone's copy is out of date: send what is true now
            raise ActionRefused("source_changed")
        if not 1 <= row <= min(len(pack.rows), MAX_ROWS):
            raise ActionRefused("choice_unavailable")
        if family not in families_of(pack):
            raise _code("choice_unavailable", "family_unavailable")
        section = _sections_of(pack.rows[row - 1]).get(family, {})
        if any(part in section and not _editable(part, section[part] or "") for part in own):
            raise ActionRefused("setting_invalid")  # the phone was never shown these words
        own = {part: text for part, text in own.items() if section.get(part) != text}
        basic = tuple(part for part in basic if part in section)
        if not own and not basic:
            raise ActionRefused("no_change")
        if _open_with_edits(
            context.app, pack.info.path
        ):  # asked again, on the GUI thread, before the write
            raise _code("app_busy", "pc_editing")
        name = FAMILY_NAMES[family]
        before = dict(zip(LIMITS, row_words(pack.rows[row - 1]), strict=True))
        changes = []
        for part, label in (("text", "Prompt"), ("negative", "Negative prompt")):
            if part not in own and part not in basic:
                continue
            old = str(section[part] or "") if part in section else before[part]
            new = own.get(part, before[part])
            changes.append(
                {
                    "key": part,
                    "label": label,
                    "from": _brief(old) or "(empty)",
                    "to": _brief(new) or "(empty)",
                }
            )
        lines = [
            f"Row {row} of {pack.label}, its own words for {name}.",
            *(["Goes back to the pack's basic wording where you chose it."] if basic else []),
            "Saved in the pack on the PC. Other rows, other models and the basic wording stay as they are.",
            "Nothing is queued.",
        ]
        words = json.dumps([own, sorted(basic)], sort_keys=True).encode("utf-8")

        def apply(receipt_id: str) -> Mapping[str, Any]:
            done = self.done_before(context, receipt_id)
            if done is not None:
                return done
            digest = on_ui(
                context.app, lambda: self._write(context.app, pack, row, family, own, basic)
            )
            result = {"digest": digest, "row": row, "family": family}
            pack_written()
            receipt = self._result_file(context, receipt_id)
            if receipt is not None:
                try:
                    atomic_write_text(receipt, json.dumps(result))
                except OSError as error:
                    # Asked again, it is refused as out of date; the words are saved and the phone is shown them.
                    log.warning("A saved pack's receipt was not written (%s)", type(error).__name__)
            return result

        return CompiledAction(
            (),
            tuple(lines),
            (),
            (CONTROL, pack.id, pack.digest, str(row), family, hashlib.sha256(words).hexdigest()),
            reprocess=False,
            kind="followup",
            title=f"Save words for {name}",
            changes=tuple(changes),
            apply=apply,
        )

    @staticmethod
    def _write(
        app: Any, pack: Pack, row: int, family: str, own: Mapping[str, str], basic: Sequence[str]
    ) -> str:
        """On the GUI thread: check the PC's open pack, write, then bring the PC's screens up to date."""

        path = pack.info.path
        state = getattr(app, "app_state", None)
        workspace = _open_in(app, path)
        if _open_with_edits(app, path):
            raise _code("app_busy", "pc_editing")
        try:
            digest = write_row_words(path, pack.digest, row, family, own, basic)
        except PackChanged as error:
            pack_written()
            raise ActionRefused("source_changed") from error
        except RowGone as error:
            raise ActionRefused("prompt_required") from error
        except (OSError, ValueError) as error:
            log.warning("A pack could not be saved for the phone (%s)", type(error).__name__)
            raise ActionRefused("compile_failed") from None
        try:
            if workspace is not None:
                tab = getattr(getattr(app, "main_window", None), "prompt_tab", None)
                reload_open = getattr(getattr(tab, "model_words", None), "reload_open_pack", None)
                reload_open() if callable(reload_open) else workspace.load_pack(path)
            saved = getattr(state, "pack_file_saved", None)
            if callable(saved):  # a Preview made from the old words must not stay current
                saved(path, packs_dir=getattr(app, "_packs_dir", None) or path.parent)
        except _SCREEN_ERRORS as error:  # the pack is saved; only the PC's screen is behind
            log.warning("The PC's view of a saved pack is out of date (%s)", type(error).__name__)
        return digest

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        if context.host is None:
            return ()
        changed = Changed()
        return (
            SectionSource(
                changed.watch(lambda: build_sections(visible_packs(context, kept=True))),
                BUILD_SECONDS,
                due=changed,
                feature=FEATURE,
            ),
        )


HANDLER = PackWordsHandler()

__all__ = [
    "CONTROL",
    "FEATURE",
    "HANDLER",
    "PackWordsHandler",
    "build_sections",
    "entry_of",
    "families_of",
    "word_pages",
]
