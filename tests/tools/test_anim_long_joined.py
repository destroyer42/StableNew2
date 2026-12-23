"""ANIM-LONG-RECOVER: the joined movie is found from the ledger and proven; a segment, a stale hash, a wrong count or
rate, or an ambiguous folder is refused.  Hermetic: fake ledgers and a stub fingerprinter, no FFmpeg, no GPU."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from tools.qualification.anim_long import joined as j
from tools.qualification.anim_long import run as run_mod

pytestmark = pytest.mark.tool_nightly

JOB = "job1"
USED = [5, 4, 4]  # 13 frames, joins at 5 and 9


def _movie_folder(
    root: Path,
    name: str = "f1",
    *,
    job: str = JOB,
    used: list[int] | None = None,
    fps: float = 24,
    content: bytes = b"joined",
) -> Path:
    used = used or USED
    folder = root / name
    folder.mkdir(parents=True)
    segs = []
    for i, _ in enumerate(used):
        clip = folder / f"seg{i:02d}.mp4"
        clip.write_bytes(b"seg%d" % i)
        segs.append({"index": i, "clip": {"path": str(clip)}})
    movie = folder / "whole_driver.mp4"
    movie.write_bytes(content)
    sha = hashlib.sha256(content).hexdigest()
    manifest = folder / "assembly.json"
    total = sum(used)
    manifest.write_text(
        json.dumps(
            {
                "schema": j.MANIFEST_SCHEMA,
                "job_id": job,
                "output_path": str(movie),
                "output_sha256": sha,
                "fps": fps,
                "total_frames": total,
            }
        ),
        encoding="utf-8",
    )
    ledger = {
        "schema": j.LEDGER_SCHEMA,
        "job_id": job,
        "state": "completed",
        "plan_sha256": "p",
        "total_segments": len(used),
        "completed_prefix": len(used),
        "segments": segs,
        "assembly": {
            "output_path": str(movie),
            "output_sha256": sha,
            "manifest_path": str(manifest),
            "total_frames": total,
            "fps": fps,
            "segments": [{"segment": i, "frames_used": n} for i, n in enumerate(used)],
        },
    }
    (folder / j.LEDGER).write_text(json.dumps(ledger), encoding="utf-8")
    return folder


def _fp(n: int = 13, fps: float | None = 24.0, tag: str = "a", changed: tuple[int, ...] = ()):
    frames = tuple(("x" if i in changed else tag) + f"{i:031d}" for i in range(n))
    return lambda _path: j.Fingerprint(frames, fps)


def test_the_assembly_is_resolved_from_the_ledger_with_its_joins(tmp_path: Path) -> None:
    folder = _movie_folder(tmp_path)
    found = j.resolve_joined(folder, JOB, expected_frames=13, fingerprinter=_fp())
    assert found["path"].endswith("whole_driver.mp4") and found["join_frames"] == [5, 9]
    assert found["frames"] == 13 and found["fps"] == 24.0 and found["plan_sha256"] == "p"


def test_shuffled_artifacts_and_a_last_segment_decoy_still_give_the_assembly(
    tmp_path: Path,
) -> None:
    folder = _movie_folder(tmp_path)
    last = str(folder / "seg02.mp4")
    first = str(folder / "seg00.mp4")
    raw = {
        "artifacts": [{"primary_path": last}, {"primary_path": str(folder / "whole_driver.mp4")}],
        "video": {"path": first},
    }
    found = j.select_joined(raw, JOB, expected_frames=13, fingerprinter=_fp())
    assert Path(found["path"]).name == "whole_driver.mp4"


def test_a_ledger_that_names_a_segment_as_the_assembly_is_refused(tmp_path: Path) -> None:
    folder = _movie_folder(tmp_path)
    ledger = json.loads((folder / j.LEDGER).read_text(encoding="utf-8"))
    ledger["assembly"]["output_path"] = str(folder / "seg02.mp4")
    (folder / j.LEDGER).write_text(json.dumps(ledger), encoding="utf-8")
    with pytest.raises(j.JoinedRefused, match="segment clip"):
        j.resolve_joined(folder, JOB, fingerprinter=_fp())


def test_missing_changed_or_foreign_files_are_refused(tmp_path: Path) -> None:
    folder = _movie_folder(tmp_path)
    with pytest.raises(j.JoinedRefused, match="belongs to job"):
        j.resolve_joined(folder, "other", fingerprinter=_fp())
    (folder / "whole_driver.mp4").write_bytes(b"changed")
    with pytest.raises(j.JoinedRefused, match="hash"):
        j.resolve_joined(folder, JOB, fingerprinter=_fp())
    (folder / "whole_driver.mp4").unlink()
    with pytest.raises(j.JoinedRefused, match="missing"):
        j.resolve_joined(folder, JOB, fingerprinter=_fp())
    with pytest.raises(j.JoinedRefused, match="not readable"):
        j.resolve_joined(tmp_path / "none", JOB, fingerprinter=_fp())


def test_wrong_counts_and_rates_are_refused(tmp_path: Path) -> None:
    folder = _movie_folder(tmp_path)
    with pytest.raises(j.JoinedRefused, match="expected 14"):
        j.resolve_joined(folder, JOB, expected_frames=14, fingerprinter=_fp())
    with pytest.raises(j.JoinedRefused, match="decodes to 12"):
        j.resolve_joined(folder, JOB, fingerprinter=_fp(12))
    with pytest.raises(j.JoinedRefused, match="decodes at 25"):
        j.resolve_joined(folder, JOB, fingerprinter=_fp(13, 25.0))
    with pytest.raises(j.JoinedRefused, match="could not be decoded"):
        j.resolve_joined(folder, JOB, fingerprinter=lambda _p: None)
    slow = _movie_folder(tmp_path, "f2", fps=25)
    with pytest.raises(j.JoinedRefused, match="frame rate is 25"):
        j.resolve_joined(slow, JOB, fingerprinter=_fp())


def test_two_artifact_folders_or_two_ledgers_are_ambiguous(tmp_path: Path) -> None:
    a, b = _movie_folder(tmp_path, "a"), _movie_folder(tmp_path, "b")
    raw = {
        "artifacts": [{"primary_path": str(a / "seg00.mp4")}, {"primary_path": str(b / "x.mp4")}]
    }
    with pytest.raises(j.JoinedRefused, match="2 artifact folders"):
        j.select_joined(raw, JOB, fingerprinter=_fp())
    with pytest.raises(j.JoinedRefused, match="2 folders"):
        j.folder_of_job(tmp_path, JOB)
    with pytest.raises(j.JoinedRefused, match="0 folders"):
        j.folder_of_job(tmp_path, "nope")


def test_framemd5_gives_frames_and_the_rate() -> None:
    out = b"#tb 0: 1/24\n0, 0, 0, 1, 10, " + b"a" * 32 + b"\n0, 1, 1, 1, 10, " + b"b" * 32 + b"\n"
    got = j.parse_framemd5(out)
    assert len(got.frames) == 2 and got.fps == 24.0


def test_a_pair_needs_a_changed_frame_near_every_join(tmp_path: Path) -> None:
    a = j.resolve_joined(_movie_folder(tmp_path, "a", content=b"A"), JOB, fingerprinter=_fp())
    near = j.resolve_joined(
        _movie_folder(tmp_path, "b", content=b"B"),
        JOB,
        fingerprinter=_fp(changed=(5, 9)),
    )
    assert j.check_pair(a, near) == [1, 2]
    one = j.resolve_joined(
        _movie_folder(tmp_path, "c", content=b"C"), JOB, fingerprinter=_fp(changed=(1,))
    )
    with pytest.raises(j.JoinedRefused, match="no changed frame"):
        j.check_pair(a, one)
    with pytest.raises(j.JoinedRefused, match="same file"):
        j.check_pair(a, a)


def test_run_jobs_records_the_assembly_and_drops_an_unproven_clip(tmp_path: Path) -> None:
    folder = _movie_folder(tmp_path)
    entry: dict[str, Any] = {"video_path": str(folder / "seg00.mp4"), "status": "completed"}
    raw = {"artifacts": [{"primary_path": str(folder / "seg00.mp4")}]}
    run_mod.adopt_joined(
        entry, raw, JOB, lambda r, jid: j.select_joined(r, jid, fingerprinter=_fp())
    )
    assert entry["video_path"].endswith("whole_driver.mp4")
    assert entry["first_artifact_path"].endswith("seg00.mp4") and "frame_md5" not in entry["joined"]
    bad: dict[str, Any] = {"video_path": str(folder / "seg00.mp4")}
    run_mod.adopt_joined(bad, raw, "other", lambda r, jid: j.select_joined(r, jid))
    assert bad["video_path"] is None and "belongs to job" in bad["joined_error"]


def test_recover_builds_a_record_and_refuses_a_missing_job(tmp_path: Path) -> None:
    root = tmp_path / "out"
    root.mkdir()
    _movie_folder(root, "x0", job="j0", content=b"0")
    _movie_folder(root, "x4", job="j4", content=b"4")
    record = {
        "jobs": {
            "c__blend_0": {"status": "completed", "job_id": "j0", "video_path": "seg"},
            "c__blend_4": {"status": "completed", "job_id": "j4", "video_path": "seg"},
        }
    }
    fp = {"j0": _fp(), "j4": _fp(changed=(5, 9))}

    def per_file(path: Path) -> j.Fingerprint | None:
        return fp["j0" if "x0" in str(path) else "j4"](path)

    got = j.recover(record, root, {"c": 13}, fingerprinter=per_file)
    assert got["jobs"]["c__blend_4"]["video_path"].endswith("whole_driver.mp4")
    assert got["join_changes"] == {"c": [1, 2]}
    del record["jobs"]["c__blend_4"]
    with pytest.raises(j.JoinedRefused, match="no completed job"):
        j.recover(record, root, {"c": 13}, fingerprinter=per_file)
