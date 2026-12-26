"""The first two writers of a new registry lock file must wait for each other, not fail."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.assets.cache_lock import registry_cache_lock


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses a write to a locked byte")
def test_a_writer_waits_when_another_holds_the_lock_on_a_new_empty_file(tmp_path: Path) -> None:
    import msvcrt

    cache = tmp_path / "registry.json"
    asked: list[bool] = []

    def cancelled() -> bool:  # gives up on the second look, after one refused attempt
        asked.append(True)
        return len(asked) > 1

    with (tmp_path / "registry.json.lock").open("a+b") as holder:
        msvcrt.locking(holder.fileno(), msvcrt.LK_NBLCK, 1)  # the file is still empty
        try:
            with pytest.raises(InterruptedError), registry_cache_lock(cache, cancelled=cancelled):
                pytest.fail("entered while the lock was held")
        finally:
            holder.seek(0)
            msvcrt.locking(holder.fileno(), msvcrt.LK_UNLCK, 1)
    with registry_cache_lock(cache):
        pass
