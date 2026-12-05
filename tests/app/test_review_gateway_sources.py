"""PHONE-FAST (a): only authoritative outputs are published to the phone (hermetic: temp roots, fake gateway)."""

from __future__ import annotations

import json
from pathlib import Path
from threading import Event

import pytest
from PIL import Image

from src.app.review_gateway_client import GatewayClient
from src.app.review_gateway_sources import is_temporary_path
from src.app.site_output_library import LibraryItem, Preview, key_for
from tests.app.test_review_gateway_sync import Env
from tests.helpers.review_gateway_fakes import SECRET

FRAMES_RUN = "Reprocess/20261126_090000_clips"


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    environment.large.unlink()
    environment.small.unlink()
    yield environment
    environment.close()


def make_item(env, relative: str, *, mime: str = "image/png", provenance: str = "embedded"):
    path = env.root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if mime == "image/png":
        Image.new("RGB", (64, 48), "#224466").save(path)
    else:
        path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + path.name.encode() * 200)
    stat = path.stat()
    return LibraryItem(
        path=relative,
        mime=mime,
        version=(stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns),
        provenance=provenance,
    )


def write_manifest(env, run: str, **payload) -> None:
    folder = env.root / run / "manifests"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "clip.json").write_text(json.dumps(payload), encoding="utf-8")


def absolute(env, run: str, name: str) -> str:
    return str(env.root / run / name)


def publish(env, monkeypatch, *items, **options):
    monkeypatch.setattr(
        env.publisher, "candidates", lambda _limit: [(key_for(i.path), i) for i in items]
    )
    # A video's poster needs FFmpeg and a real clip; the poster is not what these tests are about.
    monkeypatch.setattr(
        env.library, "grid_preview", lambda *_a, **_k: Preview("image/jpeg", b"thumb")
    )
    return env.publisher.publish(
        GatewayClient(env.gateway, SECRET), limit=8, cancel=Event(), **options
    )


def state(env, item) -> str | None:
    row = env.ledger.published(key_for(item.path))
    return None if row is None else row["state"]


def test_a_movie_clips_image_is_never_published_but_its_movie_is(env, monkeypatch):
    frame = make_item(env, "movie_clips/run/frame_00001_.png")
    movie = make_item(env, "movie_clips/run/movie.mp4", mime="video/mp4")
    publish(env, monkeypatch, frame, movie)
    assert state(env, frame) == "frame"
    assert state(env, movie) == "published"


def test_a_frame_listed_by_a_video_manifest_is_never_published(env, monkeypatch):
    frame = make_item(env, f"{FRAMES_RUN}/wan_00001_.png", provenance="unknown")
    still = make_item(env, f"{FRAMES_RUN}/portrait.png")
    write_manifest(
        env,
        FRAMES_RUN,
        video_path=absolute(env, FRAMES_RUN, "wan.mp4"),
        video_paths=[absolute(env, FRAMES_RUN, "wan.mp4")],
        frame_paths=[absolute(env, FRAMES_RUN, "wan_00001_.png")],
    )
    publish(env, monkeypatch, frame, still)
    assert state(env, frame) == "frame"
    assert state(env, still) == "published"


def test_images_a_manifest_without_a_video_lists_are_ordinary_outputs(env, monkeypatch):
    still = make_item(env, f"{FRAMES_RUN}/grid_00001_.png")
    write_manifest(env, FRAMES_RUN, frame_paths=[absolute(env, FRAMES_RUN, "grid_00001_.png")])
    publish(env, monkeypatch, still)
    assert state(env, still) == "published"


@pytest.mark.parametrize(
    "recorded",
    [
        {"artifact": {"retained_paths": ["{source}"]}},
        {"interpolation": {"engine": "rife"}},  # a manifest written before retained_paths existed
    ],
)
def test_an_unsmoothed_clip_is_never_published(env, monkeypatch, recorded):
    source = make_item(env, f"{FRAMES_RUN}/wan.mp4", mime="video/mp4")
    smooth = make_item(env, f"{FRAMES_RUN}/wan_rife.mp4", mime="video/mp4")
    source_path = absolute(env, FRAMES_RUN, "wan.mp4")
    smooth_path = absolute(env, FRAMES_RUN, "wan_rife.mp4")
    payload = json.loads(json.dumps(recorded).replace("{source}", json.dumps(source_path)[1:-1]))
    write_manifest(
        env, FRAMES_RUN, video_path=smooth_path, video_paths=[smooth_path, source_path], **payload
    )
    publish(env, monkeypatch, source, smooth)
    assert state(env, source) == "retained"
    assert state(env, smooth) == "published"


