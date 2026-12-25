"""Save frame... in the PC Review tab keeps the picture the phone's Frame keeps (temporary folders, synthetic clips)."""

# ruff: noqa: F811

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.gui.view_contracts.review_workspace_contract import item_key
from src.gui.views import review_clip_frame_v2 as frames
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.review import clip_desk_frame as desk
from src.review.clip_frames import frame_path, read_lineage
from src.video.review_preview import PreviewClip, PreviewResult, prepare_review_preview
from tests.app.test_phone_use_frame import FRAMES, _clip, _digest, needs_ffmpeg
from tests.gui_v2.edit_work_helpers import use_manual_registry
from tests.gui_v2.test_review_clips_gui import _open_mixed, _state


def _preview(path, count: int = 5) -> PreviewClip:
    raw = b"".join(bytes([shade * 20]) * (8 * 6 * 3) for shade in range(count))
    return PreviewClip(str(path), 8, 6, 64, 48, 16.0, count, count, count / 16, raw)


@needs_ffmpeg
def test_a_frame_is_kept_once_under_the_phones_name_with_its_lineage(tmp_path) -> None:
    clip, root = _clip(tmp_path / "walk.mp4"), tmp_path / "output"
    before = _digest(clip)

    kept = desk.save_clip_frame(clip, 3, root, None)
    assert kept.written and kept.path == frame_path(root, before, 3)
    assert (kept.width, kept.height) == (64, 48)
    lineage = read_lineage(kept.path)
    assert lineage is not None and (lineage["artifact_sha256"], lineage["frame"]) == (before, 3)

    written = kept.path.read_bytes()
    assert not desk.save_clip_frame(clip, 3, root, None).written
    assert kept.path.read_bytes() == written and _digest(clip) == before

    last = desk.save_clip_frame(clip, None, root, None)
    assert last.path == frame_path(root, before, FRAMES - 1)
    assert desk.frame_origin_text(kept.path, {before: "walk.mp4"}).startswith("Frame 3 of walk.mp4")
    assert before[:16] in desk.frame_origin_text(kept.path, {})


@needs_ffmpeg
def test_a_frame_outside_the_clip_and_a_missing_clip_write_nothing(tmp_path) -> None:
    clip, root = _clip(tmp_path / "walk.mp4"), tmp_path / "output"
    with pytest.raises(desk.ClipFrameNotSaved):
        desk.save_clip_frame(clip, FRAMES, root, None)
    clip.unlink()
    with pytest.raises(desk.ClipFrameNotSaved, match="gone"):
        desk.save_clip_frame(clip, 0, root, None)
    assert not root.exists()


def test_a_varying_frame_rate_gives_only_the_last_frame(tmp_path, monkeypatch) -> None:
    clip = tmp_path / "walk.mp4"
    clip.write_bytes(b"clip")
    facts = SimpleNamespace(
        frame_count=9, fps_rational="16/1", reported_fps=16.0, fps_is_variable_suspected=True
    )
    monkeypatch.setattr(
        desk, "inspect_driving_video", lambda *_args, **_kwargs: SimpleNamespace(facts=facts)
    )
    asked: list[tuple[int, bool]] = []
    monkeypatch.setattr(
        desk, "keep_frame", lambda *_args, **found: asked.append((found["frame"], found["last"]))
    )
    with pytest.raises(desk.ClipFrameNotSaved, match="varies"):
        desk.save_clip_frame(clip, 2, tmp_path, None)
    desk.save_clip_frame(clip, None, tmp_path, None)
    assert asked == [(8, True)]


