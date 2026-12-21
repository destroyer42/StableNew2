"""PMF-3-PACK-SCHEMA-TEST: every pack file validates against docs/schemas/stablenew.promptpack.v1.json."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from src.promptpacks.storage import save_prompt_pack_document

REPO = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((REPO / "docs/schemas/stablenew.promptpack.v1.json").read_text("utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)
FIXTURES = sorted((REPO / "tests/fixtures/packs").glob("*.json"))


def _errors(document: dict[str, Any]) -> list[str]:
    return [e.message for e in VALIDATOR.iter_errors(document)]


def _sectioned() -> dict[str, Any]:
    return {
        "pack_data": {
            "name": "sections",
            "written_for": "sdxl",
            "slots": [
                {
                    "index": 0,
                    "text": "a knight",
                    "negative": "blurry",
                    "loras": [["detail", 0.6]],
                    "positive_embeddings": [
                        "good",
                        ["better", 0.8],
                        {"name": "best", "weight": 1.1},
                    ],
                    "model_sections": {
                        "z_image": {"text": "A calm knight.", "loras": [], "negative": "x, y"},
                        "flux1": {"positive_embeddings": [], "negative_embeddings": ["bad"]},
                        "future_model": {"anything": [1, 2]},
                    },
                }
            ],
            "matrix": {"enabled": False, "slots": []},
        },
        "preset_data": {"steps": 20},
        "model_settings": {"z_image": {"txt2img": {"steps": 9, "width": 1024}}},
    }


def test_schema_is_a_valid_schema() -> None:
    Draft202012Validator.check_schema(SCHEMA)


def test_pack_fixtures_exist() -> None:
    assert FIXTURES


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_pack_fixture_validates(path: Path) -> None:
    assert _errors(json.loads(path.read_text("utf-8"))) == []


def test_pack_saved_by_the_pc_validates(tmp_path: Path) -> None:
    for document in (_sectioned(), json.loads(FIXTURES[0].read_text("utf-8"))):
        saved = save_prompt_pack_document(tmp_path / "p.json", document)
        on_disk = json.loads(saved.read_text("utf-8"))
        assert on_disk["schema_version"] == 1
        assert _errors(on_disk) == []


def _mutations() -> list[tuple[str, Any]]:
    def set_(path: list[Any], value: Any):
        def apply(doc: dict[str, Any]) -> None:
            node: Any = doc
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value

        return apply

    row = ["pack_data", "slots", 0]
    sec = [*row, "model_sections"]
    return [
        ("section-not-object", set_([*sec, "z_image"], "text")),
        ("sections-not-object", set_(sec, [])),
        ("section-text-number", set_([*sec, "z_image", "text"], 5)),
        ("section-negative-list", set_([*sec, "flux1", "negative"], ["a"])),
        ("section-lora-bad-pair", set_([*sec, "z_image", "loras"], [["a"]])),
        ("section-lora-weight-text", set_([*sec, "z_image", "loras"], [["a", "x"]])),
        ("section-embeddings-not-list", set_([*sec, "flux1", "negative_embeddings"], "bad")),
        ("row-loras-not-list", set_([*row, "loras"], "detail")),
        ("slots-not-list", set_(["pack_data", "slots"], {})),
        ("written-for-number", set_(["pack_data", "written_for"], 3)),
        ("settings-family-not-object", set_(["model_settings", "z_image"], 1)),
        ("settings-checkpoint", set_(["model_settings", "z_image", "model"], "x.safetensors")),
        (
            "settings-nested-checkpoint",
            set_(["model_settings", "z_image", "txt2img", "sd_model_checkpoint"], "x"),
        ),
        ("pack-data-missing", lambda d: d.pop("pack_data")),
        ("version-2", set_(["schema_version"], 2)),
    ]


@pytest.mark.parametrize(
    ("name", "mutate"), _mutations(), ids=lambda v: v if isinstance(v, str) else ""
)
def test_broken_pack_or_section_fails(name: str, mutate: Any) -> None:
    document = copy.deepcopy(_sectioned())
    assert _errors(document) == []
    mutate(document)
    assert _errors(document), name
