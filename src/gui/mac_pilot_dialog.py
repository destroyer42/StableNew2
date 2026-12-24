"""Mac pilot window: settings, check, the test clip or one picture, and the open job. Opened by the owner only."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import filedialog, messagebox, ttk
from typing import TYPE_CHECKING, Any

from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import (
    BackgroundWorkRunner,
    WorkOutcome,
    pooled_spawn,
)
from src.gui.view_contracts.serial_pilot import preview_mac_pilot, queue_mac_picture
from src.queue.serial_attempt_runtime import RELEASE_BUTTON
from src.services.mac_pilot_desk import UnreadableRecord

if TYPE_CHECKING:
    from src.services.mac_image_desk import MacImageDesk
    from src.services.mac_pilot_desk import MacPilotDesk

RELEASE_QUESTION = (
    "Did you look at ComfyUI on the Mac?\n\n"
    "Yes records this job as failed and lets the Windows queue go on. The job is not sent again. "
    "If the Mac is still rendering it, that clip is not collected."
)

MAC_QUEUED = "The picture is in the queue for the Mac."


class MacPilotPanel(ttk.Frame):
    switch_text = "Allow the Mac for the test clip (off by default)"
    send_text = "Send the Mac test clip"
    name = "Mac pilot"
    release_question = RELEASE_QUESTION

    def __init__(
        self,
        master: tk.Misc,
        desk: MacPilotDesk,
        *,
        runner: BackgroundWorkRunner | None = None,
        ask: Callable[[str, str], bool] | None = None,
    ) -> None:
        super().__init__(master, padding=10)
        self._desk = desk
        self._runner = runner or BackgroundWorkRunner(
            spawn=pooled_spawn("Mac pilot"), dispatch=tk_dispatcher_for(self).invoke
        )
        self._ask = ask or (lambda title, text: messagebox.askyesno(title, text, parent=self))
        stored = desk.stored()
        self.enabled = tk.BooleanVar(self, stored["enabled"])
        self.path = tk.StringVar(self, stored["settings_path"])
        self.status = tk.StringVar(self)
        ttk.Checkbutton(self, text=self.switch_text, variable=self.enabled).grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(self, text="Mac settings file").grid(row=1, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.path, width=70).grid(row=2, column=0, sticky="ew")
        ttk.Button(self, text="Browse…", command=self._browse).grid(row=2, column=1)
        ttk.Label(self, text="Approved values (name=value lines from the check)").grid(
            row=3, column=0, sticky="w"
        )
        self.approval = tk.Text(self, height=8, width=90)
        self.approval.insert("1.0", stored["approval"])
        self.approval.grid(row=4, column=0, columnspan=2, sticky="ew")
        row = ttk.Frame(self)
        row.grid(row=5, column=0, columnspan=2, sticky="w", pady=6)
        self.buttons: dict[str, ttk.Button] = {}
        for text, command in (
            ("Save", self.save),
            ("Check the Mac", self.check),
            (self.send_text, self.send_clip),
            ("Check again", self.check_again),
            (RELEASE_BUTTON, self.release),
        ):
            self.buttons[text] = ttk.Button(row, text=text, command=command)
            self.buttons[text].pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(self, textvariable=self.status, wraplength=720).grid(
            row=6, column=0, columnspan=2, sticky="w"
        )
        self.output = tk.Text(self, height=16, width=90, state=tk.DISABLED)
        self.output.grid(row=7, column=0, columnspan=2, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(7, weight=1)
        self._run("", desk.open_job)

    def _browse(self) -> None:
        chosen = filedialog.askopenfilename(parent=self, filetypes=[("JSON", "*.json")])
        if chosen:
            self.path.set(chosen)

    def _busy(self, busy: bool) -> None:
        for button in self.buttons.values():
            button.configure(state=tk.DISABLED if busy else tk.NORMAL)

    def _done(self, outcome: WorkOutcome) -> None:
        if not self.winfo_exists():
            return
        self._busy(False)
        text = outcome.error or str(outcome.value or "")
        self.status.set(text.split("\n", 1)[0])
        self.output.configure(state=tk.NORMAL)
        self.output.delete("1.0", tk.END)
        self.output.insert("1.0", text)
        self.output.configure(state=tk.DISABLED)

    def _run(self, note: str, work: Callable[[], Any]) -> None:
        self._busy(True)
        self.status.set(note)
        self._runner.start("MacPilot", lambda: WorkOutcome(value=work()), self._done)

    def save(self) -> None:
        enabled, path = self.enabled.get(), self.path.get()
        approval = self.approval.get("1.0", tk.END)

        def work() -> str:
            self._desk.save(enabled=enabled, settings_path=path, approval=approval)
            return f"Saved. The {self.name} is {'on' if enabled else 'off'}."

        self._run("Saving…", work)

    def check(self) -> None:
        path = self.path.get()
        self._run(
            "Checking the Mac (the first time takes minutes: it hashes the model files)…",
            lambda: self._desk.check(path),
        )

    def send_clip(self) -> None:
        def done(outcome: WorkOutcome) -> None:
            if not outcome.error:
                sent = "The test clip is in the queue." if outcome.value else "Nothing was sent."
                outcome = WorkOutcome(value=sent)
            self._done(outcome)

        self._busy(True)
        preview_mac_pilot(
            self._desk.service,
            self._runner,
            confirm_queue=lambda summary: self._ask("Send the Mac test clip", summary),
            done=done,
        )

    def check_again(self) -> None:
        self._run("Looking…", self._desk.check_again)

    def release(self) -> None:
        if self._ask("Release this Mac job", self.release_question):
            self._release(unreadable=False)

    def _release(self, *, unreadable: bool) -> None:
        def work() -> WorkOutcome:
            try:
                return WorkOutcome(value=self._desk.release(confirmed=True, unreadable=unreadable))
            except UnreadableRecord as question:
                return WorkOutcome(value=question)

        def done(outcome: WorkOutcome) -> None:
            question = outcome.value
            self._done(outcome)
            if isinstance(question, UnreadableRecord) and self.winfo_exists():
                if self._ask("Release a job with an unreadable record", str(question)):
                    self._release(unreadable=True)

        self._busy(True)
        self.status.set("Releasing…")
        self._runner.start("MacPilot", work, done)


class MacPicturePanel(MacPilotPanel):
    """The same controls for the picture route. Its one send is the job shown in the Preview panel."""

    switch_text = "Allow the Mac for pictures (off by default; each job still names its worker)"
    send_text = "Send the picture in Preview to the Mac"
    name = "Mac picture route"
    release_question = RELEASE_QUESTION.replace("clip", "picture")
    _desk: MacImageDesk

    def send_clip(self) -> None:
        """Shows the frozen consent text first. Without a Yes nothing is queued and nothing is sent."""

        def done(outcome: WorkOutcome) -> None:
            if not outcome.error:
                outcome = WorkOutcome(value=MAC_QUEUED if outcome.value else "Nothing was sent.")
            self._done(outcome)

        self._busy(True)
        queue_mac_picture(
            self._desk,
            self._runner,
            confirm_queue=lambda summary: self._ask("Send one picture to the Mac", summary),
            done=done,
        )


def open_mac_pilot_window(master: tk.Misc, desk: MacPilotDesk) -> tk.Toplevel:
    window = tk.Toplevel(master)
    window.title("Mac pilot")
    if desk.picture is None:
        MacPilotPanel(window, desk).pack(fill=tk.BOTH, expand=True)
        return window
    tabs = ttk.Notebook(window)
    tabs.add(MacPilotPanel(tabs, desk), text="Test clip")
    tabs.add(MacPicturePanel(tabs, desk.picture), text="Picture")
    tabs.pack(fill=tk.BOTH, expand=True)
    return window
