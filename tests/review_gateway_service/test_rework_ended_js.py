"""REWORK-FAILED-STUCK: the phone's words for a rework that ended without a result. Skipped without Node."""

from __future__ import annotations

import json
import shutil

import pytest

from .test_gallery_view_js import STATIC, run

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")


def ended_text(item: dict) -> str:
    model = json.dumps((STATIC / "features" / "lanes" / "model.js").as_uri())
    return run(f"return (await import({model})).endedText({json.dumps(item)});")


def test_each_end_has_its_own_words_and_the_reason_is_said() -> None:
    failed = ended_text({"rework_ended": {"outcome": "failed", "reason": "Out of memory"}})
    bare = ended_text({"rework_ended": {"outcome": "failed"}})
    cancelled = ended_text({"rework_ended": {"outcome": "cancelled"}})
    assert "Out of memory" in failed and "{" not in failed
    assert len({failed, bare, cancelled}) == 3 and all((failed, bare, cancelled))


def test_an_item_without_an_end_says_nothing() -> None:
    assert ended_text({}) == "" and ended_text({"rework_ended": None}) == ""
