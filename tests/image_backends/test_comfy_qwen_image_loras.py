"""IMG-LORA-FAMILIES 2: which LoRAs the Qwen-Image models take, the header check and the three LoRA graphs."""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace

import pytest

from src.assets.compatibility import CompatibilityStatus
from src.gui_v2.lora_browser import menu_loras
from src.image_backends.comfy_image_graphs import ComfyImageGraphError, graph_for_profile
from src.image_backends.comfy_qwen_image_lora import (
    QWEN_IMAGE_20B_RULE,
    QWEN_IMAGE_21_RULE,
    lora_shape_problem,
    qwen_lora_selection,
    strip_lora_tags,
)
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V4,
    QWEN_IMAGE_20B_FP8_PROFILE_V5,
    QWEN_IMAGE_21_PROFILE_V2,
    QWEN_IMAGE_21_PROFILE_V3,
    QWEN_IMAGE_21_TURBO_PROFILE_V2,
    QWEN_IMAGE_21_TURBO_PROFILE_V3,
)
from src.image_backends.forge_klein_lora import classify_lora_fit
from src.image_backends.model_policy import policy_for_profile
from tests.gui_v2.test_lora_browser_240 import resource

PAIRS = [
    (
        QWEN_IMAGE_21_PROFILE_V2,
        QWEN_IMAGE_21_PROFILE_V3,
        "1.2.0",
        "b9532b522530354f4f83a4d2debf13438e6bcd37b2ef7de67c239f78d77bc357",
    ),
    (
        QWEN_IMAGE_21_TURBO_PROFILE_V2,
        QWEN_IMAGE_21_TURBO_PROFILE_V3,
        "1.2.0",
        "a4b19e78f33cd9d5859dae67fe4e7d2b506d87c739771ea227e500a148f45de8",
    ),
    (
        QWEN_IMAGE_20B_FP8_PROFILE_V4,
        QWEN_IMAGE_20B_FP8_PROFILE_V5,
        "1.4.0",
        "9be40e348e6d0ddd1979c805a44ccb529f87129114f70389d7d9cf4ee51889e9",
    ),
]


def write_lora(path, width, key="transformer_blocks.0.attn.to_q.lora_A.weight"):
    header = json.dumps(
        {key: {"dtype": "F16", "shape": [4, width], "data_offsets": [0, 0]}}
    ).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header)
    return path


def _record(base_model, path=None):
    location = SimpleNamespace(
        sidecar_metadata={"baseModel": base_model} if base_model else {}, path=path
    )
    return SimpleNamespace(
        sha256="a" * 64,
        embedded_metadata={},
        locations=(location,),
        compatibility=SimpleNamespace(status=CompatibilityStatus.UNKNOWN, family=None, evidence=()),
    )


def _build(profile, loras=()):
    side = 1328 if profile.structural_transformer else 1024
    return graph_for_profile(profile).build(
        prompt="a teapot",
        seed=7,
        width=side,
        height=side,
        filename_prefix="p",
        **({"loras": loras} if loras else {}),
    )


@pytest.mark.parametrize(
    ("base_model", "on_20b", "on_21"),
    [
        ("Qwen/Qwen-Image", "compatible", "incompatible"),
        ("Qwen-Image", "compatible", "incompatible"),
        ("Qwen-Image-2.1", "incompatible", "compatible"),
        ("Qwen/Qwen-Image-2.1-Turbo", "incompatible", "compatible"),
        ("Qwen-Image-Edit", "unverified", "incompatible"),
        ("Qwen", "unverified", "unverified"),
        ("qwen_image_2", "incompatible", "unverified"),
        ("Qwen 2.1", "incompatible", "compatible"),
        ("qwen_image_layered", "unverified", "incompatible"),
        ("", "unverified", "unverified"),
        ("Flux.1 D", "incompatible", "incompatible"),
    ],
)
def test_each_model_takes_only_its_own_loras(base_model, on_20b, on_21):
    got = [
        classify_lora_fit(rule, "x", _record(base_model)).status.value
        for rule in (QWEN_IMAGE_20B_RULE, QWEN_IMAGE_21_RULE)
    ]
    assert got == [on_20b, on_21]


def test_a_file_that_only_says_qwen_is_settled_by_its_header_for_21_alone(tmp_path):
    wide, narrow = write_lora(tmp_path / "w", 4096), write_lora(tmp_path / "n", 3072)
    proven = classify_lora_fit(QWEN_IMAGE_21_RULE, "x", _record("Qwen", wide))
    assert proven.status.value == "compatible" and "4096 wide" in str(proven.as_dict())
    # 3072 is also the Edit and Layered models' width, so it proves nothing: the file needs a label.
    for rule in (QWEN_IMAGE_21_RULE, QWEN_IMAGE_20B_RULE):
        decision = classify_lora_fit(rule, "x", _record("Qwen", narrow))
        assert decision.status.value == "unverified" and ".civitai.info" in decision.reason
    # A header without the Qwen label proves nothing either; nor does one that cannot be read.
    for record in (_record("", wide), _record("Qwen", tmp_path / "gone")):
        assert classify_lora_fit(QWEN_IMAGE_21_RULE, "x", record).status.value == "unverified"


def test_the_trainer_label_qwen_image_2_is_settled_by_the_header(tmp_path):
    wide, narrow = write_lora(tmp_path / "w", 4096), write_lora(tmp_path / "n", 3072)

    def fit(rule, side, path):
        record = _record(side, path)
        record.embedded_metadata = {"ss_base_model_version": "qwen_image_2"}
        return classify_lora_fit(rule, "x", record).status.value

    assert fit(QWEN_IMAGE_21_RULE, "", wide) == "compatible"
    for path in (narrow, tmp_path / "gone"):
        assert fit(QWEN_IMAGE_21_RULE, "", path) == "unverified"
    for side in ("Qwen-Image-2.1", "Qwen 2.1"):
        assert fit(QWEN_IMAGE_21_RULE, side, wide) == "compatible"
    # 20B never takes it, not even beside a side file that names 20B.
    for side in ("", "Qwen 2.1", "Qwen-Image"):
        assert fit(QWEN_IMAGE_20B_RULE, side, wide) != "compatible"


