"""The roadmap check (tools/ci/roadmap_check.py): no open item may vanish, prompts match rows, and the digest is true."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "roadmap_check_under_test", ROOT / "tools" / "ci" / "roadmap_check.py"
)
assert SPEC and SPEC.loader
roadmap_check = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = roadmap_check
SPEC.loader.exec_module(roadmap_check)

PROMPT = "[prompt](packages-x.md)"
ONE = f"| VIDEO-01B | Workflow versions | ready | | {PROMPT} |"
TWO = f"| AUDIT-21C | Trim tool | rob | Rob's yes | {PROMPT} |"


def _roadmap(*rows: str, closed: tuple[str, ...] = (), commit: str = "0123abc") -> str:
    return "\n".join(
        [
            "# Roadmap",
            f"Reconciled with main at: {commit}",
            "",
            "| Id | Outcome | State | Waits on | Detail |",
            "|---|---|---|---|---|",
            *rows,
            "",
            "## Closed",
            "",
            "| Id | How it closed |",
            "|---|---|",
            *closed,
            "",
        ]
    )


def _tree(root: Path, text: str, prompts: tuple[str, ...] = ("VIDEO-01B", "AUDIT-21C")) -> Path:
    folder = root / "docs" / "roadmap"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ROADMAP.md").write_text(text, encoding="utf-8")
    (folder / "packages-x.md").write_text(
        "\n".join(f"### {name}. Title\n" for name in prompts), encoding="utf-8"
    )
    return root


def test_the_real_roadmap_passes() -> None:
    assert roadmap_check.problems(ROOT) == []


def test_a_sound_roadmap_passes(tmp_path: Path) -> None:
    text = _roadmap(ONE, TWO)
    assert roadmap_check.problems(_tree(tmp_path, text), base=text) == []


def test_an_open_item_may_not_vanish(tmp_path: Path) -> None:
    root = _tree(tmp_path, _roadmap(ONE), prompts=("VIDEO-01B",))
    found = roadmap_check.problems(root, base=_roadmap(ONE, TWO))
    assert len(found) == 1 and "AUDIT-21C was open on main and is gone" in found[0]

    root = _tree(
        tmp_path, _roadmap(ONE, closed=("| AUDIT-21C | PR 900 |",)), prompts=("VIDEO-01B",)
    )
    assert roadmap_check.problems(root, base=_roadmap(ONE, TWO)) == []


def test_a_closed_row_may_be_deleted_later(tmp_path: Path) -> None:
    root = _tree(tmp_path, _roadmap(ONE), prompts=("VIDEO-01B",))
    base = _roadmap(ONE, closed=("| AUDIT-21C | PR 900 |",))
    assert roadmap_check.problems(root, base=base) == []


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (f"| VIDEO-01B | Versions | running | x | {PROMPT} |", "state `running`"),
        (f"| VIDEO-01B | Versions | waits | | {PROMPT} |", "say what it waits on"),
        (f"| VIDEO-01B | | ready | | {PROMPT} |", "has no outcome"),
        ("| VIDEO-01B | Versions | ready | | none |", "needs a link"),
        ("| VIDEO-01B | Versions | ready | | [x](gone.md) |", "does not exist"),
        (f"| VIDEO-01B | Versions | ready | {PROMPT} |", "4 cells, expected 5"),
        (f"| video one | Versions | ready | | {PROMPT} |", "is not an id"),
        (f"{ONE}\n{ONE}", "listed twice"),
    ],
)
def test_malformed_rows_are_named(tmp_path: Path, row: str, expected: str) -> None:
    root = _tree(tmp_path, _roadmap(row), prompts=("VIDEO-01B",))
    assert expected in "\n".join(roadmap_check.problems(root, base=""))


def test_prompts_and_rows_must_match(tmp_path: Path) -> None:
    without_row = _tree(tmp_path / "a", _roadmap(ONE))
    assert "a prompt for AUDIT-21C, which has no open row" in "\n".join(
        roadmap_check.problems(without_row, base="")
    )
    without_prompt = _tree(tmp_path / "b", _roadmap(ONE, TWO), prompts=("VIDEO-01B",))
    assert "AUDIT-21C says its prompt is in packages-x.md" in "\n".join(
        roadmap_check.problems(without_prompt, base="")
    )


def test_a_missing_roadmap_or_reconcile_line_fails(tmp_path: Path) -> None:
    assert "is missing" in roadmap_check.problems(tmp_path, base="")[0]
    text = _roadmap(ONE, TWO).replace("Reconciled with main at: 0123abc", "")
    assert any(
        "Reconciled with main at" in p
        for p in roadmap_check.problems(_tree(tmp_path, text), base="")
    )


def test_merged_work_still_listed_is_found_by_commit_subject() -> None:
    rows = roadmap_check.parse(_roadmap(ONE, TWO)).open
    subjects = [
        "VIDEO-01 part B: versions for v0.48.2 (#880)",
        "AUDIT-21: something else (#881)",
        "PHONE-UX-08: last decision bar (#882)",
    ]
    assert roadmap_check.merged_but_open(rows, subjects) == ["VIDEO-01B (#880)"]


def test_digest_names_a_row_that_waits_on_closed_work() -> None:
    waiting = f"| VIDEO-02A | Next step | waits | AUDIT-21C and a free GPU | {PROMPT} |"
    still_open = roadmap_check.parse(_roadmap(TWO, waiting))
    closed = roadmap_check.parse(_roadmap(waiting, closed=("| AUDIT-21C | PR 900 |",)))

    assert "Waits on closed work" not in roadmap_check.digest(still_open, [])
    assert "VIDEO-02A (closed: AUDIT-21C)." in roadmap_check.digest(closed, [])


def test_digest_reads_the_named_commit_not_the_working_tree(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "start")
    _tree(tmp_path, _roadmap(ONE, TWO, commit=git("rev-parse", "HEAD")))
    git("add", "-A")
    git("commit", "-q", "-m", "AUDIT-21C: trim tool (#901)")
    _tree(tmp_path, _roadmap(ONE), prompts=("VIDEO-01B",))

    script = [
        sys.executable,
        str(ROOT / "tools" / "ci" / "roadmap_check.py"),
        "--root",
        str(tmp_path),
    ]
    out = subprocess.run(
        [*script, "--digest", "--ref", "main"], check=True, capture_output=True, text=True
    ).stdout
    assert "2 open items" in out
    assert "AUDIT-21C (#901) (close them" in out
    assert "Waiting on Rob: AUDIT-21C." in out

    failed = subprocess.run(script, capture_output=True, text=True, check=False)
    assert failed.returncode == 1 and "AUDIT-21C was open on main and is gone" in failed.stderr


def _rows(*names: str) -> list:
    lines = (f"| {name} | Outcome | ready | | [prompt](packages-x.md) |" for name in names)
    return roadmap_check.parse(_roadmap(*lines)).open


def test_a_merged_title_that_starts_with_the_id_closes_the_row() -> None:
    closes, doubts = roadmap_check.closable(
        _rows("MOVE-81", "PMF-1", "PMF-1B"),
        ["PMF-1: model first | on the pack list (#1089)", "MOVE-81: long clips warn (#1111)"],
    )
    assert closes == [
        roadmap_check.Close("MOVE-81", "PR 1111: long clips warn"),
        roadmap_check.Close("PMF-1", "PR 1089: model first / on the pack list"),
    ]
    assert doubts == []


@pytest.mark.parametrize(
    ("row", "subject"),
    [
        ("MAC-AI", "MAC-AI-LEFT: the rest (#1)"),
        ("MAC-AI", "MAC-AI slice 1: condense (#2)"),
        ("MAC-AI", "MAC-AI: phone half (#3)"),
        ("MAC-AI", "MAC-AI: PC half of the picker (#4)"),
        ("MAC-AI", "MAC-AI 2: more families (#5)"),
        ("MAC-AI", "MAC-AI part 2 of the work (#6)"),
        ("VIDEO-01B", "VIDEO-01 part B: versions (#7)"),
        ("MAC-AI-LEFT", "MAC-AI-LEFT: the rest (#8)"),
        ("MAC-AI", "Fence a pilot behind a switch (MAC-AI) (#9)"),
    ],
)
def test_a_part_is_listed_for_a_person_and_never_closed(row: str, subject: str) -> None:
    closes, doubts = roadmap_check.closable(_rows(row), [subject])
    assert closes == []
    assert [name for name, _ in doubts] == [row]


def test_one_part_keeps_a_row_open_and_unmerged_or_longer_ids_do_nothing() -> None:
    subjects = ["MAC-AI: the whole thing (#2)", "MAC-AI: phone half (#1)"]
    assert roadmap_check.closable(_rows("MAC-AI"), subjects)[0] == []
    ignored = ["MAC-AI: not a merge", "MAC-AI2: another row (#3)"]
    assert roadmap_check.closable(_rows("MAC-AI"), ignored) == ([], [])


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_close_is_a_dry_run_until_apply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], newline: str
) -> None:
    def git(*args: str) -> str:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        done = subprocess.run(
            ["git", "-C", str(tmp_path), *identity, *args], capture_output=True, check=True
        )
        return done.stdout.decode().strip()

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "start")
    text = _roadmap(ONE, TWO, closed=("| OLD-1 | PR 1 |",), commit=git("rev-parse", "HEAD"))
    _tree(tmp_path, text, prompts=("AUDIT-21C",))
    path = tmp_path / "docs" / "roadmap" / "ROADMAP.md"
    path.write_bytes(text.replace("\n", newline).encode("utf-8"))
    git("commit", "-q", "--allow-empty", "-m", "VIDEO-01B: versions (#12)")
    head = git("rev-parse", "HEAD")
    before = path.read_bytes()

    args = ["--close", "--root", str(tmp_path), "--ref", "HEAD"]
    assert roadmap_check.main(args) == 0
    assert "Would close 1 row(s)" in capsys.readouterr().out
    assert path.read_bytes() == before

    assert roadmap_check.main([*args, "--apply"]) == 0
    written = path.read_bytes().decode("utf-8")
    assert ONE not in written
    assert f"|---|---|{newline}| VIDEO-01B | PR 12: versions |{newline}| OLD-1 | PR 1 |" in written
    assert written.count(newline) == before.decode().count(newline)
    assert roadmap_check.problems(tmp_path, base="") == []
    assert git("rev-parse", "HEAD") == head


def test_apply_needs_close() -> None:
    with pytest.raises(SystemExit):
        roadmap_check.main(["--apply"])
