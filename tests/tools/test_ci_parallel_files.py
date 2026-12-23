"""CI-CENSUS-XDIST: which test files may run beside others, and a shard run in two groups."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import census_shards as cs  # noqa: E402
import parallel_files as pf  # noqa: E402

FREE = "def test_ok():\n    assert True\n"


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npython_files = ["test_*.py"]\n',
        encoding="utf-8",
    )
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


# --- the rule ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("import tkinter as tk\n", "screen"),
        ("def test_x(tk_root):\n    pass\n", "screen"),
        ("from src.app_factory import build_v2_app\n", "screen"),
        ("lock = SingleInstanceLock(port=1)\n", "single-instance lock"),
        ("from src import main\n", "single-instance lock"),
        ("sock.bind(('127.0.0.1', 0))\n", "network port"),
        ("server = ThreadingHTTPServer(('127.0.0.1', 7860), H)\n", "network port"),
        ("p = Path(tempfile.gettempdir()) / 'x'\n", "fixed temporary path"),
        ("assert threading.active_count() == 1\n", "thread count"),
        (
            "probe = ROOT / 'src' / '_probe.py'\nprobe.write_text('x')\n",
            "writes into the checkout",
        ),
        ("text = (ROOT / 'a').read_text()\n", None),
        ("def broken(:\n", "unreadable"),
        ("server = ThreadingHTTPServer(('127.0.0.1', 0), H)\n", None),
        ("def test_x(tmp_path, monkeypatch):\n    monkeypatch.setenv('A', 'b')\n", None),
        ("observer.bind(child)\n", None),
    ],
)
def test_what_a_file_uses_decides(tmp_path: Path, text: str, reason: str | None) -> None:
    root = _repo(tmp_path, {"tests/api/test_a.py": text})

    assert pf.Classifier(root).reason("tests/api/test_a.py") == reason


def test_a_missing_file_and_every_file_of_a_screen_folder_run_alone(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"tests/gui_v2/test_plain.py": FREE})
    classifier = pf.Classifier(root)

    assert classifier.reason("tests/gui_v2/test_plain.py") == "screen"
    assert classifier.reason("tests/api/test_gone.py") == "unreadable"


def test_a_helper_passes_its_reason_on_also_through_a_relative_import(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "tests/helpers/windows.py": "import tkinter\n",
            "tests/helpers/between.py": "from . import windows\n",
            "tests/app/kit.py": "from tests.helpers.between import x\n",
            "tests/app/test_absolute.py": "from tests.app.kit import x\n",
            "tests/app/test_relative.py": "def test_x():\n    from .kit import x\n",
            "tests/app/test_free.py": FREE,
        },
    )

    free, alone = pf.split(
        ["tests/app/test_absolute.py", "tests/app/test_free.py", "tests/app/test_relative.py"], root
    )

    assert free == ["tests/app/test_free.py"]
    assert alone == {"tests/app/test_absolute.py": "screen", "tests/app/test_relative.py": "screen"}


def test_a_ui_module_counts_only_when_it_opens_its_own_window(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "src/gui/words.py": "TITLE = 'x'\n",
            "src/gui/panels/hub.py": "import tkinter as tk\ndef show():\n    return tk.Tk()\n",
            "tests/app/test_words.py": "from src.gui.words import TITLE\n",
            "tests/app/test_hub.py": "from src.gui.panels import (\n    hub,\n)\n",
            "tests/app/test_patch.py": "NAME = 'src.gui.panels.hub.show'\n",
        },
    )
    classifier = pf.Classifier(root)

    assert classifier.reason("tests/app/test_words.py") is None
    assert classifier.reason("tests/app/test_hub.py") == "screen"
    assert classifier.reason("tests/app/test_patch.py") == "screen"


def test_the_repository_split_is_complete_and_its_named_files_exist() -> None:
    active = cs.active_test_files()
    free, alone = pf.split(active, ROOT)

    assert sorted([*free, *alone]) == active and not set(free) & set(alone)
    assert (
        len(free) > len(active) / 2
    )  # a rule that catches nearly everything would end the gain unnoticed
    assert set(pf.ALONE) <= set(active) and all(pf.ALONE.values())
    assert alone["tests/test_shutdown_paths.py"] == "single-instance lock"


# --- a shard in two groups ------------------------------------------------------------------------------------------


@pytest.fixture
def shard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """One shard run with four workers. pytest-xdist is only on the hosted runners, so its options are recorded and
    dropped, and both groups run as ordinary pytest."""

    calls: list[tuple[str, list[str]]] = []
    ordinary = cs._run_pytest

    def run(argsfile: Path, xml_path: Path, root: Path, extra) -> int:
        calls.append((argsfile.name, list(extra)))
        kept = list(extra)
        if "-n" in kept:
            del kept[kept.index("-n") : kept.index("-n") + 4]
        return ordinary(argsfile, xml_path, root, kept)

    monkeypatch.setattr(cs, "_run_pytest", run)

    def start(files: dict[str, str], workers: int = 4):
        root = _repo(tmp_path, files)
        out = tmp_path / "out"
        code = cs.run_shard(
            1, 0, out, root=root, workers=workers, extra_pytest_args=("-p", "no:cacheprovider")
        )
        return code, root, out, calls

    return start


WINDOW = "import tkinter\ndef test_w():\n    assert True\n"


def test_free_files_get_the_workers_and_the_rest_one_process(shard) -> None:
    code, root, out, calls = shard(
        {"tests/test_a.py": FREE, "tests/test_b.py": FREE, "tests/test_w.py": WINDOW}
    )

    assert code == 0
    assert calls == [
        (
            "census-shard-0.parallel.args",
            ["-p", "no:cacheprovider", "-n", "4", "--dist", "loadfile"],
        ),
        ("census-shard-0.alone.args", ["-p", "no:cacheprovider"]),
    ]
    problems, evidence = cs.verify_results(1, out, root=root, timings=None)
    assert problems == []
    assert evidence["summary"]["passed"] == 3
    assert "| 0 | parallel | 2 | 0 |" in cs.render_aggregate(problems, evidence)


def test_one_worker_is_one_ordinary_run_without_groups(shard) -> None:
    code, root, out, calls = shard({"tests/test_a.py": FREE, "tests/test_w.py": WINDOW}, workers=1)

    assert code == 0
    assert calls == [("census-shard-0.args", ["-p", "no:cacheprovider"])]
    assert "groups" not in json.loads((out / "census-shard-0.manifest.json").read_text("utf-8"))
    assert not list(out.glob("*.parallel.*")) and not list(out.glob("*.alone.*"))
    assert cs.verify_results(1, out, root=root, timings=None)[0] == []


def test_a_failure_in_the_first_group_fails_the_shard_and_the_second_still_runs(shard) -> None:
    code, root, out, calls = shard(
        {"tests/test_a.py": "def test_bad():\n    assert False\n", "tests/test_w.py": WINDOW}
    )

    problems, evidence = cs.verify_results(1, out, root=root, timings=None)
    assert code == 1 and len(calls) == 2
    assert any("in the parallel group" in p for p in problems)
    assert (evidence["summary"]["failed"], evidence["summary"]["passed"]) == (1, 1)


def test_a_group_without_any_test_does_not_fail_a_shard_that_ran_some(shard) -> None:
    code, root, out, _ = shard({"tests/test_a.py": "X = 1\n", "tests/test_w.py": WINDOW})

    assert code == 0
    assert cs.verify_results(1, out, root=root, timings=None)[0] == []
    assert cs.combined_exit_code([5, 5]) == 5
    assert cs.combined_exit_code([5, 2]) == 2


def _edit(path: Path, change) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda out: (out / "census-shard-0.alone.xml").unlink(), "alone group has no result"),
        (
            lambda out: _edit(
                out / "census-shard-0.manifest.json", lambda d: d["groups"]["parallel"].pop()
            ),
            "differ from the split",
        ),
        (
            lambda out: _edit(
                out / "census-shard-0.manifest.json",
                lambda d: d["groups"]["parallel"].extend(d["groups"]["alone"]),
            ),
            "differ from the split",
        ),
        (
            lambda out: _edit(out / "census-shard-0.manifest.json", lambda d: d.pop("groups")),
            "differ from the split",
        ),
        (
            lambda out: _edit(
                out / "census-shard-0.result.json", lambda d: d["groups"].pop("parallel")
            ),
            "parallel group has no result",
        ),
        (
            lambda out: (out / "census-shard-0.alone.xml").write_bytes(
                (out / "census-shard-0.parallel.xml").read_bytes()
            ),
            "ran files outside it",
        ),
        (
            lambda out: (out / "census-shard-0.xml").write_bytes(
                (out / "census-shard-0.alone.xml").read_bytes()
            ),
            "results in its groups",
        ),
    ],
)
def test_verify_fails_closed_on_a_lost_doubled_or_foreign_result(shard, damage, message) -> None:
    _, root, out, _ = shard({"tests/test_a.py": FREE, "tests/test_w.py": WINDOW})
    damage(out)

    problems, _ = cs.verify_results(1, out, root=root, timings=None)

    assert any(message in p for p in problems), problems


def test_a_pytest_that_leaves_no_junit_fails_the_shard(shard, monkeypatch) -> None:
    monkeypatch.setattr(cs, "_run_pytest", lambda *_args: 0)
    code, root, out, _ = shard({"tests/test_a.py": FREE, "tests/test_w.py": WINDOW})

    assert code == 1
    assert cs.verify_results(1, out, root=root, timings=None)[0]


def test_durations_of_tests_that_ran_beside_each_other_never_become_the_weights(shard) -> None:
    _, root, out, _ = shard({"tests/test_a.py": FREE})

    manifest, problems = cs.refresh_timings(1, out, "x", root=root)

    assert manifest is None and any("beside each other" in p for p in problems)


def test_a_worker_count_below_one_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="--workers"):
        cs.run_shard(1, 0, tmp_path / "out", root=tmp_path, workers=0)


# --- hosted wiring -------------------------------------------------------------------------------------------------


def test_hosted_ci_splits_only_a_pull_requests_selection_and_the_trials_own_run() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    lines = [line for line in workflow.splitlines() if "--workers" in line]

    assert len(lines) == 1 and "census_shards.py run-shard" in lines[0]
    assert lines[0].endswith(
        "--workers ${{ (needs.required.outputs.all_tests != 'true' || "
        "github.head_ref == 'claude/ci-parallel-tests') && '4' || '1' }}"
    )
    assert "\npytest-xdist==" in (ROOT / "requirements-ci.txt").read_text(encoding="utf-8")
