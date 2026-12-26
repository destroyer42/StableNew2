"""CONTROL-USE-COUNT: the PC's file of control counts, its click hook and its report."""

from __future__ import annotations

import tkinter as tk
from datetime import date, timedelta
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace

from src.gui.control_use_hook import watch_clicks
from src.services.control_use import PHONE_STATIC, ControlUse, ControlUseFile, phone_names
from src.utils.control_names import vocabulary
from tools.control_use import report

ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2030, 3, 15)
TYPED = "a portrait of my neighbour"


def today() -> date:
    return TODAY


def make(tmp_path: Path, **options) -> ControlUse:
    return ControlUse(ControlUseFile(tmp_path / "control_use.json", today), today=today, **options)


def counts(use: ControlUse) -> dict[str, int]:
    return use.file.read()[0].get(TODAY.isoformat(), {})


def test_no_free_text_can_get_into_the_file(tmp_path: Path) -> None:
    use = make(tmp_path)

    use.record_pc("image.model")
    use.record_pc(TYPED)
    use.add_phone(
        "a" * 32,
        [
            (TODAY.isoformat(), TYPED, 1),
            (TODAY.isoformat(), "portrait.png", 1),
            (TODAY.isoformat(), "characters.open.my_neighbour", 2),
            (TYPED, "tabs.queue", 1),
        ],
    )
    use.file.add([(TODAY.isoformat(), TYPED, 1), (TODAY.isoformat(), "pc:" + TYPED, 1)])
    use.flush()

    assert counts(use) == {"pc:image.model": 1, "phone:characters.open.*": 2}
    text = use.file.path.read_text(encoding="utf-8")
    assert "neighbour" not in text and "portrait" not in text


def test_counts_survive_a_restart(tmp_path: Path) -> None:
    first = make(tmp_path)
    first.record_pc("image.model")
    first.flush()

    second = make(tmp_path)
    second.record_pc("image.model")
    second.flush()

    assert counts(second) == {"pc:image.model": 2}


def test_a_batch_delivered_twice_is_counted_once(tmp_path: Path) -> None:
    rows = [(TODAY.isoformat(), "tabs.queue", 3)]

    assert make(tmp_path).add_phone("b" * 32, rows)
    again = make(tmp_path)
    assert again.add_phone("b" * 32, rows)

    assert counts(again) == {"phone:tabs.queue": 3}


def test_a_broken_file_is_replaced(tmp_path: Path) -> None:
    use = make(tmp_path)
    use.file.path.write_bytes(b"\x00\x00{not json")

    use.record_pc("image.model")
    use.flush()

    assert counts(use) == {"pc:image.model": 1}


def test_a_write_that_fails_raises_nothing_and_keeps_a_phone_batch_waiting(tmp_path: Path) -> None:
    use = make(tmp_path)
    use.file.path.mkdir()  # a folder where the file should be

    use.record_pc("image.model")
    use.flush()

    assert not use.add_phone("c" * 32, [(TODAY.isoformat(), "tabs.queue", 1)])


def test_days_older_than_ninety_are_dropped(tmp_path: Path) -> None:
    use = make(tmp_path)
    kept = (TODAY - timedelta(days=89)).isoformat()
    old = (TODAY - timedelta(days=90)).isoformat()

    use.file.add([(old, "pc:image.model", 1), (kept, "pc:image.model", 1)])

    assert list(use.file.read()[0]) == [kept]


def test_switched_off_nothing_is_written(tmp_path: Path) -> None:
    use = make(tmp_path, enabled=False)

    use.record_pc("image.model")
    use.flush()

    assert use.add_phone("d" * 32, [(TODAY.isoformat(), "tabs.queue", 1)])
    assert not use.file.path.exists()


def test_a_click_counts_for_the_help_id_of_a_control_and_not_of_the_background() -> None:
    bound: dict = {}
    root = SimpleNamespace(bind_all=lambda name, call, add: bound.update({name: call}))
    seen: list[str] = []
    watch_clicks(root, SimpleNamespace(record_pc=seen.append))

    def widget(kind: type, help_id: str | None = None, master=None):
        made = object.__new__(
            kind
        )  # no display needed: only the type, the help id and the parent are read
        made.master = master
        if help_id:
            made._help_id = help_id
        return made

    panel = widget(ttk.Frame, "image.model")
    for clicked in (widget(ttk.Button, master=panel), panel, "popdown", widget(tk.Button)):
        bound["<ButtonRelease-1>"](SimpleNamespace(widget=clicked))

    assert seen == ["image.model"]


def test_the_report_lists_use_and_what_was_never_used(tmp_path: Path) -> None:
    use = make(tmp_path)
    use.file.add(
        [
            (TODAY.isoformat(), "pc:image.model", 2),
            ((TODAY - timedelta(days=1)).isoformat(), "phone:tabs.queue", 5),
            ((TODAY - timedelta(days=40)).isoformat(), "pc:image.sampler", 9),
        ]
    )

    text = report(use.file, 30, TODAY)

    used, unused = text.split("Never used")
    assert used.index("phone:tabs.queue") < used.index("pc:image.model")
    assert "image.sampler" not in used and "pc:image.sampler" in unused
    assert "pc:image.model\n" not in unused


def test_the_names_of_the_phone_app_are_found() -> None:
    names = phone_names()

    assert names.fixed("settings.clear") == "settings.clear"
    assert names.fixed("settings.clear") in names.controls
    assert names.fixed("characters.open.4f2a") == "characters.open.*"
    assert names.fixed("characters.open.*") == "characters.open.*"
    assert names.fixed("tabs.queue") == "tabs.queue"
    assert names.fixed("secret.words.here") is None
    assert vocabulary(PHONE_STATIC / "no-such-folder").fixed("tabs.queue") is None


def test_the_gateway_copy_of_the_names_module_is_the_same() -> None:
    gateway = ROOT / "services/review_gateway/review_gateway/control_names.py"
    pc = ROOT / "src/utils/control_names.py"

    assert gateway.read_text(encoding="utf-8") == pc.read_text(encoding="utf-8")
