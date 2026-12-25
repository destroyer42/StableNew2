"""PHONE-UX-29: the phone contract has one declared source, and everything else is written from it or held to it."""

from __future__ import annotations

import ast
import json
import re
import shutil
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from review_gateway import phone_contract as gateway

from src.app import review_gateway_contract as pc
from src.app.phone_control import descriptors, registry
from src.utils import review_gateway_flags as pc_flags
from tools import phone_contract as tool

SAMPLE = {
    "about": "A sample: wave a flag at a clip.",
    "gateway_features": ["wave_flag"],
    "actions": {"wave_back": {"media": "either", "group": "extension", "text": True}},
    "controls": {
        "wave_flag": {
            "media": "video",
            "target": {
                "type": "object",
                "additionalProperties": False,
                "required": ["item"],
                "properties": {"item": {}},
            },
        }
    },
    "sections": {"flags": {"at_start": True}},
    "definitions": {
        "control_params_wave_flag": {
            "type": "object",
            "additionalProperties": False,
            "required": ["step"],
            "properties": {"step": {"enum": ["prepare", "confirm"]}, "colour": {"type": "string"}},
        },
        "control_result_wave_flag": {"type": "object"},
        "section_body_flags": {"type": "object"},
    },
}


def committed_schema() -> dict:
    return json.loads((tool.ROOT / tool.SCHEMA).read_text(encoding="utf-8"))


@pytest.fixture
def copied(tmp_path: Path) -> Path:
    """A root of its own with the repository's source."""

    shutil.copytree(tool.ROOT / tool.SOURCE, tmp_path / tool.SOURCE)
    return tmp_path


def declare(root: Path, feature: dict, name: str = "zz_wave_flag") -> None:
    """Add one source file; the names of a new file go last in file-name order, so this one sorts after them all."""

    path = root / tool.SOURCE / "features" / f"{name}.json"
    path.write_text(json.dumps(feature), encoding="utf-8")


def test_every_committed_file_is_what_the_source_says() -> None:
    """The wire format too: the schema both ends check against is byte for byte the one built from the source."""

    assert tool.stale() == [], "run: python tools/phone_contract.py"


def test_a_new_feature_is_one_new_file(copied: Path) -> None:
    before = tool.build(tool.load(copied / tool.SOURCE))
    declare(copied, SAMPLE)
    after = tool.build(tool.load(copied / tool.SOURCE))

    schema = json.loads(after[tool.SCHEMA])
    Draft202012Validator.check_schema(schema)
    check = Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/control_request"})
    request = {
        "control": "wave_flag",
        "target": {"item": {"library_id": "a" * 32, "sha256": "b" * 64}},
        "params": {"step": "prepare", "colour": "red"},
    }
    assert check.is_valid(request)
    assert not check.is_valid({**request, "target": {}})
    assert not check.is_valid({**request, "params": {"step": "queue"}})
    result = schema["$defs"]["acknowledgement"]["properties"]["receipt"]["properties"]["result"]
    assert result["properties"]["wave_flag"] == {"$ref": "#/$defs/control_result_wave_flag"}
    assert schema["$defs"]["action_name"]["enum"][-1] == "wave_back"

    on_pc: dict = {}
    exec(after[tool.PC], on_pc)  # noqa: S102 - our own generated module
    assert on_pc["CONTROL_PARAMS"]["wave_flag"] == {"colour"}
    assert on_pc["CONTROL_TARGETS"]["wave_flag"] == {"item"}
    assert on_pc["CONTROL_STEPS"]["wave_flag"] == {"prepare", "confirm"}
    assert "wave_back" in on_pc["TEXT_ACTIONS"] & on_pc["EXTENSION_ACTIONS"]
    in_gateway: dict = {}
    exec(after[tool.GATEWAY], in_gateway)  # noqa: S102
    assert "wave_flag" in in_gateway["PHONE_CONTROLS"] & in_gateway["VIDEO_CONTROLS"]
    assert "wave_back" in in_gateway["PHONE_ACTIONS"] & in_gateway["EITHER_KIND_ACTIONS"]
    assert in_gateway["SECTION_NAME"].fullmatch("flags")
    assert in_gateway["CONTROL_SECTIONS"][-1] == "flags"
    assert in_gateway["FEATURES"] == (*gateway.FEATURES, "wave_flag")
    assert '  "flags",\n];' in after[tool.PAGE] and "|flags)$/" in after[tool.PAGE]

    # What was there before is still there, as it was.
    old = json.loads(before[tool.SCHEMA])["$defs"]
    filled = {"action_name", "action_request", "control_name", "control_request"}
    filled |= {"acknowledgement", "catalog_section"}
    assert {name for name in old if old[name] != schema["$defs"][name]} <= filled


def test_a_stale_or_missing_file_is_named(copied: Path) -> None:
    for name, text in tool.build(tool.load(copied / tool.SOURCE)).items():
        (copied / name).parent.mkdir(parents=True, exist_ok=True)
        (copied / name).write_text(text, encoding="utf-8")
    assert tool.stale(copied) == []
    (copied / tool.PAGE).write_text("// by hand\n", encoding="utf-8")
    (copied / tool.PC).unlink()
    assert tool.stale(copied) == [tool.PC, tool.PAGE]
    declare(copied, SAMPLE)
    assert tool.stale(copied) == list(tool.OUTPUTS)


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"about": ""}, "about"),
        ({"control": {}}, "unknown member"),
        ({"definitions": {}}, "no definition"),
        ({"gateway_features": ["pose_set"]}, "declared twice"),
        ({"sections": {"pose_set": {}}}, "declared twice"),
        ({"sections": {"flags": {"names": ["lanes"]}}}, "starts with"),
        ({"actions": {"wave_back": {"media": "sound", "group": "extension"}}}, "media"),
        ({"controls": {"wave_flag": {}}}, "no target"),
    ],
)
def test_a_declaration_that_cannot_be_right_is_refused(copied: Path, change, says) -> None:
    declare(copied, SAMPLE | change)
    with pytest.raises(tool.SourceError, match=says):
        tool.load(copied / tool.SOURCE)


