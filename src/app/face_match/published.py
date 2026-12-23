"""The newest files sent to the phone, read from the gateway sync's ledger without touching it."""

from __future__ import annotations

import sqlite3
from pathlib import Path

_NEWEST = (
    "SELECT published.sha256, COALESCE(public_digest.file_sha256, published.sha256), published.rel_path"
    " FROM published LEFT JOIN public_digest"
    " ON public_digest.library_id = published.library_id"
    " AND public_digest.public_sha256 = published.sha256"
    " WHERE published.state = 'published' ORDER BY published.at DESC LIMIT ?"
)


def newest_files(path: Path, limit: int) -> list[tuple[str, str, str]]:
    """``(sha256 sent, the PC file's sha256, rel_path)`` newest first; none without a readable ledger."""

    try:
        if not path.is_file():
            return []
        connection = sqlite3.connect(
            f"file:{path.resolve().as_posix()}?mode=ro", uri=True, timeout=2.0
        )
        try:
            rows = connection.execute(_NEWEST, (limit,)).fetchall()
        finally:
            connection.close()
    except (OSError, sqlite3.Error):
        return []
    return [(str(row[0]), str(row[1]), str(row[2])) for row in rows]
