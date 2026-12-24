"""PHONE-UX-29: write every list of the phone contract from its one declared source.

The source is ``docs/schemas/phone_contract/``: ``base.json`` (the payloads every feature shares) and one file a
feature under ``features/``. A new control, action or catalog section is declared there and nowhere else.
From it come the files in ``OUTPUTS``, which are committed: the phone, the gateway and the PC
have no build step, and the gateway (which never imports ``src/``) gets a copy of its own. The PC names a flag by
its constant in ``PC_FLAGS``, never by a string (a test holds it to that).

    python tools/phone_contract.py            # write the files
    python tools/phone_contract.py --check    # exit 1 when one of them is not what the source says

A new feature: add ``features/<name>.json`` (``pose_set.json`` is a small example), run the tool, commit both. Its
members, all optional but ``about``:

- ``about``: one line, what the feature is.
- ``gateway_features``: the flags ``/sync/health`` lists, so that a PC knows this gateway takes the feature.
- ``actions``: item actions, with ``media`` and ``group``; ``choice``, ``text``, ``always_shown``, ``batch`` and
  ``result`` where they apply.
- ``controls``: item-less requests, with ``target`` (the schema of what it is about); ``media``, ``confirm_params``,
  ``pc_steps`` and ``result`` where they apply. Its params and steps are read from its definition.
- ``sections``: catalog sections; ``at_start`` when the app reads it on opening, ``names`` when it has pages.
- ``definitions``: the schemas ``control_params_<control>``, ``control_result_<control>``, ``section_body_<section>``
  and any they use.

What is left is code: the handler in ``src/app/phone_control/registry.py`` (a test asks for one), the flag's use on
the PC, and the page's screen and wording. ``base.json``'s ``order`` is never added to: new names go last by
themselves. A change that breaks an old phone or PC still needs a new ``schema_version``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("docs/schemas/phone_contract")
SCHEMA = "docs/schemas/stablenew.review-gateway-sync.v1.json"
PC = "src/app/review_gateway_contract.py"
GATEWAY = "services/review_gateway/review_gateway/phone_contract.py"
PAGE = "services/review_gateway/review_gateway/static/core/contract.js"
#: In ``utils``: the video, review and learning layers name flags too, and none of them imports ``app``.
PC_FLAGS = "src/utils/review_gateway_flags.py"
OUTPUTS = (SCHEMA, PC, GATEWAY, PAGE, PC_FLAGS)

MEDIA = ("image", "video", "either")
#: How the PC treats an action; each is a set of its own in ``review_gateway_protocol``.
GROUPS = ("slice_one", "slice_two", "clip", "extension", "storyboard")
BATCHES = ("fix", "tweak", "clips")
#: The members of a control's params that are the same for all of them.
COMMON_PARAMS = ("step", "prepared_record", "summary_revision")
STEPS = ("prepare", "confirm", "queue")

_FEATURE_KEYS = {"about", "gateway_features", "actions", "controls", "sections", "definitions"}
_ACTION_KEYS = {"media", "group", "choice", "text", "always_shown", "batch", "result"}
_CONTROL_KEYS = {"media", "target", "pc_steps", "confirm_params", "result"}
_SECTION_KEYS = {"names", "at_start"}
_NAME = re.compile(r"[a-z][a-z0-9_]*")


class SourceError(ValueError):
    """The declared source contradicts itself."""


@dataclass(frozen=True)
class Source:
    base: Mapping[str, Any]
    features: tuple[str, ...]
    gateway_features: tuple[str, ...]
    actions: Mapping[str, Mapping[str, Any]]
    controls: Mapping[str, Mapping[str, Any]]
    sections: Mapping[str, Mapping[str, Any]]
    definitions: Mapping[str, Any]

    def ordered(self, kind: str, names: Iterable[str]) -> list[str]:
        """``names`` in the order the files had before there was a source (``base.order``), new ones last."""

        place = {name: index for index, name in enumerate(self.base["order"][kind])}
        return sorted(names, key=lambda name: place.get(name, len(place)))


def _closed(where: str, value: Mapping[str, Any], allowed: set[str]) -> None:
    if unknown := set(value) - allowed:
        raise SourceError(f"{where}: unknown member {', '.join(sorted(unknown))}")


def load(folder: Path) -> Source:
    """Read and check the source. Features are read in file-name order."""

    base = json.loads((folder / "base.json").read_text(encoding="utf-8"))
    flags: list[str] = list(base["gateway_features"])
    merged: dict[str, dict[str, Any]] = {
        "actions": {},
        "controls": {},
        "sections": {},
        "definitions": dict(base["definitions"]),
    }
    names = []
    for path in sorted((folder / "features").glob("*.json")):
        feature = json.loads(path.read_text(encoding="utf-8"))
        names.append(path.stem)
        _closed(path.name, feature, _FEATURE_KEYS)
        if not feature.get("about"):
            raise SourceError(f"{path.name}: say what the feature is in 'about'")
        flags += feature.get("gateway_features", [])
        for part, known in merged.items():
            for name, value in feature.get(part, {}).items():
                if name in known:
                    raise SourceError(f"{path.name}: {name} is declared twice in {part}")
                if not _NAME.fullmatch(name):
                    raise SourceError(f"{path.name}: {name!r} is not a name")
                known[name] = value
    if len(set(flags)) != len(flags):
        raise SourceError("a gateway feature is declared twice")
    source = Source(base, tuple(names), tuple(flags), **merged)
    _check(source)
    return source


def _check(source: Source) -> None:
    for name, action in source.actions.items():
        _closed(name, action, _ACTION_KEYS)
        if action.get("media") not in MEDIA or action.get("group") not in GROUPS:
            raise SourceError(f"{name}: media is one of {MEDIA}, group one of {GROUPS}")
        if action.get("batch") not in (None, *BATCHES):
            raise SourceError(f"{name}: batch is one of {BATCHES}")
    needed = []
    for name, control in source.controls.items():
        _closed(name, control, _CONTROL_KEYS)
        if control.get("media") not in (None, "video"):
            raise SourceError(f"{name}: media is 'video' or left out")
        needed += [f"control_params_{name}", control.get("result", f"control_result_{name}")]
    for name, section in source.sections.items():
        _closed(name, section, _SECTION_KEYS)
        if any(re.split(r"/", one)[0] != name for one in section.get("names", [])):
            raise SourceError(f"{name}: each of its names starts with the section's own")
        needed.append(f"section_body_{name}")
    needed += [action["result"] for action in source.actions.values() if "result" in action]
    if missing := [name for name in needed if name not in source.definitions]:
        raise SourceError(f"no definition of {', '.join(missing)}")
    for name in source.controls:
        _target_kinds(source, name)
        _steps(source, name)
        own = set(_own_params(source, name))
        if extra := set(source.controls[name].get("confirm_params", [])) - own:
            raise SourceError(f"{name}: confirm_params {sorted(extra)} are not among its params")


def _target_kinds(source: Source, control: str) -> list[str]:
    """The member that names what the control is about; ``""`` is the empty target."""

    target = source.controls[control].get("target")
    if not isinstance(target, dict):
        raise SourceError(f"{control}: no target")
    kinds = []
    for branch in target.get("anyOf", [target]):
        required = branch.get("required", [])
        if set(required) != set(branch.get("properties", {})):
            raise SourceError(f"{control}: every member of a target is required")
        kinds.append("lane" if "lane" in required else (required or [""])[0])
    return kinds


def _own_params(source: Source, control: str) -> list[str]:
    members = source.definitions[f"control_params_{control}"]["properties"]
    return [name for name in members if name not in COMMON_PARAMS]


def _steps(source: Source, control: str) -> list[str]:
    step = source.definitions[f"control_params_{control}"]["properties"]["step"]
    asked = source.controls[control].get("pc_steps") or step.get("enum") or [step.get("const")]
    if not set(asked) <= set(STEPS):
        raise SourceError(f"{control}: steps are {STEPS}")
    return list(asked)


def _section_names(source: Source) -> list[str]:
    pieces = [
        one for name, section in source.sections.items() for one in section.get("names", [name])
    ]
    return source.ordered("section_names", pieces)


def _actions_with(source: Source, member: str, value: Any = True) -> list[str]:
    return [name for name in _action_names(source) if source.actions[name].get(member) == value]


def _action_names(source: Source) -> list[str]:
    return source.ordered("actions", source.actions)


def _control_names(source: Source) -> list[str]:
    return source.ordered("controls", source.controls)


def _filled(value: Any, lists: Mapping[str, Any]) -> Any:
    """``value`` with each ``{"$declared": name}`` of the base replaced by that list."""

    if isinstance(value, dict):
        if set(value) == {"$declared"}:
            return lists[value["$declared"]]
        return {key: _filled(one, lists) for key, one in value.items()}
    return [_filled(one, lists) for one in value] if isinstance(value, list) else value


def schema(source: Source) -> dict[str, Any]:
    batched = [name for name in source.actions if source.actions[name].get("batch")]
    results = {
        name: control.get("result", f"control_result_{name}")
        for name, control in source.controls.items()
    } | {name: action["result"] for name, action in source.actions.items() if "result" in action}
    lists = {
        "action_names": _action_names(source),
        "choice_actions": _actions_with(source, "choice"),
        "text_actions": _actions_with(source, "text"),
        "shown_actions": _actions_with(source, "always_shown"),
        "batch_actions": source.ordered("batch_actions", batched),
        "control_names": _control_names(source),
        "control_branches": [
            {
                "if": {"properties": {"control": {"const": name}}},
                "then": {
                    "properties": {
                        "target": source.controls[name]["target"],
                        "params": {"$ref": f"#/$defs/control_params_{name}"},
                    }
                },
            }
            for name in _control_names(source)
        ],
        "results": {
            name: {"$ref": f"#/$defs/{results[name]}"}
            for name in source.ordered("results", results)
        },
        "section_pattern": f"^({'|'.join(_section_names(source))})$",
    }
    definitions = {
        name: _filled(source.definitions[name], lists)
        for name in source.ordered("definitions", source.definitions)
    }
    built = {**source.base["schema"], "$defs": definitions}
    refs = set(re.findall(r'"\$ref": "#/\$defs/([^"]+)"', json.dumps(built)))
    if missing := refs - set(definitions):
        raise SourceError(f"no definition of {', '.join(sorted(missing))}")
    return built


# -- Python output, as ``ruff format`` would leave it -----------------------------------------------------------------


def _frozenset(names: Sequence[str], indent: str = "") -> str:
    if not names:
        return "frozenset()"
    lines = "".join(f'{indent}        "{name}",\n' for name in names)
    return f"frozenset(\n{indent}    {{\n{lines}{indent}    }}\n{indent})"


def _tuple(names: Sequence[str]) -> str:
    return "(\n" + "".join(f'    "{name}",\n' for name in names) + ")"


def _table(rows: Mapping[str, Sequence[str]]) -> str:
    return (
        "{\n"
        + "".join(f'    "{name}": {_frozenset(row, "    ")},\n' for name, row in rows.items())
        + "}"
    )


def _section_regex(source: Source) -> str:
    first, *rest = _section_names(source)
    lines = "".join(f'    r"|{one}"\n' for one in rest)
    return f're.compile(\n    r"{first}"\n{lines})'


def _python(doc: str, imports: str, parts: Iterable[tuple[str, str, str]]) -> str:
    head = (
        f'"""{doc}\n\nWritten by ``tools/phone_contract.py`` from ``{SOURCE.as_posix()}/``. Do not edit: change the'
        f' source and run the tool.\n"""\n\nfrom __future__ import annotations\n\n{imports}\n'
    )
    return head + "\n".join(f"#: {note}\n{name} = {text}" for name, note, text in parts) + "\n"


