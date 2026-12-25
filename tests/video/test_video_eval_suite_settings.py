"""EVAL-SUITE-UNKNOWN-KEYS: a suite setting the build would ignore refuses the suite and is named."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.video import video_eval_suite as suite_module
from src.video.clip_finishing import normalize_finishing
from src.video.setting_block import SettingBlock
from src.video.svd_config import SVDConfig
from src.video.video_eval_suite import WORKFLOW_FORM_KEYS, EvalSuiteError
from src.video.video_interpolation import normalize_interpolation_request
from src.video.video_workflow_njr_builder import (
    _normalize_camera_intent,
    _normalize_controlnet,
    _normalize_depth_input,
)

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = sorted((ROOT / "docs/runbooks/examples").glob("*.suite.json"))


def _workflow_arm(**form):
    return {
        "arm_id": "a",
        "backend": "video_workflow",
        "form": {"workflow_id": "wan22_ti2v_5b_i2v_v1", **form},
    }


def test_an_unknown_form_setting_is_named_with_the_name_the_form_reads() -> None:
    with pytest.raises(
        EvalSuiteError, match=r"arm a: unknown setting form\.smooth .*interpolation"
    ):
        suite_module._load_arm(_workflow_arm(smooth=True))


@pytest.mark.parametrize(
    ("svd", "named"),
    [
        ({"smooth": True}, "svd.smooth"),
        ({"inference": {"step": 20}}, "svd.inference.step"),
    ],
)
def test_an_unknown_svd_setting_is_named(svd, named) -> None:
    with pytest.raises(EvalSuiteError, match=re.escape(named)):
        suite_module._load_arm({"arm_id": "a", "backend": "svd_native", "svd": svd})


def test_every_svd_setting_the_config_has_is_known() -> None:
    config = SVDConfig().to_dict()
    config["inference"].pop("seed", None)  # the suite's seed owns it
    arm = suite_module._load_arm({"arm_id": "a", "backend": "svd_native", "svd": config})

    assert arm.overrides == json.loads(json.dumps(config))


def test_every_setting_the_builder_reads_is_known() -> None:
    source = (ROOT / "src/video/video_workflow_njr_builder.py").read_text(encoding="utf-8")
    read = set(re.findall(r'form_data(?:\.get\(|\[)"([a-z_0-9]+)"', source))

    assert read and read <= WORKFLOW_FORM_KEYS


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.name)
def test_the_arms_of_every_suite_in_the_repository_load(path) -> None:
    written = json.loads(path.read_text(encoding="utf-8"))["arms"]

    loaded = [suite_module._load_arm(arm) for arm in written]

    assert loaded
    for raw, arm in zip(written, loaded, strict=True):
        assert arm.arm_id == raw["arm_id"]
        assert arm.overrides == (raw.get("svd" if arm.backend == "svd_native" else "form") or {})


@pytest.mark.parametrize(
    ("form", "named"),
    [
        ({"interpolation": {"enabled": True, "factor": 2}}, "form.interpolation.factor"),
        ({"cut_interpolation": {"enabeld": True}}, "form.cut_interpolation.enabeld"),
        ({"controlnet": {"strength": 0.5}}, "form.controlnet.strength"),
        ({"camera_intent": {"preset": "dolly_in", "speed": 1}}, "form.camera_intent.speed"),
        ({"depth_input": {"file": "d.png"}}, "form.depth_input.file"),
        ({"finishing": {"loop": "ping_pong"}}, "form.finishing.loop"),
    ],
)
def test_an_unknown_name_inside_a_nested_block_is_named_with_its_arm(form, named) -> None:
    with pytest.raises(EvalSuiteError, match="arm a: unknown setting .*" + re.escape(named)):
        suite_module._load_arm(_workflow_arm(**form))


def test_the_name_a_person_wrote_is_answered_with_the_one_that_is_read() -> None:
    with pytest.raises(EvalSuiteError, match="'multiplier'"):
        suite_module._load_arm(_workflow_arm(interpolation={"factor": 2}))


def test_every_declared_name_of_a_nested_block_is_accepted() -> None:
    assert suite_module._FORM_BLOCK_SETTINGS
    for block, names in suite_module._FORM_BLOCK_SETTINGS.items():
        arm = suite_module._load_arm(_workflow_arm(**{block: dict.fromkeys(names, "")}))
        assert names and set(arm.overrides[block]) == set(names)


def test_a_reader_cannot_read_a_name_it_did_not_declare() -> None:
    with pytest.raises(LookupError, match="surprise"):
        SettingBlock({}, ("known",)).get("surprise")


def test_the_readers_run_through_every_name_they_read() -> None:
    assert normalize_interpolation_request(
        {
            "enabled": True,
            "multiplier": 2,
            "method": "rife",
            "executable_path": "x",
            "model_dir": "y",
        }
    )
    assert normalize_finishing(
        {"loop_mode": "crossfade", "upscale": True, "deflicker": True, "trim_end_seconds": 2}
    )
    for read in (_normalize_camera_intent, _normalize_controlnet, _normalize_depth_input):
        read({})
