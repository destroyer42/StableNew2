"""The joined movie of a whole-driver job: found from the sequence ledger, verified, never guessed.

A whole-driver job (blend 0 or 4) writes its segment clips and, last, one assembled movie (``whole_driver.mp4``).  The
sequence ledger (``sequence_state.json``) names that assembly and carries its SHA-256, frame count and rate; the assembly
manifest repeats them.  The acceptance capture lists artifacts in the order the runner gave them, so "the first artifact"
can be a segment: the first ANIM-LONG whole-driver sitting rated segment clips.  Everything here picks the assembly by its
ledger entry and refuses anything that does not agree: a segment, a changed or missing file, a wrong frame count or rate,
a ledger of another job, or more than one candidate folder.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LEDGER = "sequence_state.json"
LEDGER_SCHEMA = "stablenew.video_sequence_ledger.v1"
MANIFEST_SCHEMA = "stablenew.movie_assembly_manifest.v1"
FPS = 24.0
#: Frames either side of a join in which at least one picture must differ between the two blend arms.
JOIN_WINDOW = 4


class JoinedRefused(Exception):
    """The joined movie of a job could not be proven; the message says what disagreed."""


@dataclass(frozen=True, slots=True)
class Fingerprint:
    """Every decoded frame's MD5 and the frame rate the container reports (``None`` when it cannot be read)."""

    frames: tuple[str, ...]
    fps: float | None


Fingerprinter = Callable[[Path], Fingerprint | None]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def parse_framemd5(stdout: bytes) -> Fingerprint:
    """Frame MD5s and the rate from ``-f framemd5`` output (``#tb 0: 1/24`` and each line's duration)."""

    frames: list[str] = []
    base: tuple[int, int] | None = None
    duration: int | None = None
    for raw in stdout.decode("utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line.startswith("#tb"):
            try:
                num, den = line.rsplit(":", 1)[-1].strip().split("/")
                base = (int(num), int(den))
            except ValueError:
                base = None
            continue
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split(",")]
        digest = parts[-1].lower()
        if len(digest) == 32 and all(char in "0123456789abcdef" for char in digest):
            frames.append(digest)
            if duration is None and len(parts) >= 4 and parts[3].isdigit():
                duration = int(parts[3])
    fps = None
    if base and duration and base[0] > 0:
        fps = base[1] / (base[0] * duration)
    return Fingerprint(tuple(frames), fps)


def fingerprint(path: Path) -> Fingerprint | None:
    """Decode ``path`` with FFmpeg (CPU) and fingerprint each frame; ``None`` when FFmpeg cannot be run."""

    from src.pipeline.video import resolve_ffmpeg_executable
    from src.video.motion_source_preparation import build_file_md5_command

    executable = resolve_ffmpeg_executable()
    if executable is None:
        return None
    command = build_file_md5_command(executable, path, "rgb24")
    try:
        out = subprocess.run(command, capture_output=True, check=True, timeout=600).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    result = parse_framemd5(out)
    return result if result.frames else None


def _load(path: Path, what: str) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise JoinedRefused(f"{what} {path} is not readable: {error}") from error
    if not isinstance(data, dict):
        raise JoinedRefused(f"{what} {path} is not an object")
    return data


def _same(a: Any, b: Any) -> bool:
    try:
        return Path(str(a)).resolve() == Path(str(b)).resolve()
    except OSError:
        return False


