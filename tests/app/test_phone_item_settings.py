"""MORE-INFO-2 on the PC: ``item_settings``, More info's full prompt and settings, read from the NJR that made an item.

The reader runs against job snapshots shaped as the app records them (a Video Workflow clip, a storyboard take, a
txt2img→img2img picture) and a repository that only answers ``get_job``; finding the job from the file is the
existing resolvers' work (``clip_job``, embedded metadata), stubbed here. Every answer is checked against the schema.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import item_settings, registry
from src.app.phone_control.item_settings import (
    HANDLER,
    MAX_SHOTS,
    PROMPT_MAX,
    clip_settings,
    image_settings,
)
from src.app.phone_control.plan import ActionRefused
from src.app.review_gateway_lanes import LaneSections, LedgerLaneFacts, lane_section_sources
from src.app.review_gateway_protocol import CONTROL_STEPS, CONTROL_TARGETS
from src.app.review_gateway_store import SyncLedger
from src.review.review_lanes import LaneIndex
from src.review.review_lists import default_lists
from tests.helpers.review_gateway_fakes import validate_def

WORKFLOW = "wan22_i2v_a14b_4step_full_picture_v1"
HELPER = "general-nsfw-v008a"


def _clip_job(**extra: Any) -> dict[str, Any]:
    stage_extra = {
        "workflow_id": WORKFLOW,
        "workflow_version": "1",
        "prompt": "a woman on a beach at dusk, she turns and waves",
        "negative_prompt": "blurry, watermark",
        "seed": 1234,
        "fps": 16,
        "frame_count": 81,
        "helper_loras": [{"helper": HELPER, "high": 0.8, "low": 0.5}],
        "source_preparation": {
            "original_source_path": "D:\\StableNew-Assets\\output\\run\\beach.png"
        },
        "interpolation": {"enabled": True},
        **extra,
    }
    return {
        "job_id": "clip-job",
        "stages": [
            {
                "stage_type": "video_workflow",
                "sampler_name": "workflow",
                "steps": 1,
                "cfg_scale": 1.0,
                "enabled": True,
                "extra": stage_extra,
            }
        ],
        "provenance": {
            "metadata": {
                "video_workflow": {
                    "display_name": "Wan 2.2 A14B",
                    "motion_intent": {
                        "motion_phrase": "she turns and waves",
                        "preset": {"id": "gesture"},
                    },
                }
            }
        },
    }


def _picture_job() -> dict[str, Any]:
    return {
        "job_id": "picture-job",
        "stages": [
            {
                "stage_type": "txt2img",
                "model": "juggernautXL_v9.safetensors",
                "sampler_name": "DPM++ 2M",
                "scheduler": "Karras",
                "steps": 30,
                "cfg_scale": 6.5,
                "enabled": True,
            },
            {"stage_type": "img2img", "denoising_strength": 0.35, "enabled": True},
            {"stage_type": "adetailer", "enabled": False},
        ],
        "workload": {
            "positive_prompt": "portrait of a sailor, golden hour",
            "negative_prompt": "lowres",
            "config": {
                "width": 832,
                "height": 1216,
                "global_positive_prompt": "masterpiece",
                "global_negative_prompt": "bad hands",
                "pipeline": {
                    "apply_global_positive_txt2img": True,
                    "apply_global_negative_txt2img": False,
                },
            },
        },
        "provenance": {"lora_tags": [{"name": "detail_tweaker", "weight": 0.6}]},
    }


class Repository:
    def __init__(self, jobs: dict[str, dict[str, Any]]) -> None:
        self.jobs = jobs

    def get_job(self, job_id: str) -> Any:
        job = self.jobs.get(job_id)
        return SimpleNamespace(snapshot={"normalized_job": job}) if job else None


@pytest.fixture
def resolved(monkeypatch: pytest.MonkeyPatch):
    """Which job each file name was made by, and its seed, as the existing resolvers would answer."""

    made: dict[str, str] = {}
    monkeypatch.setattr(
        item_settings, "find_job", lambda _repo, path, _clip: made.get(path.name, "")
    )
    monkeypatch.setattr(item_settings, "_seed", lambda _repo, _path, _clip: "1234")
    return made


def _ask(repository: Any, path: Path):
    plain = SimpleNamespace(
        settings=(), recipe=None, suggestion="", params={"step": "prepare"}
    )  # a request with nothing but its step
    return HANDLER.compile(
        SimpleNamespace(repository=repository), plain, (path, "d" * 64), lambda: 7
    )


def test_registered_prepare_only_for_an_item() -> None:
    assert registry.CONTROLS["item_settings"] is HANDLER
    assert CONTROL_TARGETS["item_settings"] == frozenset({"item"})
    assert CONTROL_STEPS["item_settings"] == frozenset({"prepare"})


def test_a_clip_answers_its_words_settings_and_a_recipe(resolved: dict[str, str]) -> None:
    resolved["walk.mp4"] = "clip-job"
    compiled = _ask(Repository({"clip-job": _clip_job()}), Path("walk.mp4"))
    found = compiled.result
    validate_def(found, "control_result_item_settings")
    assert compiled.queue_position == "none" and not compiled.records
    assert found["kind"] == "clip"
    assert found["engine"] == "Wan 2.2 A14B" and found["workflow"] == WORKFLOW
    assert found["prompt"] == "a woman on a beach at dusk"
    assert found["motion"] == "she turns and waves"
    assert found["negative"] == "blurry, watermark"
    assert (found["frames"], found["fps"], found["seconds"]) == (81, 16.0, 5.06)
    assert found["helpers"] == [{"name": HELPER, "high": 0.8, "low": 0.5}]
    assert found["source"] == "beach.png"  # never the PC's folders
    assert found["seed"] == "1234"
    assert (
        "steps" not in found and "cfg" not in found
    )  # the workflow stage's placeholders mean nothing
    assert "shots" not in found
    recipe = found["recipe"]
    assert recipe["for"] == "make_video"
    assert recipe["values"] == {
        "workflow_id": WORKFLOW,
        "smooth": True,
        "duration_seconds": 5.1,
        "preset": "gesture",
        "motion": "she turns and waves",
        "prompt": "a woman on a beach at dusk",
        "negative": "blurry, watermark",
        "helper_1": HELPER,
        "helper_1_high": 0.8,
        "helper_1_low": 0.5,
    }


def test_a_take_lists_each_shot_newest_first_and_offers_no_recipe() -> None:
    segments = [{"index": index, "prompt": f"shot {index} words"} for index in range(MAX_SHOTS + 3)]
    found = clip_settings(_clip_job(sequence_metadata={"segments": segments}))
    validate_def(found, "control_result_item_settings")
    assert [shot["index"] for shot in found["shots"]] == list(range(MAX_SHOTS + 2, 2, -1))
    assert found["shots"][0]["prompt"] == f"shot {MAX_SHOTS + 2} words"
    assert "recipe" not in found  # a sequence's shots are not one clip's settings


def test_a_single_segment_clip_is_not_a_take() -> None:
    found = clip_settings(
        _clip_job(sequence_metadata={"segments": [{"index": 0, "prompt": "one"}]})
    )
    assert "shots" not in found


def test_a_clip_on_an_engine_this_pc_lacks_offers_no_recipe() -> None:
    found = clip_settings(_clip_job(workflow_id="retired_engine_v0"))
    assert found["workflow"] == "retired_engine_v0"
    assert "recipe" not in found


def test_a_picture_answers_its_checkpoint_sampler_and_prompts(resolved: dict[str, str]) -> None:
    resolved["sailor.png"] = "picture-job"
    found = _ask(Repository({"picture-job": _picture_job()}), Path("sailor.png")).result
    validate_def(found, "control_result_item_settings")
    assert found["kind"] == "image"
    assert found["model"] == "juggernautXL_v9"
    assert (found["sampler"], found["scheduler"], found["steps"], found["cfg"]) == (
        "DPM++ 2M",
        "Karras",
        30,
        6.5,
    )
    assert (found["width"], found["height"], found["denoise"], found["seed"]) == (
        832,
        1216,
        0.35,
        "1234",
    )
    assert found["loras"] == [{"name": "detail_tweaker", "weight": 0.6}]
    assert found["stages"] == ["txt2img", "img2img"]  # a stage that did not run is not listed
    assert found["prompt"] == "portrait of a sailor, golden hour" and found["negative"] == "lowres"
    assert found["global_prompt"] == "masterpiece"
    assert "global_negative" not in found  # recorded, but not applied
    assert found["recipe"] == {
        "for": "prompt_edit",
        "values": {
            "mode": "regenerate",
            "positive": "portrait of a sailor, golden hour",
            "negative": "lowres",
            "steps": 30,
            "cfg": 6.5,
        },
    }


def test_every_field_is_bounded() -> None:
    job = _picture_job()
    job["workload"]["positive_prompt"] = "x" * (PROMPT_MAX + 500)
    job["provenance"]["lora_tags"] = [
        {"name": f"lora{index}" * 40, "weight": 99} for index in range(20)
    ]
    job["stages"][0]["steps"] = 400  # beyond Edit prompt's own bounds
    found = image_settings(job)
    validate_def(found, "control_result_item_settings")
    assert len(found["prompt"]) == PROMPT_MAX
    assert len(found["loras"]) == 8 and "weight" not in found["loras"][0]
    assert "steps" not in found["recipe"]["values"]


def test_an_item_no_job_made_is_refused_with_its_code(resolved: dict[str, str]) -> None:
    with pytest.raises(ActionRefused) as refused:
        _ask(Repository({}), Path("stray.png"))
    assert refused.value.detail == "choice_unavailable"
    assert refused.value.result == {"code": "no_job"}
    validate_def(refused.value.result, "control_result_item_settings")


def test_a_job_with_no_generating_stage_has_no_settings(resolved: dict[str, str]) -> None:
    resolved["odd.png"] = "odd-job"
    with pytest.raises(ActionRefused) as refused:
        _ask(
            Repository({"odd-job": {"stages": [{"stage_type": "upscale", "enabled": True}]}}),
            Path("odd.png"),
        )
    assert refused.value.result == {"code": "no_settings"}


def test_without_a_repository_or_with_settings_it_is_refused(resolved: dict[str, str]) -> None:
    with pytest.raises(ActionRefused) as refused:
        HANDLER.compile(
            SimpleNamespace(repository=None), None, (Path("a.png"), "d" * 64), lambda: 7
        )
    assert refused.value.detail == "control_unavailable"
    with pytest.raises(ActionRefused) as refused:
        HANDLER.compile(
            SimpleNamespace(repository=Repository({})),
            SimpleNamespace(settings=(("steps", 4),), recipe=None, suggestion=""),
            (Path("a.png"), "d" * 64),
            lambda: 7,
        )
    assert refused.value.detail == "setting_unknown"
    with pytest.raises(ActionRefused) as refused:
        _ask(Repository({}), Path("notes.txt"))
    assert refused.value.detail == "operation_unsupported"


@pytest.mark.parametrize(
    ("can", "features", "said"),
    [
        (True, ("item_settings",), True),
        (True, (), False),
        (False, ("item_settings",), False),
        (True, ("item_settings", "start_picture"), True),
        (True, ("item_settings", "clip_again_engine"), True),
        (True, ("clip_again_engine",), False),
    ],
)
def test_the_lists_say_this_pc_reads_settings_only_when_it_and_the_gateway_can(
    tmp_path: Path, can: bool, features: tuple[str, ...], said: bool
) -> None:
    """A phone asks only then, so an older gateway or PC shows More info as it was."""

    ledger = SyncLedger(tmp_path / "ledger.sqlite3")
    facts = LedgerLaneFacts(ledger, tmp_path)
    facts.can_frame = can  # the job repository is there
    sources = lane_section_sources(
        LaneIndex(ledger.path),
        tmp_path / "learning.jsonl",
        facts,
        default_lists,
        clock=lambda: datetime(2026, 12, 11, tzinfo=UTC),
    )
    sent: dict[str, dict] = {}

    def send(name: str, payload: dict) -> bool:
        sent[name] = payload["body"]
        return True

    client = SimpleNamespace(features=frozenset(features), send_catalog_section=send)
    LaneSections(sources, facts).step(client, 100.0)

    body = sent["review_lists"]
    assert body.get("item_settings", False) is said
    assert body.get("again_engine", False) is (said and "clip_again_engine" in features)
    assert body.get("start_picture", False) is ("start_picture" in features)
    validate_def(body, "section_body_review_lists")


class _Sent:
    """The publish ledger, as far as matching a start picture reads it: ``{library_id: (file digest, row)}``."""

    def __init__(self, **pictures: tuple[bytes, str, str]) -> None:
        self.rows = {
            key_of: (
                hashlib.sha256(data).hexdigest(),
                {"sha256": "e" * 64, "state": state, "kind": kind},
            )
            for key_of, (data, state, kind) in pictures.items()
        }

    def sent_image(self, digest: str) -> tuple[str, str] | None:
        return next(
            ((name, row["sha256"]) for name, (held, row) in self.rows.items() if held == digest),
            None,
        )

    def published(self, library_id: str) -> Any:
        return self.rows[library_id][1] if library_id in self.rows else None

    def file_digest(self, library_id: str, _sha256: str) -> str:
        return self.rows[library_id][0]


def _started(tmp_path: Path, ledger: _Sent, inputs: str, original: str = "") -> dict[str, Any]:
    stage: dict[str, Any] = {"stage_type": "video_workflow", "enabled": True, "extra": {}}
    if original:
        stage["extra"] = {"source_preparation": {"original_source_path": str(tmp_path / original)}}
    job = {"stages": [stage], "input_image_paths": [str(tmp_path / inputs)]}
    return item_settings.start_picture(ledger, tmp_path, job)


@pytest.mark.parametrize(("folder", "said"), [("txt2img", "picture"), ("clip_stills", "frame")])
def test_a_clips_start_picture_is_named_by_id_only(tmp_path: Path, folder: str, said: str) -> None:
    (tmp_path / folder).mkdir()
    (tmp_path / folder / "start.png").write_bytes(b"picture")
    ledger = _Sent(one=(b"picture", "published", "image"))

    found = _started(tmp_path, ledger, f"{folder}/start.png")

    assert found == {"start_item": {"library_id": "one", "sha256": "e" * 64}, "start_kind": said}


def test_a_prepared_crop_is_answered_with_the_picture_it_was_made_from(tmp_path: Path) -> None:
    (tmp_path / "crop.png").write_bytes(b"crop")
    (tmp_path / "start.png").write_bytes(b"picture")
    ledger = _Sent(one=(b"picture", "published", "image"))

    found = _started(tmp_path, ledger, "crop.png", "start.png")

    assert found["start_item"]["library_id"] == "one"


@pytest.mark.parametrize(
    "sent",
    [
        (b"other", "published", "image"),
        (b"picture", "deleted", "image"),
        (b"picture", "published", "video"),
    ],
)
def test_a_start_picture_the_gateway_does_not_have_is_left_out(
    tmp_path: Path, sent: tuple[bytes, str, str]
) -> None:
    (tmp_path / "start.png").write_bytes(b"picture")

    assert _started(tmp_path, _Sent(one=sent), "start.png") == {}
    assert _started(tmp_path, _Sent(one=sent), "gone.png") == {}


def test_the_start_picture_is_answered_only_when_asked_and_passes_the_contract(
    resolved: dict[str, str], tmp_path: Path
) -> None:
    (tmp_path / "start.png").write_bytes(b"picture")
    job = _clip_job()
    job["input_image_paths"] = [str(tmp_path / "start.png")]
    repository = Repository({"j1": job})
    resolved["clip.mp4"] = "j1"
    context = SimpleNamespace(
        repository=repository,
        ledger=_Sent(**{"f" * 32: (b"picture", "published", "image")}),
        output_root=tmp_path,
    )

    def ask(params: dict[str, Any]) -> dict[str, Any]:
        request = SimpleNamespace(settings=(), recipe=None, suggestion="", params=params)
        return HANDLER.compile(
            context, request, (tmp_path / "clip.mp4", "d" * 64), lambda: 7
        ).result

    assert "start_item" not in ask({"step": "prepare"})
    found = ask({"step": "prepare", "start_picture": True})
    assert found["start_item"] == {"library_id": "f" * 32, "sha256": "e" * 64}
    assert str(tmp_path) not in json.dumps(found)
    validate_def(found, "control_result_item_settings")
