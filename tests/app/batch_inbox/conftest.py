"""Shared builders for the batch-inbox tests: a root with real source files, and a valid batch to bend."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest


class Inbox:
    """One allowed source root, one file outside it, and valid batches that refer to the real files."""

    def __init__(self, base: Path) -> None:
        self.root = base / "subjects"
        self.root.mkdir()
        self.source = self.root / "a.png"
        self.source.write_bytes(b"png")
        self.suite = self.root / "suite.json"
        self.suite.write_text("{}", encoding="utf-8")
        self.outside = base / "elsewhere" / "secret.png"
        self.outside.parent.mkdir()
        self.outside.write_bytes(b"secret")

    def video(self, **changes: Any) -> dict[str, Any]:
        return {
            "kind": "video_workflow",
            "workflow": "wan22_animate_v1",
            "version": "1.3.0",
            "fields": {"frames": 121},
            "sources": [str(self.source)],
            **changes,
        }

    def eval_suite(self, **changes: Any) -> dict[str, Any]:
        return {
            "kind": "eval_suite_run",
            "suite": str(self.suite),
            "suite_digest": "sha256:" + "a" * 64,
            **changes,
        }

    def recipe(self, **changes: Any) -> dict[str, Any]:
        return {
            "kind": "image_recipe",
            "recipe": "Portrait",
            "revision": 2,
            "prompt": "a lighthouse",
            **changes,
        }

    def batch(self, **changes: Any) -> dict[str, Any]:
        """The design's section 7 example, with a real digest and source path."""

        return {
            "schema": "stablenew.batch-inbox.v1",
            "batch_id": "lim-video-2026-12-08",
            "label": "LIM-VIDEO re-run",
            "reason": "limit test, Animate 1.3.0 at 121 frames",
            "created_by": "tools.acceptance.lim_video_acceptance",
            "authorization": {"kind": "standing_idle_gpu", "reference": "owner rule 2026-12-07"},
            "plan_digest": "sha256:" + "0" * 64,
            "accepted_warnings": ["experimental_workflow"],
            "review": {"kind": "rating", "sitting": "pairs"},
            "supports": "",
            "capability": None,
            "intents": [self.video()],
            **changes,
        }

    @staticmethod
    def encode(batch: Any) -> bytes:
        return json.dumps(batch).encode("utf-8")


@pytest.fixture
def inbox(tmp_path: Path) -> Inbox:
    return Inbox(tmp_path)