def pc_module(source: Source) -> str:
    controls = _control_names(source)
    parts = [("ACTIONS", "Every item action.", _frozenset(_action_names(source)))]
    parts += [
        (f"{group.upper()}_ACTIONS", note, _frozenset(_actions_with(source, "group", group)))
        for group, note in zip(
            GROUPS,
            (
                "RG-140 slice 1.",
                "RG-140 slice 2.",
                "V1-6: continue a clip. Never offline: no ``queue`` step (RG-160).",
                "PHONE-CONTROL: compiled by their package's handler (``phone_control.registry``).",
                "PHONE-STORYBOARD: make a Storyboard, or another take of a shot. Never offline either.",
            ),
            strict=True,
        )
    ]
    batch_notes = (
        "PHONE-BATCH PB-3a: the actions whose requests may name the batch they belong to (``params.batch``).",
        "PHONE-BATCH PB-3b: Tweak prompt for many pictures: edits (``params.settings``) and a batch.",
        "BATCH-CONTINUE: Continue and Again with changes for many clips, with a batch.",
    )
    parts += [
        (name, note, _frozenset(_actions_with(source, "batch", batch)))
        for name, batch, note in zip(
            ("BATCH_ACTIONS", "TWEAK_BATCH_ACTIONS", "CLIP_BATCH_ACTIONS"),
            BATCHES,
            batch_notes,
            strict=True,
        )
    ]
    parts += [
        (
            "CHOICE_ACTIONS",
            "Their prepare names one of the PC's options (``params.choice``); without one the PC lists them.",
            _frozenset(_actions_with(source, "choice")),
        ),
        (
            "TEXT_ACTIONS",
            "Their prepare carries one line of the owner's words (``params.text``).",
            _frozenset(_actions_with(source, "text")),
        ),
        (
            "SHOWN_ACTIONS",
            "Always shown before they are made: no ``queue`` step.",
            _frozenset(_actions_with(source, "always_shown")),
        ),
        (
            "CONTROL_PARAMS: Mapping[str, frozenset[str]]",
            "The members of each control's ``params`` beside the step and its prepare reference.",
            _table({name: _own_params(source, name) for name in controls}),
        ),
        (
            "CONTROL_TARGETS: Mapping[str, frozenset[str]]",
            'What each control may be about (the member that names it; ``""`` is the empty target).',
            _table({name: _target_kinds(source, name) for name in controls}),
        ),
        (
            "CONTROL_STEPS: Mapping[str, frozenset[str]]",
            "The steps a control takes, where not all of them.",
            _table(
                {name: _steps(source, name) for name in controls if len(_steps(source, name)) < 3}
            ),
        ),
        (
            "CONTROL_CONFIRM_PARAMS: Mapping[str, frozenset[str]]",
            "Members a confirm may repeat beside its prepare reference.",
            _table(
                {
                    name: source.controls[name]["confirm_params"]
                    for name in controls
                    if "confirm_params" in source.controls[name]
                }
            ),
        ),
        ("SECTION_NAME", "The catalog sections, each its own document.", _section_regex(source)),
    ]
    return _python(
        "The PC's lists of the phone contract.",
        "import re\nfrom collections.abc import Mapping\n",
        parts,
    )