def test_a_two_clip_manifest_without_interpolation_publishes_both(env, monkeypatch):
    first = make_item(env, f"{FRAMES_RUN}/a.mp4", mime="video/mp4")
    second = make_item(env, f"{FRAMES_RUN}/b.mp4", mime="video/mp4")
    paths = [absolute(env, FRAMES_RUN, name) for name in ("a.mp4", "b.mp4")]
    write_manifest(env, FRAMES_RUN, video_path=paths[0], video_paths=paths)
    publish(env, monkeypatch, first, second)
    assert state(env, first) == state(env, second) == "published"


def test_a_manifest_written_after_the_first_look_is_honoured(env, monkeypatch):
    still = make_item(env, f"{FRAMES_RUN}/portrait.png")
    publish(env, monkeypatch, still)
    frame = make_item(env, f"{FRAMES_RUN}/wan_00001_.png")
    write_manifest(
        env,
        FRAMES_RUN,
        video_path=absolute(env, FRAMES_RUN, "wan.mp4"),
        frame_paths=[absolute(env, FRAMES_RUN, "wan_00001_.png")],
    )
    publish(env, monkeypatch, frame)
    assert state(env, frame) == "frame"


def test_an_unlabelled_numbered_png_waits_while_a_job_runs(env, monkeypatch):
    """A running video job may have saved its frames but not yet written its manifest."""

    frame = make_item(env, f"{FRAMES_RUN}/wan_00001_.png", provenance="unknown")
    upload = make_item(env, f"{FRAMES_RUN}/photo.png", provenance="unknown")
    result = publish(env, monkeypatch, frame, upload, hold_unlabelled_video=True)
    assert state(env, frame) is None and result.pending == 1
    assert state(env, upload) == "published"
    publish(env, monkeypatch, frame)
    assert state(env, frame) == "published"


def test_exclusion_reads_nothing_outside_the_output_root(env, tmp_path):
    from src.app.review_gateway_sources import SourceFilter

    outside = LibraryItem(path="../elsewhere/a.png", mime="image/png", version=(0, 0, 1, 0, 0))
    assert SourceFilter(env.root).exclusion(outside) == ""
    assert not (tmp_path / "elsewhere").exists()
    assert Path(env.root).is_dir()


# -- working files stay on the PC; finished outputs and the owner's own folders are published -------------------------

WORKING_FILES = [
    ("prepared_video_sources/0a1b2c3d_480x832_cover_resize_center_crop.png", "image/png"),
    ("prepared_driving_videos/0a1b2c3d.mp4", "video/mp4"),
    ("eval_plans/video/stage/motion/head_turn.mp4", "video/mp4"),
    ("storyboards/abc123/root/frames/0001.png", "image/png"),
    ("continue_frames/job-1/last.png", "image/png"),
    ("PhotoOptimize/workspace/assets/photo_1/original/photo.png", "image/png"),
    ("PhotoOptimize/workspace/staging_runs/s1/PhotoOptimize/run/draft.png", "image/png"),
    ("SVD/run/_svd_temp/abc/postprocess/rife_output/0001.png", "image/png"),
    ("Pipeline/run/conditioning/depth.png", "image/png"),
    ("movie_clips/run/sequence/prefix/part.mp4", "video/mp4"),
    ("movie_clips/run/.asm_x1/part.mp4", "video/mp4"),
    ("Reprocess/run/clip_smooth_work/rife/rife_output/00000001.png", "image/png"),  # RIFE, mid-pass
    ("Pipeline/run/clip_upscale_work/frames/0001.png", "image/png"),
    (".work/stage/driver.mp4", "video/mp4"),
]
OWNER_FILES = [
    ("Best Examples/Motion Candidates/copy.mp4", "video/mp4"),
    ("Best Examples/20261114_134844_pack/final.png", "image/png"),
    ("Second Best/20261114_150942_pack/final.png", "image/png"),
    (
        "Best Examples/sequence/clip.mp4",
        "video/mp4",
    ),  # an app folder name, but in the owner's folder
    ("some_new_folder/thing.png", "image/png"),
    ("loose.png", "image/png"),
]
FINAL_OUTPUTS = [
    ("Pipeline/run/final.png", "image/png"),
    ("Pipeline/run/upscaled/final.png", "image/png"),  # where the upscale stage writes
    ("20261126_090000_before_routes/final.png", "image/png"),  # a run folder from before the routes
    ("Reprocess/run/fixed.png", "image/png"),
    ("PhotoOptimize/workspace/assets/photo_1/outputs/result.png", "image/png"),
    ("movie_clips/run/clip_smooth.mp4", "video/mp4"),
    ("SVD/run/svd_clip.mp4", "video/mp4"),
]


