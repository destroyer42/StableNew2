"""REFPACK-PHONE: the phone half of the face-reference unit (PR 1019).

The ``pose_set`` control and section are ``pose_set.py`` (REFPACK-POSE-SET). This module is the ``refpack`` section: the
library pictures by SHA-256 (name is the file name only; the OpenPose library and the ``identity_references`` folder) and
the Face reference default (``identity_unit.DEFAULT_MODEL``, weight 0.8). ``run_pack``'s ``row_units`` names a picture by
digest; ``row_units`` here turns it into a unit before the row's own units. Nothing is downloaded; a digest the library
does not hold is ``choice_unavailable``.

INSTANTID-USE: the ``face_models`` section lists the face models with what is missing and InstantID's own numbers. A face
entry of ``row_units`` may name one (``model``) and change those numbers (``values``); without a model it is the default.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from operator import itemgetter
from typing import Any

from src.app.phone_control.plan import ActionRefused, Section, SectionSource
from src.conditioning import identity_unit
from src.conditioning.openpose import MAX_WEIGHT, MIN_WEIGHT
from src.utils import review_gateway_flags as gateway_flags
from src.utils.picker_order import in_picker_order

log = logging.getLogger(__name__)

#: The gateway feature that takes the section and ``run_pack``'s ``row_units``.
FEATURE = gateway_flags.ROW_UNITS
MAX_PICTURES = 300
MAX_ROW_UNITS = 20
#: The gateway feature that takes the ``face_models`` section and a face entry's ``model`` and ``values``.
MODELS_FEATURE = gateway_flags.FACE_MODELS
POSE_PREFIX = "app_made/"

#: Tests replace this with a registry that points at a temporary library.
RegistryFactory = Callable[[], Any]
_registry_factory: RegistryFactory | None = None


def set_registry_factory(factory: RegistryFactory | None) -> None:
    global _registry_factory
    _registry_factory = factory


def _registry() -> Any:
    if _registry_factory is not None:
        return _registry_factory()
    from src.assets import AssetRegistry

    return AssetRegistry()


def pictures() -> list[dict[str, str]]:
    """The library's pictures: ``{name, digest, kind}``; a pose picture is one the app made or any under the library."""

    from src.conditioning.openpose_catalog import cached_listing, refresh_listing

    registry = _registry()
    listing = cached_listing(registry)
    if not listing.entries:
        listing = refresh_listing(registry)
    found = []
    for entry in sorted(listing.entries, key=lambda item: item.identity)[:MAX_PICTURES]:
        found.append(
            {
                "name": entry.identity.rsplit("/", 1)[-1][:120],
                "digest": entry.sha256,
                "kind": "pose" if entry.identity.startswith(POSE_PREFIX) else "library",
                "identity": entry.identity,
            }
        )
    return [*found, *_identity_pictures()]


def _identity_pictures() -> list[dict[str, str]]:
    """The ``identity_references`` folder (state dir): the pictures a face unit reads. Missing folder: none."""

    from src.conditioning.openpose_catalog import reference_entries

    return [
        {
            "name": entry.identity.rsplit("/", 1)[-1][:120],
            "digest": entry.sha256,
            "kind": "face",
            "identity": entry.identity,
        }
        for entry in reference_entries()
    ]


