// PHONE-UX-14D: "Cancel job" of a waiting job is one tap, and stays on the phone for a few seconds with an Undo. Nothing
// is sent until they are over, or the next job is cancelled. (The running job's cancel asks first instead: ops.js.)

import { snackbar } from "../../core/kit/snackbar.js";
import { t } from "../../core/labels.js";

const held = new Set(); // ids of the waiting jobs being held

export const isHeld = (job) => held.has(job);
export const heldJobs = () => [...held];

// send() asks the PC; redraw() shows the row as it is now.
export function holdCancel(job, { send, redraw }) {
  const over = (then) => () => {
    held.delete(job.job);
    then();
    redraw();
  };
  held.add(job.job);
  snackbar({ text: t("queue.cancel.held", { job: job.label }), onUndo: over(() => {}), onEnd: over(send) });
  redraw();
}