@pytest.mark.parametrize(("relative", "mime"), WORKING_FILES)
def test_a_working_file_is_never_published(env, monkeypatch, relative, mime):
    item = make_item(env, relative, mime=mime, provenance="unknown")
    result = publish(env, monkeypatch, item)
    assert result.published == 0 and not env.gateway.manifests
    if is_temporary_path(
        relative
    ):  # a pass's own folder: never published, and no ledger row either (SYNC-SPEED-3)
        assert state(env, item) is None
    else:
        assert state(env, item) in {"working_file", "frame"}


@pytest.mark.parametrize(("relative", "mime"), FINAL_OUTPUTS + OWNER_FILES)
def test_a_final_output_or_a_file_in_the_owners_folder_is_published(
    env, monkeypatch, relative, mime
):
    item = make_item(env, relative, mime=mime)
    publish(env, monkeypatch, item)
    assert state(env, item) == "published"


@pytest.mark.parametrize("provenance", ["unknown", "embedded"])
def test_a_frame_the_owner_kept_from_a_clip_is_published_as_an_ordinary_image(
    env, monkeypatch, provenance
):
    """CLIP-REVIEW CR-4: ``clip_stills`` is not a working folder, and its file name is not what the frame filter reads."""

    from src.review.clip_frames import STILLS_FOLDER, frame_path

    kept = frame_path(env.root, "6f" * 32, 3)
    assert kept.parent.name == STILLS_FOLDER == "clip_stills"
    item = make_item(env, kept.relative_to(env.root).as_posix(), provenance=provenance)

    result = publish(env, monkeypatch, item)

    assert state(env, item) == "published" and result.published == 1
    manifest = next(iter(env.gateway.manifests.values()))
    assert manifest["kind"] == "image"  # an image, so Make video and the Rework actions apply to it


def test_a_working_folder_is_never_the_one_a_kept_frame_goes_to(env):
    from src.app.review_gateway_sources import _WORKING_FOLDERS, SourceFilter
    from src.review.clip_frames import STILLS_FOLDER

    assert STILLS_FOLDER.casefold() not in _WORKING_FOLDERS
    assert SourceFilter(env.root).exclusion_of(f"{STILLS_FOLDER}/a.png", "image") == ""
    # The follow's picture beside it (``continue_frames``) is still kept off the phone.
    assert SourceFilter(env.root).exclusion_of("continue_frames/follow/a.png", "image") != ""


def test_a_video_poster_image_is_never_published(env, monkeypatch):
    run = "SVD/20261126_090000_svd"
    poster = make_item(env, f"{run}/svd_clip_preview.png", provenance="unknown")
    clip = make_item(env, f"{run}/svd_clip.mp4", mime="video/mp4")
    write_manifest(
        env,
        run,
        video_path=absolute(env, run, "svd_clip.mp4"),
        thumbnail_path=absolute(env, run, "svd_clip_preview.png"),
    )
    publish(env, monkeypatch, poster, clip)
    assert state(env, poster) == "frame"
    assert state(env, clip) == "published"


