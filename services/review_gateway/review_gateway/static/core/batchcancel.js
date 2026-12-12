// PHONE-BATCH PB-5: "Cancel waiting jobs" for a batch the phone queued: the receipt of a batched fix, Tweak prompt or Make
// clips, and the inbox group of a batch. The button only asks; the Queue feature (which owns the queue_op flow) shows
// the PC's summary of how many jobs wait, run and are done, and nothing is cut until the owner confirms it there.
// It appears only when the PC's queue section says it takes it (an older PC, or a gateway without "queue_batch", never
// sends that).

import { bus } from "./bus.js";
import { section } from "./catalog.js";
import { el } from "./dom.js";
import { t } from "./labels.js";
import { canQueue } from "./session.js";

export const cancelOffered = () => canQueue() && section("queue")?.body?.batch_cancel === true;

// A button for ``batchId`` (the id the PC and the phone both know), or null when there is nothing to ask.
export function cancelBatchButton(batchId) {
  if (!batchId || !cancelOffered()) return null;
  return el("button", {
    type: "button",
    class: "batch-cancel",
    text: t("core.cancel_waiting"),
    hook: "core.cancel-waiting",
    onclick: () => bus.emit("batch:cancel", { batch: batchId }),
  });
}
