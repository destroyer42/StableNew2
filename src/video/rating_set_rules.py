"""The rules a new rating set must meet before the phone is asked to judge it.

``register_checked`` is how a set maker registers: ``review_gateway_rating``, every study builder under ``tools/``
and the finished-batch sitting. It runs the checks and then ``register_rating_task``.

A set file may say two things that are read here and taken out before the set is validated and sent:

* ``"set_type": "repair"`` or ``"edit"`` (or ``--type``): every item has the original as its ``reference``, and the
  first question is ``fixed`` ("did it fix it?"), before any "which is better?".
* an item's ``"inputs": {"pose": "poses/1.png", "source": ...}``: every picture that went into making it. Each is
  shown as the item's ``reference`` or as one of its clips. Several go into one ``reference`` made by ``compose``.

Two pictures of one item must differ visibly (see ``difference``), or the maker says why with ``--near-identical``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.video.rating_prepared import prepared_sets
from src.video.video_eval_rating_task import RatingSpecError, register_rating_task, validate_spec

SET_TYPES = ("repair", "edit")
FIXED = "fixed"
#: ``difference`` below this is not something a person can see: a re-encode differs by 1 or 2 of 255, a changed face
#: or hand by tens. Measured on the worst square, so a small local change in a large picture still counts.
VISIBLE_DIFFERENCE = 6.0
_SQUARE = 32
_PICTURES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})


def take_declarations(data: dict[str, Any], set_type: str = "") -> tuple[str, dict[str, Any]]:
    """Take ``set_type`` and the items' ``inputs`` out of ``data``; returns the type and ``{item_id: inputs}``."""

    declared = data.pop("set_type", "")
    if declared and set_type and declared != set_type:
        raise RatingSpecError(f"--type {set_type}, but the set says set_type {declared}")
    declared = declared or set_type
    if declared and declared not in SET_TYPES:
        raise RatingSpecError(f"set_type is one of {', '.join(SET_TYPES)}, not {declared!r}")
    inputs = {}
    for item in data.get("items") or ():
        if isinstance(item, dict) and "inputs" in item:
            used = item.pop("inputs")
            if not isinstance(used, dict) or not all(
                isinstance(path, str) and path for path in used.values()
            ):
                raise RatingSpecError(
                    f"item {item.get('item_id')}: inputs is {{name: picture path}}"
                )
            inputs[str(item.get("item_id"))] = used
    return declared, inputs


def _pixels(path: Path) -> Any:
    """The picture as RGB, or ``None`` when it is not a readable picture (a clip, a missing file)."""

    from PIL import Image

    if path.suffix.casefold() not in _PICTURES or not path.is_file():
        return None
    try:
        with Image.open(path) as image:
            return image.convert("RGB")
    except (OSError, ValueError):
        return None


def _same(one: Any, other: Any) -> bool:
    return bool(one.size == other.size and one.tobytes() == other.tobytes())


def side_by_side(paths: list[Path]) -> Any:
    """The input pictures left to right, scaled to the tallest one's height."""

    from PIL import Image

    pictures = [_pixels(path) for path in paths]
    if not pictures or any(picture is None for picture in pictures):
        raise RatingSpecError("compose takes readable pictures")
    height = max(picture.height for picture in pictures)
    scaled = [
        p.resize((max(1, round(p.width * height / p.height)), height), Image.Resampling.LANCZOS)
        for p in pictures
    ]
    out = Image.new("RGB", (sum(p.width for p in scaled), height))
    left = 0
    for picture in scaled:
        out.paste(picture, (left, 0))
        left += picture.width
    return out


def difference(one: Path, other: Path) -> float | None:
    """The mean difference (0-255) in the most different 32-pixel square; ``None`` if either is not a picture."""

    import numpy as np

    first, second = _pixels(one), _pixels(other)
    if first is None or second is None:
        return None
    if first.size != second.size:
        return 255.0
    gap = np.abs(np.asarray(first, np.int16) - np.asarray(second, np.int16)).mean(axis=2)
    return float(
        max(
            gap[top : top + _SQUARE, left : left + _SQUARE].mean()
            for top in range(0, gap.shape[0], _SQUARE)
            for left in range(0, gap.shape[1], _SQUARE)
        )
    )


def _require_inputs(item: dict[str, Any], used: dict[str, str], root: Path) -> None:
    name_of = item["item_id"]
    shown = [item.get("reference"), *(clip["path"] for clip in item.get("clips", ()))]
    shown_paths = [(root / path).resolve() for path in shown if path]
    pictures = [p for p in map(_pixels, shown_paths) if p is not None]
    missing = []
    for name, path in used.items():
        source = (root / path).resolve()
        if not source.is_file():
            raise RatingSpecError(f"item {name_of}: input {name} has no file")
        picture = _pixels(source)
        if source not in shown_paths and not (
            picture is not None and any(_same(picture, other) for other in pictures)
        ):
            missing.append(name)
    if not missing:
        return
    reference = _pixels((root / item["reference"]).resolve()) if item.get("reference") else None
    sources = [(root / path).resolve() for path in used.values()]
    if reference is not None and all(_pixels(path) is not None for path in sources):
        if _same(reference, side_by_side(sources)):
            return
    raise RatingSpecError(
        f"item {name_of}: input picture(s) not shown: {', '.join(missing)}. Make it the item's reference or a clip, "
        "or make the reference from all its inputs, in order, with: compose OUT.png IN.png ..."
    )


