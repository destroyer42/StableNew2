"""Versioned, ordered ControlNet declarations and frozen records (PR-IMG-CNET-220).

The legacy openpose.v1 contract is unchanged. Unit settings and image snapshots use
its existing validation primitives internally; persisted multi-unit records have
their own contract and never masquerade as a legacy OpenPose declaration.

CL-0 adds the ``identity`` and ``identity_keypoints`` modalities: a reference picture shown to an IP-Adapter family weight
(Plus Face, FaceID Plus v2, InstantID). Unlike a pose unit, the Forge ``module`` is the exact preprocessor that runs on the
reference (``preprocessor`` in the record), it must agree with the documented identity model, and the model files are
hash-pinned in ``assets.controlnet_identity``. Pose units keep ``preprocessor: None`` unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.assets.controlnet_identity import (
    IDENTITY_KEYPOINTS_MODALITY,
    IDENTITY_MODALITIES,
    IDENTITY_MODALITY,
    IDENTITY_MODELS,
    METHOD_INSTANTID,
    identity_model,
    identity_model_problem,
)
from src.conditioning.openpose import CONTRACT as LEGACY_CONTRACT
from src.conditioning.openpose import (
    PREPROCESSOR_NONE,
    OpenPoseDeclarationError,
    OpenPoseSelection,
    parse_declaration,
)
from src.conditioning.openpose_snapshot import FrozenOpenPose

CONTRACT = "controlnet.v1"
UNIT_CONTRACT = "controlnet-unit.v1"
SLOT_FIELD = "controlnet_units"
#: Pose and structure modalities (what the editors offer); a reference-image identity unit is separate (``IDENTITY_MODALITIES``).
MODALITIES = ("openpose", "canny", "depth")
ALL_MODALITIES = (*MODALITIES, *IDENTITY_MODALITIES)
MAX_UNITS = 2  # pose/structure units
#: InstantID is two units (adapter + keypoints ControlNet), so InstantID with an OpenPose unit is three.
MAX_TOTAL_UNITS = 3


def legacy_settings(raw: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **{key: value for key, value in raw.items() if key != "modality"},
        "contract": LEGACY_CONTRACT,
    }


def unit_from_legacy(raw: Mapping[str, Any]) -> dict[str, Any]:
    """One Pose / Body Position unit carrying every setting of a legacy openpose.v1 declaration (map, model, strength,
    guidance start/end, control mode, resize, enabled). Nothing is validated or dropped here: a defective legacy value
    stays defective in the unit, where the readiness lines and the compiler name it as before."""

    return {
        **raw,
        "contract": UNIT_CONTRACT,
        "modality": "openpose",
        "preprocessor": raw.get("preprocessor", "None"),
    }


def convert_legacy_slot(legacy: Any, units: Any) -> tuple[Any, bool]:
    """``(units declaration, converted)`` for a slot that may carry a legacy OpenPose value next to ordered units.

    The legacy reference becomes the first pose unit (the legacy path always ran alone, so it keeps the front; a face
    reference still goes before every pose unit). A slot
    with no legacy value, a legacy value that is not a mapping, a malformed units declaration or no room for another
    pose unit comes back unchanged with ``False``: nothing is ever dropped silently."""

    if not isinstance(legacy, Mapping):
        return units, False
    if units is None:
        return {"contract": CONTRACT, "units": [unit_from_legacy(legacy)]}, True
    if (
        not isinstance(units, Mapping)
        or set(units) != {"contract", "units"}
        or units.get("contract") != CONTRACT
        or not isinstance(units.get("units"), list)
        or not all(isinstance(unit, Mapping) for unit in units["units"])
    ):
        return units, False
    own = [dict(unit) for unit in units["units"]]
    if sum(1 for unit in own if unit.get("modality") in MODALITIES) >= MAX_UNITS:
        return units, False
    from src.conditioning.identity_unit import (
        order_identity_first,
    )  # imports this module, so not at the top

    ordered = order_identity_first(
        [unit_from_legacy(legacy), *own]
    )  # a face reference always comes first
    return {"contract": CONTRACT, "units": ordered}, True


def _identity_modules(modality: str) -> frozenset[str]:
    return frozenset(item.module for item in IDENTITY_MODELS.values() if item.modality == modality)


def _identity_problem(modality: str, module: Any, model: str) -> str:
    """Why an identity unit's preprocessor/model pair is not the documented one (empty when it is)."""

    if module not in _identity_modules(modality):
        names = ", ".join(sorted(_identity_modules(modality)))
        return f"an {modality} unit must name its preprocessor exactly ({names}); free text is not accepted"
    if model:
        problem = identity_model_problem(modality, model)
        if problem:
            return problem
        known = identity_model(model)
        if known is not None and known.module != module:
            return f"preprocessor '{module}' does not run model '{known.key}' (it needs '{known.module}')"
    return ""