def test_every_working_folder_stablenew_writes_is_named(env):
    """The names come from the code that writes them, so a renamed folder cannot start leaking again."""

    from src.app.review_gateway_sources import WORKING, SourceFilter
    from src.app.site_phone_continue import FRAMES_FOLDER
    from src.state.eval_plans_paths import EVAL_PLANS_FOLDER
    from src.video.motion_source_preparation import PREPARED_DIRNAME
    from src.video.storyboard_root import STORYBOARDS_FOLDER
    from src.video.workflow_source_preparation import prepared_source_destination

    prepared = prepared_source_destination(env.root, "a" * 64, {"width": 480, "height": 832})
    folders = [
        prepared.parent.name,
        PREPARED_DIRNAME,
        EVAL_PLANS_FOLDER,
        STORYBOARDS_FOLDER,
        FRAMES_FOLDER,
    ]
    found = {
        name: SourceFilter(env.root).exclusion_of(f"{name}/a.png", "image") for name in folders
    }
    assert found == dict.fromkeys(folders, WORKING)


# -- BUG-CONTINUE-PUBLISH: a sequence (a phone Continue clip, a storyboard) is one movie item --------------------------


def write_sequence_ledger(
    env, run: str, *, segments: int = 1, assembled: bool = True, smoothed: bool = True
):
    stem = "20261128-2329_storyboard-A14B_1bbae16b"
    ledger: dict = {
        "schema": "stablenew.video_sequence_ledger.v1",
        "state": "completed" if assembled else "failed",
        "segments": [
            {"index": index, "clip": {"path": absolute(env, run, f"{stem}_seg{index:02d}.mp4")}}
            for index in range(segments)
        ],
        "assembly": None,
    }
    if assembled:
        native = absolute(env, run, f"{stem}.mp4")
        final = absolute(env, run, f"{stem}_smooth.mp4") if smoothed else native
        ledger["assembly"] = {"output_path": final, "native": {"output_path": native}}
    (env.root / run).mkdir(parents=True, exist_ok=True)
    (env.root / run / "sequence_state.json").write_text(json.dumps(ledger), encoding="utf-8")
    return stem


def sequence_outputs(env, run: str, stem: str, *, segments: int = 1):
    """What a finished sequence leaves in its run folder, as the Output Library indexes it."""

    for index in range(segments):
        write_manifest_named(
            env,
            run,
            f"{stem}_seg{index:02d}.json",
            video_path=absolute(env, run, f"{stem}_seg{index:02d}.mp4"),
            video_paths=[absolute(env, run, f"{stem}_seg{index:02d}.mp4")],
            frame_paths=[absolute(env, run, f"wan_a14b_job_seg{index:02d}_00001_.png")],
        )
    # The assembly manifest names its movie as ``output_path``; it is no video manifest of the kind above.
    write_manifest_named(
        env,
        run,
        f"{stem}_movie_assembly.json",
        schema="stablenew.movie_assembly_manifest.v1",
        output_path=absolute(env, run, f"{stem}.mp4"),
    )
    return {
        "segments": [
            make_item(env, f"{run}/{stem}_seg{index:02d}.mp4", mime="video/mp4")
            for index in range(segments)
        ],
        "native": make_item(env, f"{run}/{stem}.mp4", mime="video/mp4"),
        "smooth": make_item(env, f"{run}/{stem}_smooth.mp4", mime="video/mp4"),
        "frame": make_item(env, f"{run}/wan_a14b_job_seg00_00001_.png", provenance="unknown"),
        "anchor": make_item(env, f"{run}/sequence/anchors/seg_00_last.png", provenance="unknown"),
        "smoothing": make_item(
            env, f"{run}/{stem}_smooth_work/frames/frame_000239.png", provenance="unknown"
        ),
        "rife": make_item(
            env, f"{run}/{stem}_smooth_work/rife/rife_input/frame_000026.png", provenance="unknown"
        ),
    }


def write_manifest_named(env, run: str, name: str, **payload) -> None:
    folder = env.root / run / "manifests"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(payload), encoding="utf-8")