def resolve_joined(
    folder: Path,
    job_id: str,
    *,
    expected_frames: int | None = None,
    expected_fps: float = FPS,
    fingerprinter: Fingerprinter = fingerprint,
) -> dict[str, Any]:
    """The verified evidence of the joined movie in ``folder`` for ``job_id``; raises ``JoinedRefused`` otherwise.

    ``expected_frames`` is the owner's count for the case; when ``None`` the ledger's own total must still agree with the
    decoded movie."""

    folder = Path(folder)
    ledger = _load(folder / LEDGER, "ledger")
    if ledger.get("schema") != LEDGER_SCHEMA:
        raise JoinedRefused(f"{folder / LEDGER}: unexpected schema {ledger.get('schema')!r}")
    if ledger.get("job_id") != job_id:
        raise JoinedRefused(
            f"{folder}: ledger belongs to job {ledger.get('job_id')!r}, not {job_id!r}"
        )
    segments = ledger.get("segments") or []
    total = ledger.get("total_segments")
    if (
        ledger.get("state") != "completed"
        or not segments
        or total != len(segments)
        or ledger.get("completed_prefix") != total
    ):
        raise JoinedRefused(f"{folder}: the sequence did not complete all its segments")
    assembly = ledger.get("assembly")
    if not isinstance(assembly, dict) or not assembly.get("output_path"):
        raise JoinedRefused(f"{folder}: the ledger names no assembled movie")
    movie = Path(str(assembly["output_path"]))
    if movie.parent.resolve() != folder.resolve():
        raise JoinedRefused(f"{movie} is outside the job folder {folder}")
    segment_paths = [str((s.get("clip") or {}).get("path", "")) for s in segments]
    if any(_same(movie, path) for path in segment_paths if path):
        raise JoinedRefused(f"{movie} is a segment clip, not the assembly")
    if not movie.is_file():
        raise JoinedRefused(f"{movie} is missing")
    actual = sha256_of(movie)
    if actual != assembly.get("output_sha256"):
        raise JoinedRefused(f"{movie} no longer matches the ledger's hash (changed or stale)")

    manifest_path = Path(str(assembly.get("manifest_path") or ""))
    manifest = _load(manifest_path, "assembly manifest")
    if manifest.get("schema") != MANIFEST_SCHEMA or manifest.get("job_id") != job_id:
        raise JoinedRefused(f"{manifest_path} is not job {job_id}'s assembly manifest")
    if not _same(manifest.get("output_path"), movie) or manifest.get("output_sha256") != actual:
        raise JoinedRefused(
            f"{manifest_path} disagrees with the ledger about the movie or its hash"
        )

    used = [int(s.get("frames_used", 0)) for s in assembly.get("segments") or []]
    claimed = int(assembly.get("total_frames") or 0)
    if (
        len(used) != len(segments)
        or sum(used) != claimed
        or manifest.get("total_frames") != claimed
    ):
        raise JoinedRefused(
            f"{folder}: the segment frame counts do not add up to the assembly's total"
        )
    if expected_frames is not None and claimed != expected_frames:
        raise JoinedRefused(f"{movie}: ledger says {claimed} frames, expected {expected_frames}")
    for source, rate in (("ledger", assembly.get("fps")), ("manifest", manifest.get("fps"))):
        if rate is None or abs(float(rate) - expected_fps) > 1e-6:
            raise JoinedRefused(
                f"{movie}: the {source} frame rate is {rate}, expected {expected_fps:g}"
            )

    decoded = fingerprinter(movie)
    if decoded is None:
        raise JoinedRefused(f"{movie} could not be decoded")
    if len(decoded.frames) != claimed:
        raise JoinedRefused(
            f"{movie} decodes to {len(decoded.frames)} frames, ledger says {claimed}"
        )
    if decoded.fps is None or abs(decoded.fps - expected_fps) > 1e-3:
        raise JoinedRefused(f"{movie} decodes at {decoded.fps} fps, expected {expected_fps:g}")

    joins = []
    position = 0
    for count in used[:-1]:
        position += count
        joins.append(position)  # the first frame of the next segment
    return {
        "job_id": job_id,
        "plan_sha256": ledger.get("plan_sha256"),
        "sequence_id": ledger.get("sequence_id"),
        "ledger": str(folder / LEDGER),
        "manifest": str(manifest_path),
        "path": str(movie),
        "sha256": actual,
        "frames": len(decoded.frames),
        "fps": decoded.fps,
        "segment_frames_used": used,
        "join_frames": joins,
        "frames_digest": hashlib.sha256("\n".join(decoded.frames).encode("ascii")).hexdigest(),
        "frame_md5": list(decoded.frames),
    }


def candidate_folders(paths: Iterable[Any]) -> list[Path]:
    """The distinct folders of the artifact paths of one job (a segment and the assembly share one)."""

    seen: dict[str, Path] = {}
    for path in paths:
        if path:
            parent = Path(str(path)).parent
            seen[str(parent.resolve())] = parent
    return list(seen.values())


