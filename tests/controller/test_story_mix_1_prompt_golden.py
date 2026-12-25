"""STORY-MIX-1: a prompt-only take, a prompt-only chain and their Storyboard file are what they were before takes had kinds.

``tests/golden/story_mix_1_prompt_takes.json`` was written by this file's ``snapshot`` on c03dfa3a, before any take kind
existed. Every NJR is compared whole (stage config and frozen plan included), with folders, generated ids, times and
the digests of the pictures this test draws replaced by stable names (a PNG's bytes depend on the image library).
Regenerate only for a deliberate change: run this module as a script, with ``STABLENEW_SETTINGS_DIR`` set to an empty
folder under the temporary folder.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.controller.storyboard_submission_service import (
    ContinueRequest,
    ContinueRow,
    StoryboardSubmissionService,
)
from src.pipeline.njr_core_v26 import thaw_json
from src.queue.job_model import JobStatus
from src.video.sequence_ledger import sha256_of
from src.video.sequence_plan import ROOT_PARENT
from src.video.storyboard_tree_store import StoryboardTreeStore
from tests.helpers.own_settings import require_own_settings
from tests.helpers.storyboard_380 import REG, builder, frames_out_job, png

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "story_mix_1_prompt_takes.json"
HELPERS = ({"helper": "dr34ml4y-i2v-v2", "high": 0.6, "low": 0.4},)
_TIME = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(\.\d+)?(\+00:00|Z)?")
_ID = re.compile(
    r"(?<![0-9a-f])(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?![0-9a-f])"
)
#: A run folder is named after a digest of its output root.
_RUN = re.compile(r"(_video_)[0-9a-f]{12}")
#: A clock value or a digest over the folder names: the content they cover is compared instead.
_VARIES = {
    "created_ts",
    "created_at",
    "updated_at",
    "plan_digest",
    "plan_sha256",
    "manifest_sha256",
}


def _name_pictures(found: Any, root: str) -> Any:
    """``found`` with each drawn picture's SHA-256, and the 20 digits a prepared picture is named after, by file name."""

    text = json.dumps(found)
    for picture in sorted(
        Path(root).rglob("*.png"), reverse=True
    ):  # a source before its prepared copy
        digest = sha256_of(picture)
        if digest in text:
            text = text.replace(digest, f"<{picture.stem}>").replace(
                digest[:20], f"<{picture.stem}>"
            )
    return json.loads(text)


def _clean(value: Any, root: str, ids: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {
            str(key): "<varies>" if key in _VARIES else _clean(value[key], root, ids)
            for key in sorted(value, key=str)
        }
    if isinstance(value, (list, tuple)):
        return [_clean(item, root, ids) for item in value]
    if isinstance(value, str):
        text = value.replace(root, "<tmp>").replace(Path(root).as_posix(), "<tmp>")
        if "<tmp>" in text:
            text = _RUN.sub(r"\g<1><run>", text.replace("\\", "/"))
        return _ID.sub(
            lambda found: ids.setdefault(found.group(0), f"<id{len(ids)}>"),
            _TIME.sub("<time>", text),
        )
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return f"<{type(value).__name__}>"


def _njr(record: Any, root: str) -> Any:
    return _clean(
        {
            "stages": [
                {"type": stage.stage_type, "extra": thaw_json(stage.extra)}
                for stage in record.stage_chain
            ],
            "config": thaw_json(record.config),
            "extra_metadata": thaw_json(record.extra_metadata),
            "inputs": list(record.input_image_paths),
            "prompt": record.positive_prompt,
            "negative": record.negative_prompt,
            "seed": record.seed,
        },
        root,
        {},
    )


def snapshot(tmp_path: Path) -> dict[str, Any]:
    """The NJRs and tree files of three prompt-only Continues, from real admission."""

    root = str(tmp_path)
    repository, job_id, _frames = frames_out_job(tmp_path, count=81)
    queued: list[Any] = []

    def submit_njrs(njrs: list[Any], _policy: Any) -> list[str]:
        queued.extend(njrs)
        return [repository.add(njr, status=JobStatus.QUEUED) for njr in njrs]

    ids, seeds = count(1), count(500)
    service = StoryboardSubmissionService(
        njr_builder=builder(tmp_path),
        workflow_registry=REG,
        job_service=lambda: SimpleNamespace(submit_njrs=submit_njrs),
        repository=lambda: repository,
        store=StoryboardTreeStore(tmp_path / "trees"),
        output_root=lambda: root,
        new_id=lambda: f"{next(ids):032x}",
        draw_seed=lambda: next(seeds),
    )
    cases: dict[str, Any] = {}

    def run(name: str, tree: Any, handoff: int | None, mode: str, rows: Any, **kw: Any) -> None:
        queued.clear()
        result = service.submit(
            ContinueRequest(
                storyboard_id=tree.storyboard_id,
                expected_revision=tree.revision,
                parent_id=ROOT_PARENT,
                handoff_index=handoff,
                mode=mode,  # type: ignore[arg-type]
                rows=tuple(ContinueRow(*row) for row in rows),
                smooth=False,
                **kw,
            )
        )
        cases[name] = {
            "njrs": [_njr(record, root) for record in queued],
            "tree": _clean(result.tree.to_dict(), root, {}),
        }

    clip = service.create_from_clip(job_id, "Scene")
    run("take", clip, 77, "parallel", [("the person turns", "", "")])
    clip = service.store.load(clip.storyboard_id)
    run(
        "chain",
        clip,
        80,
        "sequential",
        [("the person turns", "grain", "11"), ("the person sits", "", "")],
        helper_loras=HELPERS,
        experimental_opt_in=True,
        frame_count=49,
    )
    still = service.create_from_image(
        str(png(tmp_path / "sources" / "still.png")), clip.root.to_dict()["settings"], "Still"
    )
    run("still_chain", still, None, "sequential", [("waves", "", ""), ("sits", "", "7")])
    return _name_pictures(cases, root)


def test_prompt_only_takes_and_chains_are_unchanged(tmp_path: Path) -> None:
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    actual = json.loads(json.dumps(snapshot(tmp_path)))
    assert sorted(actual) == sorted(expected)
    for name in expected:
        assert actual[name] == expected[name], name


if __name__ == "__main__":
    require_own_settings()
    with tempfile.TemporaryDirectory() as folder:
        found = snapshot(Path(folder).resolve())
    GOLDEN.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    sys.stdout.write(f"{GOLDEN}\n")
