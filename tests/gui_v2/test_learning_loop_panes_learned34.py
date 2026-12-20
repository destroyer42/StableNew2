"""LEARNED-3+4 on the PC: Test it, Close finished, Restore hidden, no Never on finish-or-close, "Got it".

Real Tk with injected confirmation, loop and tester; no backend, GPU or queue.
"""

from __future__ import annotations

from types import SimpleNamespace

from src.gui.controllers.learning_loop_loader import LoopView
from src.gui.views.keep_rates_window import KeepRatesWindow
from src.learning import learning_digest as ld
from src.learning import proposal_decisions as acts
from src.learning.decision_rates import build_report
from tests.gui_v2.test_learning_loop_panes_loop2 import Loop, _card, _wait


class Loop34(Loop):
    planning_resources = object()

    def __init__(self, view: LoopView, finished=()) -> None:
        super().__init__(view)
        self.finished = list(finished)
        self.recorded: list[tuple] = []

    def record_test(self, proposal, experiment, *, receipt, channel) -> str:
        self.recorded.append((proposal.proposal_id, experiment, receipt, channel))
        return "Recorded."

    def restore_hidden(self) -> str:
        return self._act("restore", "all")

    def finished_experiments(self, proposal):
        return list(self.finished)

    def stuck_experiments(self, proposal):
        return []

    def close_finished(self, proposal) -> str:
        return self._act("close_finished", proposal.proposal_id)


class FakeTester:
    def __init__(self) -> None:
        self.prepared: list[tuple] = []
        self.admitted: list[object] = []

    def prepare(self, proposal, index, resources):
        self.prepared.append((proposal.proposal_id, index))
        return SimpleNamespace(
            proposal=proposal, lines=("Tests cfg_scale on 4 pictures.",), experiment_id="exp-1"
        )

    def admit(self, test, record) -> str:
        self.admitted.append(test)
        record(test.proposal, "exp-1", "receipt-1")
        return "Queued."


def _window(tk_root, loop, *, tester=None, answer=True, starts=None):
    asked: list[str] = []

    def confirm(title: str, text: str) -> bool:
        asked.append(f"{title}\n{text}")
        return answer

    window = KeepRatesWindow(
        tk_root,
        lambda: build_report([], {}),
        loop=loop,  # type: ignore[arg-type]
        confirm=confirm,
        starts=starts,
        tester=tester,
    )
    _wait(window)
    return window, asked


def _select(window, row: str = "0") -> None:
    window.loop_panes.suggestions.selection_set(row)
    window.loop_panes.suggestion_chosen()


def test_test_it_prepares_asks_then_queues_and_records_the_test(tk_root) -> None:
    loop = Loop34(LoopView((_card(ld.KIND_TEST_THIS, 1),)))
    tester = FakeTester()
    window, asked = _window(tk_root, loop, tester=tester, starts=lambda _p: ["start-a", "start-b"])
    panes = window.loop_panes
    _select(window)

    assert panes.accept_button.cget("text") == "Test it"
    assert str(panes.accept_button.cget("state")) == "normal"
    panes.accept_button.invoke()
    _wait(window, lambda: tester.admitted)
    _wait(window)

    assert tester.prepared == [("prp-1", 0)]
    assert asked and asked[0].startswith("Queue this test?") and "cfg_scale" in asked[0]
    assert loop.recorded == [("prp-1", "exp-1", "receipt-1", "desktop")]
    window.destroy()


def test_declining_the_confirmation_queues_and_records_nothing(tk_root) -> None:
    loop = Loop34(LoopView((_card(ld.KIND_TEST_THIS, 1),)))
    tester = FakeTester()
    window, asked = _window(
        tk_root, loop, tester=tester, answer=False, starts=lambda _p: ["start-a"]
    )
    _select(window)

    window.loop_panes.accept_button.invoke()
    _wait(window, lambda: tester.prepared)
    _wait(window)

    assert asked and tester.admitted == [] and loop.recorded == []
    window.destroy()


def test_test_it_is_disabled_without_a_tester_or_a_start_picture(tk_root) -> None:
    loop = Loop34(LoopView((_card(ld.KIND_TEST_THIS, 1),)))
    window, _asked = _window(tk_root, loop, tester=None, starts=lambda _p: ["a"])
    _select(window)
    assert str(window.loop_panes.accept_button.cget("state")) == "disabled"
    window.destroy()

    window, _asked = _window(tk_root, loop, tester=FakeTester(), starts=lambda _p: [])
    _select(window)
    assert str(window.loop_panes.accept_button.cget("state")) == "disabled"
    window.destroy()


def test_finish_or_close_has_no_never_and_closes_finished_experiments_after_asking(
    tk_root,
) -> None:
    loop = Loop34(
        LoopView((_card(ld.KIND_FINISH_OR_CLOSE, 1),)), finished=[("id-1", "Finished test")]
    )
    window, asked = _window(tk_root, loop)
    panes = window.loop_panes
    _select(window)

    assert str(panes.never_button.cget("state")) == "disabled"
    assert str(panes.accept_button.cget("state")) == "normal"
    assert "Close" in panes.accept_button.cget("text")
    panes.accept_button.invoke()
    _wait(window)

    assert loop.acts == [("close_finished", "prp-1")]
    assert asked and "Close finished experiments?" in asked[0] and "Finished test" in asked[0]
    window.destroy()


def test_restore_hidden_is_offered_only_when_something_is_hidden_and_asks_first(tk_root) -> None:
    loop = Loop34(LoopView((_card(ld.KIND_MAKE_DEFAULT, 1),), 0))
    window, _asked = _window(tk_root, loop)
    assert str(window.loop_panes.restore_button.cget("state")) == "disabled"
    window.destroy()

    loop = Loop34(LoopView((_card(ld.KIND_MAKE_DEFAULT, 1),), 2))
    window, asked = _window(tk_root, loop)
    panes = window.loop_panes
    assert str(panes.restore_button.cget("state")) == "normal"
    panes.restore_button.invoke()
    _wait(window)

    assert loop.acts == [("restore", "all")]
    assert asked and "2 card(s)" in asked[0]
    window.destroy()


def test_not_now_and_never_say_what_they_do_in_the_card_text(tk_root) -> None:
    loop = Loop34(LoopView((_card(ld.KIND_MAKE_DEFAULT, 1),)))
    window, _asked = _window(tk_root, loop)
    _select(window)
    detail = window.loop_panes.suggestion_detail_var.get()
    assert "Not now" in detail and "Never" in detail and "Restore hidden" in detail
    assert acts.RESTORED == "restored"
    window.destroy()
