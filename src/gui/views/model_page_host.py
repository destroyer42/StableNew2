"""MODEL-PAGE: what the catalog window needs around its model page. Reads the facts on a worker and redraws.

The wording is ``src.gui_v2.model_page_view``; the facts are ``src.learning.model_facts_reader``; the next test is the
window's own What Should I Test Next?, passed in as a callable. Nothing here writes or starts anything.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.gui.views.model_evidence_rows import display_name, recorded_evidence
from src.gui.views.model_page_panel import ModelPagePanel
from src.gui_v2.model_page_view import (
    NEXT_PENDING,
    NEXT_UNKNOWN,
    NextTest,
    build_page,
    message_page,
    next_test_of,
    select_record,
)
from src.learning.model_facts import ModelFactsReport
from src.learning.model_facts_reader import ModelFactsReader
from src.learning.model_record_gaps import record_gaps
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

FACTS_LOADING = "Reading what StableNew knows about your models. The first time can take a while."
NO_HISTORY_NOTE = "The job history is not available in this window, so past runs are missing here."

#: ``RuntimeError`` and ``LookupError`` cover a registry or history that changed or closed under the worker.
_UNREADABLE = (
    OSError,
    ValueError,
    TypeError,
    AttributeError,
    LookupError,
    RuntimeError,
    sqlite3.Error,
)


class ModelPageHost:
    def __init__(self, window: Any, panel: ModelPagePanel) -> None:
        self.window, self.panel = window, panel
        self.facts: ModelFactsReport | None = None
        self.note = FACTS_LOADING
        self.next_answer = NEXT_UNKNOWN
        self._cancel = threading.Event()
        self._token = 0

    def cancel(self) -> None:
        self._cancel.set()

    def _reader(self) -> ModelFactsReader:
        """One reader per Learning tab, so a second opening reuses what the first one read."""
        owner, repository = self.window.owner, self.window._history_repository()
        reader: ModelFactsReader | None = getattr(owner, "_model_facts_reader", None)
        if reader is None:
            from src.learning.learning_paths import get_learning_records_path

            controller = getattr(owner, "learning_controller", None)
            writer = getattr(controller, "_learning_record_writer", None)
            records = getattr(writer, "records_path", None)
            reader = ModelFactsReader(
                records_path=Path(records or get_learning_records_path(create_parent=False)),
                repository=repository,
            )
            if repository is not None:  # one without the history is not worth keeping
                owner._model_facts_reader = reader
        return reader

    def read(self, *, refresh: bool = False) -> None:
        self._cancel.set()
        self._cancel = cancel = threading.Event()
        reader = self._reader()
        missing = "" if self.window._history_repository() is not None else NO_HISTORY_NOTE

        def shown(result: Any) -> None:
            if cancel.is_set():
                return
            if isinstance(result, ModelFactsReport):
                self.facts, self.note = result, missing
                self.panel.draw_gaps(record_gaps(result))
                self.window._redraw()
            else:
                self.note = f"The facts could not be read ({type(result).__name__})."
            self.render()

        def run() -> None:
            try:
                result: Any = reader.read(cancelled=cancel.is_set, refresh=refresh)
            except InterruptedError:
                return
            except _UNREADABLE as exc:  # the list and the tools work without the facts
                logger.exception("Model facts could not be read")
                result = exc
            self.window._deliver((0, "page", result, shown))

        get_thread_registry().spawn(
            target=run, name="model-evidence-facts", purpose="read-only facts for the model page"
        )

    def evidence_for(self, row: Mapping[str, Any]) -> str:
        if self.facts is None:
            return ""
        name, digest = Path(row["relative"]).name, str(row.get("sha256") or "")
        return recorded_evidence(select_record(self.facts, name, digest)[0])

    def render(self) -> None:
        row = self.window._selected()
        if row is None:
            self.panel.draw(message_page("Select a model", "Its page appears here."))
            return
        title = display_name(row)
        if self.facts is None:
            self.panel.draw(message_page(title, self.note, self.next_answer))
            return
        name, digest = Path(row["relative"]).name, str(row.get("sha256") or "")
        record, why = select_record(self.facts, name, digest)
        if record is None:
            self.panel.draw(message_page(title, why, self.next_answer))
            return
        problems = [*self.facts.problems, *filter(None, (self.note,))]
        self.panel.draw(build_page(record, self.next_answer, title=title, problems=problems))

    # ------------------------------------------------------------------ block 5

    def set_next(self, answer: NextTest) -> None:
        self._token += 1
        self.next_answer = answer
        self.render()

    def selection_changed(self, can_plan: bool) -> None:
        self.set_next(NEXT_PENDING if can_plan else NEXT_UNKNOWN)

    def show_next(self, view: Any) -> None:
        self.set_next(next_test_of(view))

    def planning_failed(self) -> None:
        if self.next_answer is NEXT_PENDING and self.window._selected():
            self.set_next(NextTest("not known: the saved evidence was not read."))

    def find_next(self, prepare: Callable[[], Callable[[], Any]]) -> None:
        """Ask for the first answer without opening the dialog. ``prepare`` runs here, what it returns on a worker."""
        try:
            ask = prepare()
        except (ValueError, AttributeError) as exc:
            self.set_next(NextTest(f"not known: {exc}"))
            return
        self.set_next(NEXT_PENDING)
        token = self._token

        def shown(answer: NextTest) -> None:
            if token == self._token:
                self.set_next(answer)

        def run() -> None:
            try:
                answer = next_test_of(ask())
            except _UNREADABLE as exc:  # one sentence of the page, never the window
                logger.debug("No next test for the model page", exc_info=True)
                answer = NextTest(f"not known: {exc}")
            self.window._deliver((0, "page", answer, shown))

        get_thread_registry().spawn(
            target=run, name="model-evidence-next", purpose="read-only next test for the model page"
        )
