"""Contract tests for app_controller_services seams.

These tests lock the behavior of extracted service modules so that further
decomposition of AppController does not inadvertently change semantics.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.controller.app_controller_services.learning_completion_router import (
    build_learning_completion_handler,
    route_job_completion_to_learning,
)


class TestRoutJobCompletionToLearning:
    """route_job_completion_to_learning contract."""

    def test_no_op_when_main_window_is_none(self, caplog: pytest.LogCaptureFixture):
        """Must not raise or log when main_window is None."""
        assert route_job_completion_to_learning(None, object(), {}) is None
        assert caplog.records == []

    def test_no_op_when_learning_tab_missing(self):
        """Nothing is delivered when main_window has no learning_tab, not even to a window-level controller."""
        controller = MagicMock()
        mw = SimpleNamespace(learning_controller=controller, controller=controller)
        route_job_completion_to_learning(mw, object(), {})
        controller.on_job_completed_callback.assert_not_called()

    def test_no_op_when_controller_missing(self):
        """Nothing is delivered when learning_tab has no controller attribute, not even to the tab itself."""
        tab = MagicMock(spec=["on_job_completed_callback"])
        mw = MagicMock(learning_tab=tab)
        route_job_completion_to_learning(mw, object(), {})
        tab.on_job_completed_callback.assert_not_called()

    def test_calls_on_job_completed_callback(self):
        """Must call on_job_completed_callback(job, result) when present."""
        job = MagicMock()
        result = {"status": "ok"}
        callback = MagicMock()
        controller = MagicMock(on_job_completed_callback=callback)
        tab = MagicMock(learning_controller=controller)
        mw = MagicMock(learning_tab=tab)

        route_job_completion_to_learning(mw, job, result)

        callback.assert_called_once_with(job, result)

    def test_falls_back_to_controller_attribute(self):
        """Must fall back to .controller when .learning_controller is absent."""
        job = MagicMock()
        result = {"status": "ok"}
        callback = MagicMock()
        controller = MagicMock(on_job_completed_callback=callback)
        # learning_controller is intentionally absent
        tab = MagicMock(spec=["controller"])
        tab.controller = controller
        mw = MagicMock(learning_tab=tab)

        route_job_completion_to_learning(mw, job, result)

        callback.assert_called_once_with(job, result)

    def test_callback_that_is_not_callable_is_logged_not_raised(
        self, caplog: pytest.LogCaptureFixture
    ):
        """The port check only looks for the attribute, so the failed call is caught and logged."""
        controller = MagicMock(on_job_completed_callback="not-callable")
        tab = MagicMock(learning_controller=controller)
        mw = MagicMock(learning_tab=tab)
        route_job_completion_to_learning(mw, object(), {})
        [record] = caplog.records
        assert record.levelno == logging.ERROR
        assert record.exc_info is not None and record.exc_info[0] is TypeError

    def test_swallows_callback_exception(self, caplog: pytest.LogCaptureFixture):
        """Exceptions inside the callback must be caught, not propagated."""

        def bad_callback(job, result):
            raise RuntimeError("boom")

        controller = MagicMock(on_job_completed_callback=bad_callback)
        tab = MagicMock(learning_controller=controller)
        mw = MagicMock(learning_tab=tab)
        # Should not raise
        route_job_completion_to_learning(mw, object(), {})
        [record] = caplog.records
        assert record.exc_info is not None and str(record.exc_info[1]) == "boom"


class TestBuildLearningCompletionHandler:
    """build_learning_completion_handler contract."""

    def test_returns_callable(self):
        handler = build_learning_completion_handler(lambda: None)
        assert callable(handler)

    def test_handler_calls_get_main_window_on_each_call(self):
        """get_main_window must be called fresh for every handler invocation."""
        calls = []
        mw = MagicMock(spec=[])  # no learning_tab → no-op delivery

        def get_mw():
            calls.append(1)
            return mw

        handler = build_learning_completion_handler(get_mw)
        handler(object(), {})
        handler(object(), {})
        assert len(calls) == 2

    def test_handler_delivers_to_callback(self):
        """Handler built from a live window must deliver job+result."""
        callback = MagicMock()
        controller = MagicMock(on_job_completed_callback=callback)
        tab = MagicMock(learning_controller=controller)
        mw = MagicMock(learning_tab=tab)

        handler = build_learning_completion_handler(lambda: mw)
        job = MagicMock()
        result = {"x": 1}
        handler(job, result)

        callback.assert_called_once_with(job, result)
