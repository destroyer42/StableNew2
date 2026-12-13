"""PHONE-FAST: the PC asks once for the frames and un-smoothed clips it published earlier to be withdrawn."""

from __future__ import annotations

import json
from threading import Event

import pytest

from src.app.review_gateway_client import GatewayClient
from tests.app.test_review_gateway_sources import write_manifest
from tests.app.test_review_gateway_sync import RUN, Env
from tests.helpers.review_gateway_fakes import SECRET


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.close()


def record(env, library_id: str, rel_path: str, kind: str = "image", state: str = "published"):
    env.ledger.mark_published(
        library_id, "v1", rel_path, "a" * 64, kind, state, "2026-11-26T00:00:00Z"
    )


def seed(env) -> None:
    manifests = env.root / RUN / "manifests"
    manifests.mkdir(parents=True, exist_ok=True)
    (manifests / "clip.json").write_text(
        json.dumps(
            {
                "video_path": "clip_smooth.mp4",
                "video_paths": ["clip_smooth.mp4", "clip_raw.mp4"],
                "interpolation": {"factor": 2},
                "frame_paths": ["listed_00001_.png"],
            }
        ),
        encoding="utf-8",
    )
    record(env, "frame-by-route", "movie_clips/a/frame.png")
    record(env, "frame-listed", f"{RUN}/listed_00001_.png")
    record(env, "clip-retained", f"{RUN}/clip_raw.mp4", "video")
    record(env, "clip-final", f"{RUN}/clip_smooth.mp4", "video")
    record(env, "still", f"{RUN}/portrait.png")
    record(env, "never-sent", "movie_clips/a/other.png", state="frame")


def withdraw(env) -> None:
    client = GatewayClient(env.gateway, SECRET)
    client.health()
    env.publisher.withdraw_unpublishable(client, Event())


def test_published_frames_and_retained_clips_are_withdrawn_once(env):
    env.gateway.features = ["item_withdraw"]
    seed(env)
    withdraw(env)
    assert sorted(env.gateway.withdrawn) == ["clip-retained", "frame-by-route", "frame-listed"]
    record(env, "later", "movie_clips/a/later.png")
    env.gateway.withdrawn.clear()
    withdraw(env)
    assert env.gateway.withdrawn == []
    assert env.ledger.published("frame-listed")["state"] == "published"


def test_an_older_gateway_is_asked_nothing_and_asked_after_its_update(env):
    seed(env)
    withdraw(env)
    assert env.gateway.withdrawn == []
    env.gateway.features = ["item_withdraw"]
    withdraw(env)
    assert len(env.gateway.withdrawn) == 3


def test_a_refused_withdrawal_is_tried_again(env):
    env.gateway.features = ["item_withdraw"]
    env.gateway.refuse_withdrawals = True
    seed(env)
    withdraw(env)
    env.gateway.refuse_withdrawals = False
    withdraw(env)
    assert len(env.gateway.withdrawn) == 3


def test_working_files_published_earlier_are_withdrawn_after_an_earlier_sweep_finished(env):
    env.gateway.features = ["item_withdraw"]
    env.ledger.set_meta({"sources_withdrawn_v2": "done", "sources_withdraw_cursor_v2": "999"})
    record(env, "prepared-still", "prepared_video_sources/0a_480x832_cover.png")
    record(env, "prepared-driver", "prepared_driving_videos/0a.mp4", "video")
    record(env, "still", f"{RUN}/portrait.png")
    # The owner's own folders are phone folder sections like any other.
    record(env, "owner-copy", "Best Examples/Motion Candidates/copy.mp4", "video")
    withdraw(env)
    assert sorted(env.gateway.withdrawn) == ["prepared-driver", "prepared-still"]


def test_smoothing_frames_and_segment_clips_published_earlier_are_withdrawn(env):
    """BUG-CONTINUE-PUBLISH: a PC whose v3 sweep finished looks again for what a sequence left on the phone."""

    env.gateway.features = ["item_withdraw"]
    env.ledger.set_meta({"sources_withdrawn_v3": "done", "sources_withdraw_cursor_v3": "999"})
    run = "Reprocess/20261128_232946_A14B_1bbae16b"
    (env.root / run / "manifests").mkdir(parents=True)
    (env.root / run / "sequence_state.json").write_text(
        json.dumps(
            {
                "schema": "stablenew.video_sequence_ledger.v1",
                "segments": [{"clip": {"path": str(env.root / run / "movie_seg00.mp4")}}],
                "assembly": {
                    "output_path": str(env.root / run / "movie_smooth.mp4"),
                    "native": {"output_path": str(env.root / run / "movie.mp4")},
                },
            }
        ),
        encoding="utf-8",
    )
    # The smoothing pass removed its frames long ago: the path alone says what it was.
    record(env, "smoothing-frame", f"{run}/movie_smooth_work/frames/frame_000239.png")
    record(env, "segment-clip", f"{run}/movie_seg00.mp4", "video")
    record(env, "movie", f"{run}/movie_smooth.mp4", "video")
    record(env, "still", f"{RUN}/portrait.png")
    withdraw(env)
    assert sorted(env.gateway.withdrawn) == ["segment-clip", "smoothing-frame"]


def test_frames_sent_before_their_clip_was_recorded_are_withdrawn(env):
    """OUTPUT-INDEX-FRAMES: a PC whose v4 sweep finished looks again for the frames a running job sent."""

    env.gateway.features = ["item_withdraw"]
    env.ledger.set_meta({"sources_withdrawn_v4": "done", "sources_withdraw_cursor_v4": "999"})
    write_manifest(env, RUN, video_path=f"{RUN}/clip.mp4", frame_paths=[f"{RUN}/early_00080_.png"])
    record(env, "early-frame", f"{RUN}/early_00080_.png")
    record(env, "still", f"{RUN}/portrait.png")
    withdraw(env)
    assert env.gateway.withdrawn == ["early-frame"]


def test_frames_of_the_runs_that_recorded_nothing_are_withdrawn_and_a_batch_stays(env):
    """OUTPUT-INDEX-OLD-FRAMES: a PC whose v5 sweep finished withdraws the frames of 2026-11-29 and nothing else."""

    env.gateway.features = ["item_withdraw"]
    env.ledger.set_meta({"sources_withdrawn_v5": "done", "sources_withdraw_cursor_v5": "999"})
    run = "Reprocess/20261129_005619_clip"
    record(env, "old-frame", f"{run}/wan_a14b_e4acedc8db85674e078cda7448c7b641_00001_.png")
    record(env, "old-movie", f"{run}/wan_a14b_e4acedc8db85674e078cda7448c7b641.mp4", "video")
    batch = "Reprocess/20261129_201402_batch"
    record(env, "batch-1", f"{batch}/01-1_txt2img+adetailer_model_a1b2.png")
    record(env, "batch-2", f"{batch}/01-2_txt2img+adetailer_model_c3d4.png")
    record(env, "other-run", f"{batch}/wan_a14b_{'0' * 32}_00001_.png")
    withdraw(env)
    assert env.gateway.withdrawn == ["old-frame"]
