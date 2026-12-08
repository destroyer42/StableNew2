"""A damaged ``held_batches`` setting still fails open, but never silently (IG-1 review follow-up)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from src.queue.idle_batch_eligibility import HELD_BATCHES_SETTING, held_batches_from_setting
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository

ELIGIBILITY_LOGGER = "src.queue.idle_batch_eligibility"


@pytest.fixture
def repository(tmp_path: Path):
    repo = JobRepository(tmp_path / "queue.db")
    yield repo
    repo.close()


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == ELIGIBILITY_LOGGER and record.levelno == logging.WARNING
    ]


@pytest.mark.parametrize(
    ("stored", "type_name"),
    [
        ("video_workflow:b1", "str"),
        ({"video_workflow:b1": True}, "dict"),
        (7, "int"),
        (True, "bool"),
    ],
)
def test_a_non_list_setting_holds_nothing_and_names_the_type(repository, caplog, stored, type_name):
    repository.set_setting(HELD_BATCHES_SETTING, stored)

    with caplog.at_level(logging.WARNING):
        queue = JobQueue(repository=repository)

    assert queue.held_batches() == ()
    (message,) = warnings_of(caplog)
    assert HELD_BATCHES_SETTING in message and f"is a {type_name}," in message


def test_non_string_entries_are_dropped_by_name_and_the_good_tokens_stay(repository, caplog):
    repository.set_setting(HELD_BATCHES_SETTING, ["video_workflow:b1", 5, None, "", ["x"]])

    with caplog.at_level(logging.WARNING):
        queue = JobQueue(repository=repository)

    assert queue.held_batches() == ("video_workflow:b1",)
    (message,) = warnings_of(caplog)
    assert "(NoneType, int, list, str)" in message


def test_bad_json_holds_nothing_and_the_log_names_the_setting(repository, caplog):
    repository.set_setting(HELD_BATCHES_SETTING, [])
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE repository_metadata SET value = ? WHERE key = ?",
            ('["video_workflow:b1"', HELD_BATCHES_SETTING),
        )

    with caplog.at_level(logging.WARNING):
        queue = JobQueue(repository=repository)

    assert queue.held_batches() == ()
    assert any(
        record.levelno >= logging.WARNING
        and f"setting:{HELD_BATCHES_SETTING}" in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize("stored", [None, [], ["video_workflow:b1"]])
def test_a_missing_or_good_setting_is_quiet(caplog, stored):
    with caplog.at_level(logging.WARNING):
        held_batches_from_setting(stored)

    assert warnings_of(caplog) == []
