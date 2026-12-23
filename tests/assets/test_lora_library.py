"""V64-LORA-LIBRARY: reading, importing, renaming and removing the operator's own Wan2.2 LoRAs. Tiny made-up files."""

from __future__ import annotations

import json
import os

import pytest

from src.assets import lora_library as library
from src.assets.lora_library import LoraLibraryError
from src.assets.wan_helper_lora_pins import WAN_HELPER_LORAS
from tests.helpers.tiny_lora import plain_lora, write_lora


@pytest.fixture
def loras(tmp_path):
    folder = tmp_path / "comfy" / "loras"
    folder.mkdir(parents=True)
    return folder


def _import(path, loras, **changes):
    asked = {"label": "My style", "expert": "high", "folders": [loras], **changes}
    return library.import_lora(path, **asked)


# ------------------------------------------------------------------ the header


@pytest.mark.parametrize(
    "shapes",
    [
        plain_lora(),
        plain_lora(down="lora_down.weight", up="lora_up.weight"),
        plain_lora(down="lora_A.default.weight", up="lora_B.default.weight"),
        plain_lora(prefix="lora_unet_", down="lora_down.weight", up="lora_up.weight"),
        plain_lora(
            {"blocks.0.cross_attn.k": (5120, 5120)},
            prefix="lora_unet__",
            down="lora_down.weight",
            up="lora_up.weight",
        ),
        {**plain_lora(rank=4), "diffusion_model.blocks.0.ffn.0.alpha": []},
        plain_lora({"head.head": (5120, 64), "time_projection.1": (5120, 30720)}),
    ],
)
def test_every_spelling_comfyui_reads_is_taken(tmp_path, shapes) -> None:
    found = library.inspect_lora(
        write_lora(tmp_path / "wan22_style_high_noise.safetensors", shapes)
    )
    assert found.suggested == "high" and found.notes == ()
    assert found.label == "wan22 style high noise"
    assert found.rank == (4 if len(shapes) == 7 else 1)


@pytest.mark.parametrize(
    ("shapes", "reason"),
    [
        ({**plain_lora(), "diffusion_model.blocks.0.ffn.0.dora_scale": [13824, 1]}, "is a DoRA"),
        ({**plain_lora(), "diffusion_model.blocks.0.ffn.0.diff_b": [13824]}, "1 part(s)"),
        (plain_lora({"blocks.40.ffn.0": (5120, 13824)}), "not a Wan LoRA"),
        ({**plain_lora(), "diffusion_model.blocks.1.ffn.0.lokr_w1": [4, 4]}, "1 part(s)"),
        (
            {**plain_lora(), **plain_lora({"blocks.0.cross_attn.k_img": (5120, 5120)})},
            "Wan 2.1 image",
        ),
        (plain_lora({"blocks.0.self_attn.q": (1536, 1536)}), "small Wan 1.3B"),
        (plain_lora({"blocks.0.self_attn.q": (3072, 3072)}), "Wan 2.2 5B"),
        (plain_lora({"blocks.0.ffn.0": (5120, 8960)}), "wrong size"),
        (plain_lora({"double_blocks.0.img_attn.proj": (3072, 3072)}), "FLUX or HunyuanVideo"),
        (plain_lora({"transformer_blocks.0.attn1.to_q": (4096, 4096)}), "LTX or Qwen"),
        ({"lora_te_text_model.lora_down.weight": [1, 768]}, "Stable Diffusion"),
        (plain_lora(prefix="blocks."), "in a way ComfyUI does not read"),
        (
            plain_lora(prefix="lora_unet__", down="lora_down.weight", up="lora_up.weight"),
            "not a Wan",
        ),
        ({"diffusion_model.blocks.0.ffn.0.lora_A.weight": [1, 5120]}, "is incomplete"),
        (
            {
                "diffusion_model.blocks.0.ffn.0.lora_A.weight": [2, 5120],
                "diffusion_model.blocks.0.ffn.0.lora_B.weight": [13824, 1],
            },
            "do not belong together",
        ),
        ({"decoder.weight": [4]}, "not a Wan LoRA"),
    ],
)
def test_what_the_slots_cannot_use_is_refused_in_plain_words(tmp_path, shapes, reason) -> None:
    with pytest.raises(LoraLibraryError) as refused:
        library.inspect_lora(write_lora(tmp_path / "x.safetensors", shapes))
    assert reason in str(refused.value)
    assert str(tmp_path) not in str(refused.value)


