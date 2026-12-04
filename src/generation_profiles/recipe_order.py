"""RECIPES-2: the order the owner gave the recipes, one small file beside the profiles.

``<profile dir>/recipe_order.json``: ``{schema_version, revision, order, receipt}``. The order spans image and clip
recipes. A recipe's id is its place, so a new revision keeps it; a deleted one leaves a stale id that is ignored and
dropped at the next save. A missing or unreadable file means "never ordered" (revision 0). The desktop's model picker
keeps its own order. Nothing here queues.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final, TypeVar

from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import GenerationProfileStore, ProfileStoreError, RecipeChanged
from src.utils.atomic_io import atomic_write_json

SCHEMA_VERSION: Final = 1
FILE_NAME: Final = "recipe_order.json"
#: The most ids one order holds (a transport bound, as the recipes section's).
ORDER_MAX: Final = 200
#: How many of the latest receipts the file remembers, so a replayed order is answered and not applied twice.
RECEIPTS_KEPT: Final = 20
_ID_RE: Final = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_Item = TypeVar("_Item")


@dataclass(frozen=True)
class RecipeOrder:
    revision: int = 0
    order: tuple[str, ...] = ()
    #: The receipt of the request that wrote it, so a repeated apply writes nothing more.
    receipt: str = ""
    #: The receipts of the last ``RECEIPTS_KEPT`` writes, newest last (RC-0).
    receipts: tuple[str, ...] = ()


def clean_order(order: Any) -> tuple[str, ...]:
    """1 to ``ORDER_MAX`` different recipe ids, or ``ProfileError``."""

    if (
        not isinstance(order, (list, tuple))
        or not 1 <= len(order) <= ORDER_MAX
        or not all(isinstance(item, str) and _ID_RE.fullmatch(item) for item in order)
        or len(set(order)) != len(order)
    ):
        raise ProfileError("a recipe order is 1 to 200 different recipe ids")
    return tuple(order)


def load_order(store: GenerationProfileStore) -> RecipeOrder:
    path = store.root / FILE_NAME
    if not path.exists():
        return RecipeOrder()
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
        revision = data["revision"]
        if data["schema_version"] != SCHEMA_VERSION or type(revision) is not int or revision < 1:
            raise ProfileError("unsupported recipe order")
        receipt = str(data.get("receipt") or "")
        listed = data.get("receipts")
        kept = (
            tuple(str(item) for item in listed if item)
            if isinstance(listed, list)
            else ((receipt,) if receipt else ())
        )
        return RecipeOrder(revision, clean_order(data["order"]), receipt, kept[-RECEIPTS_KEPT:])
    except (OSError, ValueError, KeyError, TypeError) as error:
        store._note(f"ignored {FILE_NAME}: {error}")
        return RecipeOrder()


def save_order(
    store: GenerationProfileStore,
    order: Sequence[str],
    *,
    receipt: str,
    expected_revision: int | None = None,
) -> RecipeOrder:
    """The next revision of the order, under the directory's write lock.

    ``expected_revision`` is the revision the writer read: a different one raises ``RecipeChanged`` and nothing is
    written. A receipt the file already remembers is answered with the current order, not applied again (RC-0).
    """

    wanted = clean_order(order)
    with store.state.lock:
        current = load_order(store)
        if receipt and receipt in current.receipts:
            return current
        if expected_revision is not None and current.revision != expected_revision:
            raise RecipeChanged(
                f"the recipe order is at revision {current.revision}, not {expected_revision}"
            )
        receipts = (*current.receipts, receipt) if receipt else current.receipts
        saved = RecipeOrder(current.revision + 1, wanted, receipt, receipts[-RECEIPTS_KEPT:])
        try:
            atomic_write_json(
                store.root / FILE_NAME,
                {
                    "schema_version": SCHEMA_VERSION,
                    "revision": saved.revision,
                    "order": list(saved.order),
                    "receipt": saved.receipt,
                    "receipts": list(saved.receipts),
                },
                indent=2,
            )
        except (OSError, TypeError, ValueError) as error:
            raise ProfileStoreError(f"Could not save the recipe order: {error}") from error
    store.state.wrote()
    return saved


def ordered(
    items: Iterable[_Item],
    order: Sequence[str],
    *,
    ident: Callable[[_Item], str],
    newest: Callable[[_Item], Any],
) -> list[_Item]:
    """Recipes never ordered first, newest first (a new one goes to the top); then the ordered ones, in order."""

    place = {recipe_id: index for index, recipe_id in enumerate(order)}
    found = list(items)
    fresh = sorted((i for i in found if ident(i) not in place), key=newest, reverse=True)
    kept = sorted((i for i in found if ident(i) in place), key=lambda i: place[ident(i)])
    return [*fresh, *kept]


__all__ = [
    "FILE_NAME",
    "ORDER_MAX",
    "RECEIPTS_KEPT",
    "RecipeOrder",
    "clean_order",
    "load_order",
    "ordered",
    "save_order",
]