def pc_flags_module(source: Source) -> str:
    flags = source.ordered("gateway_features", source.gateway_features)
    names = [flag.upper() for flag in flags]
    if len(set(names)) != len(names) or "ALL_FLAGS" in names:
        raise SourceError("two gateway features have the same constant name")
    head = (
        '"""The PC\'s names for the flags a gateway lists in ``/sync/health``.\n\n'
        f"Written by ``tools/phone_contract.py`` from ``{SOURCE.as_posix()}/``. Do not edit: change the"
        ' source and run the tool.\n"""\n\nfrom __future__ import annotations\n\nfrom typing import Final\n\n'
    )
    constants = "".join(
        f'{name}: Final = "{flag}"\n' for name, flag in zip(names, flags, strict=True)
    )
    members = "".join(f"        {name},\n" for name in names)
    return f"{head}{constants}\n#: Every flag above.\nALL_FLAGS: Final = frozenset(\n    {{\n{members}    }}\n)\n"


def gateway_module(source: Source) -> str:
    video = [name for name in _control_names(source) if "media" in source.controls[name]]
    flags = source.ordered("gateway_features", source.gateway_features)
    return _python(
        "The gateway's lists of the phone contract.",
        "import re\n",
        [
            ("PHONE_ACTIONS", "Every item action.", _frozenset(_action_names(source))),
            (
                "VIDEO_ACTIONS",
                "The actions on a video; every other one takes an image.",
                _frozenset(_actions_with(source, "media", "video")),
            ),
            (
                "EITHER_KIND_ACTIONS",
                "PHONE-MOTION PM-3: on an image or a video (the PC checks which it can follow).",
                _frozenset(_actions_with(source, "media", "either")),
            ),
            ("PHONE_CONTROLS", "Every item-less request.", _frozenset(_control_names(source))),
            ("VIDEO_CONTROLS", "The controls about a video item.", _frozenset(video)),
            ("SECTION_NAME", "The catalog sections' names.", _section_regex(source)),
            (
                "CONTROL_SECTIONS",
                "The catalog sections the app reads when it opens.",
                _tuple(_start_sections(source)),
            ),
            ("FEATURES", "What ``/sync/health`` says this gateway knows.", _tuple(flags)),
        ],
    )


