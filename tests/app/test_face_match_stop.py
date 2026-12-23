"""FACEMATCH-BLOCKS-EXIT: closing the app while a picture is being scored ends the scorer's child and the worker.

The real scorer and ``run_bounded`` start a real, slow stand-in for ``tools.ident_score``; no face model is needed.
"""

from __future__ import annotations

import hashlib
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psutil
import pytest
from PIL import Image

from src.app.face_match import scorer as scorer_module
from src.app.face_match.held import FileDigests
from src.app.face_match.scorer import IdentScorer
from src.app.face_match.service import FaceMatchService
from src.app.face_match.store import FaceMatchStore
from src.utils import managed_process
from src.utils.thread_registry import get_thread_registry
from tests.helpers.process_state import reset_process_global_runtime_state

#: Far under the child's sleep and the scorer's own timeout, and roomy enough for a busy machine.
STOP_BOUND = 30.0

STAND_IN = """
import json, os, pathlib, sys, time
here = pathlib.Path.cwd()
with (here / "started.txt").open("a") as log:
    print(os.getpid(), file=log)
if (here / "quick").exists():
    out = pathlib.Path(sys.argv[sys.argv.index("--out") + 1])
    out.mkdir(parents=True)
    (out / "report.json").write_text(json.dumps({"items": [{"score": 0.5}]}))
else:
    time.sleep(600)
"""


class Bench:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.reference = self.picture("ref.png", 1)
        self.sent: list[tuple[str, str, str]] = []
        self.services: list[FaceMatchService] = []
        #: What each finished child said, for the message of a wait that gives up.
        self.outcomes: list[str] = []
        self.before = self.processes()

    def processes(self) -> set[int]:
        return {child.pid for child in psutil.Process().children(recursive=True)}

    def picture(self, name: str, shade: int) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (8, 8), (shade, shade, shade)).save(path)
        return path

    def send(self, name: str, shade: int) -> None:
        path = self.picture(f"out/{name}", shade)
        self.sent.append((str(len(self.sent)), FileDigests().of(path), name))

    def children(self) -> list[int]:
        try:
            return [int(line) for line in (self.root / "started.txt").read_text().split()]
        except OSError:
            return []

    def start(self) -> None:
        service = FaceMatchService(
            FaceMatchStore(self.root / "state"),
            None,
            busy=lambda: False,
            output_root=lambda: self.root / "out",
            published=lambda limit: self.sent[:limit],
            rating_folder=self.root / "rating_tasks",
            scorer=IdentScorer(self.root / "forge"),
            references=lambda path, _repository: (self.reference,),
        )
        self.services.append(service)
        service.start()

    def stored(self) -> int:
        store = FaceMatchStore(self.root / "state")
        chosen = hashlib.sha256(FileDigests().of(self.reference).encode()).hexdigest()
        return sum(store.get(digest, chosen) is not None for _, digest, _ in self.sent)

    def wait_until(self, condition: Callable[[], Any], timeout: float = 60.0) -> None:
        deadline = time.monotonic() + timeout
        while not condition():
            assert time.monotonic() < deadline, (
                f"the condition never held; children started: {self.children()}; "
                f"children ended: {self.outcomes or 'none'}"
            )
            time.sleep(0.02)

    def close_app(self) -> None:
        """What the app's shutdown does with this worker: the registry's signal and join, nothing else."""

        started = time.monotonic()
        result = get_thread_registry().shutdown_all(timeout=STOP_BOUND)
        assert time.monotonic() - started < STOP_BOUND
        assert result["timeout"] == 0
        assert not self.processes() - self.before


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Bench]:
    # A regular package: a bare folder loses to the repository's own ``tools`` when PYTHONPATH names the repository,
    # as the gate runner sets it, and the child would then run the real scorer.
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "__init__.py").touch()
    (tmp_path / "tools" / "ident_score.py").write_text(STAND_IN, encoding="utf-8")
    monkeypatch.setattr(scorer_module, "ROOT", tmp_path)
    monkeypatch.setattr(IdentScorer, "installed", lambda self: True)
    monkeypatch.setattr(IdentScorer, "_python", lambda self: Path(sys.executable))
    made = Bench(tmp_path)
    made.send("first.png", 2)
    real = managed_process.run_bounded

    def recorded(command: Any, **options: Any) -> managed_process.ProcessOutcome:
        outcome = real(command, **options)
        made.outcomes.append(
            f"code {outcome.returncode}, cancelled {outcome.cancelled}, "
            f"launch error {outcome.launch_error!r}, stderr {outcome.stderr[-2000:]!r}"
        )
        return outcome

    monkeypatch.setattr(managed_process, "run_bounded", recorded)
    yield made
    for service in made.services:
        service.shutdown(STOP_BOUND)


def test_closing_ends_a_running_score_and_it_is_made_again_next_time(bench: Bench) -> None:
    bench.start()
    bench.wait_until(bench.children)

    bench.close_app()

    assert bench.stored() == 0

    (bench.root / "quick").touch()
    reset_process_global_runtime_state()  # the next start of the app
    bench.start()
    bench.wait_until(lambda: bench.stored() == 1)


def test_a_stop_before_the_child_has_started_leaves_none(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = managed_process.run_bounded
    ended: list[bool] = []

    def stop_first(command: Any, **options: Any) -> managed_process.ProcessOutcome:
        get_thread_registry().begin_shutdown()
        try:
            return real(command, **options)
        finally:
            ended.append(True)

    monkeypatch.setattr(managed_process, "run_bounded", stop_first)
    bench.start()
    bench.wait_until(lambda: ended)

    bench.close_app()

    assert bench.stored() == 0


def test_a_stop_between_two_pictures_starts_no_second_child(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    (bench.root / "quick").touch()
    bench.send("second.png", 3)
    put = FaceMatchStore.put

    def put_then_close(self: FaceMatchStore, *args: Any) -> None:
        put(self, *args)
        get_thread_registry().begin_shutdown()

    monkeypatch.setattr(FaceMatchStore, "put", put_then_close)
    bench.start()
    bench.wait_until(lambda: bench.stored() == 1)

    bench.close_app()

    assert len(bench.children()) == 1
    assert bench.stored() == 1
