"""The ADetailer companion hands a locked shift to each masked inpaint (the pinned extension does not).

The companion module imports Forge's ``modules`` package, so a stand-in is installed for the import; nothing here
contacts Forge.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

SOURCE = (
    Path(__file__).resolve().parents[2]
    / "tools/forge_extensions/stablenew-adetailer-local/scripts/stablenew_adetailer_local.py"
)


@pytest.fixture
def companion(monkeypatch):
    fake = ModuleType("modules")
    fake.script_callbacks = SimpleNamespace(on_app_started=lambda *_a, **_k: None)
    monkeypatch.setitem(sys.modules, "modules", fake)
    spec = importlib.util.spec_from_file_location("stablenew_adetailer_local_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Script:
    def fix_p2(self, *_args):
        pass

    def get_override_settings(self, _args):
        return {}


def _inpaint(companion, **kwargs):
    p2 = SimpleNamespace(distilled_cfg_scale=3.5)
    capture = companion._Capture(_Script(), {}, **kwargs)
    capture.fix_p2(SimpleNamespace(), p2, None, None, None, 0)
    return p2, capture


def test_each_masked_inpaint_runs_at_the_requested_shift(companion):
    p2, capture = _inpaint(companion, distilled_cfg_scale=9.0)

    assert p2.distilled_cfg_scale == 9.0
    assert capture.sampled_masks == 1


def test_without_a_shift_the_inpaint_keeps_forges_default(companion):
    p2, _ = _inpaint(companion)

    assert p2.distilled_cfg_scale == 3.5
