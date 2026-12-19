// PHONE-UX-14A: the header's one status chip. It names the most pressing of "Needs you (N)" (decisions and requests the
// gateway refused), "Saved on this phone (N)" (not yet accepted) and "Sent (N)" (waiting for the PC), shows nothing
// when all is done, and opens the screen that holds that state.

import { bus } from "./bus.js";
import { t } from "./labels.js";
import { QUEUE_KEY, REJECTED_KEY, readList } from "./outbox.js";

// Where a tap goes. 14B and 14C point these at the Queue's own sections.
export const CHIP_TARGET = { needs: "#/rejected", saved: "#/queue", sent: "#/requests" };

let sentCount = 0; // requests the PC has not answered: only the queued feature knows them

// The most pressing state, or null: {state, n}.
export function chipState() {
  const needs = readList(REJECTED_KEY).length;
  if (needs) return { state: "needs", n: needs };
  const saved = readList(QUEUE_KEY).length;
  if (saved) return { state: "saved", n: saved };
  return sentCount ? { state: "sent", n: sentCount } : null;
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

// Called by the feature that knows how many requests wait for the PC.
export function setSent(n) {
  if (n === sentCount) return;
  sentCount = n;
  showBadges();
}

export function startChip() {
  const chip = document.getElementById("status-chip");
  chip.addEventListener("click", () => {
    const now = chipState();
    if (now) location.hash = CHIP_TARGET[now.state];
  });
  bus.on("unsent:changed", showBadges);
  showBadges();
}
