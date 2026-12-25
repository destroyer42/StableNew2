"""LORA-LABEL-IN-APP: the label in a LoRA's info file, and what the LoRA's own header points to. Made-up files only."""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace

import pytest

from src.image_backends import lora_labels
from src.image_backends.comfy_ideogram46_lora import IDEOGRAM46_RULE
from src.image_backends.comfy_qwen_image_lora import QWEN_IMAGE_20B_RULE, QWEN_IMAGE_21_RULE
from src.image_backends.forge_klein_lora import FLUX1_RULE, KLEIN_4B_RULE, ZIMAGE_TURBO_RULE
from src.image_backends.ideogram4_lora import IDEOGRAM4_RULE
from src.image_backends.lora_labels import (
    BY_HAND,
    FAMILIES,
    FROM_FILE,
    LOOKED_UP,
    LabelError,
    LabelKept,
    family_by_id,
    family_of,
    label_of,
    suggest_family,
    suggest_from_header,
    write_label,
)
from src.image_backends.sdxl_lora_fit import SDXL_RULE

RULES = {
    "sdxl": SDXL_RULE,
    "pony": SDXL_RULE,
    "illustrious": SDXL_RULE,
    "flux1": FLUX1_RULE,
    "klein_4b": KLEIN_4B_RULE,
    "zimage_turbo": ZIMAGE_TURBO_RULE,
    "qwen_image": QWEN_IMAGE_20B_RULE,
    "qwen_image_21": QWEN_IMAGE_21_RULE,
    "ideogram_4": IDEOGRAM4_RULE,
    "ideogram_46": IDEOGRAM46_RULE,
}


def record(side=None, embedded=None):
    return SimpleNamespace(
        sha256="a" * 64,
        embedded_metadata=embedded or {},
        locations=(SimpleNamespace(sidecar_metadata=side or {}),),
        compatibility=None,
    )


@pytest.fixture
def lora(tmp_path):
    path = tmp_path / "made-up style.safetensors"
    path.write_bytes(b"weights")
    return path


def info(lora):
    return lora.with_name("made-up style.civitai.info")


def test_every_family_in_the_list_is_read_back_as_itself():
    assert [family_of(family.base_model) for family in FAMILIES] == list(FAMILIES)


@pytest.mark.parametrize("family_id", sorted(RULES))
def test_the_label_a_family_writes_is_the_one_its_model_takes(family_id):
    text = family_by_id(family_id).base_model
    assert RULES[family_id].establishes(text) and not RULES[family_id].names_other(text)


def test_a_first_label_makes_the_side_file_and_leaves_the_lora_alone(lora):
    write_label(lora, "Pony", LOOKED_UP, trigger_words=["misty", "", "glow"])

    data = json.loads(info(lora).read_text(encoding="utf-8"))
    assert data["baseModel"] == "Pony" and data["trainedWords"] == ["misty", "glow"]
    assert lora.read_bytes() == b"weights"
    label = label_of(record(data))
    assert label.family.id == "pony" and label.words == "Pony (SDXL) (looked up online)"


def test_a_label_is_merged_and_every_other_key_stays(lora):
    kept = {"id": 7, "trainedWords": ["old"], "model": {"name": "Made up"}, "base_model": "?"}
    info(lora).write_text(json.dumps(kept), encoding="utf-8")

    write_label(lora, "SDXL 1.0", BY_HAND, trigger_words=["new"])

    data = json.loads(info(lora).read_text(encoding="utf-8"))
    assert data["baseModel"] == data["base_model"] == "SDXL 1.0"
    assert {key: data[key] for key in ("id", "trainedWords", "model")} == {
        key: kept[key] for key in ("id", "trainedWords", "model")
    }


def test_a_lookup_never_replaces_a_label_and_the_owner_may(lora):
    write_label(lora, "Pony", BY_HAND)
    before = info(lora).read_bytes()
    with pytest.raises(LabelKept):
        write_label(lora, "SDXL 1.0", LOOKED_UP)
    assert info(lora).read_bytes() == before

    write_label(lora, "Flux.1 D", BY_HAND)
    assert json.loads(info(lora).read_text(encoding="utf-8"))["baseModel"] == "Flux.1 D"


def test_a_failed_write_and_a_damaged_file_leave_the_old_file(lora, monkeypatch):
    info(lora).write_text("{not json", encoding="utf-8")
    with pytest.raises(LabelError, match="damaged"):
        write_label(lora, "Pony", BY_HAND)
    assert info(lora).read_text(encoding="utf-8") == "{not json"

    info(lora).write_text('{"id": 1}', encoding="utf-8")

    def full(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(lora_labels, "atomic_write_text", full)
    with pytest.raises(LabelError, match="could not be saved"):
        write_label(lora, "Pony", BY_HAND)
    assert info(lora).read_text(encoding="utf-8") == '{"id": 1}'


def test_where_a_label_came_from():
    assert label_of(record()).words == "No label yet"
    assert label_of(record({"baseModel": "Pony"})).words.endswith("(from the info file next to it)")
    own = label_of(record(embedded={"ss_base_model_version": "sdxl_base_v1-0"}))
    assert own.source == FROM_FILE and own.family.id == "sdxl"


def flux_shapes(double, single, width):
    names = [f"double_blocks.{n}.img_attn.qkv.lora_down.weight" for n in range(double)]
    names += [f"single_blocks.{n}.linear1.lora_down.weight" for n in range(single)]
    return dict.fromkeys(names, (16, width))


@pytest.mark.parametrize(
    ("shapes", "family"),
    [
        (flux_shapes(19, 38, 3072), "flux1"),
        (flux_shapes(5, 20, 3072), "klein_4b"),
        (flux_shapes(8, 24, 4096), "klein_9b"),
        ({"diffusion_model.layers.3.attention.to_q.lora_A.weight": (16, 3840)}, "zimage_turbo"),
        ({"diffusion_model.blocks.4.cross_attn.k.lora_down.weight": (16, 5120)}, "wan"),
        ({"unknown.weight": (4, 4)}, None),
    ],
)
def test_the_header_points_to_a_family_or_to_nothing(shapes, family):
    found = suggest_from_header(shapes, {})
    assert (found.family.id if found else None) == family


def test_a_suggestion_reads_only_the_header_and_writes_nothing(tmp_path):
    path = tmp_path / "made-up.safetensors"
    header = {
        name: {"dtype": "F16", "shape": list(shape), "data_offsets": [0, 0]}
        for name, shape in flux_shapes(19, 38, 3072).items()
    }
    raw = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw)
    found = suggest_family(path, record())
    assert found is not None and found.family.id == "flux1" and found.why
    assert list(tmp_path.iterdir()) == [path]
    broken = tmp_path / "broken.safetensors"
    broken.write_bytes(b"no")
    assert suggest_family(broken, record()) is None
