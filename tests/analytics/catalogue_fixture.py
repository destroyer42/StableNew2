"""Invented source records for the Analytics tests: made-up figures, no private data."""

from __future__ import annotations

from typing import Any


def ours() -> dict[str, Any]:
    return {
        "image_models": [
            {
                "id": "flux-klein4b",
                "name": "Klein Four",
                "runtime": "Forge",
                "pros": ["fast"],
                "cons": [],
            }
        ],
        "video_models": [
            {"id": "wan22_i2v_a14b_4step_full_picture_v1", "name": "A14B own", "limits": []}
        ],
        "gateway_models": [{"id": "lfm3:1.7b", "name": "LFM3-1.7B", "source": "pins"}],
        "features": {
            "image": {
                "flux-klein4b": {
                    "hires": {
                        "implemented": "supported",
                        "tested": "3 test file(s)",
                        "validated": "recorded physical run: x",
                    },
                    "adetailer": {
                        "implemented": "unsupported",
                        "tested": "1 test file(s)",
                        "validated": "no recorded physical run",
                    },
                }
            },
            "video": {},
        },
        "timings": [
            {
                "domain": "image",
                "model": "flux-klein4b",
                "measure": "txt2img",
                "role": "warm",
                "median_s": 5.0,
                "min_s": 4.0,
                "max_s": 6.0,
                "host_class": "64 GB (after upgrade)",
                "dates": ["2026-12-20"],
                "n": 3,
                "source": "own-run-1",
                "peak_vram_mib_median": 9000.0,
            },
            {
                "domain": "image",
                "model": "flux-klein4b",
                "measure": "txt2img cold",
                "role": "cold",
                "median_s": 20.0,
                "host_class": "64 GB",
                "dates": [],
                "source": "own-run-2",
            },
            {
                "domain": "image",
                "model": "mystery-arm",
                "measure": "x",
                "role": "warm",
                "median_s": 1.0,
                "host_class": "64 GB",
                "dates": [],
                "source": "own-run-3",
            },
            {
                "domain": "gateway",
                "model": "lfm3:1.7b",
                "measure": "n/a",
                "role": "warm",
                "median_s": None,
                "host_class": "see source",
                "dates": [],
                "source": "own-run-4",
            },
        ],
        "qual_facts": [],
        "ratings": {
            "image_bakeoff": [
                {
                    "model": "flux-klein4b",
                    "board": "quality",
                    "content": "SFW",
                    "strength": 0.5,
                    "place": 2,
                    "source": "own-sitting",
                }
            ]
        },
    }


def theirs() -> dict[str, Any]:
    return {
        "image_models": [
            {
                "id": "klein4b",
                "model": "FLUX.2 Klein 4B FP8",
                "status": "daily",
                "timing": "6 s",
                "rating": "ok",
            }
        ],
        "video_models": [
            {
                "id": "a14b",
                "model": "Wan2.2 I2V-A14B 4-step, full picture, CK attention",
                "status": "default",
            }
        ],
        "gateway_models": [{"id": "gemma", "model": "Gemma 4 12B QAT Q4_0", "status": "tested"}],
        "timings": [
            {
                "key": "t1",
                "area": "image",
                "model": "Klein 4B",
                "stage": "txt2img, warm (bake-off)",
                "seconds": 6.3,
                "low": None,
                "high": None,
                "detail": "35 steps",
                "date": "2026-12-06",
                "host": "48 GB",
                "source": "page-a",
            },
            {
                "key": "t2",
                "area": "image",
                "model": "Klein 4B",
                "stage": "txt2img, warm",
                "seconds": 5.9,
                "low": None,
                "high": None,
                "detail": "",
                "date": "2026-12-07",
                "host": "64 GB",
                "source": "page-b",
            },
            {
                "key": "t3",
                "area": "video",
                "model": "A14B default (CK attention)",
                "stage": "clip, warm",
                "seconds": 150,
                "low": 140,
                "high": 160,
                "detail": "81 frames",
                "date": "2026-12-08",
                "host": "64 GB",
                "source": "page-c",
            },
        ],
        "ratings": [
            {
                "key": "r1",
                "area": "gateway",
                "model": "Gemma 4 12B",
                "measure": "Any",
                "result": "Not rated",
                "score": None,
                "date": "",
                "source": "",
            }
        ],
        "features": [
            {
                "key": "f1",
                "area": "image",
                "model": "Klein 4B",
                "feature": "hires",
                "state": "tested",
                "evidence": "page",
            },
            {
                "key": "f2",
                "area": "image",
                "model": "Klein 4B",
                "feature": "txt2img",
                "state": "validated",
                "evidence": "page",
            },
        ],
        "outside": [
            {
                "key": "o1",
                "area": "image",
                "model": "Klein 4B",
                "feature": "inpaint",
                "in_matrix": True,
                "repo_state": "tested",
                "outside": "possible",
                "evidence": "docs",
                "how": "needs a mask file",
                "test_cost": "needs code",
                "cost_rank": 1,
                "experiment": "run once",
            },
            {
                "key": "o2",
                "area": "image",
                "model": "Klein 4B",
                "feature": "controlnet",
                "outside": "unsupported",
                "test_cost": "n/a",
                "cost_rank": 9,
            },
            {
                "key": "o3",
                "area": "image",
                "model": "Klein 4B",
                "feature": "lora",
                "outside": "likely",
                "test_cost": "settings only",
                "cost_rank": 0,
            },
        ],
    }


GAPS_MD = "# Notes\n\n## Gaps and out-of-date documents\n\n### Not measured\n- Nothing on 64 GB.\n### Repo documents that disagree\n- STATUS says X.\n\n## Other\n- not a gap\n"


def merged() -> dict[str, Any]:
    from tools.model_catalogue.merge import merge_all

    return merge_all(ours(), theirs(), gaps_markdown=GAPS_MD, generated_at="2026-12-21T10:00:00")
