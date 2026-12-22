"""EVAL-SUITE-UNKNOWN-KEYS: a suite setting the build would ignore refuses the suite and is named."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.video import video_eval_suite as suite_module
from src.video.svd_config import SVDConfig
from src.video.video_eval_suite import WORKFLOW_FORM_KEYS, EvalSuiteError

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
    suite_module._load_arm({"arm_id": "a", "backend": "svd_native", "svd": config})


def test_every_setting_the_builder_reads_is_known() -> None:
    source = (ROOT / "src/video/video_workflow_njr_builder.py").read_text(encoding="utf-8")
    read = set(re.findall(r'form_data(?:\.get\(|\[)"([a-z_0-9]+)"', source))

    assert read and read <= WORKFLOW_FORM_KEYS


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.name)
def test_the_arms_of_every_suite_in_the_repository_load(path) -> None:
    for arm in json.loads(path.read_text(encoding="utf-8"))["arms"]:
        suite_module._load_arm(arm)
