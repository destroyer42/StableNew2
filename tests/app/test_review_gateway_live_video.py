"""VIDEO-INDEX-LIVE: a movie a job just finished reaches the phone while later jobs run (hermetic: temp roots, fake
gateway, FFprobe/FFmpeg replaced).

The Output Library probes videos only while no job runs (``OutputLibrary._enrich``), so with a busy queue a finished
movie stayed unindexed and never reached the phone. A completed job now names its own outputs; the index worker
probes those clips (and the new clips in their run folders) one at a time while the next job runs.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from src.app import site_library_video, site_output_library
from src.app.review_gateway_publish import GatewayPublisher
from src.app.runtime_stack import build_review_gateway_sync
from src.app.site_output_library import OutputLibrary, key_for
from tests.app.test_review_gateway_sources import sequence_outputs, write_sequence_ledger
from tests.app.test_review_gateway_sync import Env, copy_strip

CLIP_RUN = "movie_clips/20261129_011500_A14B_5be1c0de"


class Probes:
    """FFprobe stand-in: records the thread and time of every call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, threading.Thread, float]] = []

    def __call__(self, stream, _cancel=None):
        self.calls.append((Path(stream.name).name, threading.current_thread(), time.monotonic()))
        return {
            "width": 832,
            "height": 480,
            "duration": 5.0,
            "fps": 16.0,
            # Written as the job finished, as a real clip's container tags say.
            "payload": {
                "prompt": "a walk on the beach",
                "created_utc": datetime.now(UTC).isoformat(),
            },
        }


@pytest.fixture
def probes(monkeypatch):
    found = Probes()
    monkeypatch.setattr(site_library_video, "probe", found)
    monkeypatch.setattr(site_library_video, "poster", lambda *_a, **_k: b"\xff\xd8poster")
    monkeypatch.setattr(site_output_library, "_URGENT_PROBE_SECONDS", 0.05, raising=False)
    return found


@pytest.fixture
def busy_env(tmp_path, probes):
    """A sync whose queue is always busy and whose Output index sees the same busy runner."""

    clock = [1000.0]
    environment = Env(tmp_path, busy=lambda: True, monotonic=lambda: clock[0])
    environment.large.unlink()
    environment.small.unlink()
    environment.library = OutputLibrary(
        environment.root, "review-gateway", lambda: None, preview_idle=lambda: False
    )
    environment.publisher = GatewayPublisher(
        environment.library, environment.ledger, transcode=None, strip=copy_strip
    )
    yield environment
    environment.close()


def clip(env, relative: str) -> Path:
    path = env.root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + path.name.encode() * 256)
    return path


def rows(env) -> dict[str, int]:
    with env.library.store.connection() as db:
        return {
            str(row["path"]): int(row["enriched"])
            for row in db.execute("SELECT path, enriched FROM media")
        }


