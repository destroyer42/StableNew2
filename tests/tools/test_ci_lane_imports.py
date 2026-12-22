"""CI-SPEED-3: the lanes that reach a ``tests`` module, on a small made-up tree."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import lane_imports  # noqa: E402
import validation_plan as vp  # noqa: E402

pytestmark = pytest.mark.tool_nightly

TREE = {
    "tests/__init__.py": "",
    "tests/conftest.py": "from tests.helpers.always import X\n",
    "tests/helpers/__init__.py": "",
    "tests/helpers/always.py": "X = 1\n",
    "tests/helpers/phone.py": "",
    "tests/helpers/win.py": "from tests.helpers.deep import X\n",
    "tests/helpers/deep.py": "X = 1\n",
    "tests/helpers/video.py": "",
    "tests/helpers/plain.py": "",
    "tests/helpers/orphan.py": "",
    "tests/helpers/orphan_user.py": "from tests.helpers import orphan\n",
    "tests/helpers/child.py": "",
    "tests/helpers/by_path.py": "",
    "tests/helpers/in_code.py": "",
    "tests/app/conftest.py": "import sibling_support\n",
    "tests/app/sibling_support.py": "",
    "tests/app/test_win.py": (
        "from tests.helpers import win\n"
        "CHILD = 'from tests.helpers.child import y'\n"
        "PATH = 'by_path.py'\n"
    ),
    "tests/video/test_clip.py": (
        "from ..helpers import video\nfrom tests.app.test_win import CHILD\nneeds_ffmpeg = 1\n"
    ),
    "tests/phone_e2e/test_screen.py": "from tests.helpers.phone import y\n",
    "tests/pipeline/test_other.py": (
        "from tests.helpers import plain\nimport tests.helpers.in_code\n"
    ),
}


def _tree(tmp_path: Path, **extra: str) -> Path:
    for path, text in {**TREE, **extra}.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return tmp_path


def _reach(root: Path, *changed: str) -> set[str] | None:
    return lane_imports.lanes_reaching(
        changed,
        root=root,
        windows_targets=vp.WINDOWS_LANE_TARGETS,
        ffmpeg_guard=vp.FFMPEG_GUARD,
        phone_tree=vp.PHONE_E2E_TREE,
    )


@pytest.mark.parametrize(
    ("module", "lanes"),
    [
        ("tests/helpers/phone.py", {"phone_e2e"}),
        ("tests/helpers/video.py", {"ffmpeg_lane"}),
        ("tests/helpers/win.py", {"windows", "ffmpeg_lane"}),  # the video test imports the app test
        ("tests/helpers/deep.py", {"windows", "ffmpeg_lane"}),  # transitively
        ("tests/helpers/child.py", {"windows", "ffmpeg_lane"}),  # named in child-process code
        ("tests/helpers/by_path.py", {"windows", "ffmpeg_lane"}),  # loaded by file name
        ("tests/app/sibling_support.py", {"windows"}),  # a lane's conftest, bare import
        ("tests/helpers/plain.py", set()),  # only a test outside every lane
        ("tests/helpers/in_code.py", set()),
        ("tests/app/test_win.py", {"windows", "ffmpeg_lane"}),
        ("tests/pipeline/test_other.py", set()),  # a test nobody imports needs no lane
    ],
)
def test_a_module_selects_the_lanes_that_import_it(
    tmp_path: Path, module: str, lanes: set[str]
) -> None:
    assert _reach(_tree(tmp_path), module) == lanes


@pytest.mark.parametrize(
    "module",
    [
        "tests/helpers/always.py",  # the root conftest loads it
        "tests/helpers/__init__.py",
        "tests/helpers/orphan.py",  # only a helper nobody imports uses it
        "tests/helpers/orphan_user.py",
        "tests/helpers/deleted.py",  # gone, and nothing left imports it
    ],
)
def test_what_cannot_be_resolved_runs_every_lane(tmp_path: Path, module: str) -> None:
    assert _reach(_tree(tmp_path), module) is None


def test_a_deleted_module_still_finds_whoever_imports_it(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / "tests/helpers/phone.py").unlink()
    assert _reach(root, "tests/helpers/phone.py") == {"phone_e2e"}


@pytest.mark.parametrize(
    "extra",
    [
        {"tests/helpers/broken.py": "def (:\n"},
        {"tests/pipeline/test_p.py": "pytest_plugins = ['tests.helpers.plain']\n"},
        {"tests/pipeline/test_p.py": "pytest_plugins = NAMES\n"},
        {"tools/run.py": "import tests.helpers.plain\n"},
        {"pytest.ini": "[pytest]\naddopts = -p tests.helpers.plain\n"},
    ],
)
def test_unreadable_files_plugins_and_outside_names_run_every_lane(
    tmp_path: Path, extra: dict[str, str]
) -> None:
    assert _reach(_tree(tmp_path, **extra), "tests/helpers/plain.py") is None


def test_an_outside_name_matches_whole_names_only(tmp_path: Path) -> None:
    other = "# as in tests/helpers/plain.py\nNAME = 'tests.helpers.plain_two'\n"
    root = _tree(tmp_path, **{"tools/run.py": other})
    assert _reach(root, "tests/helpers/plain.py") == set()


def test_a_lane_that_builds_a_tests_module_name_runs_for_every_helper(tmp_path: Path) -> None:
    loader = "import importlib\nimportlib.import_module('tests.helpers.' + name)\n"
    root = _tree(tmp_path, **{"tests/phone_e2e/test_load.py": loader})
    assert _reach(root, "tests/helpers/plain.py") == {"phone_e2e"}
    assert _reach(root, "tests/pipeline/test_other.py") == set()


def test_a_word_or_a_sentence_is_not_a_mention(tmp_path: Path) -> None:
    text = 'KEY = "plain"\n"""About the phone tests."""\nimportlib.import_module(name)\n'
    root = _tree(tmp_path, **{"tests/phone_e2e/test_words.py": text})
    assert _reach(root, "tests/helpers/plain.py") == set()


def test_the_real_tree_keeps_shared_helpers_in_their_lanes() -> None:
    assert _reach(ROOT, "tests/helpers/clip_recipe_cases.py") == {"phone_e2e"}
    assert _reach(ROOT, "tests/helpers/video_tab_driver.py") == {"ffmpeg_lane", "windows"}
    assert _reach(ROOT, "tests/helpers/host_isolation.py") is None
