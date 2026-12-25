"""FARM-2C-3: 200 seeded rounds of faults over two slots: cancel, close, power cut, lost link, lost card, switch.

After every round each job has one final state and at most one published result, was sent to the Mac at most once and
never ran on the other computer, and no computer ever had two running rows. A seed fixes the jobs and the events, not
which thread is first, so a rare failure may need several tries. To repeat one round alone:
``TWO_SLOT_SEED=<seed> pytest tests/queue/test_two_slot_fault_rounds.py -k one_round``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.queue.test_two_slots import ready  # noqa: F401 - a fixture
from tests.queue.two_slot_faults import Round

FIRST_SEED = 20261225_000
ROUNDS = 200
PARTS = 10


def play(folder: Path, seed: int) -> None:
    folder.mkdir()
    this = Round(folder, seed)
    try:
        this.run()
    except BaseException as error:
        error.add_note(f"TWO_SLOT_SEED={seed}; jobs: {this.names}; events: {this.log}")
        raise
    finally:
        this.close()


@pytest.mark.parametrize("part", range(PARTS))
def test_two_slot_fault_rounds(tmp_path: Path, ready: None, part: int) -> None:  # noqa: F811
    for seed in range(FIRST_SEED + part, FIRST_SEED + ROUNDS, PARTS):
        play(tmp_path / str(seed), seed)


@pytest.mark.skipif("TWO_SLOT_SEED" not in os.environ, reason="only to repeat one round")
def test_one_round(tmp_path: Path, ready: None) -> None:  # noqa: F811
    play(tmp_path / "round", int(os.environ["TWO_SLOT_SEED"]))
