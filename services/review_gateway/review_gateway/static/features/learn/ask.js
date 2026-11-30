// Asking the PC for a Learning test: the request, its summary, then Queue. The PC freezes the test with Learning's own
// Preview and admits it through Learning; nothing is queued until its receipt says so. With the PC away the request
// can wait in the outbox (RG-160): the PC makes it when it is back. The waiting itself is core/ask.js's.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { QUEUE_KEY, changeList, flush } from "../../core/outbox.js";

const button = (text, onclick, primary) => el("button", { type: "button", class: primary ? "primary" : "", text, onclick });

function say(title, text, ...actions) {
  return sheet(
    el("h2", { text: title }),
    el("p", { class: "muted", text }),
    el("div", { class: "sheet-actions" }, [...actions, button("Close", closeSheet, !actions.length)]),
  );
}

// "queue": the PC compiles and admits it when it arrives, and shows any warnings then.
function waitForPc(request) {
  changeList(QUEUE_KEY, (list) => [
    ...list,
    { control: request.control, target: request.target, params: { ...request.params, step: "queue" }, idempotency_key: idempotencyKey() },
  ]);
  flush();
  toast("Saved; the PC makes the test when it is back");
  closeSheet();
}

const GONE = "That picture is no longer in the PC's output folder (it was deleted or moved). Pick another picture.";

// request: {control, target, params}; ``back(text)`` shows the form again with why it was not possible.
export async function askTest(title, request, back) {
  const exchange = async (params, waiting) => {
    const node = say(title, waiting);
    const alive = () => document.getElementById("sheet") === node;
    try {
      const { record_id: recordId } = await sendRequest({ ...request, params, idempotency_key: idempotencyKey() });
      const answer = await waitFor(recordId, alive);
      if (!answer) return;
      if (answer.state === "pending") {
        return say(title, "The PC has not answered. It may be off.", button("Wait for the PC", () => waitForPc(request), true));
      }
      answered(recordId, answer, params.step);
    } catch (error) {
      if (!alive()) return;
      if (!error.status) {
        return say(title, "The PC cannot be reached now.", button("Wait for the PC", () => waitForPc(request), true));
      }
      say(title, `Not sent: ${error.code || "no connection"}.`, button("Back", () => back()));
    }
  };

  const answered = (recordId, answer, asked) => {
    const summary = answer.receipt && answer.receipt.action_summary;
    if (asked === "confirm" && answer.state === "applied") {
      const jobs = (answer.receipt.job_ids || []).length;
      return say(
        `${title}: queued`,
        `${jobs} job${jobs === 1 ? "" : "s"} admitted on the PC. When they are done, rate the pictures blind in Rate.`,
      );
    }
    if (answer.state !== "applied" && !(answer.reason_code === "summary_changed" && summary)) {
      const gone = answer.reason_code === "unknown_item" && request.target?.item;
      return back(`Not possible: ${gone ? GONE : refusalText(answer)}`);
    }
    return sheet(
      answer.state === "applied" ? null : el("p", { class: "error", text: "The PC's summary changed. Check it again." }),
      ...summaryView(summary),
      el("div", { class: "sheet-actions" }, [
        button("Back", () => back()),
        button(
          "Queue",
          (event) => {
            event.currentTarget.disabled = true;
            exchange({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision }, "Waiting for the PC…");
          },
          true,
        ),
      ]),
    );
  };

  await exchange({ step: "prepare", ...request.params }, "Asking the PC for a summary…");
}
