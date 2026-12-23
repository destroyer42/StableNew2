"""What reading other parts' files, settings and jobs can raise. The face match is extra: it then stays silent."""

from __future__ import annotations

import csv
import sqlite3
import subprocess

EXPECTED = (
    OSError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    RuntimeError,  # also no managed Forge, and a child that could not be contained
    ImportError,
    EOFError,
    csv.Error,
    sqlite3.Error,
    subprocess.SubprocessError,
)

__all__ = ["EXPECTED"]