def wait(condition, what: str, seconds: float = 20.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, what
        time.sleep(0.02)


def indexed_unprobed(env, *relative: str) -> None:
    env.library.start(refresh=True)
    wait(lambda: all(rows(env).get(name) == 0 for name in relative), "the index did not list them")


def published_paths(env) -> set[str]:
    return {env.ledger.published(key)["rel_path"] for key in env.gateway.manifests}


def test_a_clip_finished_while_the_next_job_runs_is_indexed_and_published(busy_env, probes):
    env = busy_env
    movie = clip(env, f"{CLIP_RUN}/clip_smooth.mp4")
    relative = f"{CLIP_RUN}/clip_smooth.mp4"
    indexed_unprobed(env, relative)
    env.sync.run_cycle()
    time.sleep(0.3)
    # The broad scan still leaves videos alone while a job runs.
    assert rows(env)[relative] == 0 and not probes.calls and not env.gateway.manifests

    env.sync.notify_job_completed([str(movie)])

    def cycle() -> bool:
        env.sync.run_cycle()
        return relative in published_paths(env)

    wait(cycle, "the finished movie was not published while the next job ran", 8.0)
    assert env.sync._busy()  # never idle during the test
    assert [name for name, *_ in probes.calls] == ["clip_smooth.mp4"]
    manifest = env.gateway.manifests[key_for(relative)]
    assert manifest["kind"] == "video"


def test_probing_never_runs_on_the_tk_thread(busy_env, probes):
    env = busy_env
    movie = clip(env, f"{CLIP_RUN}/clip.mp4")
    indexed_unprobed(env, f"{CLIP_RUN}/clip.mp4")
    env.sync.run_cycle()
    # The completion handler (any thread; here the test's main thread, as Tk would be) only records the paths.
    env.sync.notify_job_completed([str(movie)])
    assert not probes.calls
    wait(lambda: env.sync.run_cycle() is not None and bool(probes.calls), "the clip was not probed")
    threads = {thread for _name, thread, _at in probes.calls}
    assert threading.main_thread() not in threads
    assert {thread.name for thread in threads} == {"Site Output index"}


def test_a_finished_sequence_publishes_only_its_one_movie_while_the_queue_runs(busy_env, probes):
    env = busy_env
    run = "Reprocess/20261129_002900_A14B_1bbae16b"
    stem = write_sequence_ledger(env, run, segments=2)
    sequence_outputs(env, run, stem, segments=2)
    videos = [f"{run}/{stem}_seg00.mp4", f"{run}/{stem}_seg01.mp4", f"{run}/{stem}.mp4"]
    smooth = f"{run}/{stem}_smooth.mp4"
    indexed_unprobed(env, *videos, smooth)
    env.sync.run_cycle()
    # The job's result names its assembled movie; the other clips are found in its run folder.
    result = {"metadata": {"sequence_artifact": {"primary_path": str(env.root / smooth)}}}
    from src.video.storyboard_import import recorded_output_paths

    env.sync.notify_job_completed(recorded_output_paths(result))

    def settled() -> bool:
        env.sync.run_cycle()
        return all(
            (row := env.ledger.published(key_for(name))) is not None
            and row["state"] in {"published", "retained"}
            for name in (*videos, smooth)
        )

    wait(settled, "the sequence's clips were not looked at while the queue ran", 12.0)
    assert published_paths(env) == {smooth}
    for name in videos:
        assert env.ledger.published(key_for(name))["state"] == "retained"


def test_a_burst_of_finished_clips_is_probed_at_a_bounded_rate(busy_env, probes, monkeypatch):
    env = busy_env
    monkeypatch.setattr(site_output_library, "_URGENT_PROBE_SECONDS", 0.2, raising=False)
    monkeypatch.setattr(site_output_library, "_URGENT_PROBES_PER_JOB", 3, raising=False)
    names = [f"{CLIP_RUN}/clip_{index:02}.mp4" for index in range(5)]
    for name in names:
        clip(env, name)
    indexed_unprobed(env, *names)
    env.publisher.prioritize(
        [str(env.root / names[0])]
    )  # one job; its folder holds four more clips
    wait(lambda: len(probes.calls) == 3, "the job's clips were not probed")
    time.sleep(0.6)
    assert len(probes.calls) == 3  # one job's allowance; the rest wait for idle as before
    times = [at for *_rest, at in probes.calls]
    assert all(later - earlier >= 0.19 for earlier, later in zip(times, times[1:], strict=False))
    assert probes.calls[0][0] == "clip_00.mp4"  # the file the job named goes first


def test_only_paths_inside_the_output_root_are_taken(busy_env, tmp_path):
    env = busy_env
    store = env.library.store
    taken = env.library.prioritize(
        [
            str(tmp_path / "elsewhere" / "clip.mp4"),
            "relative/clip.mp4",
            str(env.root / "movie_clips" / "loose.mp4"),
            str(env.root / CLIP_RUN / "clip.mp4"),
        ]
    )
    assert taken == 2
    assert set(store.urgent_keys) == {
        key_for("movie_clips/loose.mp4"),
        key_for(f"{CLIP_RUN}/clip.mp4"),
    }
    # A route folder itself is never swept: only a job's own run folder is.
    assert set(store.urgent_folders) == {CLIP_RUN}


def test_the_running_app_names_the_finished_jobs_outputs_without_probing(tmp_path, probes):
    handlers = []

    class Jobs:
        def register_completion_handler(self, handler):
            handlers.append(handler)

    class App:
        job_service = Jobs()

    class Job:
        result = {"metadata": {"video_workflow_artifact": {"primary_path": "C:/out/clip.mp4"}}}

    sync = build_review_gateway_sync(
        App(), state_dir=tmp_path / "state", records_path=tmp_path / "records.jsonl"
    )
    handlers[0](Job(), {"success": True})
    assert sync.fresh_outputs_wanted()
    assert sync._finished_outputs == ["C:/out/clip.mp4"]
    assert not probes.calls