def _public(items: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    """``kind`` is ``face`` for the reference folder, ``pose`` for the app-made set and ``library`` for the rest of the
    OpenPose library; the phone offers a face unit the first and last kinds and a pose unit the library's."""

    found = []
    for item in items:
        base = {"name": item["name"], "digest": item["digest"]}
        found.append({**base, "kind": item["kind"]})
    return in_picker_order(found, key=itemgetter("name"))


def section() -> Section:
    return Section(
        "refpack",
        {
            "pictures": _public(pictures()),
            "face": {"model": identity_unit.DEFAULT_MODEL, "weight": identity_unit.DEFAULT_WEIGHT},
        },
    )


def _face_choices() -> tuple[identity_unit.FaceModelChoice, ...]:
    """The face models as the PC editor lists them; the companion files in Forge's own folders are checked at run."""

    from src.conditioning.openpose_catalog import controlnet_folder

    return identity_unit.face_model_choices(controlnet_folder(_registry()), None)


def face_models_section() -> Section:
    models = []
    for choice in _face_choices():
        entry: dict[str, Any] = {
            "id": choice.key,
            "label": identity_unit.model_label(choice.key)[:120],
            "available": choice.available,
            "missing": [item[:200] for item in choice.missing[:10]],
        }
        if identity_unit.is_instantid(choice.key):
            entry["values"] = {
                "weight": identity_unit.INSTANTID_WEIGHT,
                "keypoints_weight": identity_unit.KEYPOINTS_WEIGHT,
                "keypoints_start": identity_unit.KEYPOINTS_GUIDANCE_START,
                "keypoints_end": identity_unit.KEYPOINTS_GUIDANCE_END,
            }
            entry["cfg"] = identity_unit.INSTANTID_CFG
        models.append(entry)
    return Section(MODELS_FEATURE, {"models": in_picker_order(models, key=itemgetter("label"))})


def _face_units(asset: str, model: Any, values: Any) -> list[dict[str, Any]]:
    """The unit, or both InstantID units, for one face picture. ``values`` belong to InstantID only."""

    if model is None:
        if values is not None:
            raise ActionRefused("setting_invalid")
        return [identity_unit.new_identity_unit(asset)]
    if not any(choice.key == model and choice.available for choice in _face_choices()):
        raise ActionRefused("choice_unavailable")
    numbers = {} if values is None else values
    if (
        not isinstance(numbers, Mapping)
        or (numbers and not identity_unit.is_instantid(model))
        or not set(numbers) <= {"weight", "keypoints_weight", "keypoints_start", "keypoints_end"}
        or any(type(value) not in (int, float) for value in numbers.values())
    ):
        raise ActionRefused("setting_invalid")
    units = identity_unit.new_identity_units(asset, model=model, **numbers)
    for unit in units:
        if (
            not MIN_WEIGHT <= unit["weight"] <= MAX_WEIGHT
            or not 0 <= unit["guidance_start"] < unit["guidance_end"] <= 1
        ):
            raise ActionRefused("setting_invalid")
    return units


def row_units(raw: Any, rows: Sequence[int]) -> dict[int, tuple[dict[str, Any], ...]]:
    """``{row: units}`` from ``[{row, kind, picture, model?, values?}]``: one face unit (InstantID: both its units), then one pose unit, per row. ``picture`` is a
    library SHA-256; an unknown digest, a row outside the run or a repeated kind is refused."""

    if raw in (None, []):
        return {}
    if not isinstance(raw, list) or len(raw) > MAX_ROW_UNITS:
        raise ActionRefused("setting_invalid")
    # A face unit reads the reference folder first; a pose unit only the OpenPose library.
    faces: dict[str, dict[str, str]] = {}
    poses: dict[str, dict[str, str]] = {}
    for item in pictures():
        (faces if item["kind"] == "face" else poses).setdefault(item["digest"], item)
    for digest, item in poses.items():
        faces.setdefault(digest, item)
    found: dict[int, dict[str, list[dict[str, Any]]]] = {}
    for entry in raw:
        if (
            not isinstance(entry, Mapping)
            or not {"row", "kind", "picture"} <= set(entry)
            or not set(entry) <= {"row", "kind", "picture", "model", "values"}
            or (entry["kind"] != "face" and len(entry) > 3)
        ):
            raise ActionRefused("setting_invalid")
        row, kind, digest = entry["row"], entry["kind"], entry["picture"]
        if type(row) is not int or row not in rows or kind not in ("face", "pose"):
            raise ActionRefused("setting_invalid")
        picture = (
            (faces if kind == "face" else poses).get(digest) if isinstance(digest, str) else None
        )
        if picture is None:
            raise ActionRefused("choice_unavailable")
        if kind in found.setdefault(row, {}):
            raise ActionRefused("setting_invalid")
        if kind == "face":
            made = _face_units(picture["identity"], entry.get("model"), entry.get("values"))
        else:
            from src.gui_v2.controlnet_guidance import new_unit

            made = [new_unit("openpose", asset=picture["identity"])]
        found[row][kind] = made
    return {
        row: tuple(unit for kind in ("face", "pose") for unit in units.get(kind, ()))
        for row, units in found.items()
    }


def face_changes(rows: Iterable[int], records: Sequence[Any]) -> list[dict[str, str]]:
    """The summary's line per row whose face picture was added for this run, read from the compiled job itself."""

    changes = []
    for row in rows:
        record = next((r for r in records if r.prompt_pack_row_index == row - 1), None)
        if record is None:
            continue
        units = (record.config.get("controlnet_units") or {}).get("units", ())
        faces = {unit["modality"]: unit for unit in units if "identity" in str(unit["modality"])}
        adapter, keypoints = faces.get("identity"), faces.get("identity_keypoints")
        if adapter is None:
            continue
        parts = [
            identity_unit.model_label(adapter["model"]),
            str(adapter["asset"]).rsplit("/", 1)[-1][:60],
            f"strength {adapter['weight']:g}",
        ]
        if keypoints is not None:
            parts += [
                f"keypoints {keypoints['weight']:g}, guidance {keypoints['guidance_start']:g} "
                f"to {keypoints['guidance_end']:g}",
                f"CFG {record.cfg_scale:g}",
            ]
        changes.append(
            {
                "key": f"row_{row}_face",
                "label": f"Face reference, row {row}",
                "from": "",
                "to": " · ".join(parts)[:200],
            }
        )
    return changes


def section_sources() -> tuple[SectionSource, ...]:
    return (
        SectionSource(lambda: (section(),), build_every=60.0, feature=FEATURE),
        SectionSource(lambda: (face_models_section(),), build_every=60.0, feature=MODELS_FEATURE),
    )


__all__ = [
    "FEATURE",
    "MODELS_FEATURE",
    "face_changes",
    "face_models_section",
    "pictures",
    "row_units",
    "section",
    "section_sources",
]
