// PHONE-BATCH PB-5: "Cancel waiting jobs" of one batch, from a batch's receipt or its inbox group (core/batchcancel.js
// emits "batch:cancel"). It is the queue operation of ops.js with the batch as its target: the PC says how many jobs of
// the batch wait, run and are done, the owner confirms, and only the waiting ones are removed; a job that started is
// never stopped. Nothing here knows how a batch is found; that is the PC's.

import { closeSheet, el, sheet } from "../../core/dom.js";
import { run } from "./ops.js";

const HEADING = "Cancel waiting jobs";

export function cancelBatch(batch) {
  let current = null; // the sheet that is showing "Asking the PC…" now
  const alive = () => current !== null && document.getElementById("sheet") === current;
  const asking = () => {
    current = sheet(
      el("h2", { text: HEADING }),
      el("p", { class: "muted", role: "status", text: "Asking the PC…" }),
      el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Close", onclick: closeSheet })]),
    );
  };
  asking();
  run({
    op: "cancel",
    batch,
    alive,
    asking,
    // The summary replaces the asking sheet, and a finished request leaves nothing to show: close what is ours.
    settled: () => {
      if (alive()) closeSheet();
    },
  });
}
