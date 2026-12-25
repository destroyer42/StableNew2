# Subsystem: Video
# Role: Decide that a dispatched ComfyUI prompt is stuck, long before the workflow's full time limit.

"""Early endings for the wait on one ComfyUI prompt, clip or picture. No request here: the wait loop feeds what it saw.

- The prompt is gone: ComfyUI answered, again and again for ``PROMPT_MISSING_SECONDS``, that it is in neither its queue
  nor its history. Such a prompt can never finish.
- Sampling is frozen: the progress socket is open, the sampler is between two of its steps, and the step has not moved
  for ``sampling_stall_seconds``.

- Nothing moves outside sampling (loading, the first step, decoding, saving): the socket is open and has brought no event
  of this prompt for ``quiet_seconds``.
- The socket was lost, or never opened, and trying again brought no event of this prompt, for ``lost_socket_seconds``.
- ComfyUI says nothing at all, neither an answer to a status poll nor an event, for ``quiet_seconds``.

- The prompt waits while another program's prompt runs, for ``behind_seconds`` in all. Only our own prompt is removed.

A prompt that waits for our own prompts is not judged, nor is one without a tracker while ComfyUI answers: the full limit
ends those. One unanswered poll proves nothing: it restarts the first clock and does not advance the second.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from src.video.comfy_progress import ComfyPhase

if TYPE_CHECKING:
    from src.video.comfy_progress import ComfyPromptProgress

logger = logging.getLogger(__name__)

PROMPT_MISSING_SECONDS = 60.0
#: A healthy step may be slow (an offloaded model, a context-window clip runs the model several times per step), so the
#: limit is the largest of: this floor, a quarter of the workflow's own full limit, and five times the slowest gap
#: between two steps of this prompt. A step longer than a quarter of the limit would leave no time for the rest.
SAMPLING_STALL_FLOOR_SECONDS = 600.0
SAMPLING_STALL_SHARE_OF_LIMIT = 0.25
SAMPLING_STALL_SLOWEST_STEPS = 5.0
#: One node may work this long without an event. Measured: at most 451 s for all finishing nodes of a prompt together and
#: 71 s for a decode (139 clip records, December 2026), so twice the longest. It also reads the largest model set (39 GB,
#: LTX-2.5) at 43 MB/s. A longer workflow gets a quarter of its full limit, like a sampling step.
QUIET_FLOOR_SECONDS = 900.0
#: Without a socket a slow job looks like a stuck one, so this is longer than the longest whole prompt on record (1,383 s
#: of 1,037), or half the full limit for a longer workflow.
LOST_SOCKET_FLOOR_SECONDS = 1800.0
LOST_SOCKET_SHARE_OF_LIMIT = 0.5
#: A picture's full limit is only 600 to 900 s, below the floors above, so no clock may use more than half of it. The
#: 300 to 450 s left for one node read a 20 GB model at 45 to 70 MB/s; the slowest first step on record took 60 s.
PICTURE_MOST_OF_LIMIT = 0.5
#: A clip's full limit can be 600 to 900 s too. The longest silence a healthy clip can show is all its finishing nodes in
#: one: 451 s on record, and 480 s is four fifths of 600 s. The others are far shorter: 71 s for a decode, 60 s for a
#: first step, 45 s for a step. Below 600 s the share would come under those 451 s, so only the full limit applies there.
CLIP_MOST_OF_LIMIT = 0.8
_CLIP_SHARE_FROM_SECONDS = 600.0
#: How long another program's prompt may keep ours waiting: longer than our own longest prompt (1,383 s), like a lost
#: socket. No more than the clip's or picture's share of the limit, because the rest of it must do for our own work.
BEHIND_ANOTHER_SECONDS = 1800.0
_BEHIND = ComfyPhase("waiting for another program's job in ComfyUI")
_SAY_EVERY_SECONDS = 10.0
#: The prompts this app has waited for, so that one of them running first is not taken for another program's.
_our_prompts: set[str] = set()
#: One wait between two answered polls counts for at most this long, so a PC that slept is not a stall.
_MAX_COUNTED_GAP_SECONDS = 30.0
_WORTH_SAYING_SECONDS = 60.0


def prompt_state(
    client: Any,
    prompt_id: str,
    membership: Callable[[Any, str], str | None],
    *,
    in_history: bool = False,
) -> str:
    """``"running"``, ``"pending"``, ``"behind"`` (it waits and another program's prompt runs), ``"missing"`` (ComfyUI
    answered without it) or ``"unknown"`` (no usable answer).

    A prompt the history still knows (``in_history``) is never missing."""

    _our_prompts.add(prompt_id)
    try:
        queue = client.get_queue()
    except (RuntimeError, ValueError, OSError):  # no answer does not mean the prompt is gone
        return "unknown"
    found = membership(queue, prompt_id)
    if found is not None:
        return "behind" if found == "pending" and _another_program_runs(queue) else found
    listed = isinstance(queue, Mapping) and all(
        isinstance(queue.get(key), (list, tuple)) for key in ("queue_running", "queue_pending")
    )
    return "missing" if listed and not in_history else "unknown"


def _another_program_runs(queue: Mapping[str, Any]) -> bool:
    """ComfyUI lists a prompt as ``[number, prompt id, graph, extra data, outputs]``."""

    for item in queue.get("queue_running") or ():
        if not isinstance(item, (list, tuple)) or len(item) < 2 or str(item[1]) in _our_prompts:
            continue
        extra = item[3] if len(item) > 3 else None
        client_id = extra.get("client_id") if isinstance(extra, Mapping) else None
        if not str(client_id or "").startswith("stablenew-"):  # else from an earlier run of the app
            return True
    return False


def prompt_stalled(prompt_id: str, waited_seconds: float, reason: str) -> TimeoutError:
    """The failure to raise: the full limit's own exception type, so every later step treats it as that timeout."""

    return TimeoutError(
        f"Gave up on Comfy workflow prompt_id '{prompt_id}' after {waited_seconds:.0f} s: {reason}"
    )


