"""Recording a finished test in the private catalogue, and its way into the export. Every model and figure is invented."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.analytics import model_catalogue as mc
from tests.analytics.catalogue_fixture import GAPS_MD, ours, theirs
from tools.model_catalogue import record as rec
from tools.model_catalogue.merge import merge_all
from tools.model_catalogue.names import host_class


def result() -> dict[str, Any]:
    return {
        "source": "reports/made-up/report.md",
        "times": [
            {
                "domain": "image",
                "model": "flux-klein4b",
                "workflow": "1024x1024, 4 steps",
                "role": "warm",
                "host_class": "64 GB",
                "dates": ["2027-01-02"],
                "n": 4,
                "median_s": 7.5,
                "min_s": 7.0,
                "max_s": 8.0,
                "settings": "made-up sampler",
            }
        ],
        "ratings": [
            {
                "domain": "video",
                "model": "wan22_i2v_a14b_4step_full_picture_v1",
                "measure": "Same person",
                "result": "Yes in 3 of 4",
                "n": 4,
                "dates": ["2027-01-02"],
            }
        ],
        "features": [
            {
                "domain": "image",
                "model": "flux-klein4b",
                "feature": "hires",
                "verdict": "refused",
                "evidence": "the made-up engine says no",
                "dates": ["2027-01-02"],
            }
        ],
    }


@pytest.fixture
def source(tmp_path: Path) -> Path:
    (tmp_path / "cat" / "data").mkdir(parents=True)
    (tmp_path / "cat" / "data" / "qual_facts.json").write_text(
        json.dumps({"note": "kept", "facts": [], "not_used": [1]}), encoding="utf-8"
    )
    return tmp_path / "cat"


def _run(source: Path, doc: dict[str, Any], *more: str) -> int:
    file = source.parent / "result.json"
    file.write_text(json.dumps(doc), encoding="utf-8")
    return rec.main(["--source", str(source), "--file", str(file), *more])


def _store(source: Path) -> str:
    return (source / "data" / "qual_facts.json").read_text(encoding="utf-8")


def test_a_second_run_changes_nothing_and_only_counts_are_printed(
    source: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(source, result()) == 0
    first = _store(source)
    printed = capsys.readouterr().out
    assert "7.5" not in printed and "klein" not in printed
    store = json.loads(first)
    assert [len(store[k]) for k in ("facts", "ratings", "features")] == [1, 1, 1]
    assert store["note"] == "kept" and store["not_used"] == [1]
    assert _run(source, result()) == 0
    assert _store(source) == first


def test_other_figures_for_the_same_test_need_replace(source: Path) -> None:
    _run(source, result())
    before = _store(source)
    changed = result()
    changed["times"][0]["median_s"] = 7.7
    assert _run(source, changed) != 0
    assert _store(source) == before
    assert _run(source, changed, "--replace") == 0
    assert [r["median_s"] for r in json.loads(_store(source))["facts"]] == [7.7]


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        ("times", "median_s", 99.0),  # outside its own lowest and highest
        ("times", "n", 0),
        ("times", "role", "lukewarm"),
        ("times", "host_class", ""),
        ("times", "dates", ["2 January"]),
        ("ratings", "result", ""),
        ("features", "verdict", "maybe"),
        ("features", "made_up_field", "x"),
    ],
)
def test_a_wrong_row_writes_nothing(source: Path, kind: str, field: str, value: Any) -> None:
    before = _store(source)
    doc = result()
    doc[kind][0][field] = value
    assert _run(source, doc) != 0
    assert _store(source) == before


def test_a_mac_is_a_host_of_its_own() -> None:
    assert host_class("Mac (made-up chip, 64-GB)") != host_class("64 GB")
    assert "Mac" in host_class("Mac (made-up chip, 64-GB)")


def _merged(**extra: Any) -> dict[str, Any]:
    doc = merge_all(
        {**ours(), **extra}, theirs(), gaps_markdown=GAPS_MD, generated_at="2027-01-03T10:00:00"
    )
    assert mc.validate_catalogue(doc) == []
    return doc


def test_recorded_results_reach_the_export() -> None:
    res = result()
    rows = {
        kind: [{**row, "source": res["source"]} for row in res[kind]]
        for kind in ("times", "ratings", "features")
    }
    doc = _merged(
        qual_facts=rows["times"],
        recorded_ratings=rows["ratings"],
        recorded_features=rows["features"],
    )
    assert any(t["source"].endswith("made-up/report.md") for t in doc["timings"])
    rating = next(r for r in doc["ratings"] if r["result"] == "Yes in 3 of 4 (4 rated)")
    assert rating["score"] is None and rating["model_id"]
    hires = [
        f for f in doc["features"] if f["feature"] == "hires" and "engine says no" in f["evidence"]
    ]
    assert [f["state"] for f in hires] == ["no"]
    # The model now has a rating, so it is no longer listed as unrated.
    plain = _merged()

    def unrated(d: dict[str, Any]) -> int:
        return sum(1 for g in d["gaps"] if g["kind"] == "no_rating")

    assert unrated(doc) == unrated(plain) - 1


def test_matrix_cells_reach_the_export_without_becoming_unmatched_names() -> None:
    cells = [
        {
            "cell": "sdxl.lora",
            "family": "sdxl",
            "feature": "lora",
            "probe": "refused",
            "reason": "made-up reason",
            "validated": False,
            "check_state": None,
        }
    ]
    doc = _merged(matrix_features={"cells": cells})
    assert [f["state"] for f in doc["features"] if "made-up reason" in f["evidence"]] == ["no"]
    assert len(doc["unmatched"]) == len(_merged()["unmatched"])
