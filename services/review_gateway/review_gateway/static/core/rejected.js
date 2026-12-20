// What the gateway would not take, each with its reason, Try again or Dismiss: rows of the Queue tab's "Needs you"
// (PHONE-UX-14C). Changing a list says so on the bus, and the Queue redraws.

import { actionLabel } from "./catalog.js";
import { el } from "./dom.js";
import { LABELS, t } from "./labels.js";
import { mediaUrl } from "./media.js";
import { ratingsText } from "./clipratings.js";
import { notMoved } from "./outbox-store.js";
import { NOT_SAVED, QUEUE_KEY, REJECTED_KEY, changeList, flush, isRequest, readList, without } from "./outbox.js";

// PHONE-UX-23: the waiting entries could not be moved to the sturdier store; they are safe where they were.
const notMovedRow = () =>
  el("section", { class: "run", hook: "core.not-moved" }, [
    el("h2", { text: t("core.not_moved") }),
    el("p", { class: "muted", text: t("core.not_moved_why") }),
  ]);

export function rejectedRows() {
  const retry = (entry) => {
    const { reason, ...again } = entry;
    changeList(QUEUE_KEY, (list) => [...list, again]); // first on the one list, then off the other: never on neither
    changeList(REJECTED_KEY, without(entry.idempotency_key));
    flush();
  };
  const dismiss = (entry) => changeList(REJECTED_KEY, without(entry.idempotency_key));
  const rows = readList(REJECTED_KEY).map((entry) => {
    const choice = isRequest(entry)
      ? actionLabel(entry.control || entry.action)
      : LABELS.core.choice[entry.favorite ? "favorite" : entry.verdict === "keep" ? "keep" : entry.verdict === "hold" ? "lane" : "delete"];
    const item = entry.library_id ? entry : entry.target?.item;
    return el("section", { class: "run", hook: "core.rejected-row", "data-entry": entry.idempotency_key }, [
      el("h2", { text: t("core.was_not_saved", { choice }) }),
      el("p", { class: "muted", text: [NOT_SAVED[entry.reason] || t("core.not_accepted"), ratingsText(entry.clip_review)].filter(Boolean).join(" · ") }),
      item ? el("div", { class: "covers" }, [el("img", { src: mediaUrl(item, "thumb"), alt: "" })]) : null,
      el("div", { class: "tools" }, [
        el("button", { type: "button", class: "primary", text: t("core.try_again"), onclick: () => retry(entry), hook: "core.retry" }),
        el("button", { type: "button", text: t("core.dismiss"), onclick: () => dismiss(entry), hook: "core.dismiss" }),
      ]),
    ]);
  });
  return notMoved() ? [notMovedRow(), ...rows] : rows;
}
