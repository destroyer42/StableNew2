"""The phone's switch for one job on each computer (FARM-2B-3): the same call as the PC's check box."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.app.phone_control.plan import ActionRefused
from src.controller.job_service_two_slots import switch_two_slots
from src.queue.two_slots import TwoSlotsRefused

#: The whole queue's, so no target.
TWO_SLOTS_OPS = frozenset({"two_slots_on", "two_slots_off"})


def state_of(queue: Any) -> dict[str, Any]:
    """``on``, ``available`` (may it be turned on) and ``reason`` (why not)."""
    return dict(queue.two_slots_state())


def switch(
    service: Any, op: str
) -> tuple[str, tuple[str, ...], tuple[str, ...], Callable[[], None]]:
    """The title, the lines, the state and the act of one switch."""
    on = op == "two_slots_on"
    state = state_of(service.job_queue)
    if state["on"] == on:
        raise ActionRefused("no_change")
    if on and not state["available"]:
        raise ActionRefused("operation_unsupported")

    def apply() -> None:
        try:
            switch_two_slots(service, on)
        except TwoSlotsRefused as error:
            raise ActionRefused("operation_unsupported") from error

    if on:
        lines = ("The PC and the Mac each run one job at the same time.",)
        return "Use both computers at the same time", lines, (str(on),), apply
    lines = ("One job in total runs again. Jobs that run now finish first.",)
    return "Run one job at a time", lines, (str(on),), apply


__all__ = ["TWO_SLOTS_OPS", "state_of", "switch"]