def _identity_pairing(units: list[tuple[str, str, bool]]) -> str:
    """InstantID's two halves travel together: ``units`` is ``(modality, module, enabled)`` per unit, in order."""

    enabled = [
        (modality, module)
        for modality, module, on in units
        if on and modality in IDENTITY_MODALITIES
    ]
    instant_adapters = [
        item for item in enabled if item[0] == IDENTITY_MODALITY and item[1] == _instantid_module()
    ]
    keypoints = [item for item in enabled if item[0] == IDENTITY_KEYPOINTS_MODALITY]
    if len([item for item in enabled if item[0] == IDENTITY_MODALITY]) > 1 or len(keypoints) > 1:
        return "at most one identity reference unit (and one InstantID keypoints unit) is supported"
    if bool(instant_adapters) != bool(keypoints):
        return "InstantID needs both its face-adapter unit and its face-keypoints unit"
    return ""


def _instantid_module() -> str:
    return next(
        item.module
        for item in IDENTITY_MODELS.values()
        if item.modality == IDENTITY_MODALITY and item.method == METHOD_INSTANTID
    )


def _split_identity(unit: Mapping[str, Any]) -> tuple[dict[str, Any], Any]:
    """The unit with the identity preprocessor folded back to ``None`` (what the pose primitives validate) and that name."""

    return {**unit, "preprocessor": PREPROCESSOR_NONE}, unit.get("preprocessor")


@dataclass(frozen=True, slots=True)
class UnitSelection:
    modality: str
    settings: OpenPoseSelection
    #: The Forge preprocessor (``module``): ``None`` for a pre-rendered pose map, the exact identity preprocessor otherwise.
    preprocessor: str = PREPROCESSOR_NONE

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.settings.to_dict(),
            "contract": UNIT_CONTRACT,
            "modality": self.modality,
            "preprocessor": self.preprocessor,
        }


def parse_units(raw: Any) -> tuple[UnitSelection, ...]:
    """Validate even disabled declarations; automatic preprocessing is unqualified."""
    if (
        not isinstance(raw, Mapping)
        or set(raw) != {"contract", "units"}
        or raw.get("contract") != CONTRACT
    ):
        raise OpenPoseDeclarationError(
            (f"ControlNet declaration must contain contract '{CONTRACT}' and units",)
        )
    units = raw.get("units")
    if not isinstance(units, list) or len(units) > MAX_TOTAL_UNITS:
        raise OpenPoseDeclarationError(
            (f"ControlNet units must be an ordered list of at most {MAX_TOTAL_UNITS} units",)
        )
    selections = []
    for index, unit in enumerate(units):
        if (
            not isinstance(unit, Mapping)
            or unit.get("contract") != UNIT_CONTRACT
            or unit.get("modality") not in ALL_MODALITIES
        ):
            raise OpenPoseDeclarationError(
                (f"ControlNet unit {index + 1}: invalid contract or unsupported modality",)
            )
        modality = unit["modality"]
        preprocessor = PREPROCESSOR_NONE
        body: Mapping[str, Any] = unit
        if modality in IDENTITY_MODALITIES:
            body, preprocessor = _split_identity(unit)
            problem = _identity_problem(
                modality, preprocessor, str(unit.get("model") or "").strip()
            )
            if problem:
                raise OpenPoseDeclarationError((f"ControlNet unit {index + 1}: {problem}",))
        elif unit.get("preprocessor", "None") != "None":
            raise OpenPoseDeclarationError(
                (
                    f"ControlNet unit {index + 1}: automatic preprocessing is unqualified; supply a pre-rendered map with preprocessor None",
                )
            )
        try:
            settings = parse_declaration(legacy_settings(body))
        except OpenPoseDeclarationError as exc:
            raise OpenPoseDeclarationError(
                tuple(f"ControlNet unit {index + 1}: {item}" for item in exc.problems)
            ) from exc
        selections.append(UnitSelection(modality, settings, preprocessor))
    pose = [item for item in selections if item.modality in MODALITIES]
    if len(pose) > MAX_UNITS:
        raise OpenPoseDeclarationError(
            (
                f"ControlNet declaration carries {len(pose)} pose/structure units; at most {MAX_UNITS} are supported",
            )
        )
    pairing = _identity_pairing(
        [(item.modality, item.preprocessor, item.settings.enabled) for item in selections]
    )
    if pairing:
        raise OpenPoseDeclarationError((f"ControlNet identity units: {pairing}",))
    return tuple(selections)


