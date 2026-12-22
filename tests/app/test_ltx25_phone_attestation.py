"""LTX-2.5 from a phone: the Operator Site's engine choice and the review gateway's Continue clip.

Neither asks for the licence confirmation (owner decision 2026-12-21): the job carries the standing acceptance, and an
older page that still sends the version it confirmed keeps working.  Real builder, catalog and Storyboard service over
fake jobs.  No GPU, Comfy, FFmpeg or network.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.site_media_files import SiteOutputError
from src.app.site_phone_continue import compile_continuation
from src.app.site_phone_video import PhoneVideo
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.video.licence_attestation import (
    ATTESTATION_KEY,
    LTX25_ATTESTATION_TEXT,
    LTX25_ATTESTATION_VERSION,
    recorded_attestation,
)
from src.video.storyboard_tree_store import StoryboardTreeStore
from src.video.workflow_admission import require_workflow_admission
from src.video.workflow_catalog_ltx25 import LTX25_ID, LTX25_VERSION
from src.video.workflow_catalog_wan_a14b import WAN_A14B_ID, WAN_A14B_VERSION
from tests.helpers.storyboard_380 import (
    REG,
    FakeRepository,
    builder,
    frames_out_job,
    source_image,
    unsmoothed_mp4,
)

# --- Operator Site: the engine is chosen on the phone ---------------------------------------------


def _ltx_arm(**extra: Any) -> dict[str, Any]:
    return {
        "workflow_id": LTX25_ID,
        "workflow_version": LTX25_VERSION,
        "experimental_opt_in": True,
        **extra,
    }


def _preview(tmp_path: Path, arm: dict[str, Any]):
    from src.video.video_workflow_njr_builder import sha256_file

    root = tmp_path / "output"
    path = source_image(root, (576, 1024))
    digest = sha256_file(path)
    item = SimpleNamespace(width=576, height=1024)
    library = SimpleNamespace(
        root=root,
        image=lambda _id: (item, b"", digest),
        path_for=lambda _item: path,
    )
    catalog = SimpleNamespace(scope="scope", library=library, require_active=lambda: None)
    video = PhoneVideo(SimpleNamespace())
    frames = 25 if arm["workflow_id"] == LTX25_ID else 81
    body = {
        "kind": "video",
        "scope": "scope",
        "sources": [{"id": "one", "digest": digest}],
        "arms": [arm],
        "prompt": "she waves",
        "negative_prompt": "",
        "seed": 7,
        "frames": frames,
    }
    return video.preview(catalog, body, evaluation=False)


def test_the_site_is_told_no_sentence_to_show() -> None:
    workflows = PhoneVideo(SimpleNamespace()).options()["workflows"]

    assert LTX25_ID in {item["workflow_id"] for item in workflows}
    assert not any(ATTESTATION_KEY in item for item in workflows)


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {ATTESTATION_KEY: LTX25_ATTESTATION_VERSION},
        {ATTESTATION_KEY: "an-older-text"},
        {ATTESTATION_KEY: True},
    ],
)
def test_the_site_queues_an_ltx_arm_with_or_without_an_older_pages_field(tmp_path, extra) -> None:
    [njr] = _preview(tmp_path, _ltx_arm(**extra)).records

    record = recorded_attestation(njr.extra_metadata)
    assert record is not None and record["basis"] == "standing"
    assert record["text_version"] == LTX25_ATTESTATION_VERSION
    require_workflow_admission(njr)


def test_the_site_accepts_no_confirmation_field_for_another_engine(tmp_path) -> None:
    arm = {
        "workflow_id": WAN_A14B_ID,
        "workflow_version": WAN_A14B_VERSION,
        "experimental_opt_in": False,
    }
    assert ATTESTATION_KEY not in _preview(tmp_path, arm).records[0].extra_metadata

    with pytest.raises(SiteOutputError, match="invalid_video_preview"):
        _preview(tmp_path, {**arm, ATTESTATION_KEY: LTX25_ATTESTATION_VERSION})


# --- review gateway: Continue clip keeps the clip's engine ----------------------------------------


class _Repository(FakeRepository):
    def list_recent_jobs(self, *, limit: int = 50, statuses: Any = None) -> list[Any]:
        return [
            SimpleNamespace(job_id=job.job_id, result=job.result)
            for job in reversed(list(self.jobs.values()))
            if not statuses or job.status in statuses
        ][:limit]


def _continue_setup(tmp_path: Path, form: dict[str, Any]) -> SimpleNamespace:
    from src.video.sequence_ledger import sha256_of

    source, job_id, _frames = frames_out_job(tmp_path, count=25, size=(768, 1344), form=form)
    repository = _Repository(jobs=dict(source.jobs), files=dict(source.files))
    service = StoryboardSubmissionService(
        njr_builder=builder(tmp_path),
        workflow_registry=REG,
        job_service=lambda: SimpleNamespace(submit_njrs=lambda *a: pytest.fail("not the phone")),
        repository=lambda: repository,
        store=StoryboardTreeStore(tmp_path / "trees"),
        output_root=lambda: str(tmp_path),
        draw_seed=lambda: 1,
    )
    clip = unsmoothed_mp4(source, job_id)
    return SimpleNamespace(service=service, clip=clip, digest=sha256_of(clip))


def _ltx_clip_form() -> dict[str, Any]:
    return {
        "workflow_id": LTX25_ID,
        "workflow_version": LTX25_VERSION,
        "prompt": "she waves",
        "seed": "11",
        "frame_count": 25,
        "experimental_opt_in": True,
    }


def test_continuing_an_ltx_clip_asks_nothing_and_records_the_standing_acceptance(tmp_path) -> None:
    env = _continue_setup(tmp_path, _ltx_clip_form())
    compiled = compile_continuation(
        env.service, tmp_path, env.clip, env.digest, "she turns", 7, video=pytest.fail
    )

    assert compiled.build is not None, compiled.lines
    assert LTX25_ATTESTATION_TEXT not in compiled.lines
    assert LTX25_ATTESTATION_VERSION not in compiled.identity
    submitted: list[Any] = []

    def admit(njrs: list[Any]) -> list[str]:
        for njr in njrs:
            require_workflow_admission(njr)
        submitted.extend(njrs)
        return ["phone-1"]

    compiled.build(admit)

    [njr] = submitted
    assert recorded_attestation(njr.extra_metadata)["basis"] == "standing"


def test_continuing_another_engines_clip_is_unchanged(tmp_path) -> None:
    from tests.helpers.storyboard_380 import a14b_settings

    env = _continue_setup(tmp_path, a14b_settings(frame_count=25))
    compiled = compile_continuation(
        env.service, tmp_path, env.clip, env.digest, "she turns", 7, video=pytest.fail
    )

    assert LTX25_ATTESTATION_TEXT not in compiled.lines
    assert LTX25_ATTESTATION_VERSION not in compiled.identity