@pytest.mark.parametrize(
    "route", ["Reprocess", "movie_clips"]
)  # a phone Continue keeps its clip's route; movie_clips is the default
def test_a_finished_sequence_publishes_only_its_smoothed_movie(env, monkeypatch, route):
    run = f"{route}/20261128_232946_A14B_1bbae16b"
    stem = write_sequence_ledger(env, run, segments=2)
    outputs = sequence_outputs(env, run, stem, segments=2)
    items = [*outputs.pop("segments"), *outputs.values()]
    result = publish(env, monkeypatch, *items)
    published = [item.path for item in items if state(env, item) == "published"]
    assert published == [f"{run}/{stem}_smooth.mp4"]
    assert result.published == 1 and len(env.gateway.manifests) == 1
    manifest = next(iter(env.gateway.manifests.values()))
    assert manifest["kind"] == "video"
    assert manifest["run_id"] == "20261128_232946_A14B_1bbae16b"
    for name in (f"{stem}_seg00.mp4", f"{stem}_seg01.mp4", f"{stem}.mp4"):
        assert state(env, make_item(env, f"{run}/{name}", mime="video/mp4")) == "retained"
    # Every image under movie_clips is a frame; under any other route each still says what it is.
    still = (lambda kind: "frame") if route == "movie_clips" else (lambda kind: kind)
    assert state(env, outputs["smoothing"]) is None  # the smoothing pass's folders are temporary:
    assert state(env, outputs["rife"]) is None  # not recorded at all (SYNC-SPEED-3)
    assert state(env, outputs["anchor"]) == still("working_file")
    assert state(env, outputs["frame"]) == "frame"


def test_an_unsmoothed_sequence_publishes_its_assembled_movie(env, monkeypatch):
    run = "Reprocess/20261128_232946_A14B_1bbae16b"
    stem = write_sequence_ledger(env, run, smoothed=False)
    outputs = sequence_outputs(env, run, stem)
    publish(env, monkeypatch, outputs["segments"][0], outputs["native"])
    assert state(env, outputs["segments"][0]) == "retained"
    assert state(env, outputs["native"]) == "published"


def test_a_sequence_that_never_assembled_keeps_its_segments_until_it_does(env, monkeypatch):
    run = "Reprocess/20261128_232946_A14B_1bbae16b"
    stem = write_sequence_ledger(env, run, assembled=False)
    segment = sequence_outputs(env, run, stem)["segments"][0]
    publish(env, monkeypatch, segment)
    assert state(env, segment) == "published"
    # Resumed and assembled later: the rewritten ledger is read again, not answered from the cache.
    write_sequence_ledger(env, run)
    assert env.publisher._sources.exclusion(segment) == "retained"


def test_a_normal_clip_beside_its_frames_is_one_movie_item(env, monkeypatch):
    run = "Reprocess/20261128_222550_clip_038d16e8"
    clip = make_item(env, f"{run}/20261128-2225_clip-A14B_038d16e8.mp4", mime="video/mp4")
    frame = make_item(env, f"{run}/wan_a14b_038d16e8_00081_.png", provenance="unknown")
    write_manifest(
        env,
        run,
        video_path=absolute(env, run, clip.path.rsplit("/", 1)[1]),
        video_paths=[absolute(env, run, clip.path.rsplit("/", 1)[1])],
        frame_paths=[absolute(env, run, "wan_a14b_038d16e8_00081_.png")],
    )
    publish(env, monkeypatch, clip, frame)
    assert state(env, clip) == "published"
    assert state(env, frame) == "frame"


def test_the_names_the_filter_knows_come_from_the_code_that_writes_them():
    from src.app import review_gateway_sources as sources
    from src.video import seedvr2_upscale, sequence_ledger, video_interpolation

    assert seedvr2_upscale.WORK_DIR_SUFFIX in sources._WORK_SUFFIXES
    assert video_interpolation.WORK_DIR_SUFFIX in sources._WORK_SUFFIXES
    # A stitched cut is smoothed into ``<stem>_smooth.mp4`` with its work beside it as ``<stem>_smooth_work``.
    assert f"{Path('x_smooth.mp4').stem}_work".endswith(video_interpolation.WORK_DIR_SUFFIX)
    assert sources._SEQUENCE_LEDGER == sequence_ledger.LEDGER_FILE_NAME
    assert sources._SEQUENCE_SCHEMA == sequence_ledger.LEDGER_SCHEMA
