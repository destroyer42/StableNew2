"""The warning for new or changed tests without a real assertion."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import assertion_warnings  # noqa: E402
import run_pr_gate  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    identity = [
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "-c",
        "commit.gpgsign=false",
    ]
    subprocess.run(["git", *identity, *args], cwd=repo, check=True, capture_output=True)


def _write(repo: Path, relative: str, text: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _write(tmp_path, "tests/test_old.py", "def test_old():\n    print(1)\n")
    _write(
        tmp_path,
        "tests/helpers/shared.py",
        "def compare(a):\n    assert a\n\n\ndef build(a):\n    return a\n",
    )
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    return tmp_path


def _names(repo: Path) -> list[str]:
    return [name for _, _, name in assertion_warnings.find_unasserted("HEAD", root=repo)]


@pytest.mark.parametrize(
    "body",
    [
        "    assert value",
        "    assert run() == 1",
        "    with pytest.raises(ValueError):\n        run()",
        "    pytest.fail('no')",
        "    mock.assert_called_once_with(1)",
        "    mock.run.assert_not_awaited()",
        "    self.assertEqual(1, run())",
        "    np.testing.assert_allclose(a, b)",
        "    expect(page.locator('a')).to_be_visible()",
        "    check_shape(run())",
        "    if run():\n        raise AssertionError('no')",
    ],
)
def test_an_assertion_is_not_flagged(repo: Path, body: str) -> None:
    _write(repo, "tests/test_new.py", f"def test_new():\n{body}\n")

    assert _names(repo) == []


@pytest.mark.parametrize(
    "source",
    [
        "def same(a):\n    assert a\n\ndef test_new():\n    same(1)\n",
        "def inner(a):\n    assert a\n\ndef outer(a):\n    inner(a)\n\ndef test_new():\n    outer(1)\n",
        "class TestA:\n    def _same(self, a):\n        assert a\n\n    def test_new(self):\n        self._same(1)\n",
        "from tests.helpers.shared import compare\n\ndef test_new():\n    compare(1)\n",
        "from tests.helpers.shared import compare as same\n\ndef test_new():\n    same(1)\n",
        "from tests.helpers import shared\n\ndef test_new():\n    shared.compare(1)\n",
        "import tests.helpers.shared as s\n\ndef test_new():\n    s.compare(1)\n",
        "from .helpers.shared import compare\n\ndef test_new():\n    compare(1)\n",
    ],
)
def test_a_shared_assert_helper_is_accepted(repo: Path, source: str) -> None:
    _write(repo, "tests/test_new.py", source)

    assert _names(repo) == []


@pytest.mark.parametrize(
    "source",
    [
        "def test_new():\n    run()\n",
        "def test_new():\n    assert True\n",
        "def test_new():\n    assert 1 == 1, 'fine'\n",
        "from tests.helpers.shared import build\n\ndef test_new():\n    build(1)\n",
        "def again(a):\n    again(a)\n\ndef test_new():\n    again(1)\n",
        "class TestA:\n    async def test_new(self):\n        await run()\n",
    ],
)
def test_no_real_assertion_is_flagged(repo: Path, source: str) -> None:
    _write(repo, "tests/test_new.py", source)

    assert _names(repo) == ["test_new"]


def test_only_added_or_changed_tests_are_looked_at(repo: Path) -> None:
    _write(
        repo,
        "tests/test_old.py",
        "def test_old():\n    print(1)\n\n\ndef test_added():\n    print(2)\n",
    )

    assert assertion_warnings.find_unasserted("HEAD", root=repo) == [
        ("tests/test_old.py", 5, "test_added")
    ]

    _write(repo, "tests/test_old.py", "def test_old():\n    print(3)\n")

    assert _names(repo) == ["test_old"]


def test_a_moved_test_and_other_files_are_not_flagged(repo: Path) -> None:
    (repo / "tests/test_old.py").rename(repo / "tests/test_moved.py")
    _write(repo, "tests/helpers/more.py", "def test_like():\n    pass\n")
    _write(repo, "tests/test_broken.py", "def test_new(:\n")

    assert _names(repo) == []


def test_it_warns_with_file_and_line_and_never_fails(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _write(repo, "tests/test_new.py", "def test_new():\n    run()\n")

    assert assertion_warnings.main(["--base", "HEAD"], root=repo) == 0
    out = capsys.readouterr().out
    assert "::warning file=tests/test_new.py,line=1::test_new" in out
    assert "WARNING: tests/test_new.py:1: test_new" in out

    assert assertion_warnings.main(["--base", "no-such-ref"], root=repo) == 0
    assert "were not checked" in capsys.readouterr().out


def test_the_gate_and_the_hosted_job_run_it() -> None:
    scripts = [Path(command[1]).name for _, command in run_pr_gate.GATE_STEPS if command[1:]]
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert "assertion_warnings.py" in scripts
    assert "assertion_warnings.py --base ${{ github.event.pull_request.base.sha }}" in workflow