class PromptStallWatch:
    """What the wait loop has seen of one prompt; each method returns the reason to give up, or ``None``."""

    def __init__(
        self,
        full_limit_seconds: float,
        *,
        most_of_limit: float = 1.0,
        say_behind: Callable[[float], None] | None = None,
    ) -> None:
        share = SAMPLING_STALL_SHARE_OF_LIMIT * full_limit_seconds
        self._most = most_of_limit * full_limit_seconds
        self._base_limit = max(SAMPLING_STALL_FLOOR_SECONDS, share)
        self._quiet_limit = max(QUIET_FLOOR_SECONDS, share)
        self.lost_socket_seconds = max(
            LOST_SOCKET_FLOOR_SECONDS, LOST_SOCKET_SHARE_OF_LIMIT * full_limit_seconds
        )
        self._progress: ComfyPromptProgress | None = None
        self._signs = 0
        self._quiet = 0.0
        self._silent = 0.0
        self._looked: float | None = None
        self._missing_since: float | None = None
        self._pending = False
        self.behind_seconds = min(self._most, BEHIND_ANOTHER_SECONDS)
        self._say_behind = say_behind
        self._behind = 0.0
        self._behind_seen: float | None = (
            None  # the last look, when it found another program's prompt running
        )
        self._behind_said: float | None = None
        self._step: tuple[str, int, int] | None = None
        self._still = 0.0
        self._slowest = 0.0
        self._last_seen: float | None = None

    @property
    def sampling_stall_seconds(self) -> float:
        return min(self._most, max(self._base_limit, SAMPLING_STALL_SLOWEST_STEPS * self._slowest))

    @property
    def quiet_seconds(self) -> float:
        return min(self._most, self._quiet_limit)

    def unanswered(self, progress: ComfyPromptProgress | None, now: float) -> str | None:
        """A status poll got no answer; the socket may still have brought something."""

        self._missing_since = None
        if progress is not None:
            progress.poll()
        return self._saw_signs(progress, now, answered=False)

    def saw_progress(self, progress: ComfyPromptProgress | None, now: float) -> str | None:
        """A status poll was answered and ``progress`` has been polled."""

        return self._saw_signs(progress, now, answered=True) or self.saw_step(
            progress.sampling_step() if progress is not None else None, now
        )

    def last_known(self) -> str:
        """What the full limit's own failure adds: what this prompt was last seen doing."""

        if self._silent >= _WORTH_SAYING_SECONDS:
            return f"; {self._silent_text()}"
        if self._behind_seen is not None:
            return f"; {self._behind_text()}"
        if self._pending:
            return "; it was still waiting in ComfyUI's queue"
        return f"; {self._quiet_text()}" if self._quiet >= _WORTH_SAYING_SECONDS else ""

    def _saw_signs(
        self, progress: ComfyPromptProgress | None, now: float, *, answered: bool
    ) -> str | None:
        gap = 0.0 if self._looked is None else min(now - self._looked, _MAX_COUNTED_GAP_SECONDS)
        self._looked, self._progress = now, progress
        signs = 0 if progress is None else progress.signs
        news, self._signs = signs != self._signs, signs
        self._silent = 0.0 if answered or news else self._silent + gap
        # Between two sampling steps ``saw_step`` judges, with its own limit.
        judged = progress is not None and not self._pending and progress.sampling_step() is None
        self._quiet = self._quiet + gap if judged and not news else 0.0
        if self._silent >= max(self.quiet_seconds, self.sampling_stall_seconds):
            return self._silent_text()
        hears = progress is not None and progress.hears
        limit = self.quiet_seconds if hears else self.lost_socket_seconds
        return self._quiet_text() if self._quiet >= limit else None

    def _silent_text(self) -> str:
        return (
            f"ComfyUI said nothing at all for {self._silent:.0f} s, no answer to a status request and "
            f"no progress{self._doing()}"
        )

    def _quiet_text(self) -> str:
        if self._progress is not None and self._progress.hears:
            return f"no progress for {self._quiet:.0f} s outside sampling{self._doing()}"
        if self._progress is not None and self._progress.never_opened:
            return f"there was no live progress for {self._quiet:.0f} s: the progress socket never opened"
        return (
            f"the progress socket was lost and opening it again brought no news for "
            f"{self._quiet:.0f} s{self._doing()}"
        )

    def _doing(self) -> str:
        doing = self._progress.last_activity() if self._progress is not None else ""
        return f" (last seen: {doing})" if doing else ""

    def saw_state(self, state: str, now: float) -> str | None:
        self._pending = state in ("pending", "behind")
        if state == "behind":
            self._missing_since = None
            return self._saw_another_program(now)
        self._behind_seen = None
        if state != "missing":
            self._missing_since = None
            return None
        if self._missing_since is None:
            self._missing_since = now
        gone = now - self._missing_since
        if gone < PROMPT_MISSING_SECONDS:
            return None
        return f"ComfyUI no longer has it: in neither its queue nor its history for {gone:.0f} s"

    def _saw_another_program(self, now: float) -> str | None:
        if self._behind_seen is not None:
            self._behind += min(now - self._behind_seen, _MAX_COUNTED_GAP_SECONDS)
        self._behind_seen = now
        if self._behind_said is None:
            logger.info("A prompt of ours waits: ComfyUI is running another program's prompt")
        if self._behind_said is None or now - self._behind_said >= _SAY_EVERY_SECONDS:
            self._behind_said = now
            if self._say_behind is not None:
                self._say_behind(self._behind)
        return self._behind_text() if self._behind >= self.behind_seconds else None

    def _behind_text(self) -> str:
        return f"it waited {self._behind:.0f} s while ComfyUI ran another program's prompt"

    def saw_step(self, step: tuple[str, int, int] | None, now: float) -> str | None:
        """``step`` is ``ComfyPromptProgress.sampling_step()``; ``None`` when nothing can be judged."""

        gap = (
            0.0 if self._last_seen is None else min(now - self._last_seen, _MAX_COUNTED_GAP_SECONDS)
        )
        self._last_seen = now
        if step is None or self._pending:
            self._step, self._still = None, 0.0
            return None
        if step != self._step:
            if self._step is not None and step[0] == self._step[0]:
                self._slowest = max(self._slowest, self._still + gap)
            self._step, self._still = step, 0.0
            return None
        self._still += gap
        if self._still < self.sampling_stall_seconds:
            return None
        return f"sampling stopped at step {step[1]}/{step[2]}: no progress for {self._still:.0f} s"


