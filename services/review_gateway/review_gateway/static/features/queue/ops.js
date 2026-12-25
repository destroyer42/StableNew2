// PHONE-CONTROL P8: one queue operation, as the PC's two steps: "prepare" asks what it would do, "confirm" does it.
// Cancelling the running job, and anything with a warning, is shown and waits for the owner; the rest confirms itself.
// PHONE-BATCH PB-5: ``batch`` in place of ``job`` cancels the waiting jobs of a batch; the PC's summary (how many wait,
// run and are done) is always shown first.
// IG-5: ``batch`` with op "hold" or "resume" is an idle-GPU inbox batch (its id is the inbox's): not destructive, so
// like Pause it confirms itself, and its refusals are worded for the inbox.
// PHONE-IDLE-BATCH-OK: "inbox_approve" and "inbox_cancel" decide an inbox batch, so the PC's summary (the batch and its
// number of jobs) is always shown first.
// FARM-6A: a Mac job's release is always shown first. ``then`` is the op of its second question (the PC cannot read the
// job's record): the first sheet leads to it and confirms nothing itself.
// FARM-PHONE-WORKER-CHOICE: ``mac`` ({unreadable}) is a job on the Mac. Its Cancel cannot stop it, so that sheet offers what
// this phone can do instead: Check again, and the release. FARM-2C-1: ``mac.leave`` adds the confirm, which makes the PC
// stop waiting; the Mac may still finish it.
// A queue operation is never saved for later (the state it acts on would be stale), so it does not use the outbox.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";

const DONE = {
  cancel: "Cancelled",
  run_next: "Moved to the front",
  move_up: "Moved up",
  move_down: "Moved down",
  move_back: "Moved to the back",
  retry: "Queued again",
  pause: "Paused",
  resume: "Resumed",
  hold: "Held",
  inbox_approve: "Batch approved",
  inbox_cancel: "Batch cancelled",
  try_again: "Trying again",
  stop_stray: "Leftover engine stopped",
  mac_check: "The PC is looking at the Mac",
  mac_release: "Released",
  mac_release_unreadable: "Released",
  two_slots_on: "Both computers may work at the same time",
  two_slots_off: "One job at a time",
};
// The button of a summary that waits for the owner.
const GO = { cancel: "Cancel the job", run_next: "Run next", move_up: "Move up", move_down: "Move down", move_back: "Move to the back", retry: "Retry", pause: "Pause", resume: "Resume", hold: "Hold", try_again: "Try again", stop_stray: "Stop it", inbox_approve: "Approve batch", inbox_cancel: "Cancel batch", mac_check: "Check again", mac_release: "Release", mac_release_unreadable: "Release anyway", two_slots_on: "Turn on", two_slots_off: "Turn off" };
// The PC's detail codes, as they read for the queue.
const REFUSED = {
  choice_unavailable: "That job is not there any more.",
  no_change: "It already is that way.",
  operation_unsupported: "That job has changed. Look again.",
  provenance_unverified: "The PC cannot read how that job was made.",
  app_busy: "The PC was busy. Try again.",
  app_shutting_down: "The PC is shutting down.",
};

// What it means for the setting for both computers.
const REFUSED_TWO = { operation_unsupported: "The PC cannot turn this on yet." };

// What the PC's codes mean for a batch.
const REFUSED_BATCH = {
  choice_unavailable: "That batch has nothing waiting or running any more.",
  no_change: "Nothing of that batch is waiting. What is running keeps running.",
  operation_unsupported: "That batch has changed. Look again.",
};

// What the PC's codes mean for an inbox batch's Hold and Resume.
const REFUSED_INBOX = {
  choice_unavailable: "That batch is not in the inbox any more.",
  no_change: "It already is that way.",
  operation_unsupported: "The PC will not do that now. Look again; Hold all batches may be on there.",
};

// What "already is that way" means for Approve and Cancel.
const REFUSED_DECIDE = {
  inbox_approve: { ...REFUSED_INBOX, no_change: "That batch is not waiting for an OK." },
  inbox_cancel: { ...REFUSED_INBOX, no_change: "That batch is already cancelled." },
};

// What the PC's codes mean for the job on the Mac.
const REFUSED_MAC = {
  choice_unavailable: "That Mac job has already ended.",
  operation_unsupported: "The PC cannot do that for this job now. Look at ComfyUI on the Mac.",
};

