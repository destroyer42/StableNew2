// PHONE-UX-14A: the header's one status chip. It names the most pressing of "Needs you (N)" (decisions and requests the
// gateway refused), "Saved on this phone (N)" (not yet accepted) and "Sent (N)" (waiting for the PC), shows nothing
// when all is done, and opens the Queue at the section that holds that state (PHONE-UX-14C).

import { bus } from "./bus.js";
import { t } from "./labels.js";
import { notMoved } from "./outbox-store.js";
import { QUEUE_KEY, REJECTED_KEY, readList } from "./outbox.js";

const QUEUE = "#/queue";
const CHIP_TARGET = { needs: "queue.section-needs", saved: "queue.section-phone", sent: "queue.section-phone" };

let requests = { needs: 0, sent: 0 }; // those the PC answered with a problem, or not yet: only the queued feature knows
let wanted = ""; // the section a tap asked for, until the Queue is drawn

// Decisions and requests that were not accepted or went wrong, and a send list that could not be moved.
export const needsCount = () => readList(REJECTED_KEY).length + requests.needs + (notMoved() ? 1 : 0);

// The most pressing state, or null: {state, n}.
export function chipState() {
  const needs = needsCount();
  if (needs) return { state: "needs", n: needs };
  const saved = readList(QUEUE_KEY).length;
  if (saved) return { state: "saved", n: saved };
  return requests.sent ? { state: "sent", n: requests.sent } : null;
}

export function showBadges() {
  const chip = document.getElementById("status-chip");
  if (!chip) return;
  const now = chipState();
  chip.hidden = !now;
  if (now) {
    chip.textContent = t(`queue.chip.${now.state}`, { n: now.n });
    chip.dataset.state = now.state;
  } else {
    delete chip.dataset.state;
    chip.textContent = "";
  }
}

// Called by the feature that knows how many requests wait for the PC, and how many need the owner.
export function setRequests(now) {
  requests = now;
  showBadges();
}

// The Queue calls this once it is drawn: the section the chip was tapped for comes into view.
export function showWanted() {
  if (wanted) document.querySelector(`[data-hook="${wanted}"]`)?.scrollIntoView();
  wanted = "";
}

// Opens the Queue at the section that holds a state.
export function openQueueAt(state) {
  wanted = CHIP_TARGET[state];
  if (location.hash === QUEUE) showWanted();
  else location.hash = QUEUE;
}

export function startChip() {
  const chip = document.getElementById("status-chip");
  chip.addEventListener("click", () => {
    const now = chipState();
    if (now) openQueueAt(now.state);
  });
  bus.on("unsent:changed", showBadges);
  showBadges();
}
