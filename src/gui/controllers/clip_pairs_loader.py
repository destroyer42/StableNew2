"""LEARN-PAIR P1c: compose the read-only sources of the Clip pairs pane. Blocking; run it on a worker.

Beside ``keep_rates_loader``. It opens the job repository ``mode=ro`` (``RepositorySources``), reads the evidence file
and the picture files for reading only, and writes nothing. Without a repository file the report is empty and says so.
"""

from __future__ import annotations

from pathlib import Path

from src.learning.clip_pair_sources import RepositorySources
from src.learning.clip_pair_summary import read_verdicts
from src.learning.clip_pair_tables import ClipPairReport, build_clip_pair_report
from src.learning.clip_pairs import join_clip
from src.learning.decision_rates import read_current_decisions
from src.review.clip_review import read_clip_reviews


def load_clip_pair_report(
    records_path: Path, repository_path: Path | None, app_root: Path
) -> ClipPairReport:
    """The pane's report. A missing repository or evidence file gives an empty report, never an error."""

    if repository_path is None or not Path(repository_path).is_file():
        return ClipPairReport()
    records = Path(records_path)
    decisions = read_current_decisions(records)
    verdicts = read_verdicts(records)
    ratings = read_clip_reviews(records).values()
    with RepositorySources(repository_path, app_root=app_root, decisions=decisions) as sources:
        pairs = [
            join_clip(job_id, snapshot, sources) for job_id, snapshot in sources.clip_snapshots()
        ]
    return build_clip_pair_report(pairs, verdicts, ratings)
