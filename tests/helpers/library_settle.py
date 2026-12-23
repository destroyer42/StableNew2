"""Publish pictures a test has just made without waiting for them to settle.

The Output Library holds a newly written file back until it has stopped changing (0.8 seconds, looked at once a
second). A test that wrote the file itself waits more than a second per test for that and checks nothing by it.
``test_publish_sends_manifests_and_media_without_any_path`` still publishes with the real wait.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

from src.app import site_library_reconcile, site_output_library


@contextmanager
def settled_at_once() -> Iterator[None]:
    with (
        patch.object(site_library_reconcile, "_SETTLE_NS", 0),
        patch.object(site_output_library, "_POLL_SECONDS", 0.02),
    ):
        yield
