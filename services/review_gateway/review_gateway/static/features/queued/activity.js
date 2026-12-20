// PHONE-UX-14C: what this phone puts in the Queue tab: "Needs you" (what the gateway or the PC refused, and what the PC
// took with a warning) and "From this phone" (what is saved here and what the PC has not answered).

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { QUEUE_KEY, isRequest, readList } from "../../core/outbox.js";
import { rejectedRows } from "../../core/rejected.js";
import { needsOwner, pending, unsent, waitingRow } from "./queued.js";
import { entryRow, localRow } from "./waiting.js";

const heading = (text, hook) => el("h2", { class: "queue-heading", text, hook });

function needsYou() {
  const rows = [...rejectedRows(), ...needsOwner().map(entryRow)];
  return rows.length ? [heading(t("queue.section.needs", { n: rows.length }), "queue.section-needs"), ...rows] : [];
}

// Decisions are only counted: each is on its picture, and there may be hundreds.
function fromThisPhone() {
  const decisions = readList(QUEUE_KEY).filter((entry) => !isRequest(entry)).length;
  const saved = decisions === 1 ? t("queue.decision_saved") : t("queue.decisions_saved", { n: decisions });
  const rows = [
    decisions ? el("p", { class: "muted", text: saved, hook: "queue.decisions-saved" }) : null,
    ...unsent().map(localRow),
    ...pending().map(entryRow),
    waitingRow(),
  ].filter(Boolean);
  return rows.length ? [heading(t("queue.section.phone"), "queue.section-phone"), ...rows] : [];
}

export const queueRows = () => [...needsYou(), ...fromThisPhone()];
