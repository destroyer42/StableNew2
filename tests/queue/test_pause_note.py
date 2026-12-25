"""Who paused the queue and since when: kept with the pause, across a restart, and dropped by the resume."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from src.queue import pause_note
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository


def _queue(path: Path) -> tuple[JobQueue, JobRepository]:
    repository = JobRepository(path)
    return JobQueue(repository=repository), repository


def test_a_pause_keeps_who_asked_for_it_and_when(tmp_path: Path) -> None:
    queue, repository = _queue(tmp_path / "jobs.sqlite3")
    assert queue.pause_info() is None

    before = datetime.now(UTC).replace(microsecond=0)
    queue.name_next_pause("gpu-night")
    queue.pause()

    note = queue.pause_info()
    assert note is not None and note["by"] == "gpu-night"
    assert before <= datetime.fromisoformat(note["since"]) <= datetime.now(UTC)
    repository.close()


def test_a_pause_nobody_named_is_this_pcs(tmp_path: Path) -> None:
    queue, repository = _queue(tmp_path / "jobs.sqlite3")
    queue.pause()

    assert queue.pause_info()["by"] == pause_note.PC
    repository.close()


def test_the_second_call_of_one_pause_keeps_the_first_note(tmp_path: Path) -> None:
    queue, repository = _queue(tmp_path / "jobs.sqlite3")
    queue.name_next_pause(pause_note.PHONE)
    queue.pause()
    first = queue.pause_info()

    queue.pause()  # the controller repeats the service's pause
    queue.name_next_pause("someone else")
    queue.pause()

    assert queue.pause_info() == first
    queue.resume()
    queue.pause()
    assert (
        queue.pause_info()["by"] == pause_note.PC
    )  # a name given to a pause that did nothing is not kept
    repository.close()


def test_the_note_is_there_after_a_restart_and_gone_after_the_resume(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    queue, repository = _queue(path)
    queue.name_next_pause("matrix")
    queue.pause()
    note = queue.pause_info()
    repository.close()

    restarted, repository = _queue(path)
    assert restarted.is_paused() and restarted.pause_info() == note
    restarted.resume()
    assert restarted.pause_info() is None
    repository.close()

    again, repository = _queue(path)
    assert not again.is_paused() and again.pause_info() is None
    assert repository.get_setting(pause_note.SETTING, "kept") is None
    repository.close()


def test_a_queue_paused_without_a_readable_note_says_nothing_about_it(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    for stored in (
        None,
        "the PC",
        {"by": "", "since": "2026-12-25T10:00:00+00:00"},
        {"by": "x", "since": "soon"},
    ):
        repository = JobRepository(path)
        repository.set_setting("queue_paused", True)  # as an older version leaves it
        repository.set_setting(pause_note.SETTING, stored)
        queue = JobQueue(repository=repository)

        assert queue.is_paused() and queue.pause_info() is None
        assert pause_note.words_of(queue) == ""
        repository.close()


def test_the_pcs_words_give_the_day_only_when_it_is_not_today() -> None:
    class Paused:
        def __init__(self, since: datetime) -> None:
            self.since = since

        def pause_info(self) -> dict[str, str]:
            return {"by": "the phone", "since": self.since.isoformat()}

    now = datetime(2026, 12, 25, 15, 0).astimezone()
    today = now.replace(hour=14, minute=5)
    earlier = now.replace(day=23, hour=9, minute=30)

    assert pause_note.words_of(Paused(today), now) == "by the phone since 14:05"
    assert pause_note.words_of(Paused(earlier), now) == "by the phone since 23 Dec 09:30"
    assert pause_note.words_of(object()) == ""


def test_a_script_that_gave_no_real_name_is_a_script() -> None:
    assert [pause_note.shown_name(name) for name in ("", "cli", "Unknown", " gpu-line-6 ")] == [
        pause_note.SCRIPT,
        pause_note.SCRIPT,
        pause_note.SCRIPT,
        "gpu-line-6",
    ]
