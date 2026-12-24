"""CTW-2: what the presses of step 2 in the Character Training tab do. Every write is one ``CharacterShelf`` save."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog
from typing import Any

from src.generation_profiles.characters import (
    MAX_REFERENCES,
    Character,
    CharacterShelf,
    hidden_in_sfw,
)
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError
from src.gui.character_dialog import PICTURE_TYPES
from src.gui.character_reference_panel import added_text
from src.gui.kept_picture_picker import KeptPicturePicker

Saved = Callable[[Character, str], None]


class ReferenceActions:
    """``frame`` is the tab: its controller, app state and status line. ``saved`` shows a saved character."""

    def __init__(self, frame: Any, shelf: CharacterShelf, saved: Saved) -> None:
        self._frame, self._shelf, self._saved = frame, shelf, saved
        self.picker: KeptPicturePicker | None = None

    def run(self, act: str, character: Character, values: dict[str, Any]) -> None:
        if act == "choose":
            self.choose(character)
        elif act == "files":
            chosen = filedialog.askopenfilenames(
                parent=self._frame, title="Pictures made in StableNew", filetypes=PICTURE_TYPES
            )
            if chosen and (why := self.add(character, list(chosen))):
                self._say(why)
        elif act == "make":
            window = self._window()
            if window is None or not window.select_tab("generate"):
                self._say("Open Generate and run a pack of about 8 pictures.")
        elif act == "remove":
            self.remove(character, values["sha256"])

    def _say(self, text: str) -> None:
        self._frame.status_var.set(text)

    def _window(self) -> Any:
        return getattr(self._frame.app_controller, "main_window", None)

    def _records_path(self) -> Path | None:
        """The evidence file Review writes to, as the Review tab knows it."""

        read = getattr(getattr(self._window(), "review_tab", None), "_evidence_records_path", None)
        found = read() if callable(read) else None
        return Path(found) if found else None

    def choose(self, character: Character) -> None:
        mode = getattr(self._frame.app_state, "content_visibility_mode", None)
        # Kept pictures are not marked one by one: SFW mode shows none, as it shows no adult character.
        if hidden_in_sfw(Character("any", 1, "any"), mode):
            self._say("Turn SFW mode off to choose from kept pictures.")
            return
        records = self._records_path()
        if records is None:
            self._say("The kept pictures are not connected. Use Add from files.")
            return
        self.picker = KeptPicturePicker(
            self._frame,
            records,
            room=MAX_REFERENCES - len(character.references),
            use=lambda paths: self.add(character, paths),
        )

    def add(self, character: Character, paths: list[str]) -> str:
        """Save them as one revision. Returns why nothing was added, or ``""``."""

        try:
            digests = {self._shelf.read_picture(Path(path))[0].sha256 for path in paths}
            there = {
                item.sha256
                for item in character.references
                if self._shelf.reference_path(character.character_id, item).is_file()
            }
            if digests <= there:
                return "Already a reference picture of this character. Nothing was added."
            saved = self._shelf.save(
                character.character_id, expected_revision=character.revision, pictures=paths
            )
        except (ProfileError, ProfileStoreError, OSError) as exc:
            return f"Nothing was added: {exc}"
        self._saved(saved, added_text(character, saved, paths))
        return ""

    def remove(self, character: Character, sha256: str) -> None:
        left = tuple(item for item in character.references if item.sha256 != sha256)
        try:
            saved = self._shelf.save(
                character.character_id, expected_revision=character.revision, references=left
            )
        except (ProfileError, ProfileStoreError, OSError) as exc:
            self._say(f"Not removed: {exc}")
            return
        self._saved(saved, "Taken off. The file was not deleted.")


__all__ = ["ReferenceActions"]
