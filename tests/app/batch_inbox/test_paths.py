"""Source paths: absolute local files under an allowed root, with links resolved before the root check."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.app.batch_inbox import BatchRejected, RejectReason, parse_batch_bytes
from src.app.batch_inbox import paths as inbox_paths
from src.app.batch_inbox.paths import resolve_source_path

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows path forms")


def reason_for(text: str, roots) -> RejectReason:
    with pytest.raises(BatchRejected) as caught:
        resolve_source_path(text, roots)
    return caught.value.reason


def link_folder(link: Path, target: Path) -> None:
    """A junction on Windows (no privilege needed), a symlink elsewhere."""

    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.fixture
def no_filesystem(monkeypatch):
    """A refused spelling must be refused before anything is opened or looked up."""

    def touched(*args, **kwargs):
        raise AssertionError("the filesystem was touched")

    for name in ("realpath", "islink", "isjunction"):
        monkeypatch.setattr(os.path, name, touched)
    monkeypatch.setattr(Path, "open", touched)
    monkeypatch.setattr(Path, "stat", touched)


def test_a_file_under_a_root_resolves(inbox):
    assert resolve_source_path(str(inbox.source), [inbox.root]) == inbox.source.resolve()


def test_forward_slashes_name_the_same_file(inbox):
    resolved = resolve_source_path(inbox.source.as_posix(), [inbox.root])

    assert resolved == inbox.source.resolve()


@pytest.mark.parametrize(
    "text",
    [
        "\\\\host\\share\\a.png",
        "//host/share/a.png",
        "\\\\?\\C:\\a.png",
        "\\\\.\\PhysicalDrive0",
        "//./pipe/x",
        "\\\\?\\UNC\\host\\share\\a.png",
        "\\??\\C:\\a.png",
        "a.png",
        "subjects/a.png",
        "..\\a.png",
        "~/a.png",
        "%USERPROFILE%\\a.png",
        "file:///c:/a.png",
        "https://example.invalid/a.png",
        "",
        "x" * 1025,
    ],
)
def test_unc_device_relative_and_url_forms_are_refused_untouched(inbox, no_filesystem, text):
    assert reason_for(text, [inbox.root]) is RejectReason.SOURCE_PATH_REFUSED


@pytest.mark.parametrize(
    "tail",
    [
        "a.png:stream",
        "..",
        "sub\\..\\a.png",
        "./a.png",
        "NUL",
        "con.png",
        "COM1",
        "lpt9.txt",
        "a.png.",
        "a.png ",
        "a?.png",
        "a*",
        "a\x00.png",
        "a\n.png",
    ],
)
def test_streams_traversal_and_device_names_under_a_root_are_refused(inbox, no_filesystem, tail):
    text = f"{inbox.root}{os.sep}{tail}"

    assert reason_for(text, [inbox.root]) is RejectReason.SOURCE_PATH_REFUSED


@windows_only
@pytest.mark.parametrize("text", ["C:a.png", "\\a.png", "/home/x/a.png"])
def test_drive_relative_and_rootless_paths_are_refused(inbox, no_filesystem, text):
    assert reason_for(text, [inbox.root]) is RejectReason.SOURCE_PATH_REFUSED


def test_a_file_outside_every_root_is_refused(inbox):
    assert reason_for(str(inbox.outside), [inbox.root]) is RejectReason.SOURCE_OUTSIDE_ROOTS


def test_a_folder_with_a_roots_name_as_a_prefix_is_outside(inbox):
    sibling = inbox.root.with_name(inbox.root.name + "-other")
    sibling.mkdir()
    (sibling / "a.png").write_bytes(b"x")

    assert reason_for(str(sibling / "a.png"), [inbox.root]) is RejectReason.SOURCE_OUTSIDE_ROOTS


@pytest.mark.parametrize("roots", [[], ["relative"], ["\\\\host\\share"], [""]])
def test_with_no_usable_root_every_path_is_refused(inbox, roots):
    assert reason_for(str(inbox.source), roots) is RejectReason.SOURCE_OUTSIDE_ROOTS


@pytest.mark.parametrize("name", ["missing.png", ""])
def test_a_missing_file_or_a_folder_is_unreadable(inbox, name):
    text = str(inbox.root / name) if name else str(inbox.root)

    assert reason_for(text, [inbox.root]) is RejectReason.SOURCE_UNREADABLE


def test_a_file_that_cannot_be_opened_is_unreadable(inbox, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "open", denied)

    assert reason_for(str(inbox.source), [inbox.root]) is RejectReason.SOURCE_UNREADABLE


def test_a_link_that_leaves_the_root_is_refused(inbox):
    link_folder(inbox.root / "way-out", inbox.outside.parent)

    text = str(inbox.root / "way-out" / inbox.outside.name)

    assert reason_for(text, [inbox.root]) is RejectReason.SOURCE_OUTSIDE_ROOTS


def test_a_link_that_stays_in_the_root_is_followed(inbox):
    real = inbox.root / "real"
    real.mkdir()
    (real / "b.png").write_bytes(b"x")
    link_folder(inbox.root / "alias", real)

    resolved = resolve_source_path(str(inbox.root / "alias" / "b.png"), [inbox.root])

    assert resolved == (real / "b.png").resolve()


def test_a_root_reached_through_a_link_allows_both_spellings(inbox, tmp_path):
    link_folder(tmp_path / "shortcut", inbox.root)
    root = tmp_path / "shortcut"

    for text in (root / "a.png", inbox.source):
        assert resolve_source_path(str(text), [root]) == inbox.source.resolve()


@pytest.mark.parametrize("target", ["\\\\host\\share", "\\\\?\\UNC\\host\\share", "\\\\.\\pipe\\x"])
def test_a_link_to_a_unc_or_device_target_is_never_followed(inbox, monkeypatch, target):
    link = inbox.root / "net"
    real_realpath = os.path.realpath
    monkeypatch.setattr(os.path, "islink", lambda path: Path(path) == link)
    monkeypatch.setattr(os, "readlink", lambda path: target)

    def realpath(path, **kwargs):
        assert "host" not in str(path) and "pipe" not in str(path)
        return real_realpath(path, **kwargs)

    monkeypatch.setattr(os.path, "realpath", realpath)

    assert reason_for(str(link / "a.png"), [inbox.root]) is RejectReason.SOURCE_PATH_REFUSED


def test_a_link_loop_ends(inbox, monkeypatch):
    link = inbox.root / "loop"
    monkeypatch.setattr(os.path, "islink", lambda path: Path(path) == link)
    monkeypatch.setattr(os, "readlink", lambda path: str(link))

    assert reason_for(str(link / "a.png"), [inbox.root]) is RejectReason.SOURCE_PATH_REFUSED


def test_a_mapped_network_drive_is_refused(inbox, monkeypatch):
    monkeypatch.setattr(inbox_paths, "_is_remote_drive", lambda path: True)

    assert reason_for(str(inbox.source), [inbox.root]) is RejectReason.SOURCE_PATH_REFUSED


@pytest.mark.parametrize(
    "field",
    ["sources", "end_anchor_path", "mid_anchor_paths", "pose_video_path", "suite", "source"],
)
def test_every_path_field_of_a_batch_is_checked(inbox, field):
    outside = str(inbox.outside)
    intent = {
        "sources": inbox.video(sources=[outside]),
        "end_anchor_path": inbox.video(fields={"end_anchor_path": outside}),
        "mid_anchor_paths": inbox.video(fields={"mid_anchor_paths": [outside]}),
        "pose_video_path": inbox.video(fields={"pose_video_path": outside}),
        "suite": inbox.eval_suite(suite=outside),
        "source": inbox.recipe(source=outside),
    }[field]

    with pytest.raises(BatchRejected) as caught:
        parse_batch_bytes(inbox.encode(inbox.batch(intents=[intent])), source_roots=[inbox.root])

    assert caught.value.reason is RejectReason.SOURCE_OUTSIDE_ROOTS