def _require_repair(data: dict[str, Any], set_type: str) -> None:
    criteria = data["criteria"]
    if data["kind"] not in ("choice", "scores") or criteria[0]["criterion_id"] != FIXED:
        raise RatingSpecError(
            f"a {set_type} set is a choice or scores set whose first question is '{FIXED}' "
            "(did it fix it?), before which is better"
        )
    bare = [str(item["item_id"]) for item in data["items"] if not item.get("reference")]
    if bare:
        raise RatingSpecError(
            f"a {set_type} set shows the original as each item's reference; missing on {', '.join(bare[:5])}"
        )


def _add_line(data: dict[str, Any], line: str) -> None:
    data["instructions"] = "\n".join(filter(None, [data.get("instructions", ""), line]))


def _say_on_purpose(data: dict[str, Any], what: str) -> None:
    """``--on-purpose``: one more line of the set's instructions, which the phone shows above it."""

    if not what.strip():
        return
    if what.strip().casefold() == "none":
        _add_line(data, "Nothing was put in every picture on purpose.")
    else:
        _add_line(data, f"On purpose in every picture: {what.strip()}")


def require_context(data: dict[str, Any], no_prompt: str) -> None:
    """RATING-SET-PROMPTS: a set with pictures or clips shows its prompts and says what is on purpose, or is refused.

    ``no_prompt`` says why a set has no prompt (a voice, an uploaded clip) and becomes a line of its instructions. A
    question without pictures needs neither.
    """

    shown = [item for item in data["items"] if item.get("clips")]
    if not shown:
        return
    missing = []
    bare = [str(item["item_id"]) for item in shown if not str(item.get("context") or "").strip()]
    if no_prompt.strip():
        _add_line(data, f"There is no prompt to show: {no_prompt.strip()}")
    elif bare:
        names = ", ".join(bare[:5]) + (f" and {len(bare) - 5} more" if len(bare) > 5 else "")
        missing.append(
            f"{len(bare)} item(s) show no prompt ({names}): add a prompt as each item's context, "
            'or say why there is none with --no-prompt "WHY"'
        )
    if "on purpose" not in str(data.get("instructions") or "").casefold():
        missing.append(
            "the set does not say what every picture has on purpose: add --on-purpose TEXT "
            "(such as a LoRA's look or trigger word) or --on-purpose none"
        )
    if missing:
        raise RatingSpecError("; ".join(missing))


def register_checked(
    data: dict[str, Any],
    folder: str | Path,
    *,
    prepared: bool = False,
    order: int | None = None,
    set_type: str = "",
    on_purpose: str = "",
    no_prompt: str = "",
    near_identical: str = "",
) -> Path:
    """Check ``data`` against every rule here, then register it. ``data`` gets the lines and loses the declarations."""

    set_type, inputs = take_declarations(data, set_type)
    _say_on_purpose(data, on_purpose)
    # A set already prepared was checked when it was prepared and must still open.
    if data.get("task_id") not in {one.task_id for one in prepared_sets(folder)}:
        require_context(data, no_prompt)
        validate_spec(dict(data))
        require_rules(data, set_type, inputs, near_identical)
    return register_rating_task(data, folder, prepared=prepared, order=order)


def alike_items(data: Mapping[str, Any]) -> dict[str, float]:
    """``{item_id: difference}`` of the items whose two pictures show no visible difference."""

    root = Path(data["root"])
    alike = {}
    for item in data["items"]:
        clips = item.get("clips", ())
        if len(clips) == 2:
            found = difference(*(root / clip["path"] for clip in clips))
            if found is not None and found < VISIBLE_DIFFERENCE:
                alike[str(item["item_id"])] = found
    return alike


def require_rules(
    data: dict[str, Any], set_type: str, inputs: dict[str, Any], near_identical: str = ""
) -> None:
    """``data`` has passed ``validate_spec``. ``near_identical`` becomes a line of the set's instructions."""

    root = Path(data["root"])
    if set_type:
        _require_repair(data, set_type)
    for item in data["items"]:
        if item["item_id"] in inputs:
            _require_inputs(item, inputs[item["item_id"]], root)
    alike = [f"{name} ({found:.1f}/255)" for name, found in alike_items(data).items()]
    if not alike:
        return
    if not near_identical.strip():
        raise RatingSpecError(
            f"no visible difference between the two pictures of {', '.join(alike[:5])} "
            f"({len(alike)} item(s), under {VISIBLE_DIFFERENCE:g}/255): leave them out, or say why "
            'with --near-identical "WHY"'
        )
    line = f"Some pairs look nearly the same: {near_identical.strip()}"
    data["instructions"] = "\n".join(filter(None, [data.get("instructions", ""), line]))


__all__ = [
    "SET_TYPES",
    "VISIBLE_DIFFERENCE",
    "alike_items",
    "difference",
    "register_checked",
    "require_context",
    "require_rules",
    "side_by_side",
    "take_declarations",
]
