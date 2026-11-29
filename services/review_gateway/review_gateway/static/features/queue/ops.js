// PHONE-CONTROL P8: one queue operation, as the PC's two steps: "prepare" asks what it would do, "confirm" does it.
// Cancelling the running job, and anything with a warning, is shown and waits for the owner; the rest confirms itself.
// A queue operation is never saved for later (the state it acts on would be stale), so it does not use the outbox.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";

const DONE = {
  cancel: "Cancelled",
  run_next: "Moved up",
  retry: "Queued again",
  pause: "Paused",
  resume: "Resumed",
};
// The button of a summary that waits for the owner.
const GO = { cancel: "Cancel the job", run_next: "Run next", retry: "Retry", pause: "Pause", resume: "Resume" };
// The PC's detail codes, as they read for the queue.
const REFUSED = {
  choice_unavailable: "That job is not there any more.",
  no_change: "It already is that way.",
  operation_unsupported: "That job has changed. Look again.",
  provenance_unverified: "The PC cannot read how that job was made.",
  app_busy: "StableNew was busy. Try again.",
  app_shutting_down: "StableNew is shutting down.",
};

const refusal = (answer) => REFUSED[answer.receipt && answer.receipt.detail] || refusalText(answer);

// run: {op, job, alive(), asking(), settled()}; "settled" once nothing is being asked, "asking" when it is again.
export async function run({ op, job, alive, asking, settled }) {
  const request = (params) => ({
    control: "queue_op",
    target: job ? { job } : {},
    params,
    idempotency_key: idempotencyKey(),
  });
  const fail = (text) => {
    toast(text);
    settled();
  };
  const ask = async (params) => {
    const sent = await sendRequest(request(params));
    const answer = await waitFor(sent.record_id, alive);
    if (!answer) return null; // the owner has gone elsewhere
    if (answer.state === "pending") throw new Error("The PC has not answered. It may be off.");
    return { recordId: sent.record_id, answer };
  };
  const guarded = async (step) => {
    try {
      await step();
    } catch (error) {
      if (error.status === 429) fail("Too many requests from this phone for now.");
      else if (error.status || error.offline) fail(`Not sent: ${error.code || "no connection"}.`);
      else fail(error.message);
    }
  };

  const confirm = (recordId, summary, stops) =>
    guarded(async () => {
      const found = await ask({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision, op });
      if (!found) return settled();
      const { answer } = found;
      const changed = answer.receipt && answer.receipt.action_summary;
      // The job moved on in between: the PC says what it would do now, and the owner is asked. A cancel changes this
      // way when the waiting job has started, so it is the running one's now.
      if (answer.reason_code === "summary_changed" && changed) return review(found.recordId, changed, op === "cancel");
      if (answer.state === "refused") return fail(refusal(answer));
      toast(stops ? "Stopping…" : DONE[op]);
      return settled();
    });

  // Shown and waiting. "stops" is the running job's cancel.
  const review = (recordId, summary, stops) => {
    const go = el("button", {
      type: "button",
      class: "primary",
      text: GO[op],
      onclick: () => {
        closeSheet();
        asking();
        confirm(recordId, summary, stops);
      },
    });
    sheet(
      ...summaryView(summary),
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", text: stops ? "Keep it running" : "Back", onclick: closeSheet }),
        go,
      ]),
    );
    settled(); // the owner may close the sheet, which does nothing on the PC
  };

  await guarded(async () => {
    const found = await ask({ step: "prepare", op });
    if (!found) return settled();
    const { answer, recordId } = found;
    const summary = answer.receipt && answer.receipt.action_summary;
    if (answer.state === "refused" || !summary) return fail(refusal(answer));
    const stops = Boolean(answer.receipt.result?.queue_op?.ask);
    if (stops || summary.warnings.length) return review(recordId, summary, stops);
    return confirm(recordId, summary, false);
  });
}