def test_the_header_check_refuses_a_lora_comfyui_would_silently_skip(tmp_path):
    wide, narrow = write_lora(tmp_path / "w", 4096), write_lora(tmp_path / "n", 3072)
    assert lora_shape_problem(QWEN_IMAGE_21_PROFILE_V3, wide) == ""
    assert lora_shape_problem(QWEN_IMAGE_20B_FP8_PROFILE_V5, narrow) == ""
    assert "3072 wide" in lora_shape_problem(QWEN_IMAGE_21_TURBO_PROFILE_V3, narrow)
    assert "4096 wide" in lora_shape_problem(QWEN_IMAGE_20B_FP8_PROFILE_V5, wide)
    foreign = write_lora(tmp_path / "f", 4096, "lora_unet_input_blocks_1.lora_down.weight")
    assert "no layers" in lora_shape_problem(QWEN_IMAGE_21_PROFILE_V3, foreign)
    (tmp_path / "bad").write_bytes(b"not a model")
    for name in ("bad", "gone"):
        assert "cannot be read" in lora_shape_problem(QWEN_IMAGE_21_PROFILE_V3, tmp_path / name)


def test_tags_never_reach_the_text_encoder_and_other_prompts_keep_every_byte():
    assert "lora" not in strip_lora_tags("a fox, <lora:one:0.8> in snow <lora:two:1>")
    assert strip_lora_tags("a fox in snow <lora:two:1>") == "a fox in snow"
    for text in ("  a  fox ,\n (red:1.2) ", "a < b > c", ""):
        assert strip_lora_tags(text) == text


@pytest.mark.parametrize(("old", "new", "version", "digest"), PAIRS)
def test_new_graphs_are_pinned_and_without_a_lora_equal_the_old_ones(old, new, version, digest):
    graph = graph_for_profile(new)
    # Pinned: any change to a frozen graph must become a new version.
    assert (graph.reference()["version"], graph.template_sha256) == (version, digest)
    assert _build(new) == _build(old)
    with pytest.raises(ComfyImageGraphError):
        _build(old, (("a.safetensors", 1.0),))


@pytest.mark.parametrize("profile", [pair[1] for pair in PAIRS])
def test_loras_are_chained_between_the_model_loader_and_the_next_node(profile):
    plain = _build(profile)
    graph = _build(profile, (("a.safetensors", 0.8), ("b.safetensors", 1.2)))
    assert graph["20"] == {
        "class_type": "LoraLoaderModelOnly",
        "inputs": {
            "model": plain["2"]["inputs"]["model"],
            "lora_name": "a.safetensors",
            "strength_model": 0.8,
        },
    }
    assert graph["21"]["inputs"] == {
        "model": ["20", 0],
        "lora_name": "b.safetensors",
        "strength_model": 1.2,
    }
    assert graph["2"]["inputs"]["model"] == ["21", 0]
    graph["2"]["inputs"]["model"] = plain["2"]["inputs"]["model"]
    assert {key: node for key, node in graph.items() if key not in ("20", "21")} == plain
    with pytest.raises(ComfyImageGraphError):
        _build(profile, (("a.safetensors", 1.0),) * 4)


def test_old_versions_judge_nothing_and_a_repeated_or_fourth_lora_is_refused():
    class Fits:
        def for_rule(self, rule):
            return lambda name: classify_lora_fit(rule, name, _record("Qwen-Image-2.1"))

    def select(profile, prompt):
        return qwen_lora_selection(profile, prompt, Fits())

    assert select(QWEN_IMAGE_21_PROFILE_V2, "x <lora:a:1>") == ([], (), ())
    problems, _, tags = select(QWEN_IMAGE_21_PROFILE_V3, "x <lora:a:0.8>")
    assert problems == [] and [(tag.name, tag.weight) for tag in tags] == [("a", 0.8)]
    twice = select(QWEN_IMAGE_21_PROFILE_V3, "x <lora:a:1> <lora:a:0.5>")[0]
    assert any("more than once" in problem for problem in twice)
    many = " ".join(f"<lora:l{i}:1>" for i in range(4))
    assert select(QWEN_IMAGE_21_PROFILE_V3, f"x {many}")[0]


@pytest.mark.parametrize(
    ("profile", "listed"),
    [
        (QWEN_IMAGE_20B_FP8_PROFILE_V5, ["twenty"]),
        (QWEN_IMAGE_21_PROFILE_V3, ["two-one", "qwen-wide", "trainer-wide"]),
        (QWEN_IMAGE_21_TURBO_PROFILE_V3, ["two-one", "qwen-wide", "trainer-wide"]),
    ],
)
def test_the_menu_lists_only_files_that_fit(tmp_path, profile, listed):
    records = {
        "twenty": _record("Qwen-Image"),
        "two-one": _record("Qwen-Image-2.1"),
        "qwen-wide": _record("Qwen", write_lora(tmp_path / "w", 4096)),
        "flux": _record("Flux.1 D"),
        "silent": _record(""),
        "trainer-wide": _record("qwen_image_2", write_lora(tmp_path / "t", 4096)),
    }
    files = [resource(name, record=record) for name, record in records.items()]
    names, note = menu_loras(files, policy_for_profile(profile))
    assert names == listed
    assert f"{len(files) - len(listed)} hidden" in note