def folder_of_job(root: Path, job_id: str) -> Path:
    """The one folder under ``root`` whose ledger is job ``job_id``'s; none or several is a refusal."""

    found = []
    for ledger in Path(root).glob(f"*/{LEDGER}"):
        try:
            data = json.loads(ledger.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("job_id") == job_id:
            found.append(ledger.parent)
    if len(found) != 1:
        raise JoinedRefused(f"{len(found)} folders under {root} hold a ledger for job {job_id}")
    return found[0]


def select_joined(
    raw: Mapping[str, Any],
    job_id: str,
    *,
    expected_frames: int | None = None,
    fingerprinter: Fingerprinter = fingerprint,
) -> dict[str, Any]:
    """The joined movie of a finished whole-driver job from the capture record ``raw`` (never "the first artifact").

    The folder is the one every listed artifact lives in; two folders is ambiguous and refused."""

    paths = [a.get("primary_path") for a in raw.get("artifacts") or []]
    paths.append((raw.get("video") or {}).get("path"))
    folders = candidate_folders(paths)
    if len(folders) != 1:
        raise JoinedRefused(
            f"job {job_id}: {len(folders)} artifact folders, cannot tell which is the job's"
        )
    return resolve_joined(
        folders[0], job_id, expected_frames=expected_frames, fingerprinter=fingerprinter
    )


# ------------------------------------------------------------------ pairs and the recovered record


def join_changes(
    a: Mapping[str, Any], b: Mapping[str, Any], window: int = JOIN_WINDOW
) -> list[int]:
    """Per join, how many frames within ``window`` of it differ between two resolved movies (same case, other blend)."""

    if a["join_frames"] != b["join_frames"] or a["frames"] != b["frames"]:
        raise JoinedRefused("the two movies do not share their frame count and join positions")
    fa, fb = a["frame_md5"], b["frame_md5"]
    changes = []
    for join in a["join_frames"]:
        lo, hi = max(0, join - window), min(len(fa), join + window)
        changes.append(sum(1 for i in range(lo, hi) if fa[i] != fb[i]))
    return changes


def check_pair(a: Mapping[str, Any], b: Mapping[str, Any], window: int = JOIN_WINDOW) -> list[int]:
    """``join_changes`` that refuses identical movies or a join where nothing differs."""

    if a["sha256"] == b["sha256"]:
        raise JoinedRefused("the two arms are the same file")
    changes = join_changes(a, b, window)
    if not changes or min(changes) == 0:
        raise JoinedRefused(f"no changed frame near every join (changes per join: {changes})")
    return changes


def recover(
    run_record: Mapping[str, Any],
    output_root: Path,
    expected: Mapping[str, int],
    *,
    arms: Sequence[str] = ("blend_0", "blend_4"),
    fingerprinter: Fingerprinter = fingerprint,
) -> dict[str, Any]:
    """A record shaped like ``run.json`` whose ``video_path`` is the verified joined movie, for the sitting builder.

    Every (case, arm) in ``expected`` must resolve and every case's pair must differ near each join; the first failure
    raises ``JoinedRefused``.  ``frame_md5`` is dropped from the stored evidence (the digest stays)."""

    jobs: dict[str, Any] = {}
    resolved: dict[str, dict[str, dict[str, Any]]] = {}
    for case_id, frames in expected.items():
        for arm in arms:
            key = f"{case_id}__{arm}"
            entry = (run_record.get("jobs") or {}).get(key)
            if not entry or entry.get("status") != "completed" or not entry.get("job_id"):
                raise JoinedRefused(f"{key}: no completed job in the run record")
            folder = folder_of_job(output_root, str(entry["job_id"]))
            evidence = resolve_joined(
                folder, str(entry["job_id"]), expected_frames=frames, fingerprinter=fingerprinter
            )
            resolved.setdefault(case_id, {})[arm] = evidence
            jobs[key] = {
                "job": key,
                "case_id": case_id,
                "arm_id": arm,
                "job_id": entry["job_id"],
                "status": "completed",
                "video_path": evidence["path"],
                "video_sha256": evidence["sha256"],
                "frames_digest": evidence["frames_digest"],
                "joined": {k: v for k, v in evidence.items() if k != "frame_md5"},
                "replaced_first_artifact": entry.get("video_path"),
            }
    pairs = {}
    for case_id, by_arm in resolved.items():
        pairs[case_id] = check_pair(by_arm[arms[0]], by_arm[arms[1]])
    return {"jobs": jobs, "join_changes": pairs, "source": "anim-long-recover"}


__all__ = [
    "FPS",
    "JOIN_WINDOW",
    "Fingerprint",
    "JoinedRefused",
    "candidate_folders",
    "check_pair",
    "fingerprint",
    "folder_of_job",
    "join_changes",
    "parse_framemd5",
    "recover",
    "resolve_joined",
    "select_joined",
    "sha256_of",
]
