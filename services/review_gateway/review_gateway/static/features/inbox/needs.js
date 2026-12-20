// PHONE-UX-17B: the "Needs you" strip on Review home. It is there only when something is: decisions the gateway did
// not take, the PC's warnings, an update for the PC, tests to rate. Features fill it through the home.needs slot.

import { el } from "../../core/dom.js";
import { row } from "../../core/kit/row.js";
import { LABELS, t } from "../../core/labels.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { slots } from "../../core/slots.js";
import { needsCount, openQueueAt } from "../../core/unsent.js";

// The last answers that took a request. They are shown at once the next time, so the folders do not jump under a thumb.
const LATE_KEY = "rg.home.needs";

let redraw = null; // the strip on screen

function notSaved() {
  const n = needsCount();
  if (!n) return null;
  const { not_saved_detail: detail } = LABELS.inbox.needs;
  return { title: t("inbox.needs.not_saved", { n }), detail, iconName: "warning", hook: "inbox.needs-not-saved", to: () => openQueueAt("needs") };
}

const line = ({ title, detail, iconName, hook, to }) =>
  row({ title, detail, iconName, hook, onClick: typeof to === "string" ? () => (location.hash = to) : to });

export function needsStrip(context) {
  const given = slots.render("home.needs", context);
  const now = given.filter((entry) => !(entry instanceof Promise));
  let late = readSetting(LATE_KEY, []);
  const node = el("section", { class: "needs", hook: "inbox.needs" });
  redraw = () => {
    const rows = [notSaved(), ...now, ...late].filter(Boolean).map(line);
    node.hidden = !rows.length;
    node.replaceChildren(...(rows.length ? [el("h2", { class: "section-title", text: t("inbox.needs.title") }), ...rows] : []));
  };
  const mine = redraw;
  mine();
  Promise.all(given.filter((entry) => entry instanceof Promise)).then(
    (found) => {
      late = found.filter(Boolean);
      writeSetting(LATE_KEY, late);
      mine();
    },
    () => {}, // no connection: the last answers stay
  );
  return node;
}

// Something was refused, tried again or dismissed while home is on screen.
export const redrawNeeds = () => redraw?.();
