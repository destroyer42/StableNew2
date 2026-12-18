"""LAUNCH-UPDATE-CLI: the headless update command, with fakes only (no update, no process, no Git, no Tk)."""

from __future__ import annotations

import json
from pathlib import Path

from src.app import live_update as lu
from src.app import live_update_cli as cli
from src.app.live_update_service import STALE_INTENT_SECONDS, LiveUpdateService

OLD = "a" * 40
NEW = "b" * 40


def ok_preflight(expected_sha):
    return lu.Preflight(True, "", OLD, expected_sha or NEW, commits_ahead=2)


def run(tmp_path: Path, *, preflight=ok_preflight, running=False, expect=None, pid=4242):
    store = lu.LiveUpdateStore(tmp_path / "state")
    launched: list[lu.UpdaterLaunch] = []
    lines: list[str] = []
    code = cli.run_update(
        expected_sha=expect,
        store=store,
        preflight=preflight,
        launch_updater=launched.append,
        repo_root=tmp_path / "repo",
        pid=pid,
        app_running=lambda: running,
        out=lines.append,
    )
    return code, store, launched, lines


def test_update_writes_the_apps_intent_then_starts_the_unchanged_updater(tmp_path):
    code, store, launched, lines = run(tmp_path)

    assert code == cli.EXIT_OK
    intent = store.read("intent.json")
    assert intent["old_sha"] == OLD and intent["target_sha"] == NEW and intent["pid"] == 4242
    assert intent["source"] == "desktop" and intent["update_id"]
    assert launched == [lu.UpdaterLaunch(tmp_path / "repo", store.directory, 4242, OLD, NEW)]
    assert "updating" in lines[0]


def test_update_is_refused_while_the_app_runs_and_changes_nothing(tmp_path):
    code, store, launched, lines = run(tmp_path, running=True)

    assert code == cli.EXIT_REFUSED
    assert launched == [] and store.read("intent.json") is None
    assert cli.APP_RUNNING in lines[0]


def test_a_preflight_refusal_changes_nothing(tmp_path):
    code, store, launched, lines = run(
        tmp_path, preflight=lambda sha: lu.Preflight(False, lu.DIRTY_CHECKOUT, OLD, "")
    )

    assert code == cli.EXIT_REFUSED
    assert launched == [] and store.read("intent.json") is None
    assert lu.DIRTY_CHECKOUT in lines[0]


def test_already_current_is_not_an_error(tmp_path):
    code, _store, launched, _lines = run(
        tmp_path, preflight=lambda sha: lu.Preflight(False, lu.ALREADY_CURRENT, OLD, OLD)
    )

    assert code == cli.EXIT_OK and launched == []


def test_expect_sha_reaches_the_preflight(tmp_path):
    seen: list[str | None] = []

    def preflight(sha):
        seen.append(sha)
        return ok_preflight(sha)

    run(tmp_path, preflight=preflight, expect=NEW)

    assert seen == [NEW]


def test_a_second_update_is_blocked_by_the_pending_intent(tmp_path):
    _code, store, launched, _lines = run(tmp_path)
    code, _store, again, lines = (
        cli.EXIT_REFUSED,
        store,
        [],
        [],
    )
    second = cli.run_update(
        expected_sha=None,
        store=store,
        preflight=ok_preflight,
        launch_updater=again.append,
        repo_root=tmp_path / "repo",
        pid=1,
        app_running=lambda: False,
        out=lines.append,
    )

    assert second == code and again == [] and len(launched) == 1
    assert lu.UPDATE_IN_PROGRESS in lines[0]


def test_failed_updater_start_clears_the_intent(tmp_path):
    store = lu.LiveUpdateStore(tmp_path / "state")

    def boom(launch):
        raise OSError("no powershell")

    code = cli.run_update(
        expected_sha=None,
        store=store,
        preflight=ok_preflight,
        launch_updater=boom,
        repo_root=tmp_path,
        pid=1,
        app_running=lambda: False,
        out=lambda line: None,
    )

    assert code == cli.EXIT_REFUSED and store.read("intent.json") is None


# -- the handshake the new app completes, and the rollback timer ------------------------------------------------


def _app_service(store: lu.LiveUpdateStore, now: list[float]) -> LiveUpdateService:
    return LiveUpdateService(
        store=store,
        preflight=ok_preflight,
        queue=None,
        busy=lambda: False,
        launch_updater=lambda launch: None,
        repo_root=Path("."),
        pid=777,
        clock=lambda: now[0],
    )


def test_the_started_marker_the_app_writes_matches_the_cli_intent_and_the_receipt_is_collected(
    tmp_path,
):
    _code, store, _launched, _lines = run(tmp_path)
    intent = store.read("intent.json")
    now = [intent["restart_at"] + 30]
    app = _app_service(store, now)

    assert app.mark_started(NEW) is True  # what the restarted app does on start
    assert store.read("started.json")["update_id"] == intent["update_id"]

    store.write(
        "result.json", {"update_id": intent["update_id"], "status": "applied", "new_sha": NEW}
    )
    receipt = app.collect_result()

    assert receipt["status"] == "applied" and receipt["source"] == "desktop"
    assert store.read("intent.json") is None and store.read("last_result.json") is not None


def test_no_updater_result_within_the_stale_window_is_reported_lost_not_hung_forever(tmp_path):
    _code, store, _launched, _lines = run(tmp_path)
    intent = store.read("intent.json")
    now = [intent["restart_at"] + STALE_INTENT_SECONDS - 1]
    app = _app_service(store, now)

    assert app.collect_result() is None  # still waiting
    now[0] = intent["restart_at"] + STALE_INTENT_SECONDS + 1
    assert app.collect_result()["reason"] == lu.UPDATER_LOST
    assert store.read("intent.json") is None


def test_the_updater_deadline_ends_before_the_app_gives_up_on_it():
    # 15 minutes for the new build to report, well inside the app's 30 minutes (the rollback timer of the script).
    script = lu.UPDATER_SCRIPT.read_text(encoding="utf-8")
    assert "$NewBuildHealthSeconds = 900" in script
    assert 900 + 120 < STALE_INTENT_SECONDS


def test_status_shows_pending_files(tmp_path):
    _code, store, _launched, _lines = run(tmp_path)
    lines: list[str] = []

    assert cli.run_status(store, lines.append) == cli.EXIT_OK
    assert json.loads(lines[0])["intent.json"]["target_sha"] == NEW

    empty = lu.LiveUpdateStore(tmp_path / "none")
    lines.clear()
    cli.run_status(empty, lines.append)
    assert "no update pending" in lines[0]


def test_main_wires_status_and_the_app_running_guard(tmp_path):
    store = lu.LiveUpdateStore(tmp_path / "s")
    lines: list[str] = []

    assert cli.main(["status"], store=store, out=lines.append) == cli.EXIT_OK
    code = cli.main(
        ["update"],
        store=store,
        preflight=ok_preflight,
        launch_updater=lambda launch: None,
        app_running=lambda: True,
        repo_root=tmp_path,
        out=lines.append,
    )
    assert code == cli.EXIT_REFUSED and store.read("intent.json") is None
