"""A recorded warning must not keep the resource it is about open for the rest of the test run."""

from __future__ import annotations

import gc
import os
import sys
import warnings
import weakref

import pluggy
import pytest
from _pytest import hookspec

from tests.helpers import descriptor_hygiene


class _Resource:
    pass


@pytest.mark.parametrize("with_hygiene", [False, True])
def test_a_recorded_warning_lets_go_of_its_resource(with_hygiene: bool) -> None:
    """Without the hook pytest's own warning history holds the resource, which is what filled the coverage shards."""

    manager = pluggy.PluginManager("pytest")
    manager.add_hookspecs(hookspec)
    if with_hygiene:
        manager.register(descriptor_hygiene)
    resource = _Resource()
    gone = weakref.ref(resource)
    message = warnings.WarningMessage(
        ResourceWarning("unclosed"), ResourceWarning, "x.py", 1, source=resource
    )
    manager.hook.pytest_warning_recorded.call_historic(
        kwargs={"warning_message": message, "when": "runtest", "nodeid": "", "location": None}
    )
    del resource, message
    gc.collect()

    assert (gone() is None) is with_hygiene


@pytest.mark.skipif(sys.platform != "linux", reason="counts /proc/self/fd")
def test_the_limit_names_files_that_are_still_open() -> None:
    assert descriptor_hygiene.too_many_descriptors(len(os.listdir("/proc/self/fd")) + 50) == ""
    with open(__file__, encoding="utf-8") as handle:
        # The message lists the highest numbers, and files left by earlier tests may hold those: go above them all.
        highest = max(int(name) for name in os.listdir("/proc/self/fd")) + 1
        os.dup2(handle.fileno(), highest)
        try:
            assert os.path.basename(__file__) in descriptor_hygiene.too_many_descriptors(1)
        finally:
            os.close(highest)