// OOM-FIRST-AID: the leftover engine is always shown first; stopping it cannot be undone.
const REFUSED_STRAY = {
  choice_unavailable: "That engine is already gone.",
  operation_unsupported: "The PC could not stop that engine.",
};

const refusal = (answer, table = null) =>
  (table && table[answer.receipt && answer.receipt.detail]) || REFUSED[answer.receipt && answer.receipt.detail] || refusalText(answer);
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

// run: {op, then, mac, job | batch, alive(), asking(), settled()}; "settled" once nothing is being asked, "asking" when it is again.
export async function run({ op, then, mac, job, batch, alive, asking, settled }) {
  const cancelling = Boolean(batch) && op === "cancel"; // PB-5: the waiting jobs of a batch
  const deciding = Object.hasOwn(REFUSED_DECIDE, op);
  const releasing = op.startsWith("mac_release");
  const table = op.startsWith("mac_") ? REFUSED_MAC : cancelling ? REFUSED_BATCH : deciding ? REFUSED_DECIDE[op] : batch ? REFUSED_INBOX : op === "stop_stray" ? REFUSED_STRAY : op.startsWith("two_slots_") ? REFUSED_TWO : null;
  const request = (params) => ({
    control: "queue_op",
    target: batch ? { batch } : job ? { job } : {},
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

  const confirm = (recordId, summary, stops, leaves) =>
    guarded(async () => {
      const found = await ask({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision, op });
      if (!found) return settled();
      const { answer } = found;
      const changed = answer.receipt && answer.receipt.action_summary;
      // The job moved on in between: the PC says what it would do now, and the owner is asked. A cancel changes this
      // way when the waiting job has started, so it is the running one's now.
      if (answer.reason_code === "summary_changed" && changed) return review(found.recordId, changed, op === "cancel" && !batch);
      if (answer.state === "refused") return fail(refusal(answer, table));
      if (cancelling) toast(`Cancelled ${plural(answer.receipt.result?.queue_op?.batch?.removed || 0, "waiting job")}`);
      else toast(leaves ? "The PC does not wait for it any more" : stops ? "Stopping…" : DONE[op]);
      return settled();
    });

  // Shown and waiting. "stops" is the running job's cancel.
  const review = (recordId, summary, stops) => {
    const onMac = mac && op === "cancel" && stops;
    const go = el("button", {
      type: "button",
      class: "primary",
      text: cancelling ? "Cancel waiting jobs" : then ? "Continue" : onMac ? "Stop waiting" : GO[op],
      hook: onMac ? "queue.mac-cancel-leave" : releasing ? "queue.mac-go" : deciding ? "queue.batch-go" : op === "stop_stray" ? "queue.stray-go" : undefined,
      onclick: () => {
        closeSheet();
        asking();
        if (then) return run({ op: then, job, alive, asking, settled });
        return confirm(recordId, summary, stops, onMac);
      },
    });
    const instead = (text, next, hook, second) =>
      el("button", {
        type: "button",
        text,
        hook,
        onclick: () => {
          closeSheet();
          asking();
          return run({ op: next, then: second, job, alive, asking, settled });
        },
      });
    sheet(
      ...summaryView(summary),
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", text: stops ? "Keep it running" : "Back", onclick: closeSheet, hook: deciding ? "queue.batch-back" : undefined }),
        ...(onMac
          ? [
              instead("Check again", "mac_check", "queue.mac-cancel-check"),
              ...(mac.leave ? [go] : []),
              instead("I checked the Mac: release this job", "mac_release", "queue.mac-cancel-release", mac.unreadable ? "mac_release_unreadable" : undefined),
            ]
          : [go]),
      ]),
    );
    settled(); // the owner may close the sheet, which does nothing on the PC
  };

  await guarded(async () => {
    const found = await ask({ step: "prepare", op });
    if (!found) return settled();
    const { answer, recordId } = found;
    const summary = answer.receipt && answer.receipt.action_summary;
    if (answer.state === "refused" || !summary) return fail(refusal(answer, table));
    const stops = Boolean(answer.receipt.result?.queue_op?.ask);
    if (stops || cancelling || deciding || releasing || op === "stop_stray" || summary.warnings.length) return review(recordId, summary, stops);
    return confirm(recordId, summary, false);
  });
}
