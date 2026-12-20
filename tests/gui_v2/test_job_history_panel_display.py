"""Tests for JobHistoryPanelV2 display enhancements (model, seed, duration)."""

import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock

from src.gui.job_history_panel_v2 import JobHistoryPanelV2
from src.queue.job_history_store import JobHistoryEntry, JobStatus
from tests.gui_v2.tk_test_utils import get_shared_tk_root


class TestJobHistoryPanelDisplay(unittest.TestCase):
    """Test job history panel display with model, seed, and duration columns."""

    def setUp(self) -> None:
        """Set up test fixtures."""
        self.root = get_shared_tk_root()
        if not self.root:
            self.skipTest("Tk not available")
        self.controller = Mock()
        self.panel = JobHistoryPanelV2(self.root, controller=self.controller)

    def tearDown(self) -> None:
        """Clean up test fixtures."""
        if hasattr(self, "panel") and self.panel.winfo_exists():
            self.panel.destroy()  # a failure here is a real leak, not noise

    def test_columns_are_the_redesigned_set(self) -> None:
        """Completed, Type, Model, Size, Output, Duration, Status, Name; no empty-by-design columns."""
        columns = list(self.panel.history_tree["columns"])
        assert columns == [
            "time",
            "type",
            "model",
            "size",
            "output",
            "duration",
            "status",
            "name",
        ]
        for dropped in ("row", "v", "b", "seed", "pack", "images"):
            assert dropped not in columns

    def test_extract_model_from_snapshot(self) -> None:
        """Test extracting model from NJR snapshot."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            snapshot={
                "normalized_job": {
                    "base_model": "epicrealismXL_v5",
                }
            },
        )

        model = self.panel._extract_model(entry)

        assert "epicrealismXL" in model  # May be truncated
        assert model != "-"

    def test_extract_model_fallback_to_result(self) -> None:
        """Test model extraction falls back to result when snapshot missing."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            result={"model": "sd_xl_base_1.0"},
        )

        model = self.panel._extract_model(entry)

        assert "sd_xl_base" in model
        assert model != "-"

    def test_extract_model_missing_returns_dash(self) -> None:
        """Test model extraction returns '-' when data missing."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
        )

        model = self.panel._extract_model(entry)

        assert model == "-"

    def test_extract_seed_from_result(self) -> None:
        """Test extracting actual seed from result."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            result={"actual_seed": 123456789},
        )

        seed = self.panel._extract_seed(entry)

        assert seed == "123456789"

    def test_extract_seed_random_display(self) -> None:
        """Test seed displays 'Random' for -1 seed."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            snapshot={
                "normalized_job": {
                    "seed": -1,
                }
            },
        )

        seed = self.panel._extract_seed(entry)

        assert seed == "Random"

    def test_extract_seed_from_snapshot(self) -> None:
        """Test extracting seed from NJR snapshot."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            snapshot={
                "normalized_job": {
                    "seed": 987654321,
                }
            },
        )

        seed = self.panel._extract_seed(entry)

        assert seed == "987654321"

    def test_ensure_duration_from_duration_ms(self) -> None:
        """Test duration uses pre-calculated duration_ms."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            duration_ms=120000,  # 2 minutes
        )

        duration = self.panel._ensure_duration(entry)

        assert duration == "2m 0s"

    def test_ensure_duration_from_timestamps(self) -> None:
        """Test duration calculates from timestamps when duration_ms missing."""
        now = datetime.now()
        start = now - timedelta(seconds=75)

        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=start,
            started_at=start,
            completed_at=now,
            status=JobStatus.COMPLETED,
        )

        duration = self.panel._ensure_duration(entry)

        # Should be around 1m 15s
        assert "1m" in duration or "75s" in duration
        assert duration != "-"

    def test_ensure_duration_missing_returns_dash(self) -> None:
        """Test duration returns '-' when data missing."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
        )

        duration = self.panel._ensure_duration(entry)

        assert duration == "-"

    def test_entry_values_returns_all_columns(self) -> None:
        """Test _entry_values returns tuple with all visible columns."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            snapshot={
                "normalized_job": {
                    "base_model": "test_model",
                    "seed": 12345,
                }
            },
            duration_ms=30000,
        )

        values = self.panel._entry_values(entry)

        assert len(values) == 8
        assert isinstance(values, tuple)
        # Verify all fields are strings
        assert all(isinstance(v, str) for v in values)

    def test_old_entries_display_without_error(self) -> None:
        """Test old entries without new fields display correctly."""
        # Simulate old entry without snapshot or result
        entry = JobHistoryEntry(
            job_id="old-job",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            payload_summary="Old job without NJR snapshot",
        )

        values = self.panel._entry_values(entry)

        # Should not raise error and return all visible columns
        assert len(values) == 8
        # Model and seed should show '-'
        assert values[2] == "-"  # model
        assert values[3] == "-"  # size

    def test_extract_full_model_for_tooltip(self) -> None:
        """Test extracting full model name for tooltip."""
        entry = JobHistoryEntry(
            job_id="test-123",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            snapshot={
                "normalized_job": {
                    "base_model": "very_long_model_name_that_would_be_truncated_in_column",
                }
            },
        )

        full_model = self.panel._extract_full_model(entry)

        assert full_model == "very_long_model_name_that_would_be_truncated_in_column"
        assert len(full_model) > 18  # Would be truncated in display

    def test_format_duration_ms_various_times(self) -> None:
        """Test duration formatting for various time spans."""
        # Test seconds
        assert self.panel._format_duration_ms(5000) == "5s"

        # Test minutes
        assert self.panel._format_duration_ms(90000) == "1m 30s"

        # Test hours
        assert self.panel._format_duration_ms(7260000) == "2h 1m"

    def test_populate_history_with_new_columns(self) -> None:
        """Test populating history panel with entries containing new columns."""
        entries = [
            JobHistoryEntry(
                job_id="job-1",
                created_at=datetime.now(),
                status=JobStatus.COMPLETED,
                snapshot={
                    "normalized_job": {
                        "base_model": "test_model_1",
                        "seed": 111,
                    }
                },
                duration_ms=15000,
            ),
            JobHistoryEntry(
                job_id="job-2",
                created_at=datetime.now(),
                status=JobStatus.COMPLETED,
                snapshot={
                    "normalized_job": {
                        "base_model": "test_model_2",
                        "seed": 222,
                    }
                },
                duration_ms=25000,
            ),
        ]

        self.panel._populate_history(entries)

        # Verify entries were added
        children = self.panel.history_tree.get_children()
        assert len(children) == 2

        # Verify first entry has correct number of columns
        values = self.panel.history_tree.item(children[0])["values"]
        assert len(values) == 8

    def test_populate_history_skips_tree_rebuild_when_rows_are_unchanged(self) -> None:
        entries = [
            JobHistoryEntry(
                job_id="job-1",
                created_at=datetime.now(),
                status=JobStatus.COMPLETED,
                snapshot={
                    "normalized_job": {
                        "base_model": "test_model_1",
                        "seed": 111,
                    }
                },
                duration_ms=15000,
            )
        ]

        self.panel._populate_history(entries)

        delete_calls: list[tuple[object, ...]] = []
        insert_calls: list[tuple[object, ...]] = []
        original_delete = self.panel.history_tree.delete
        original_insert = self.panel.history_tree.insert

        def _tracked_delete(*args):
            delete_calls.append(args)
            return original_delete(*args)

        def _tracked_insert(*args, **kwargs):
            insert_calls.append(args)
            return original_insert(*args, **kwargs)

        self.panel.history_tree.delete = _tracked_delete  # type: ignore[assignment]
        self.panel.history_tree.insert = _tracked_insert  # type: ignore[assignment]
        self.panel._populate_history(list(entries))

        assert delete_calls == []
        assert insert_calls == []

    def test_extract_image_count_prefers_canonical_video_artifact_count(self) -> None:
        """Canonical video artifact count should drive the Images column."""
        entry = JobHistoryEntry(
            job_id="video-job",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            result={
                "metadata": {
                    "animatediff_artifact": {
                        "count": 1,
                        "primary_path": "output/run-1/clip.mp4",
                        "output_paths": ["output/run-1/clip.mp4"],
                        "artifacts": [
                            {
                                "schema": "stablenew.artifact.v2.6",
                                "artifact_type": "video",
                                "primary_path": "output/run-1/clip.mp4",
                                "output_paths": ["output/run-1/clip.mp4"],
                            }
                        ],
                    }
                }
            },
        )

        assert self.panel._extract_image_count(entry) == "1"

    def test_extract_output_folder_prefers_canonical_artifact_path(self) -> None:
        """Output folder display should derive from the canonical primary artifact path."""
        entry = JobHistoryEntry(
            job_id="video-job",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            result={
                "metadata": {
                    "animatediff_artifact": {
                        "count": 1,
                        "primary_path": "output/run-2/clip.mp4",
                        "output_paths": ["output/run-2/clip.mp4"],
                        "artifacts": [
                            {
                                "schema": "stablenew.artifact.v2.6",
                                "artifact_type": "video",
                                "primary_path": "output/run-2/clip.mp4",
                                "output_paths": ["output/run-2/clip.mp4"],
                            }
                        ],
                    }
                }
            },
        )

        assert self.panel._extract_output_folder(entry) == "run-2"

    def test_failed_job_reason_is_shown_bounded_and_only_for_failures(self) -> None:
        """GP832-F1: the recorded failure reason is what the Status tooltip offers an operator."""
        reason = "Checkpoint mismatch: the selected model is not active.  " + "x" * 600
        failed = JobHistoryEntry(
            job_id="f-1",
            created_at=datetime.now(),
            status=JobStatus.FAILED,
            error_message=reason,
            result={"success": False, "error": reason},
        )
        from_result = JobHistoryEntry(
            job_id="f-2",
            created_at=datetime.now(),
            status=JobStatus.FAILED,
            result={"success": False, "error": "sampler exploded"},
        )
        done = JobHistoryEntry(
            job_id="ok-1",
            created_at=datetime.now(),
            status=JobStatus.COMPLETED,
            error_message="stale",
        )

        text = self.panel._extract_failure_reason(failed)

        assert text.startswith("Checkpoint mismatch: the selected model is not active. ")
        assert len(text) <= 400
        assert self.panel._extract_failure_reason(from_result) == "sampler exploded"
        assert self.panel._extract_failure_reason(done) == ""


if __name__ == "__main__":
    unittest.main()
