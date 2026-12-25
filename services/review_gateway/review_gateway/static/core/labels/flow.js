// PHONE-UX-13: the "flow" wording: the three steps of a request to the PC, the same for every feature. Strict JSON between the markers (see labels.js).

export const flow =
  /* labels:begin */
  {
    "steps": "Steps of this request",
    "setup": "Set up",
    "check": "Check with the PC",
    "later": "Queue for later",
    "queue": "Queue",
    "queue_n": "Queue {n}",
    "save": "Save",
    "back": "Back",
    "close": "Close",
    "same": "Same options as last time.",
    "differs": "Different from last time: {options}.",
    "left_out": "{label} as the PC has it",
    "asking": "The PC is checking this…",
    "sending": "Sent to the PC…",
    "away": "The PC is away. It checks this when it is back and queues it with any warnings.",
    "unreachable": "The PC cannot be reached now. It can check and queue this when it is back.",
    "gone": "The PC cannot be reached now.",
    "looking": "Checking that the PC is there…",
    "silent": "The PC has not answered yet. It may be off.",
    "busy": "Too many requests from this phone for now.",
    "not_sent": "Not sent: {code}.",
    "not_queued": "Not queued: {reason}",
    "no_connection": "no connection",
    "maybe_sent": "No answer came back, so this may have been queued. Look in Queue before you ask again.",
    "saved_again": "No answer came back. Saved on this phone and sent again as the same request, so it is not queued twice.",
    "sources": "What will run, and why",
    "sources_all": "Show all",
    "changed": "The PC's summary changed. Check it again.",
    "kept": "Saved; the PC runs it when it can"
  }
  /* labels:end */
;