def test_other_and_broken_files_are_refused(tmp_path) -> None:
    whole = write_lora(tmp_path / "whole.safetensors").read_bytes()
    for name, body, reason in (
        ("a.ckpt", whole, "Choose a .safetensors"),
        ("cut.safetensors", whole[:-1], "not a complete"),
        ("empty.safetensors", b"", "not a complete"),
        ("missing.safetensors", None, "could not be read"),
    ):
        if body is not None:
            (tmp_path / name).write_bytes(body)
        with pytest.raises(LoraLibraryError, match=reason):
            library.inspect_lora(tmp_path / name)


@pytest.mark.parametrize(
    ("name", "expert"),
    [
        ("STYLE-22-H-e8.safetensors", "high"),
        ("style_wan22_LOW_v2.safetensors", "low"),
        ("style_highnoise.safetensors", "high"),
        ("style_high_low_merged.safetensors", ""),
        ("highlander_glow.safetensors", ""),
    ],
)
def test_the_expert_is_suggested_only_when_the_name_says_one(name, expert) -> None:
    assert library.suggest_expert(name) == expert


def test_what_the_header_cannot_settle_is_said(tmp_path) -> None:
    notes = library.inspect_lora(write_lora(tmp_path / "t2v_style.safetensors")).notes
    assert "Wan 2.1" in notes[0] and "text-to-video" in notes[1]
    said = write_lora(tmp_path / "s.safetensors", metadata={"ss_base_model_version": "wan2.2_i2v"})
    assert library.inspect_lora(said).notes == ()


# ------------------------------------------------------------------ importing


@pytest.mark.parametrize("expert", library.EXPERTS)
def test_an_import_records_the_file_for_the_chosen_expert(tmp_path, loras, expert) -> None:
    source = write_lora(tmp_path / "mine.safetensors")
    item = _import(source, loras, expert=expert, default_strength=0.6)

    assert library.load_library() == (item,)
    (helper,) = library.imported_helpers()
    assert (helper.high is not None, helper.low is not None) == (
        expert != "low",
        expert != "high",
    )
    file = helper.high or helper.low
    assert (file.name, file.size_bytes) == ("mine.safetensors", source.stat().st_size)
    assert file.sha256 == library._sha256(source) and helper.default_strength == 0.6
    assert (loras / "mine.safetensors").read_bytes() == source.read_bytes()
    assert library.file_problem(item.id) == ""
    # What the phone's schema takes for a helper id.
    assert len(item.id) <= 40 and not set(item.id) - set("abcdefghijklmnopqrstuvwxyz0123456789._-")


def test_no_expert_is_ever_guessed(tmp_path, loras) -> None:
    source = write_lora(tmp_path / "style_high.safetensors")
    with pytest.raises(LoraLibraryError, match="Choose the expert"):
        _import(source, loras, expert="")
    assert library.load_library() == () and not list(loras.iterdir())


def test_a_file_already_in_a_comfyui_folder_is_used_where_it_is(tmp_path, loras) -> None:
    other = tmp_path / "other" / "loras"
    source = write_lora(other / "mine.safetensors")
    item = _import(source, loras, folders=[loras, other])
    assert item.path == str(source) and not list(loras.iterdir())


def test_a_drive_without_links_gets_a_checked_copy(tmp_path, loras, monkeypatch) -> None:
    def refuse(*_args):
        raise OSError("not the same device")

    monkeypatch.setattr(library.os, "link", refuse)
    source = write_lora(tmp_path / "mine.safetensors")
    item = _import(source, loras)
    assert [path.name for path in loras.iterdir()] == ["mine.safetensors"]
    assert not os.path.samefile(item.path, source)

    usage = library.shutil.disk_usage(loras)._replace(free=1)
    monkeypatch.setattr(library.shutil, "disk_usage", lambda _path: usage)
    with pytest.raises(LoraLibraryError, match="not enough free space"):
        _import(write_lora(tmp_path / "next.safetensors", fill=1), loras, label="Next")


