"""CONT-3-HARNESS: eval suite v3 lets a case or a sequence segment set its own seed and a segment its own anchor image.

The fields exist so a screen whose arms must start a later segment from a chosen frame is a suite on the headless runner and
not a second runner. An older schema refuses the fields instead of ignoring them. Hermetic: nothing is compiled or run.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.video.video_eval_authoring import EvalSuiteDraft, EvalWorkflowCatalog, validate_draft
from src.video.video_eval_run import build_run_manifest
from src.video.video_eval_suite import (
    SUITE_SCHEMA,
    SUITE_SCHEMA_V2,
    SUITE_SCHEMA_V3,
    EvalSuiteError,
    file_sha256,
    load_eval_suite,
)

TI2V_ID = "wan22_ti2v_5b_i2v_v1"


def _suite(tmp_path: Path, *, schema: str = SUITE_SCHEMA_V3, **edits: Any) -> Path:
    folder = tmp_path / "suite"
    folder.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 96), (10, 20, 30)).save(folder / "start.png")
    Image.new("RGB", (64, 96), (90, 20, 30)).save(folder / "anchor.png")
    case: dict[str, Any] = {
        "case_id": "seq",
        "image": "start.png",
        "seed": 3300,
        "segments": [
            {"prompt": "one", "frame_count": 17, "seed": 3001},
            {
                "prompt": "two",
                "frame_count": 17,
                "seed": 3201,
                "anchor_image": "anchor.png",
                "anchor_sha256": file_sha256(folder / "anchor.png"),
            },
            {"prompt": "three", "frame_count": 17},
        ],
    }
    case.update(edits)
    path = folder / "v3.suite.json"
    path.write_text(
        json.dumps(
            {
                "schema": schema,
                "suite_id": "v3",
                "seed": 7,
                "cases": [case],
                "arms": [
                    {
                        "arm_id": "ti2v",
                        "backend": "video_workflow",
                        "form": {
                            "workflow_id": TI2V_ID,
                            "workflow_version": "1.1.0",
                            "experimental_opt_in": True,
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_a_v3_case_and_segments_carry_their_own_seeds_and_anchor(tmp_path: Path) -> None:
    suite = load_eval_suite(_suite(tmp_path))
    case = suite.cases[0]

    assert suite.schema == SUITE_SCHEMA_V3 and case.seed == 3300
    assert case.effective_seed(suite.seed) == 3300
    assert case.segment_seeds(suite.seed) == (3001, 3201, 3302)  # own seed, own seed, case seed + 2
    anchor = case.segments[1]
    assert anchor.anchor_image == (tmp_path / "suite" / "anchor.png").resolve()
    assert anchor.anchor_sha256 == file_sha256(anchor.anchor_image)
    assert case.segments[0].anchor_image is None


def test_a_case_without_the_fields_keeps_the_suite_seed_plus_the_index(tmp_path: Path) -> None:
    path = _suite(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["cases"][0].pop("seed")
    for segment in data["cases"][0]["segments"]:
        for key in ("seed", "anchor_image", "anchor_sha256"):
            segment.pop(key, None)
    path.write_text(json.dumps(data), encoding="utf-8")

    case = load_eval_suite(path).cases[0]

    assert case.seed is None and case.segment_seeds(7) == (7, 8, 9)


@pytest.mark.parametrize("schema", [SUITE_SCHEMA, SUITE_SCHEMA_V2])
def test_an_older_schema_refuses_the_v3_fields_instead_of_ignoring_them(
    tmp_path: Path, schema: str
) -> None:
    with pytest.raises(EvalSuiteError, match="seed|unknown field"):
        load_eval_suite(_suite(tmp_path, schema=schema))


def test_a_changed_or_misplaced_anchor_is_refused(tmp_path: Path) -> None:
    path = _suite(tmp_path)
    Image.new("RGB", (64, 96), (1, 2, 3)).save(tmp_path / "suite" / "anchor.png")
    with pytest.raises(EvalSuiteError, match="anchor.png changed since the suite pinned it"):
        load_eval_suite(path)

    first = _suite(tmp_path / "other")
    data = json.loads(first.read_text(encoding="utf-8"))
    data["cases"][0]["segments"][0].update(data["cases"][0]["segments"][1])
    first.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(EvalSuiteError, match="segment 1 starts from the case image"):
        load_eval_suite(first)


def test_a_seed_must_be_a_whole_number_in_range(tmp_path: Path) -> None:
    with pytest.raises(EvalSuiteError, match="seed must be a whole number"):
        load_eval_suite(_suite(tmp_path, seed=True))


def test_the_editors_validation_accepts_a_v3_suite_and_the_run_manifest_records_the_fields(
    tmp_path: Path,
) -> None:
    path = _suite(tmp_path)

    result = validate_draft(EvalSuiteDraft.open(path), EvalWorkflowCatalog())
    assert not result.errors, result.errors
    assert result.record["schema"] == SUITE_SCHEMA_V3

    suite = load_eval_suite(path)
    manifest = build_run_manifest(type("Plan", (), {"suite": suite, "run_id": "r", "jobs": ()})())
    case = manifest["cases"][0]
    assert case["seed"] == 3300
    assert [s.get("seed") for s in case["segments"]] == [3001, 3201, None]
    assert case["segments"][1]["anchor_sha256"] == suite.cases[0].segments[1].anchor_sha256
