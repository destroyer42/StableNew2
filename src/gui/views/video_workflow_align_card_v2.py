"""The inline "Line up the movement" card of the Video Workflow tab (VUX-5; design 4.6).  Presentation only.

The card drives the same ``MotionAlignmentSession`` the Align Motion window uses, so the transform, the prepared
clip, the alignment record and the NJR are exactly what that window would produce for the same numbers.  Gestures
are mapped by the Tk-free ``src.video.alignment_gestures``; every rule about what an alignment is, when it is stale
and what the form submits stays in the session.

* A canvas shows your picture with the driver's prepared frame blended on top (the same ``transform_frame``
  render the clip uses) and the driver's box in yellow.  Drag the box to move it; drag a corner to resize it (the
  opposite corner stays put).  While dragging, the overlay moves at once by a cheap affine preview of the cached
  frame; the exact render follows when the drag ends.
* Centre, Mirror, Crop driver..., Reset, Outline my person; a see-through slider; Play the check frames.
* Fit to my subject (VUX-10): the session detects both people on a worker and fits the driver's over yours; a
  clearly closer mirrored fit is offered, never applied.  The dashed outline of your person is found by itself.
* Exact numbers in plain percent; warnings in words from the existing compatibility check (advisory only).
* After the last change the alignment is applied and prepared on a worker (debounced).  A running, stale or failed
  alignment still stops Queue with its reason.  Reset returns to the cover placement, which is the unaligned clip,
  so it discards the applied alignment instead of preparing an identity copy.
* "More alignment tools..." opens today's window (point pairs, subject questionnaire, Prepare again).

``subject_outline`` supplies the automatic outline of the person in the picture (by default the session's
detected one); a hand-drawn outline overrides it.
"""

from __future__ import annotations

import io
import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
from tkinter import ttk
from typing import Any

from PIL import Image

from src.gui.view_contracts.video_motion_alignment_contract import (
    STATUS_EDITING,
    STATUS_FAILED,
    STATUS_PREPARATION_REQUIRED,
    STATUS_PREPARING,
    STATUS_STALE,
    STATUS_VERIFIED,
    AlignView,
)
from src.gui.views.motion_alignment_dialog import photo_from_image
from src.gui.views.video_workflow_alignment_host import AlignmentHost, AlignmentRow
from src.gui.widgets.disclosure_section_v2 import DisclosureSection
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.video import alignment_gestures as gestures
from src.video.motion_alignment import (
    IDENTITY,
    AlignmentError,
    AlignmentIntent,
    FrameSize,
    Rect,
)

HINT = "Drag the yellow box to put the driver's person over yours. Drag its corner to resize."
CROP_HINT = (
    "Crop driver: drag a box over the part of the driver that should fill your picture. "
    "Press Crop driver... again to cancel."
)
OUTLINE_HINT = (
    "Outline my person: drag a box around the person in your picture. Press it again to cancel."
)
FIT_LABEL = "Fit to my subject"
MIRROR_NOTE = "Mirrored: the movement's direction is reversed and left and right are swapped."
CANVAS_WIDTH, CANVAS_HEIGHT, CANVAS_MARGIN = 380, 380, 24
HANDLE = 6
PREPARE_DEBOUNCE_MS = 700
PLAY_INTERVAL_MS = 450
MAX_WARNINGS = 3
BOX_COLOR, OUTLINE_COLOR, DRAW_COLOR, FRAME_COLOR = "#ffd24a", "#9be7ff", "#7cf29c", "#ffffff"
FILL_RGB = (128, 128, 128)

MODE_NONE, MODE_CROP, MODE_OUTLINE = "", "crop", "outline"


def _open(png: bytes | None) -> Image.Image | None:
    if not png:
        return None
    try:
        with Image.open(io.BytesIO(png)) as handle:
            return handle.convert("RGB")
    except OSError:
        return None