def test_a_different_file_of_the_same_name_is_never_overwritten(tmp_path, loras) -> None:
    held = write_lora(loras / "mine.safetensors", fill=1)
    before = held.read_bytes()
    with pytest.raises(LoraLibraryError, match="already has a different file"):
        _import(write_lora(tmp_path / "mine.safetensors"), loras)
    assert held.read_bytes() == before and library.load_library() == ()


def test_names_and_files_are_used_once(tmp_path, loras, monkeypatch) -> None:
    source = write_lora(tmp_path / "mine.safetensors")
    for label, reason in (
        ("", "Give the LoRA a name"),
        ("a/b", "slash"),
        ("x" * 61, "at most 60"),
        ("none", "already used"),
        (WAN_HELPER_LORAS[0].label, "already used"),
    ):
        with pytest.raises(LoraLibraryError, match=reason):
            _import(source, loras, label=label)
    with pytest.raises(LoraLibraryError, match="steps of 0.1"):
        _import(source, loras, default_strength=0.85)
    with pytest.raises(LoraLibraryError, match="No ComfyUI"):
        _import(source, loras, folders=[tmp_path / "none"])
    _import(source, loras)
    with pytest.raises(LoraLibraryError, match="already in the library, as My style"):
        _import(source, loras, label="Again", expert="low")
    monkeypatch.setattr(library, "MAX_IMPORTED", 1)
    with pytest.raises(LoraLibraryError, match="library is full"):
        _import(write_lora(tmp_path / "b.safetensors", fill=1), loras, label="B")
    pin = WAN_HELPER_LORAS[0].high
    with pytest.raises(LoraLibraryError, match="already built in"):
        library._checked_digest(pin.sha256, ())


def test_rename_keeps_the_id_and_remove_keeps_the_file(tmp_path, loras) -> None:
    item = _import(write_lora(tmp_path / "mine.safetensors"), loras)
    library.rename_lora(item.id, "  Soft   light ")
    (renamed,) = library.load_library()
    assert (renamed.id, renamed.label) == (item.id, "Soft light")
    library.remove_lora(item.id)
    assert library.load_library() == () and (loras / "mine.safetensors").is_file()
    assert "no longer in the LoRA library" in library.file_problem(item.id)
    for change in (lambda: library.remove_lora(item.id), lambda: library.rename_lora(item.id, "X")):
        with pytest.raises(LoraLibraryError, match="no longer in the library"):
            change()


# ------------------------------------------------------------------ the file check and the library file


def test_a_changed_or_missing_file_is_named_without_its_folder(tmp_path, loras) -> None:
    item = _import(write_lora(loras / "mine.safetensors"), loras)
    path = loras / "mine.safetensors"
    os.utime(path, ns=(1, 1))
    assert library.file_problem(item.id) == ""  # touched, but the same bytes
    write_lora(path, fill=1)
    assert "changed since it was imported" in library.file_problem(item.id)
    path.unlink()
    said = library.file_problem(item.id)
    assert "mine.safetensors is missing" in said and str(tmp_path) not in said


@pytest.mark.parametrize("damage", ["{", '{"schema": "other", "loras": []}', "record"])
def test_a_library_that_cannot_be_read_is_left_alone(tmp_path, loras, damage) -> None:
    _import(write_lora(tmp_path / "mine.safetensors"), loras)
    path = library.library_path()
    if damage == "record":
        body = json.loads(path.read_text(encoding="utf-8"))
        body["loras"][0]["expert"] = "low"  # no longer the expert its id was made for
        damage = json.dumps(body)
    path.write_text(damage, encoding="utf-8")
    assert library.imported_helpers() == ()
    with pytest.raises(LoraLibraryError, match="cannot be read"):
        _import(write_lora(tmp_path / "b.safetensors", fill=1), loras, label="B")
    assert path.read_text(encoding="utf-8") == damage