def test_every_declared_control_and_extended_action_has_its_handler() -> None:
    """The handler is code and stays in ``phone_control.registry``; a declaration without one fails here."""

    assert set(registry.CONTROLS) == set(pc.CONTROL_PARAMS)
    assert pc.EXTENSION_ACTIONS | pc.STORYBOARD_ACTIONS <= set(registry.ACTIONS) <= pc.ACTIONS


def test_the_control_descriptions_keep_to_the_declared_shape() -> None:
    definitions = committed_schema()["$defs"]
    entry = definitions["setting_descriptor"]["properties"]
    # The schema leaves the kinds open on purpose: the phone ignores one it does not know.
    assert all(re.fullmatch(entry["kind"]["pattern"], kind) for kind in descriptors.KINDS)
    assert descriptors.MAX_CHOICES == entry["choices"]["maxItems"]
    assert (
        descriptors.MAX_SETTINGS == definitions["setting_set"]["properties"]["settings"]["maxItems"]
    )
    assert (
        descriptors.MAX_SETS
        == definitions["section_body_settings"]["properties"]["sets"]["maxItems"]
    )
    every = dict.fromkeys(("help", "group", "unit"), "text")
    built = descriptors.entry(
        "k",
        "K",
        "number",
        minimum=0,
        maximum=1,
        step=1,
        choices=[],
        default=0,
        max_length=1,
        **every,
    )
    assert set(built) <= set(entry)


def test_the_page_offers_only_declared_actions() -> None:
    script = (tool.ROOT / tool.PAGE).with_name("catalog.js").read_text(encoding="utf-8")
    lists = re.findall(r"export const (?:CLIP_)?ACTIONS = \[(.*?)\n\];", script, re.DOTALL)
    named = {name for found in lists for name in re.findall(r'\[\s*"([a-z_]+)"', found)}
    assert len(lists) == 2 and named and named <= gateway.PHONE_ACTIONS


def test_the_pc_flag_names_are_the_gateway_flags() -> None:
    named = {name: value for name, value in vars(pc_flags).items() if name.isupper()}
    assert named.pop("ALL_FLAGS") == frozenset(gateway.FEATURES)
    assert named == {flag.upper(): flag for flag in gateway.FEATURES}


#: ``*FEATURE`` values that are not gateway flags (``openpose_capability``).
NOT_GATEWAY_FLAGS = {"controlnet_openpose"}


#: PC files the gateway keeps a copy of (it never imports ``src``, so they write the flag out; a parity test holds the copies).
GATEWAY_COPIES = ("src/video/movement_setup.py",)


def literal_flags(code: str) -> list[int]:
    """The lines of ``code`` that write a gateway flag out instead of using its generated name."""

    found: list[ast.expr] = []
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Compare):
            # ``"x" in client.features``, ``{"x", "y"} <= features``
            if any(ast.unparse(one).endswith("features") for one in node.comparators):
                found += node.left.elts if isinstance(node.left, ast.Set) else [node.left]
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [one.id for one in targets if isinstance(one, ast.Name)]
            if node.value and any(re.search(r"(^|_)FEATURE$", name) for name in names):
                found.append(node.value)
        elif isinstance(node, ast.Call) and ast.unparse(node.func).endswith("SectionSource"):
            found += [one.value for one in node.keywords if one.arg in ("feature", "without")]
    return [
        one.lineno
        for one in found
        if isinstance(one, ast.Constant)
        and isinstance(one.value, str)
        and one.value not in NOT_GATEWAY_FLAGS
    ]


@pytest.mark.parametrize(
    "code",
    [
        'ok = "rating_thums" in client.features',
        'ok = "item_batch" not in self._gateway_features',
        'ok = {"item_source", "item_input"} <= features',
        'NEW_FEATURE: Final = "item_batch"',
        'SectionSource(build, without="phone_batch")',
    ],
)
def test_a_flag_written_out_is_found(code: str) -> None:
    assert literal_flags(code)


def test_the_pc_writes_no_flag_out() -> None:
    found = [
        f"{path.relative_to(tool.ROOT).as_posix()}:{line}"
        for path in sorted((tool.ROOT / "src").rglob("*.py"))
        if path.relative_to(tool.ROOT).as_posix() not in GATEWAY_COPIES
        for line in literal_flags(path.read_text(encoding="utf-8"))
    ]
    assert found == [], "use the names in src/utils/review_gateway_flags.py"


def test_a_file_the_gateway_copies_still_names_a_real_flag() -> None:
    for name in GATEWAY_COPIES:
        tree = ast.parse((tool.ROOT / name).read_text(encoding="utf-8"))
        values = [
            node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(one, ast.Name) and one.id == "FEATURE" for one in node.targets)
            and isinstance(node.value, ast.Constant)
        ]
        assert values and set(values) <= pc_flags.ALL_FLAGS, name