def declaration_problems(raw: Any) -> tuple[str, ...]:
    try:
        parse_units(raw)
    except OpenPoseDeclarationError as exc:
        return exc.problems
    return ()


def enabled(raw: Any) -> bool:
    """Malformed intent remains active so consumers refuse it rather than dropping it."""
    if raw is None:
        return False
    try:
        return any(unit.settings.enabled for unit in parse_units(raw))
    except OpenPoseDeclarationError:
        return True


@dataclass(frozen=True, slots=True)
class FrozenUnit:
    modality: str
    image: FrozenOpenPose
    #: The Forge preprocessor: ``None`` for a pose map; the exact identity preprocessor (run on ``image``) otherwise.
    module: str = PREPROCESSOR_NONE

    def to_config(self) -> dict[str, Any]:
        return {
            **self.image.to_config(),
            "contract": UNIT_CONTRACT,
            "modality": self.modality,
            "preprocessor": self.module,
        }

    def evidence(self) -> dict[str, Any]:
        return {
            **self.image.evidence(),
            "contract": UNIT_CONTRACT,
            "modality": self.modality,
            "preprocessor": self.module,
        }


@dataclass(frozen=True, slots=True)
class FrozenControlNet:
    units: tuple[FrozenUnit, ...]

    def to_config(self) -> dict[str, Any]:
        return {"contract": CONTRACT, "units": [unit.to_config() for unit in self.units]}

    def evidence(self) -> dict[str, Any]:
        return {"contract": CONTRACT, "units": [unit.evidence() for unit in self.units]}

    @classmethod
    def from_config(cls, raw: Any) -> FrozenControlNet:
        if (
            not isinstance(raw, Mapping)
            or set(raw) != {"contract", "units"}
            or raw.get("contract") != CONTRACT
        ):
            raise OpenPoseDeclarationError(("invalid frozen ControlNet envelope",))
        units = raw.get("units")
        if not isinstance(units, (list, tuple)) or not 1 <= len(units) <= MAX_TOTAL_UNITS:
            raise OpenPoseDeclarationError(
                (f"frozen ControlNet requires one to {MAX_TOTAL_UNITS} ordered enabled units",)
            )
        result = []
        for unit in units:
            if (
                not isinstance(unit, Mapping)
                or unit.get("contract") != UNIT_CONTRACT
                or unit.get("modality") not in ALL_MODALITIES
            ):
                raise OpenPoseDeclarationError(
                    ("invalid frozen ControlNet unit contract or modality",)
                )
            modality = unit["modality"]
            module = PREPROCESSOR_NONE
            body: Mapping[str, Any] = unit
            if modality in IDENTITY_MODALITIES:
                body, module = _split_identity(unit)
                problem = _identity_problem(modality, module, str(unit.get("model") or "").strip())
                if problem or not str(unit.get("model") or "").strip():
                    raise OpenPoseDeclarationError(
                        (f"invalid frozen identity unit: {problem or 'a model must be frozen'}",)
                    )
            result.append(
                FrozenUnit(modality, FrozenOpenPose.from_config(legacy_settings(body)), module)
            )
        pose = sum(1 for item in result if item.modality in MODALITIES)
        pairing = _identity_pairing([(item.modality, item.module, True) for item in result])
        if pose > MAX_UNITS or pairing:
            raise OpenPoseDeclarationError(
                (f"invalid frozen ControlNet unit mix: {pairing or 'too many pose units'}",)
            )
        return cls(tuple(result))
