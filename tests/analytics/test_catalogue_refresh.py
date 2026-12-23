"""The Analytics copy of the model catalogue is exported again only when its source folder is newer."""

from __future__ import annotations

import os

import pytest

from src.analytics import catalogue_refresh as cr
from src.analytics import model_catalogue as mc
from tests.helpers.analytics_catalogue import made_up_catalogue


@pytest.fixture(autouse=True)
def _no_memory_between_tests():
    cr.forget_failures()


def _source(tmp_path, when=1_000_000_000):
    folder = tmp_path / "source"
    (folder / "data").mkdir(parents=True, exist_ok=True)
    path = folder / "data" / "image_models.json"
    path.write_text("[]", encoding="utf-8")
    os.utime(path, (when, when))
    return folder


class _Export:
    def __init__(self, doc=None, error: BaseException | None = None):
        self.calls, self.doc, self.error = 0, doc or made_up_catalogue(), error

    def __call__(self, source, out):
        self.calls += 1
        if self.error:
            raise self.error
        mc_write(out, self.doc)


def mc_write(path, doc):
    import json

    path.write_text(json.dumps(doc), encoding="utf-8")


def _old_copy(tmp_path, when=500_000_000):
    out = tmp_path / "state" / "model_catalogue_v1.json"
    out.parent.mkdir(exist_ok=True)
    mc_write(out, made_up_catalogue())
    os.utime(out, (when, when))
    return out


def test_no_source_set_does_nothing(tmp_path):
    export = _Export()
    out = tmp_path / "out.json"
    assert cr.refresh_if_stale(out, source="", export=export) == ""
    assert export.calls == 0 and not out.exists()


def test_a_newer_source_replaces_the_copy_once(tmp_path):
    source, out, export = _source(tmp_path), _old_copy(tmp_path), _Export()
    assert cr.refresh_if_stale(out, source=source, export=export) == ""
    assert export.calls == 1 and out.stat().st_mtime > 1_000_000_000
    assert cr.refresh_if_stale(out, source=source, export=export) == ""
    assert export.calls == 1


def test_an_unchanged_source_is_left_alone(tmp_path):
    source, export = _source(tmp_path), _Export()
    out = _old_copy(tmp_path, when=2_000_000_000)
    assert cr.refresh_if_stale(out, source=source, export=export) == ""
    assert export.calls == 0


@pytest.mark.parametrize(
    "export",
    [
        _Export(error=ValueError("bad")),
        _Export(error=SystemExit("contract")),
        _Export(doc={"schema": "nope"}),
        _Export(doc=mc.empty_catalogue("2026-01-01T00:00:00")),
    ],
    ids=["raises", "exits", "invalid", "empty"],
)
def test_a_failed_or_empty_export_keeps_the_old_copy_and_says_so(tmp_path, export):
    source, out = _source(tmp_path), _old_copy(tmp_path)
    before = out.read_bytes()
    export.calls = 0
    note = cr.refresh_if_stale(out, source=source, export=export)
    assert "older copy" in note and str(tmp_path) not in note
    assert out.read_bytes() == before and list(out.parent.iterdir()) == [out]
    assert cr.refresh_if_stale(out, source=source, export=export) == note
    assert export.calls == 1


def test_a_missing_source_folder_keeps_the_copy_and_says_so(tmp_path):
    out = _old_copy(tmp_path)
    note = cr.refresh_if_stale(out, source=tmp_path / "gone", export=_Export())
    assert "older copy" in note and out.exists()


def test_the_real_exporter_reports_a_broken_source(tmp_path):
    source, out = _source(tmp_path), _old_copy(tmp_path)
    before = out.read_bytes()
    assert "older copy" in cr.refresh_if_stale(out, source=source)
    assert out.read_bytes() == before


def test_the_source_setting_is_unset_by_default(tmp_path, monkeypatch):
    from src.utils.config import ConfigManager

    monkeypatch.setattr(ConfigManager, "get_setting", lambda _s, _k, default=None: default)
    assert cr.configured_source() == ""


def test_the_tab_refreshes_off_the_gui_thread_and_shows_the_note(tk_root, tmp_path):
    import threading
    import time

    from src.gui.views.analytics_tab_v2 import AnalyticsTabFrameV2

    threads, pending = [], []

    def refresh(_path):
        threads.append(threading.current_thread())
        return "Could not refresh."

    tab = AnalyticsTabFrameV2(
        tk_root, catalogue_path=_old_copy(tmp_path), dispatch=pending.append, refresh=refresh
    )
    deadline = time.monotonic() + 5
    while "Could not refresh." not in tab.status_var.get() and time.monotonic() < deadline:
        while pending:
            pending.pop(0)()
        tk_root.update()
        time.sleep(0.01)
    assert "Could not refresh." in tab.status_var.get()
    assert threads and threads[0] is not threading.main_thread()
    tab.destroy()