@pytest.mark.gui
def test_the_window_opens_on_the_shown_frame_and_saves_the_one_stepped_to(
    tk_root, tmp_path, monkeypatch
):
    tab = ReviewTabFrame(tk_root)
    try:
        image, clips, _writer = _open_mixed(tab, tmp_path)
        assert _state(tab, "save_frame_button") == "disabled"
        tab._select_key(item_key(clips[0]))
        assert _state(tab, "save_frame_button") == "normal"

        said: list[str] = []
        monkeypatch.setattr(
            frames.messagebox, "showinfo", lambda _title, text, **_kwargs: said.append(text)
        )
        monkeypatch.setattr(tab.preview, "shown_frame", lambda: None)
        tab.save_frame_button.invoke()
        assert said and tab._save_frame_window is None  # nothing is on screen yet

        monkeypatch.setattr(tab.preview, "shown_frame", lambda: (_preview(clips[0]), 2))
        registry = use_manual_registry(monkeypatch)
        picture = tmp_path / "output" / "clip_stills" / "kept_frame000003.png"
        asked: list[tuple] = []

        def keep(clip, frame, root, _repository):
            asked.append((clip, frame, root))
            picture.parent.mkdir(parents=True, exist_ok=True)
            picture.write_bytes(image.read_bytes())
            return SimpleNamespace(
                path=picture, written=True, width=8, height=6, lineage=SimpleNamespace(frame=frame)
            )

        monkeypatch.setattr(frames, "save_clip_frame", keep)
        tab.save_frame_button.invoke()
        window = tab._save_frame_window
        assert window.position == 2
        window.step(1)
        window.save_button.invoke()
        assert asked == []  # read off the Tk thread
        registry.run_all()
        assert asked == [(clips[0], 3, tmp_path / "output")]
        assert "frame 3 of walk.mp4" in window.status_var.get()

        monkeypatch.setattr(tab, "_confirm_incoming_replacement", lambda: True)
        window.show_button.invoke()
        assert tab._selected_image_path == picture and clips[0] in tab._session.paths()
        assert not window.winfo_exists()
    finally:
        tab.destroy()


@pytest.mark.gui
def test_the_window_closes_when_review_hides_its_media(tk_root, tmp_path, monkeypatch):
    tab = ReviewTabFrame(tk_root)
    try:
        _image, clips, _writer = _open_mixed(tab, tmp_path)
        tab._select_key(item_key(clips[0]))
        monkeypatch.setattr(tab.preview, "shown_frame", lambda: (_preview(clips[0]), 0))
        tab.save_frame_button.invoke()
        window = tab._save_frame_window
        tab.preview.event_generate("<<MediaHidden>>")
        assert not window.winfo_exists()
    finally:
        tab.destroy()


@needs_ffmpeg
def test_a_later_part_of_a_clip_is_the_same_frames(tmp_path) -> None:
    clip = _clip(tmp_path / "walk.mp4")
    whole = prepare_review_preview(clip).clip
    part = prepare_review_preview(clip, start_frame=3, max_frames=2).clip
    assert whole is not None and part is not None
    assert (part.first_frame, part.frame_count) == (3, 2)
    for at in range(2):
        assert part.frame_image(at).tobytes() == whole.frame_image(3 + at).tobytes()


@pytest.mark.gui
def test_every_frame_of_a_long_clip_can_be_picked_a_part_at_a_time(
    tk_root, tmp_path, monkeypatch
) -> None:
    total, part = 300, 8

    def clip_from(start: int, said: int = total) -> PreviewClip:
        count = min(part, total - start)
        raw = bytes(8 * 6 * 3 * count)
        path = str(tmp_path / "long.mp4")
        return PreviewClip(path, 8, 6, 64, 48, 16.0, count, said, 20.0, raw, first_frame=start)

    starts: list[int] = []

    def read(path, *, start_frame, **_kwargs) -> PreviewResult:
        starts.append(start_frame)
        if start_frame >= total:
            return PreviewResult(str(path), "failed", message="No frame.")
        return PreviewResult(str(path), "ok", clip_from(start_frame))

    monkeypatch.setattr(frames, "prepare_review_preview", read)
    registry = use_manual_registry(monkeypatch)
    tk_root._output_root = lambda: tmp_path
    tk_root._review_repository = lambda: None
    window = frames.SaveFrameDialog(tk_root, tmp_path / "long.mp4", clip_from(0, total + 5), 7)
    try:
        window.step(1)
        assert starts == [] and window.position == 7  # read off the Tk thread
        assert str(window.save_button.cget("state")) == "disabled"
        registry.run_all()
        assert (starts, window.position) == ([8], 8)
        assert str(window.save_button.cget("state")) == "normal"

        window.go_var.set("250")
        window.go_button.invoke()
        registry.run_all()
        assert window.position == 250 and window._clip.frame_count == part  # one part held

        window.step(-1)
        registry.run_all()
        assert window.position == 249 and starts[-1] < 249 < starts[-1] + part
        read_so_far = len(starts)
        window.step(-1)
        assert window.position == 248 and len(starts) == read_so_far

        window.go_var.set("302")  # the clip has fewer frames than it says
        window.go_button.invoke()
        registry.run_all()
        assert window.position == 248 and "cannot be shown" in window.status_var.get()
        assert str(window.save_button.cget("state")) == "normal"

        for text in ("305", "-1", "x", ""):
            window.go_var.set(text)
            window.go_button.invoke()
            assert window.position == 248 and "from 0 to 304" in window.status_var.get()
    finally:
        window.destroy()
        del tk_root._output_root, tk_root._review_repository
