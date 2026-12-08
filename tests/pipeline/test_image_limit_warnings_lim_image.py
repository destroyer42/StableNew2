"""LIMITS-IMAGE (owner decision 4, 2026-12-07): an untested size or FLUX.1 dev setting warns and never blocks.

Through the canonical job builder, offline: the frozen record carries a pending ``PolicyWarning`` (the channel every
Queue surface shows), and the desktop Preview line includes it. Checked values carry none.
"""

from __future__ import annotations

from typing import Any

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.gui_v2.adaptation_notice import preview_warning_notice
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_PROFILES
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_V1
from src.image_backends.forge_flux1_profile import install_variant_lookup
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V7
from src.image_backends.model_policy import registry_variant_lookup
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.policy_warnings import CODE_IMAGE_SETTING_UNTESTED, pending_warnings

FLUX_DEV = "flux1-dev-Q4_K_S.gguf"
QWEN = QWEN_IMAGE_PROFILES[0]


@pytest.fixture
def flux_dev():
    compat = CompatibilityProfile(
        CompatibilityStatus.RESOLVED, ModelFamily.FLUX, (), checkpoint_architecture="flux1_dev"
    )
    previous = install_variant_lookup(
        registry_variant_lookup(lambda name: compat if name == FLUX_DEV else None)
    )
    try:
        yield FLUX_DEV
    finally:
        install_variant_lookup(previous)


def _record(model: str, **changes: Any):
    config = {
        "model": model,
        "prompt": "A ceramic teapot on a wooden table.",
        "negative_prompt": "",
        "seed": 5,
        "width": 1024,
        "height": 1024,
        "prompt_optimizer": {"enabled": False},
        **changes,
    }
    return JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "limit-warn").build_jobs(
        base_config=config
    )[0]


def _untested(record) -> list[str]:
    return [w.text() for w in pending_warnings(record) if w.code == CODE_IMAGE_SETTING_UNTESTED]


@pytest.mark.parametrize(
    "model", [IDEOGRAM4_PROFILE_V1.model_name, QWEN.model_name], ids=["ideogram4", "qwen_image_21"]
)
def test_a_size_above_the_listed_ones_runs_with_a_warning(model: str) -> None:
    record = _record(model, width=1536, height=1536)
    assert (record.width, record.height) == (1536, 1536)
    (text,) = _untested(record)
    assert "Size 1536x1536 is larger than the tested sizes of" in text
    assert "No run at this size has been checked" in text
    assert "Warning: Size 1536x1536" in preview_warning_notice(pending_warnings(record))


@pytest.mark.parametrize(("width", "height"), [(1024, 1024), (768, 768)])
def test_a_listed_or_smaller_size_does_not_warn(width: int, height: int) -> None:
    assert _untested(_record(QWEN.model_name, width=width, height=height)) == []


def test_a_z_image_portrait_size_gets_no_size_warning() -> None:
    record = _record(ZIMAGE_PROFILE_V7.transformer.filename, width=896, height=1152)
    assert (record.width, record.height) == (896, 1152)
    assert _untested(record) == []


def test_flux1_dev_at_its_checked_values_does_not_warn(flux_dev: str) -> None:
    assert _untested(_record(flux_dev, steps=20)) == []


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"steps": 30}, "at 30 steps, guidance 3.5 has not been tested"),
        ({"steps": 20, "distilled_cfg_scale": 5}, "at 20 steps, guidance 5 has not been tested"),
    ],
)
def test_flux1_dev_at_other_steps_or_guidance_warns(
    flux_dev: str, changes: dict[str, Any], expected: str
) -> None:
    (text,) = _untested(_record(flux_dev, **changes))
    assert expected in text and "20 steps with distilled guidance 3.5" in text


def test_flux1_size_and_settings_warnings_are_listed_together(flux_dev: str) -> None:
    record = _record(flux_dev, steps=30, width=1536, height=1536)
    assert len(_untested(record)) == 2
    assert len(preview_warning_notice(pending_warnings(record)).splitlines()) == 2