def clip_stall_watch(
    full_limit_seconds: float, report: Callable[..., None] | None
) -> PromptStallWatch:
    """The watch for a clip; ``report`` is the wait loop's own (seconds, phase) status line."""

    return PromptStallWatch(
        full_limit_seconds,
        most_of_limit=CLIP_MOST_OF_LIMIT if full_limit_seconds >= _CLIP_SHARE_FROM_SECONDS else 1.0,
        say_behind=None if report is None else lambda seconds: report(seconds, _BEHIND),
    )


def picture_stall_watch(
    full_limit_seconds: float, pipeline: Any, job_id: str | None, name: str
) -> PromptStallWatch:
    """The watch for a picture; a wait behind another program shows on the job's status line."""

    emit = getattr(pipeline, "_emit_status_update", None)

    def say_behind(seconds: float) -> None:
        if not callable(emit) or not job_id:
            return
        detail = f"{name}: {_BEHIND.label} ({int(seconds)}s)"
        try:
            emit({"job_id": job_id, "current_stage": "txt2img", "stage_detail": detail})
        except Exception:  # noqa: BLE001 - observability must never abort the wait
            logger.debug("Could not show the wait behind another program", exc_info=True)

    return PromptStallWatch(
        full_limit_seconds, most_of_limit=PICTURE_MOST_OF_LIMIT, say_behind=say_behind
    )


__all__ = [
    "BEHIND_ANOTHER_SECONDS",
    "CLIP_MOST_OF_LIMIT",
    "PICTURE_MOST_OF_LIMIT",
    "PROMPT_MISSING_SECONDS",
    "PromptStallWatch",
    "clip_stall_watch",
    "picture_stall_watch",
    "prompt_stalled",
    "prompt_state",
]
