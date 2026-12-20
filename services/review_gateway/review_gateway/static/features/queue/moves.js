// PHONE-QUEUE-REORDER: "Move" of a waiting job: the PC Queue panel's Front, Up, Down and Back, in a sheet. Each is one
// queue operation (ops.js), so the PC decides and the new order shows once the PC sends it. A job moves among the
// waiting jobs of its own priority only, as on the PC; a button that would move nothing is greyed.

import { closeSheet, el, sheet } from "../../core/dom.js";
import { t } from "../../core/labels.js";

// Front is the PC's "run_next", which older PCs know too.
const MOVES = [
  ["front", "run_next", "up"],
  ["up", "move_up", "up"],
  ["down", "move_down", "down"],
  ["back", "move_back", "down"],
];

// Which way the job can go. The phone holds the first of the waiting jobs: while more wait, one may follow.
function room(job, queue) {
  const level = queue.queued.filter((other) => other.priority === job.priority);
  const at = level.findIndex((other) => other.job === job.job);
  return { up: at > 0, down: at < level.length - 1 || queue.queued_total > queue.queued.length };
}

// The row's button, or null: an older PC does not take moves, and a job alone in its priority has nowhere to go.
// ask(op, job id) is the tab's own; off: nothing can be asked now.
export function moveButton(job, queue, { off, ask }) {
  if (!queue.moves) return null;
  const free = room(job, queue);
  if (!free.up && !free.down) return null;
  const open = () =>
    sheet(
      el("h2", { text: job.label }),
      el("p", { class: "muted", text: t("queue.move.note") }),
      el("div", { class: "queue-moves" }, MOVES.map(([name, op, way]) =>
        el("button", {
          type: "button",
          hook: `queue.move-${name}`,
          text: t(`queue.move.${name}`),
          ...(free[way] ? {} : { disabled: "" }),
          onclick: () => {
            closeSheet();
            ask(op, job.job);
          },
        }))),
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", text: t("core.close"), onclick: closeSheet, hook: "queue.move-close" }),
      ]),
    );
  return el("button", { type: "button", hook: "queue.move", text: t("queue.move.title"), onclick: open, ...(off ? { disabled: "" } : {}) });
}
