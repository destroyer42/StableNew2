"""IDEO-CAPTION: caption mapping 2 (profile v3), unchanged mapping 1 replay, and the plain-text warning.

Offline and CPU only. The golden strings are the published bytes: a difference here means a published mapping was
edited, which needs a new mapping version instead.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.review_gateway_actions import shown_warnings
from src.gui.preview_panel_v2 import PreviewPanelV2
from src.image_backends.diffusers_ideogram4_profile import (
    IDEOGRAM4_PROFILE_LATEST,
    IDEOGRAM4_PROFILE_V1,
    IDEOGRAM4_PROFILE_V2,
    IDEOGRAM4_PROFILE_V3,
)
from src.image_backends.ideogram4_caption import (
    MODE_AUTHORED,
    MODE_AUTOMATIC,
    CaptionError,
    resolve_caption,
    serialize_caption,
    verify_caption_text,
)
from src.image_backends.model_policy import resolve_model_policy
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.policy_warnings import CODE_IMAGE_AUTOMATIC_CAPTION, pending_warnings
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.prompting.prompt_adaptation import PromptAdaptationInput, adapt_prompt_for_target
from tests.image_backends import test_diffusers_backend_120 as base

V1, V2, V3 = IDEOGRAM4_PROFILE_V1, IDEOGRAM4_PROFILE_V2, IDEOGRAM4_PROFILE_V3
PLAIN = "  A red bicycle leaning on a brick wall  "
V1_GOLDEN = (
    '{"high_level_description":"A red bicycle leaning on a brick wall",'
    '"compositional_deconstruction":{"background":"","elements":[]}}'
)
V1_SHA256 = "2366b5fe2d97b1747291251e31b35b2aab3e4df3c15096dbc8c2f2584de7e17d"
AUTHORED = serialize_caption(
    {
        "high_level_description": "A blue teapot.",
        "compositional_deconstruction": {"background": "A plain wall.", "elements": []},
    }
)


def _photo(text: str, lighting: str, lens: str, background: str, subject: str) -> str:
    return serialize_caption(
        {
            "high_level_description": text,
            "style_description": {
                "aesthetics": "clear, natural, well composed",
                "lighting": lighting,
                "photo": lens,
                "medium": "photograph",
            },
            "compositional_deconstruction": {
                "background": background,
                "elements": [{"type": "obj", "desc": subject}],
            },
        }
    )


PORTRAIT = "A studio portrait of an elderly fisherman, soft window light"
LANDSCAPE = "A wide landscape of a lake and mountains at golden hour"
PRODUCT = "Product shot of a ceramic coffee mug on a white background"
PAINTING = "A misty mountain valley at sunrise\n\noil painting"
GOLDEN = {
    PORTRAIT: _photo(
        PORTRAIT,
        "soft studio lighting",
        "85mm portrait lens, shallow depth of field, eye-level",
        "A seamless plain studio backdrop with a soft gradient and a gentle shadow under the subject.",
        "A studio portrait of an elderly fisherman",
    ),
    LANDSCAPE: _photo(
        LANDSCAPE,
        "warm low sunlight with long soft shadows",
        "wide-angle lens, deep depth of field",
        "A wide natural landscape with sky and distant scenery fading into the haze.",
        LANDSCAPE,
    ),
    PRODUCT: _photo(
        PRODUCT,
        "soft studio lighting",
        "studio product photography, sharp focus, true-to-life detail",
        "A plain, evenly lit white backdrop.",
        PRODUCT,
    ),
    PAINTING: (
        '{"high_level_description":"A misty mountain valley at sunrise\\n\\noil painting",'
        '"style_description":{"aesthetics":"rich, textured, painterly",'
        '"lighting":"warm low sunlight with long soft shadows","medium":"oil painting",'
        '"art_style":"traditional painting with visible brush strokes"},'
        '"compositional_deconstruction":{"background":"A wide natural landscape with sky and distant scenery '
        'fading into the haze.","elements":[{"type":"obj","desc":"A misty mountain valley at sunrise"}]}}'
    ),
}
SHA256 = {
    PORTRAIT: "3a5e405c76ebc9852909fdc95487026b50eed768e230ae59207f191d9ae0c67f",
    LANDSCAPE: "58e30619510d69301be31f1d5b5ced5e0057fd5646e4b4bf2d35e7585173be37",
    PRODUCT: "eb97028199749406cee26d55afd3d0375100dc8ae4766f60ca4ad31f477b024a",
    PAINTING: "a61a8fd10ea6c618493e4fdcbd644832dead8b098a304737dc15212d3db93f83",
}


def test_mapping_one_is_byte_identical_and_stays_the_default() -> None:
    for resolved in (resolve_caption(PLAIN), resolve_caption(PLAIN, mapping_version=1)):
        assert resolved.caption_json == V1_GOLDEN and resolved.sha256 == V1_SHA256
        assert resolved.mapping_version == 1 and resolved.mode == MODE_AUTOMATIC


@pytest.mark.parametrize("prompt", sorted(GOLDEN))
def test_mapping_two_golden_captions(prompt: str) -> None:
    resolved = resolve_caption(prompt, mapping_version=2)
    assert resolved.caption_json == GOLDEN[prompt]
    assert resolved.sha256 == SHA256[prompt]
    assert resolved.sha256 == hashlib.sha256(resolved.caption_json.encode("utf-8")).hexdigest()
    assert resolved == resolve_caption(prompt, mapping_version=2)
    assert resolved.to_manifest()["caption_mapping_version"] == 2


def test_mapping_two_of_a_prompt_the_adapter_flattened() -> None:
    adapted = adapt_prompt_for_target(
        resolve_model_policy(V1.model_name),
        PromptAdaptationInput(
            positive_text="(red lighthouse:1.3), rocky coast BREAK (overcast sky:0.8)"
        ),
    ).positive_text
    assert adapted == "red lighthouse, rocky coast\n\novercast sky"
    assert resolve_caption(adapted, mapping_version=2).caption_json == _photo(
        adapted,
        "soft diffused overcast light",
        "natural lens perspective, sharp focus, true-to-life detail",
        "An open coastal setting with water, sky and a distant horizon.",
        "red lighthouse, rocky coast",
    )


@pytest.mark.parametrize(
    "prompt",
    [
        "teapot",
        ", teapot.",
        "!!!",
        "A photograph of an oil painting in a gallery",
        "anime style fox in a forest at night",
        "a watercolour of a harbour",
        "comic book rocket",
        "pencil sketch of a bridge",
        "pixel art castle",
        "3d render of a chair",
        "flat design logo of a leaf",
        "cartoon cactus",
        "concept art of a space station",
        "Un café à Montréal, façade bleue",
        "a very long " + "stone bridge over the water " * 40,
    ],
)
def test_every_mapping_two_caption_passes_the_verifier(prompt: str) -> None:
    resolved = resolve_caption(prompt, mapping_version=2)
    assert verify_caption_text(resolved.caption_json) == []
    caption = resolved.caption
    assert caption["high_level_description"] == prompt.strip()
    assert caption["compositional_deconstruction"]["background"]
    (element,) = caption["compositional_deconstruction"]["elements"]
    assert element["desc"] and len(element["desc"]) <= 240
    style = caption["style_description"]
    assert ("photo" in style) != ("art_style" in style)


def _parts(prompt: str) -> tuple[dict[str, Any], str, str]:
    caption = resolve_caption(prompt, mapping_version=2).caption
    deconstruction = caption["compositional_deconstruction"]
    return (
        caption["style_description"],
        deconstruction["background"],
        deconstruction["elements"][0]["desc"],
    )


def test_quality_tags_never_become_the_subject_element() -> None:
    _, _, subject = _parts("masterpiece, best quality, ultra detailed, a red fox in the snow")
    assert subject == "a red fox in the snow"
    # A prompt of nothing but tags still gets an element from its own text.
    assert _parts("masterpiece, best quality")[2] == "masterpiece, best quality"


def test_common_photo_phrases_do_not_pick_the_wrong_style_or_setting() -> None:
    style, background, _ = _parts("a red fox, shallow depth of field")
    assert "photo" in style and background.startswith("A softly detailed setting")
    style, background, _ = _parts("a potter at work in a small studio")
    assert style["lighting"] == "soft, even natural light" and "backdrop" not in background
    assert "photo" in _parts("Product shot of a mug with a logo design")[0]
    assert "photo" in _parts("a delivery van with a logo on the door")[0]


def test_authored_captions_are_untouched_and_an_unknown_mapping_is_refused() -> None:
    first = resolve_caption(AUTHORED, mapping_version=1)
    second = resolve_caption(AUTHORED, mapping_version=2)
    assert first.mode == second.mode == MODE_AUTHORED
    assert first.caption_json == second.caption_json == AUTHORED
    assert first.sha256 == second.sha256
    with pytest.raises(CaptionError, match="mapping version"):
        resolve_caption(PLAIN, mapping_version=3)


def test_the_versions_carry_their_mapping() -> None:
    assert [p.caption_mapping_version for p in (V1, V2, V3)] == [1, 1, 2]
    assert (IDEOGRAM4_PROFILE_LATEST.version, IDEOGRAM4_PROFILE_LATEST.caption_mapping_version) == (
        4,
        2,
    )
    for field in ("geometries", "presets", "components", "residency", "revision", "modes"):
        assert getattr(V2, field) == getattr(V3, field)


def _record(prompt: str, profile: Any | None = None, model: str = V1.model_name):
    config: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "seed": 42,
        "steps": 12,
        "width": 512,
        "height": 512,
        "negative_prompt": "",
        "prompt_optimizer": {"enabled": False},
    }
    if profile is not None:
        config["backend_options"] = {
            "image": {"backend_id": "diffusers", "model_profile": profile.reference()}
        }
    return JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "ideo-cap").build_jobs(base_config=config)[
        0
    ]


def _sent_caption(tmp_path: Path, record: Any) -> dict[str, Any]:
    """Run the real parent/child file protocol (fake model) and read the caption the manifest recorded."""

    result = base.backend(tmp_path).execute(
        base.Pipeline(),
        base.request(
            tmp_path,
            prompt=record.positive_prompt,
            backend_options=record.to_dict()["workload"]["config"]["backend_options"],
            image_count=1,
        ),
    )
    (path,) = result.output_paths
    manifest = Path(path).parent / "manifests" / f"{Path(path).stem}.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["ideogram4"]


@pytest.mark.parametrize("profile", [V1, V2])
def test_a_replay_of_stored_work_derives_the_mapping_one_caption(
    tmp_path: Path, profile: Any
) -> None:
    replayed = compile_replay_intent(
        ReplayIntent(record=_record(PLAIN, profile)), id_fn=lambda: "ideo-replay"
    )
    assert replayed.backend_options["image"]["model_profile"] == profile.reference()
    block = _sent_caption(tmp_path, replayed)
    assert block["caption_json"] == V1_GOLDEN and block["caption_sha256"] == V1_SHA256
    assert block["caption_mapping_version"] == 1


def test_fresh_work_sends_the_mapping_two_caption(tmp_path: Path) -> None:
    record = _record(PORTRAIT)
    assert record.backend_options["image"]["model_profile"] == IDEOGRAM4_PROFILE_LATEST.reference()
    block = _sent_caption(tmp_path, record)
    assert block["caption_json"] == GOLDEN[PORTRAIT]
    assert block["caption_sha256"] == SHA256[PORTRAIT]
    assert block["caption_mode"] == "automatic" and block["caption_mapping_version"] == 2


def test_a_plain_prompt_carries_the_warning_to_preview_and_the_phone() -> None:
    record = _record(PLAIN)
    (warning,) = pending_warnings(record)
    assert warning.code == CODE_IMAGE_AUTOMATIC_CAPTION
    assert "JSON caption" in warning.fix and "bicycle" not in warning.text()
    # The desktop Preview line, and the phone summary's merge of the jobs' warnings.
    assert "Ideogram JSON caption" in PreviewPanelV2._adaptation_notice(record)
    assert shown_warnings(SimpleNamespace(warnings=(), records=(record,))) == (warning,)


@pytest.mark.parametrize(
    ("prompt", "model"), [(AUTHORED, V1.model_name), (PLAIN, "sdxl_a.safetensors")]
)
def test_no_warning_for_an_authored_caption_or_another_model(prompt: str, model: str) -> None:
    config_model = _record(prompt, model=model)
    assert not [
        item for item in pending_warnings(config_model) if item.code == CODE_IMAGE_AUTOMATIC_CAPTION
    ]
    assert "automatic caption" not in PreviewPanelV2._adaptation_notice(config_model)


def test_the_model_note_recommends_an_authored_caption() -> None:
    note = resolve_model_policy(V1.model_name).note
    assert "best results paste an Ideogram JSON caption" in note and "not qualified" in note