class AlignCard(ttk.Frame):
    """Card body for "Line up the movement".  ``alignment_row`` is the status line with the window's button."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        host: AlignmentHost,
        subject_outline: Callable[[], Rect | None] | None = None,
        prepare_debounce_ms: int = PREPARE_DEBOUNCE_MS,
        play_interval_ms: int = PLAY_INTERVAL_MS,
    ) -> None:
        super().__init__(master, style="Panel.TFrame")
        self._host = host
        self.session = host.session
        self._subject_outline = subject_outline or self.session.detected_outline
        self._debounce_ms = int(prepare_debounce_ms)
        self._play_ms = int(play_interval_ms)
        self._closed = False
        self._mode = MODE_NONE
        self._drag: dict[str, Any] | None = None
        self._message = ""
        self._prepare_job: str | None = None
        self._play_job: str | None = None
        self._playing = False
        self._tried_key: tuple[Any, ...] | None = None
        self._photo: tk.PhotoImage | None = None
        self._images: dict[str, tuple[bytes | None, Image.Image | None]] = {}
        self.view_fit: gestures.ViewFit | None = None
        self.columnconfigure(0, weight=1)
        self._build()
        self._unsubscribe = self.session.subscribe(self.render)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.canvas.bind("<Map>", lambda _event: self.render(), add="+")
        self.render()

    # ------------------------------------------------------------------ construction

    def _build(self) -> None:
        hint = ttk.Label(self, text=HINT, justify="left", style="Dark.TLabel")
        hint.grid(row=0, column=0, sticky="ew")
        bind_wraplength(hint)
        self.canvas = tk.Canvas(
            self,
            width=CANVAS_WIDTH,
            height=CANVAS_HEIGHT,
            background="#1b1d22",
            highlightthickness=0,
            cursor="fleur",
        )
        self.canvas.grid(row=1, column=0, sticky="w", pady=(4, 4))
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_motion)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)

        look = ttk.Frame(self, style="Panel.TFrame")
        look.grid(row=2, column=0, sticky="ew")
        look.columnconfigure(1, weight=1)
        ttk.Label(look, text="See-through", style="Dark.TLabel").grid(row=0, column=0, sticky="w")
        self.opacity_var = tk.DoubleVar(self, value=float(self.session.opacity))
        self.opacity_scale = ttk.Scale(
            look, from_=0.0, to=1.0, variable=self.opacity_var, command=self._on_opacity
        )
        self.opacity_scale.grid(row=0, column=1, sticky="ew", padx=6)
        self.play_button = ttk.Button(
            look, style="Dark.TButton", text="Play", command=self.toggle_play
        )
        self.play_button.grid(row=0, column=2, sticky="e")

        actions = ttk.Frame(self, style="Panel.TFrame")
        actions.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        self.centre_button = ttk.Button(
            actions, style="Dark.TButton", text="Centre", command=self.centre
        )
        self.mirror_button = ttk.Button(
            actions, style="Dark.TButton", text="Mirror", command=self.toggle_mirror
        )
        self.crop_button = ttk.Button(
            actions,
            style="Dark.TButton",
            text="Crop driver...",
            command=lambda: self.set_mode(MODE_CROP),
        )
        self.reset_button = ttk.Button(
            actions, style="Dark.TButton", text="Reset", command=self.reset
        )
        self.outline_button = ttk.Button(
            actions,
            style="Dark.TButton",
            text="Outline my person",
            command=lambda: self.set_mode(MODE_OUTLINE),
        )
        for column, button in enumerate(
            (
                self.centre_button,
                self.mirror_button,
                self.crop_button,
                self.reset_button,
                self.outline_button,
            )
        ):
            button.grid(row=0, column=column, sticky="w", padx=(0, 4))
        #: VUX-10 "Fit to my subject", what it said and the mirrored offer; a row of its own, so the card
        #: does not grow wider.
        self.fit_slot = ttk.Frame(actions, style="Panel.TFrame")
        self.fit_slot.grid(row=1, column=0, columnspan=5, sticky="ew", pady=(4, 0))
        self._build_fit(self.fit_slot)
        actions.columnconfigure(4, weight=1)

        self.message_var = tk.StringVar(self)
        self.message_label = ttk.Label(
            self, textvariable=self.message_var, justify="left", style="Dark.TLabel"
        )
        self.message_label.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        bind_wraplength(self.message_label)
        self.warning_var = tk.StringVar(self)
        self.warning_label = ttk.Label(
            self, textvariable=self.warning_var, justify="left", style="Dark.TLabel"
        )
        self.warning_label.grid(row=5, column=0, sticky="ew")
        bind_wraplength(self.warning_label)

        self.numbers_section = DisclosureSection(self, title="Exact numbers")
        self.numbers_section.grid(row=6, column=0, sticky="ew", pady=(4, 0))
        body = self.numbers_section.body
        self.right_var = tk.StringVar(self, value="0")
        self.down_var = tk.StringVar(self, value="0")
        self.size_var = tk.StringVar(self, value="100")
        self.mirror_var = tk.BooleanVar(self, value=False)
        self._entries: list[ttk.Entry] = []
        for row, (label, var, unit) in enumerate(
            (
                ("Move right", self.right_var, "% of the picture's width"),
                ("Move down", self.down_var, "% of the picture's height"),
                ("Size", self.size_var, "% of the driver's fitted size"),
            )
        ):
            ttk.Label(body, text=label, style="Dark.TLabel").grid(row=row, column=0, sticky="w")
            entry = ttk.Entry(body, textvariable=var, width=8, style="Dark.TEntry")
            entry.grid(row=row, column=1, sticky="w", padx=4, pady=1)
            entry.bind("<Return>", lambda _e: self.commit_numbers())
            entry.bind("<FocusOut>", lambda _e: self.commit_numbers())
            self._entries.append(entry)
            ttk.Label(body, text=unit, style="Dark.TLabel").grid(row=row, column=2, sticky="w")
        self.mirror_check = ttk.Checkbutton(
            body,
            text="Mirror (flip left to right; reverses the direction of travel)",
            variable=self.mirror_var,
            command=self.commit_numbers,
            style="Dark.TCheckbutton",
        )
        self.mirror_check.grid(row=3, column=0, columnspan=3, sticky="w", pady=(2, 0))

        self.prepare_again_button = ttk.Button(
            self, style="Dark.TButton", text="Prepare again", command=self.prepare_now
        )
        self.prepare_again_button.grid(row=7, column=0, sticky="w", pady=(4, 0))
        self.alignment_row = AlignmentRow(
            self, host=self._host, button_text="More alignment tools..."
        )
        self.alignment_row.grid(row=8, column=0, sticky="ew", pady=(4, 0))

    def _build_fit(self, slot: ttk.Frame) -> None:
        slot.columnconfigure(1, weight=1)
        self.fit_button = ttk.Button(
            slot, style="Dark.TButton", text=FIT_LABEL, command=self.fit_to_subject
        )
        self.fit_button.grid(row=0, column=0, sticky="w")
        self.fit_var = tk.StringVar(self)
        self.fit_label = ttk.Label(
            slot, textvariable=self.fit_var, justify="left", style="Dark.TLabel"
        )
        self.fit_label.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        bind_wraplength(self.fit_label)
        self.hint_row = ttk.Frame(slot, style="Panel.TFrame")
        self.hint_row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self.hint_var = tk.StringVar(self)
        ttk.Label(self.hint_row, textvariable=self.hint_var, style="Dark.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.hint_button = ttk.Button(
            self.hint_row, style="Dark.TButton", command=self.use_alternative_fit
        )
        self.hint_button.grid(row=0, column=1, sticky="w", padx=(8, 0))

    # ------------------------------------------------------------------ state helpers

    def _sizes(self) -> tuple[FrameSize, FrameSize] | None:
        view = self.session.view()
        if view.target_size is None or view.driver_size is None:
            return None
        return FrameSize(*view.driver_size), FrameSize(*view.target_size)

    def current_intent(self) -> AlignmentIntent:
        try:
            return self.session.draft_intent()
        except ValueError:
            return IDENTITY

    def box(self) -> Rect | None:
        """The driver's box in picture pixels for the current draft."""

        sizes = self._sizes()
        if sizes is None:
            return None
        driver, target = sizes
        return gestures.box_for(self.current_intent(), driver=driver, target=target)

    def _commit(self, intent: AlignmentIntent) -> None:
        """Hand a gesture's transform to the session (exact render follows) and schedule preparation."""

        self._message = ""
        self.session.set_params(
            scale=f"{intent.scale:g}",
            translate_x=f"{intent.translate_x:g}",
            translate_y=f"{intent.translate_y:g}",
            mirror=bool(intent.mirror),
        )
        self._schedule_prepare()

    def _refuse(self, exc: Exception) -> None:
        self._message = str(getattr(exc, "message", "") or exc)
        self.render()

    def _apply_gesture(self, gesture: Callable[[FrameSize, FrameSize], AlignmentIntent]) -> None:
        sizes = self._sizes()
        if sizes is None:
            self._message = "The preview is not ready yet."
            self.render()
            return
        try:
            intent = gesture(*sizes)
        except AlignmentError as exc:
            self._refuse(exc)
            return
        self._commit(intent)

    # ------------------------------------------------------------------ buttons

    def centre(self) -> None:
        self._apply_gesture(lambda d, t: gestures.centre(self.current_intent(), driver=d, target=t))

    def toggle_mirror(self) -> None:
        self._apply_gesture(
            lambda d, t: gestures.toggle_mirror(self.current_intent(), driver=d, target=t)
        )

    def reset(self) -> None:
        """Back to the cover placement: the driving video as it is, with no alignment applied."""

        self._cancel_prepare()
        self._message = ""
        self.set_mode(MODE_NONE)
        self.session.reset_draft()
        if self.session.view().can_discard:
            self.session.discard()

    def fit_to_subject(self) -> None:
        self._message = ""
        self._mode, self._drag = MODE_NONE, None
        self.session.fit_to_subject(on_applied=self._schedule_prepare)
        self.render()

    def use_alternative_fit(self) -> None:
        if self.session.use_alternative_fit():
            self._schedule_prepare()

    def set_mode(self, mode: str) -> None:
        self._mode = MODE_NONE if mode == self._mode else mode
        self._drag = None
        self.render()

    @property
    def mode(self) -> str:
        return self._mode

    def commit_numbers(self) -> None:
        sizes = self._sizes()
        if sizes is None:
            return
        driver, target = sizes
        current = self.current_intent()
        shown = gestures.percent_for(current, target=target).texts()
        typed = (
            self.right_var.get().strip(),
            self.down_var.get().strip(),
            self.size_var.get().strip(),
        )
        if typed == shown and bool(self.mirror_var.get()) == current.mirror:
            return  # focus left an unchanged field: the rounded text must not move the box
        try:
            intent = gestures.intent_for_percent(
                float(self.right_var.get() or 0),
                float(self.down_var.get() or 0),
                float(self.size_var.get() or 0),
                mirror=bool(self.mirror_var.get()),
                driver=driver,
                target=target,
            )
        except ValueError as exc:  # AlignmentError is a ValueError; so is a word typed as a number
            self._refuse(exc)
            return
        self._commit(intent)

    def _on_opacity(self, _value: str) -> None:
        self.session.opacity = float(self.opacity_var.get())
        self._draw(self.session.view())

    def toggle_play(self) -> None:
        self._playing = not self._playing
        if self._play_job is not None:
            try:
                self.after_cancel(self._play_job)
            except tk.TclError:
                pass
            self._play_job = None
        self._tick()
        self.render()

    def _tick(self) -> None:
        if self._closed or not self._playing:
            return
        self.session.step_frame(1)
        self._play_job = self.after(self._play_ms, self._tick)

    # ------------------------------------------------------------------ preparation (debounced)

    def _schedule_prepare(self) -> None:
        if self._closed:
            return  # a detection may finish after the card is gone
        self._cancel_prepare()
        self._prepare_job = self.after(self._debounce_ms, self.prepare_now)

    def _cancel_prepare(self) -> None:
        if self._prepare_job is not None:
            try:
                self.after_cancel(self._prepare_job)
            except tk.TclError:
                pass
            self._prepare_job = None

    def prepare_now(self) -> None:
        """Apply the draft and prepare its frames on a worker (the session's own Apply and Prepare)."""

        self._prepare_job = None
        if self._closed:
            return
        session = self.session
        if self.current_intent().is_identity:
            if session.view().can_discard:
                session.discard()  # the cover placement is the unaligned clip: nothing to prepare
            return
        if session.status == STATUS_VERIFIED:
            return
        if session.apply():
            session.prepare()

    # ------------------------------------------------------------------ canvas gestures

    def _frame_point(self, event: Any) -> tuple[float, float] | None:
        if self.view_fit is None:
            return None
        return self.view_fit.to_frame(float(event.x), float(event.y))

    def on_press(self, event: Any) -> None:
        point = self._frame_point(event)
        box = self.box()
        if point is None or box is None or self.view_fit is None:
            return
        if self._mode in (MODE_CROP, MODE_OUTLINE):
            self._drag = {"kind": self._mode, "start": point, "end": point}
            return
        part = gestures.hit_test(
            (float(event.x), float(event.y)), self.view_fit.rect_to_view(box), handle=HANDLE + 2
        )
        if part is None:
            return
        intent = self.current_intent()
        self._drag = {"kind": part, "start": point, "intent": intent, "preview": intent, "box": box}

    def on_motion(self, event: Any) -> None:
        drag, point, sizes = self._drag, self._frame_point(event), self._sizes()
        if drag is None or point is None or sizes is None:
            return
        driver, target = sizes
        if drag["kind"] in (MODE_CROP, MODE_OUTLINE):
            drag["end"] = point
            self._draw(self.session.view())
            return
        start: AlignmentIntent = drag["intent"]
        try:
            if drag["kind"] == gestures.MOVE:
                sx, sy = drag["start"]
                preview = gestures.drag(
                    start, point[0] - sx, point[1] - sy, driver=driver, target=target
                )
            else:
                preview = gestures.resize_corner(
                    start, drag["kind"], point, driver=driver, target=target
                )
        except AlignmentError as exc:
            self._message = (
                exc.message
            )  # refused, not clamped: the box stays at the last accepted place
        else:
            drag["preview"] = preview
            self._message = ""
        self.message_var.set(self._message)
        self._draw(self.session.view())

    def on_release(self, event: Any) -> None:
        drag = self._drag
        self._drag = None
        if drag is None:
            return
        sizes = self._sizes()
        if sizes is None:
            return
        driver, target = sizes
        if drag["kind"] == MODE_CROP:
            self._mode = MODE_NONE
            try:
                region = gestures.crop_from_drag(
                    drag["start"], drag["end"], self.current_intent(), driver=driver, target=target
                )
                intent = gestures.intent_for_crop(
                    region, driver=driver, target=target, mirror=self.current_intent().mirror
                )
            except AlignmentError as exc:
                self._refuse(exc)
                return
            self._commit(intent)
            return
        if drag["kind"] == MODE_OUTLINE:
            self._mode = MODE_NONE
            self._set_outline(drag["start"], drag["end"], target)
            return
        preview: AlignmentIntent = drag["preview"]
        if preview is drag["intent"]:
            self.render()  # no accepted movement: nothing changes
            return
        self._commit(preview)

    def _set_outline(
        self, start: tuple[float, float], end: tuple[float, float], target: FrameSize
    ) -> None:
        left, right = sorted(
            (max(0.0, min(start[0], end[0])), min(target.width, max(start[0], end[0])))
        )
        top, bottom = sorted(
            (max(0.0, min(start[1], end[1])), min(target.height, max(start[1], end[1])))
        )
        if right - left < gestures.MIN_BOX_PIXELS or bottom - top < gestures.MIN_BOX_PIXELS:
            self._message = "Drag a larger box around your person."
            self.render()
            return
        session = self.session
        session.set_observations(
            "source", replace(session.source_obs, bounds=Rect(left, top, right, bottom))
        )

    def outline(self) -> Rect | None:
        """The person's outline in the picture: the hand-drawn box, else the automatically detected one."""

        drawn = self.session.source_obs.bounds
        if drawn is not None:
            return drawn
        return self._subject_outline()

    # ------------------------------------------------------------------ rendering

    def render(self) -> None:
        if self._closed:
            return
        try:
            view = self.session.view()
            session = self.session
            if view.available and not session.workspace_open and self.canvas.winfo_ismapped():
                session.open_workspace()  # decode the check frames now that the card is on screen
                return  # open_workspace notified; that render drew the card
            if self._needs_decode(view):
                session.reload()  # the form now names a source and a driver: decode them once
                return  # reload notified
            self._sync_numbers(view)
            self._sync_buttons(view)
            self.message_var.set(self._message_text(view))
            self.warning_var.set(self._warning_text(view))
            self._sync_fit(view)
            self._draw(view)
        except tk.TclError:
            return

    def _needs_decode(self, view: AlignView) -> bool:
        """No frames for inputs that were never tried (the session reloads by itself only after a decode).

        Each set of inputs is tried once, so a failed or refused decode never loops."""

        session = self.session
        if not session.workspace_open or view.loading or view.target_size is not None:
            return False
        key = session.inputs.key()
        if not view.available or key == self._tried_key:
            return False
        self._tried_key = key
        return True

    def _message_text(self, view: AlignView) -> str:
        if self._message:
            return self._message
        if self._mode == MODE_CROP:
            return CROP_HINT
        if self._mode == MODE_OUTLINE:
            return OUTLINE_HINT
        if view.param_error:
            return view.param_error
        if view.target_size is None:
            return view.load_message or (
                view.unavailable_reason
                if not view.available
                else "Choose your picture and a driving video to line them up."
            )
        return MIRROR_NOTE if view.mirror else ""

    @staticmethod
    def _warning_text(view: AlignView) -> str:
        assessment = view.compatibility
        if assessment is None:
            return ""
        lines = [f"⚠ {advisory.message}" for advisory in assessment.advisories]
        return "\n".join(lines[:MAX_WARNINGS])

    def _sync_numbers(self, view: AlignView) -> None:
        if view.target_size is None:
            return
        try:
            focused = self.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        try:
            percent = gestures.percent_for(
                self.current_intent(), target=FrameSize(*view.target_size)
            )
        except (ValueError, ZeroDivisionError):
            return
        for entry, var, text in zip(
            self._entries,
            (self.right_var, self.down_var, self.size_var),
            percent.texts(),
            strict=True,
        ):
            if focused is not entry and var.get() != text:
                var.set(text)
        if bool(self.mirror_var.get()) != view.mirror:
            self.mirror_var.set(view.mirror)

    def _sync_buttons(self, view: AlignView) -> None:
        ready = view.target_size is not None and view.available
        for button in (
            self.centre_button,
            self.mirror_button,
            self.crop_button,
            self.reset_button,
            self.outline_button,
        ):
            button.configure(state="normal" if ready else "disabled")
        self.mirror_button.configure(text="Mirror (on)" if view.mirror else "Mirror")
        self.crop_button.configure(
            text="Cancel crop" if self._mode == MODE_CROP else "Crop driver..."
        )
        self.outline_button.configure(
            text="Cancel outline" if self._mode == MODE_OUTLINE else "Outline my person"
        )
        count = len(view.frame_indices)
        self.play_button.configure(
            text="Pause"
            if self._playing
            else f"Play the {count} check frames"
            if count
            else "Play",
            state="normal" if count > 1 else "disabled",
        )
        if abs(float(self.opacity_var.get()) - float(view.opacity)) > 1e-6:
            self.opacity_var.set(view.opacity)
        again = view.status in (
            STATUS_EDITING,
            STATUS_STALE,
            STATUS_FAILED,
            STATUS_PREPARATION_REQUIRED,
        )
        self.prepare_again_button.configure(
            state="normal" if again and ready and view.status != STATUS_PREPARING else "disabled"
        )

    def _sync_fit(self, view: AlignView) -> None:
        self.fit_button.configure(
            text="Finding people..." if view.fitting else FIT_LABEL,
            state="normal" if view.can_fit else "disabled",
        )
        text = "" if view.fitting else view.fit_text
        self.fit_var.set(text)
        self.hint_var.set(view.fit_hint)
        self.hint_button.configure(text=view.fit_hint_button)
        for widget, shown in ((self.fit_label, bool(text)), (self.hint_row, bool(view.fit_hint))):
            if shown:
                widget.grid()
            else:
                widget.grid_remove()

    def _image(self, key: str, png: bytes | None) -> Image.Image | None:
        cached = self._images.get(key)
        if cached is not None and cached[0] is png:
            return cached[1]
        image = _open(png)
        self._images[key] = (png, image)
        return image

    def _draw(self, view: AlignView) -> None:
        canvas = self.canvas
        canvas.delete("all")
        if view.target_size is None or view.driver_size is None:
            self.view_fit = None
            canvas.create_text(
                CANVAS_WIDTH / 2,
                CANVAS_HEIGHT / 2,
                text="No preview yet",
                fill="#8a8f99",
            )
            return
        target, driver = FrameSize(*view.target_size), FrameSize(*view.driver_size)
        fit = gestures.ViewFit.fit(target, CANVAS_WIDTH, CANVAS_HEIGHT, CANVAS_MARGIN)
        self.view_fit = fit
        shown = (max(1, round(target.width * fit.scale)), max(1, round(target.height * fit.scale)))
        drag = self._drag
        intent = (
            drag["preview"] if drag is not None and "preview" in drag else self.current_intent()
        )
        box = gestures.box_for(intent, driver=driver, target=target)
        composed = self._compose(view, shown, box)
        if composed is not None:
            self._photo = photo_from_image(composed)
            canvas.create_image(fit.offset_x, fit.offset_y, image=self._photo, anchor="nw")
        frame = fit.rect_to_view(Rect(0, 0, target.width, target.height))
        canvas.create_rectangle(
            frame.left, frame.top, frame.right, frame.bottom, outline=FRAME_COLOR
        )
        outline = self.outline()
        if outline is not None:
            r = fit.rect_to_view(outline)
            canvas.create_rectangle(
                r.left, r.top, r.right, r.bottom, outline=OUTLINE_COLOR, dash=(4, 3)
            )
        b = fit.rect_to_view(box)
        canvas.create_rectangle(b.left, b.top, b.right, b.bottom, outline=BOX_COLOR, width=2)
        for corner in gestures.CORNERS:
            x, y = gestures.corner_point(b, corner)
            canvas.create_rectangle(
                x - HANDLE, y - HANDLE, x + HANDLE, y + HANDLE, fill=BOX_COLOR, outline=""
            )
        if drag is not None and drag["kind"] in (MODE_CROP, MODE_OUTLINE):
            (sx, sy), (ex, ey) = fit.to_view(*drag["start"]), fit.to_view(*drag["end"])
            canvas.create_rectangle(sx, sy, ex, ey, outline=DRAW_COLOR, dash=(2, 2))

    def _compose(self, view: AlignView, shown: tuple[int, int], box: Rect) -> Image.Image | None:
        """Your picture with the driver frame blended on top, at canvas resolution."""

        source = self._image("source", view.source_png)
        if source is None:
            return None
        base = source.resize(shown, Image.Resampling.BILINEAR)
        aligned = self._image("aligned", view.aligned_png)
        if aligned is None or view.placement is None:
            return base
        layer = aligned.resize(shown, Image.Resampling.BILINEAR)
        rendered = Rect(*view.placement)
        if not _same(rendered, box):
            layer = _affine_preview(layer, rendered, box, view, shown)
        return Image.blend(base, layer, max(0.0, min(1.0, float(view.opacity))))

    # ------------------------------------------------------------------ teardown

    def _on_destroy(self, event: Any = None) -> None:
        if event is not None and event.widget is not self:
            return
        self._closed = True
        self._playing = False
        for job in (self._prepare_job, self._play_job):
            if job is not None:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
        self._unsubscribe()


