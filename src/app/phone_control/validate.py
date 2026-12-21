"""The one check of what a phone asks to change (design 5.4 and section 9). Every handler uses it.

The request is untrusted input. A number outside its bounds is moved to the bound and marked clamped (warn, do not
block); a wrong value is refused with a closed code; text is only ever prompt text. A phone that drew an older set is
served what still means the same, and told what was not applied.

Pure functions; no I/O.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from src.prompting.lora_syntax import compile_tag

SEED_MAX = 4_294_967_295
#: A text field's length where its descriptor names none.
TEXT_MAX = 400

#: The prompt syntax that names a file on the PC. An unterminated tag counts: its body runs to the end.
_FILE_TAGS = (
    compile_tag(("lora", "lyco", "embedding", "hypernet(?:work)?"), body="named_any", close=False),
    re.compile(r"(?<![<\w])embedding:(?P<body>[^\s,()<>]+)", re.IGNORECASE),  # ComfyUI's form
    re.compile(r"__(?P<body>[^\s,]{1,200}?)__"),  # a wildcard
)
#: A drive-relative name ("C:name"); a one-letter name before its weight ("a:0.8") is not one.
_DRIVE = re.compile(r"\s*[A-Za-z]:(?!\s*-?(?:\d+\.?\d*|\.\d+)\s*(?::|$))")


class SettingError(ValueError):
    """A request the descriptors do not allow. ``code`` is one of the schema's closed detail codes."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class SettingsOutcome:
    #: ``{key: value}`` to apply, in the set's order.
    values: dict[str, Any]
    #: Keys moved to a bound, or text cut to its length.
    clamped: frozenset[str] = frozenset()
    #: Keys of an older set this one no longer has, shown "not applied".
    not_applied: tuple[str, ...] = ()
    #: Keys the model's compile policy owns, shown "set by this model".
    policy_owned: tuple[str, ...] = ()


def unsafe_file_tag(text: str) -> bool:
    """Whether phone words hold a tag or wildcard that could name anything but one inventory item.

    Every LoRA and embedding in the PC's inventory is a plain file name (no subfolder), so a separator, ``..``, a drive
    letter or a control character inside such a name has no honest use. The words themselves are unrestricted.
    """

    for pattern in _FILE_TAGS:
        for found in pattern.finditer(text):
            body = found.group("body")
            if (
                "/" in body
                or "\\" in body
                or ".." in body
                or _DRIVE.match(body)
                or any(unicodedata.category(char) == "Cc" for char in body)
            ):
                return True
    return False


def plain_words(value: Any, limit: int = TEXT_MAX) -> tuple[str, bool]:
    """``(one line of plain prompt text, whether it was cut)``."""

    if not isinstance(value, str) or unsafe_file_tag(value):
        raise SettingError("setting_invalid")
    plain = "".join(
        " " if unicodedata.category(char) in ("Cc", "Zl", "Zp", "Cs") else char for char in value
    )
    words = " ".join(plain.split())
    if unsafe_file_tag(words):  # the cleaned words too: they are what reaches the prompt
        raise SettingError("setting_invalid")
    return words[:limit].rstrip(), len(words) > limit


def _number(spec: Mapping[str, Any], value: Any) -> tuple[float | int, bool]:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise SettingError("setting_invalid")
    if isinstance(value, float) and not math.isfinite(value):
        raise SettingError("setting_invalid")
    minimum, maximum = spec.get("min"), spec.get("max")
    # Compared before any conversion, so a number too large for a float is simply clamped.
    bounded: Any = minimum if minimum is not None and value < minimum else value
    bounded = maximum if maximum is not None and bounded > maximum else bounded
    clamped = bounded != value
    if spec["kind"] == "integer":
        if not clamped and isinstance(value, float) and not value.is_integer():
            raise SettingError("setting_invalid")
        return int(bounded), clamped
    return round(float(bounded), 4), clamped


def _seed(value: Any) -> tuple[Any, bool]:
    if value in ("keep", "random"):
        return value, False
    if type(value) is not int:
        raise SettingError("setting_invalid")
    if value == -1:
        return "random", False
    bounded = min(max(value, 0), SEED_MAX)
    return bounded, bounded != value


def _checked(spec: Mapping[str, Any], raw: Any) -> tuple[bool, Any, bool]:
    """``(whether it changes anything, value, clamped)``."""

    kind = spec.get("kind")
    if kind in ("number", "integer"):
        value, moved = _number(spec, raw)
        return True, value, moved
    if kind == "seed":
        value, moved = _seed(raw)
        return value != "keep", value, moved
    if kind == "text":
        words, cut = plain_words(raw, spec.get("max_length") or TEXT_MAX)
        # Where the field is empty by default, empty words ask for nothing.
        return bool(words or spec.get("default")), words, cut
    if kind == "choice":
        listed = [item if isinstance(item, str) else item.get("id") for item in spec["choices"]]
        if isinstance(raw, str) and raw in listed:
            return True, raw, False
    elif kind == "toggle" and type(raw) is bool:
        return True, raw, False
    elif kind == "attest" and raw is True:
        return True, True, False
    raise SettingError("setting_invalid")


def validate_settings(
    descriptor_set: Mapping[str, Any],
    values: Mapping[str, Any],
    rendered_version: int | None = None,
    *,
    owned: Collection[str] = (),
    changed_in: Mapping[str, int] = {},  # noqa: B006 - read only
) -> SettingsOutcome:
    """Check ``values`` against one descriptor set, as the PC would publish it now.

    ``rendered_version`` is the set's version the phone drew (``None`` when it did not say). ``changed_in`` names, per
    key, the version in which its meaning last changed; ``owned`` the keys the model's compile policy decides. Refusals
    are ``setting_unknown``, ``setting_invalid``, ``attest_required`` and ``settings_stale``.
    """

    table = {spec["key"]: spec for spec in descriptor_set.get("settings", ())}
    version = descriptor_set.get("settings_version")
    older = rendered_version is not None and version is not None and rendered_version < version
    unknown = [key for key in values if key not in table]
    if unknown and not older:
        raise SettingError("setting_unknown")
    for spec in table.values():
        if spec.get("kind") == "attest" and values.get(spec["key"]) is not True:
            raise SettingError("attest_required")
    found: dict[str, Any] = {}
    clamped: set[str] = set()
    policy_owned: list[str] = []
    for key, spec in table.items():  # the set's order, so the same request always reads the same
        if key not in values:
            continue
        if rendered_version is not None and changed_in.get(key, 0) > rendered_version:
            raise SettingError("settings_stale")
        if key in owned:
            policy_owned.append(key)
            continue
        changes, value, moved = _checked(spec, values[key])
        if changes:
            found[key] = value
            if moved:
                clamped.add(key)
    return SettingsOutcome(found, frozenset(clamped), tuple(sorted(unknown)), tuple(policy_owned))


__all__ = [
    "SEED_MAX",
    "TEXT_MAX",
    "SettingError",
    "SettingsOutcome",
    "plain_words",
    "unsafe_file_tag",
    "validate_settings",
]
