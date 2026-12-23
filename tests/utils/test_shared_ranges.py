"""LIMITS-ONE-TABLE: the phone forms, the PC cards and the batch inbox read one set of ranges."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from src.app.batch_inbox import schema as inbox
from src.app.phone_control.sections_engines import MAX_BATCH_ITEMS
from src.app.review_gateway_protocol import MAX_LANE_ITEMS
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.contract import validate_settings as validate_recipe
from src.image_backends import comfy_sdxl_profile
from src.image_backends.forge_flux1_profile import FLUX1_SCHNELL_PROFILE_V2
from src.image_backends.model_policy import ControlMode, policy_for_profile
from src.pipeline import executor
from src.pipeline.site_create_settings import validate_settings
from src.utils import shared_ranges as ranges
from src.video.video_workflow_batch import MAX_BATCH_SOURCES

ROOT = Path(__file__).resolve().parents[2]

#: Each file that reads the module, with the numbers that may not be typed there again. The lists are per file
#: because small numbers (1, 30, 64) mean other things elsewhere.
READERS: dict[str, set[float]] = {
    "src/app/batch_inbox/schema.py": {4000, 2000, 2048, 2**31 - 1, 2**32 - 1, 256},
    "src/app/phone_control/item_settings.py": {4000, 150},
    "src/app/phone_control/prompt_edit.py": {4000, 2000, 150},
    "src/app/phone_control/replay_job.py": {150},
    "src/app/phone_control/sections_engines.py": {50, 1000},
    "src/app/site_phone_followup.py": {150, 200},
    "src/conditioning/openpose.py": {2.0},
    "src/controller/masked_edit_service.py": {64, 256},
    "src/controller/outpaint_edit_service.py": {64},
    "src/gui/base_generation_panel_v2.py": {150, 200, 30, 2048, 2049, 2**32 - 1},
    "src/gui/mask_editor_dialog.py": {0.01, 64, 256},
    "src/gui/outpaint_dialog.py": {0.01, 64, 2048},
    "src/gui/stage_cards_v2/advanced_img2img_stage_card_v2.py": {30, 2048, 2049},
    "src/gui/stage_cards_v2/advanced_txt2img_stage_card_v2.py": {150, 30, 2**32 - 1},
    "src/gui/stage_cards_v2/components.py": {2**32 - 1},
    "src/gui/view_contracts/storyboard_tree_contract.py": {2**31 - 1},
    "src/gui/view_contracts/video_batch_contract.py": {1000},
    "src/image_backends/comfy_sdxl_profile.py": {150},
    "src/pipeline/executor.py": {150},
    "src/pipeline/history_variation_compiler.py": {150, 200, 30, 2**32 - 1},
    "src/pipeline/site_create_settings.py": {150, 200, 30, 2048, 2**32 - 1},
    "src/video/sequence_plan.py": {2**31 - 1, 2**32 - 1},
    "src/video/video_adapter_contract.py": {2**31 - 1},
    "src/video/video_workflow_batch.py": {1000},
    "src/video/video_workflow_intent.py": {2**31 - 1},
}


def _numbers(tree: ast.AST) -> set[float]:
    """Every number written in a module, ``2**32 - 1`` counted as the number it is."""

    found: set[float] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            found.add(node.value)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow | ast.Sub):
            try:
                expression = compile(ast.Expression(node), "<range>", "eval")
                found.add(eval(expression, {"__builtins__": {}}))  # noqa: S307 - arithmetic only
            except (NameError, TypeError):
                pass
    return found


@pytest.mark.parametrize("path", sorted(READERS))
def test_a_shared_number_is_not_written_again(path: str) -> None:
    source = (ROOT / path).read_text(encoding="utf-8-sig")
    assert "shared_ranges" in source
    assert not _numbers(ast.parse(source)) & READERS[path]


def test_the_batch_inbox_json_schema_matches() -> None:
    """The JSON file cannot import the module, so its numbers are compared."""

    defs = json.loads(inbox.JSON_SCHEMA_PATH.read_text(encoding="utf-8"))["$defs"]
    assert defs["prompt"]["maxLength"] == ranges.MAX_PROMPT
    assert defs["negative_prompt"]["maxLength"] == ranges.MAX_NEGATIVE_PROMPT
    assert defs["outpaint_side"]["maximum"] == ranges.MAX_OUTPAINT_SIDE


def test_both_clip_batch_bounds_have_their_one_definition() -> None:
    assert MAX_BATCH_SOURCES == ranges.MAX_CLIP_BATCH
    assert MAX_BATCH_ITEMS == MAX_LANE_ITEMS == ranges.MAX_PHONE_ACTION_ITEMS


def test_the_wider_ranges_are_accepted() -> None:
    asked = {"steps": ranges.MAX_STEPS, "cfg_scale": ranges.MIN_CFG}
    assert validate_settings(asked, {}) == asked
    assert inbox.MAX_OUTPAINT == 2048
    assert inbox.MIN_CONTROLNET_WEIGHT == 0.0


def test_the_run_side_takes_exactly_the_steps_the_forms_offer() -> None:
    assert executor._MAX_STAGE_STEPS == comfy_sdxl_profile.MAX_STEPS == ranges.MAX_STEPS
    with pytest.raises(ValueError):
        validate_settings({"steps": ranges.MAX_STEPS + 1}, {})


def test_a_saved_recipe_above_the_run_maximum_still_loads() -> None:
    """Earlier forms saved up to 200. Such a value loads unchanged; the run still refuses it."""

    assert validate_recipe({"steps": ranges.MAX_STORED_STEPS}) == {"steps": 200}
    with pytest.raises(ProfileError):
        validate_recipe({"steps": ranges.MAX_STORED_STEPS + 1})


def test_a_few_step_models_own_range_still_wins() -> None:
    profile = FLUX1_SCHNELL_PROFILE_V2
    assert ranges.MIN_STEPS <= 100 <= ranges.MAX_STEPS
    assert profile.steps_allowed(4)
    assert not profile.steps_allowed(100)
    steps = policy_for_profile(profile).controls["steps"]
    assert (steps.mode, steps.value) == (ControlMode.FIXED, 4)