def _same(a: Rect, b: Rect) -> bool:
    return all(
        abs(x - y) < 0.01
        for x, y in zip(
            (a.left, a.top, a.right, a.bottom), (b.left, b.top, b.right, b.bottom), strict=True
        )
    )


def _affine_preview(
    layer: Image.Image, rendered: Rect, box: Rect, view: AlignView, shown: tuple[int, int]
) -> Image.Image:
    """Move the last exact render to ``box`` (a cheap preview while dragging; the exact render follows)."""

    assert view.target_size is not None
    k = shown[0] / view.target_size[0]
    visible = (
        max(0, round(max(0.0, rendered.left) * k)),
        max(0, round(max(0.0, rendered.top) * k)),
        min(shown[0], round(min(view.target_size[0], rendered.right) * k)),
        min(shown[1], round(min(view.target_size[1], rendered.bottom) * k)),
    )
    if visible[2] <= visible[0] or visible[3] <= visible[1]:
        return Image.new("RGB", shown, FILL_RGB)
    patch = layer.crop(visible)
    mapping = gestures.affine_between(rendered, box)
    x0, y0 = mapping(visible[0] / k, visible[1] / k)
    x1, y1 = mapping(visible[2] / k, visible[3] / k)
    size = (max(1, round((x1 - x0) * k)), max(1, round((y1 - y0) * k)))
    moved = Image.new("RGB", shown, FILL_RGB)
    moved.paste(patch.resize(size, Image.Resampling.BILINEAR), (round(x0 * k), round(y0 * k)))
    return moved


__all__ = ["AlignCard"]
