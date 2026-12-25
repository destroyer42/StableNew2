// PHONE-UX-14: the "queue" wording (the header's status chip, the tab's sections). Strict JSON between the markers (see labels.js).

export const queue =
  /* labels:begin */
  {
    "chip": { "needs": "Needs you ({n})", "saved": "Saved on this phone ({n})", "sent": "Sent ({n})" },
    "section": {
      "pc": "The PC",
      "engines": "Forge and ComfyUI",
      "needs": "Needs you ({n})",
      "phone": "From this phone",
      "next": "Up next on the PC",
      "next_count": "Up next on the PC ({n})",
      "done": "Done today",
      "earlier": "Earlier"
    },
    "running_on": { "local": "On this PC", "mac": "On the Mac", "unreadable": "Its computer cannot be read" },
    "engine_last_ran": "last ran {age} ago",
    "cancel": {
      "held": "Cancelling {job}",
      "row": "Being cancelled",
      "left": "The cancel of {job} was not finished before the app was left. The job is still waiting.",
      "again": "Cancel job",
      "keep": "Keep the job"
    },
    "move": {
      "title": "Move",
      "note": "Among the waiting jobs of its priority.",
      "front": "⇈ Front",
      "up": "▲ Up",
      "down": "▼ Down",
      "back": "⇊ Back"
    },
    "decision_saved": "1 decision is saved here. It goes out when this phone reaches the PC.",
    "decisions_saved": "{n} decisions are saved here. They go out when this phone reaches the PC.",
    "none_today": "Nothing has finished today.",
    "paused": "The queue is paused.",
    "paused_by": "Paused by {who} since {when}."
  }
  /* labels:end */;