def _start_sections(source: Source) -> list[str]:
    found = [name for name, section in source.sections.items() if section.get("at_start")]
    return source.ordered("start_sections", found)


def page_module(source: Source) -> str:
    sections = "".join(f'  "{name}",\n' for name in _start_sections(source))
    names = "|".join(_section_names(source)).replace("/", "\\/")
    return (
        "// The page's lists of the phone contract. Written by tools/phone_contract.py from"
        f" {SOURCE.as_posix()}/.\n// Do not edit: change the source and run the tool.\n\n"
        "// The catalog sections the features read when they open.\n"
        f"export const START_SECTIONS = [\n{sections}];\n\n"
        "// The catalog sections' names; anything else is not put into an address.\n"
        f"export const SECTION_NAME =\n  /^({names})$/;\n"
    )


def build(source: Source) -> dict[str, str]:
    """Each output's path and text."""

    return {
        SCHEMA: json.dumps(schema(source), indent=2, ensure_ascii=False) + "\n",
        PC: pc_module(source),
        GATEWAY: gateway_module(source),
        PAGE: page_module(source),
        PC_FLAGS: pc_flags_module(source),
    }


def stale(root: Path = ROOT) -> list[str]:
    """The outputs under ``root`` that are not what its source says."""

    found = []
    for name, text in build(load(root / SOURCE)).items():
        path = root / name
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            found.append(name)
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write the phone contract's files from their one source."
    )
    parser.add_argument("--check", action="store_true", help="only say which files are not current")
    wanted = parser.parse_args(argv)
    try:
        old = stale()
        if not wanted.check:
            texts = build(load(ROOT / SOURCE))
            for name in old:
                (ROOT / name).write_text(texts[name], encoding="utf-8", newline="\n")
    except SourceError as error:
        print(f"phone contract source: {error}", file=sys.stderr)
        return 1
    for name in old:
        print(f"{'not current' if wanted.check else 'wrote'}: {name}")
    if wanted.check and old:
        print("run: python tools/phone_contract.py", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
