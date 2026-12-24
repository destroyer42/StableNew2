"""Open… on the Review tab: the files or the folder to review, pictures and clips alike.

The dialogs and the results stay on the Tk thread; the recursive walk runs on the tab's worker, and only the latest
request may publish.
"""

from __future__ import annotations

from pathlib import Path
from tkinter import filedialog, ttk
from typing import TYPE_CHECKING

from src.gui.view_contracts.edit_work_runner import EditWorkRunner
from src.gui.view_contracts.review_selection_contract import (
    ReviewSelectionRevisions,
    SelectionToken,
)
from src.gui.view_contracts.review_workspace_contract import (
    FILTER_LABELS,
    ReviewWorkspaceSession,
    media_count_text,
    selection_label_text,
)
from src.review.archive import archive_root
from src.review.clip_job import CLIP_SUFFIXES, is_clip
from src.review.workspace_io import (
    IMAGE_EXTENSIONS,
    MAX_FOLDER_IMAGES,
    FolderScan,
    scan_image_folder,
)

IMAGE_PATTERNS = "*.png *.jpg *.jpeg *.webp"
CLIP_PATTERNS = " ".join(f"*{suffix}" for suffix in CLIP_SUFFIXES)
#: What Review lists from a folder; ``scan_image_folder`` alone lists images only.
REVIEW_SUFFIXES = IMAGE_EXTENSIONS | frozenset(CLIP_SUFFIXES)


class OpenItems:
    """The part of ``ReviewTabFrame`` that opens files and folders; the frame owns the set it fills."""

    selection_label: ttk.Label
    workflow_hint_label: ttk.Label
    _work: EditWorkRunner
    _revisions: ReviewSelectionRevisions
    _session: ReviewWorkspaceSession

    if TYPE_CHECKING:

        def _set_selected_images(
            self, paths: list[Path], *, folder: Path | None = None
        ) -> None: ...

        def _output_root(self) -> Path: ...

    def _on_select_images(self) -> None:
        files = filedialog.askopenfilenames(
            title="Select images or clips to review",
            filetypes=[
                ("Images and clips", f"{IMAGE_PATTERNS} {CLIP_PATTERNS}"),
                ("Image files", IMAGE_PATTERNS),
                ("Clips", CLIP_PATTERNS),
                ("All files", "*.*"),
            ],
        )
        if not files:
            return
        self._set_selected_images([Path(f) for f in files])

    def _on_select_folder(self) -> None:
        folder = filedialog.askdirectory(title="Select folder with images or clips")
        if not folder:
            return
        # The dialog and this capture stay on the UI thread; the recursive walk runs on a worker, a newer folder
        # request (or any other accepted selection) supersedes it, and nothing is published until it is current.
        root = Path(folder)
        token = self._revisions.begin_folder_scan()
        revisions = self._revisions
        skip = (archive_root(self._output_root()),)
        self.selection_label.config(text=f"Scanning {root.name or root} for images and clips...")
        self._work.submit(
            "review:folder-scan",
            lambda: scan_image_folder(
                root,
                is_cancelled=lambda: not revisions.is_current_folder_scan(token),
                skip=skip,
                suffixes=REVIEW_SUFFIXES,
            ),
            on_result=lambda scan: self._publish_folder_scan(token, scan),
            on_error=lambda exc: self._folder_scan_failed(token, root, exc),
            name="review-folder-scan",
            purpose="Enumerate a Review folder without blocking Tk",
        )

    def _restore_selection_label(self) -> None:
        items = self._session.items
        self.selection_label.config(
            text=selection_label_text(
                len(items),
                len(self._session.visible_items()),
                FILTER_LABELS[self._session.filter],
                clips=sum(is_clip(item.path) for item in items),
            )
        )

    def _publish_folder_scan(self, token: SelectionToken, scan: FolderScan) -> None:
        if not self._revisions.is_current_folder_scan(token) or scan.cancelled:
            return
        self._restore_selection_label()
        skipped = (
            f" {len(scan.unreadable)} folder(s) could not be read and were skipped."
            if scan.unreadable
            else ""
        )
        if scan.too_many:
            self.workflow_hint_label.config(
                text=(
                    f"{scan.root} holds more than {MAX_FOLDER_IMAGES:,} images and clips, so nothing was loaded. "
                    "Choose a subfolder."
                )
            )
            return
        if not scan.paths:
            self.workflow_hint_label.config(
                text=(
                    f"No PNG, JPEG or WebP images and no clips were found under {scan.root}; "
                    f"Review's selection was left as it was.{skipped}"
                )
            )
            return
        self._set_selected_images(list(scan.paths), folder=scan.root)
        if skipped:
            self.workflow_hint_label.config(text=f"Loaded {media_count_text(scan.paths)}.{skipped}")

    def _folder_scan_failed(self, token: SelectionToken, root: Path, error: Exception) -> None:
        if not self._revisions.is_current_folder_scan(token):
            return
        self._restore_selection_label()
        reason = getattr(error, "strerror", None) or type(error).__name__
        self.workflow_hint_label.config(text=f"Could not scan {root}: {reason}")
