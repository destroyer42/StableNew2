// Asking the PC for a clip: the request, its summary, then Queue. The PC compiles and decides; nothing is queued
// until its receipt says so. The waiting itself is core/ask.js's.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { actionLabel, refusalText } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { slots } from "../../core/slots.js";

const button = (text, onclick, primary) =>
  el("button", { type: "button", class: primary ? "primary" : "", text, onclick });

function say(label, text, ...actions) {
  return sheet(
    el("h2", { text: label }),
    el("p", { class: "muted", text }),
    el("div", { class: "sheet-actions" }, [...actions, button("Close", closeSheet, !actions.length)]),
  );
}

// ``back(refusal)`` shows the form again; a refusal carries {text, tick} for it.
export async function askClip(item, action, params, back) {
  const label = actionLabel(action);
  const request = (body) =>
    sendRequest({ library_id: item.library_id, sha256: item.sha256, action, params: body, idempotency_key: idempotencyKey() });
  const exchange = async (body, waiting) => {
    const node = say(label, waiting);
    const alive = () => document.getElementById("sheet") === node;
    try {
      const { record_id: recordId } = await request(body);
      const answer = await waitFor(recordId, alive);
      if (answer) answered(recordId, answer, body.step);
    } catch (error) {
      if (!error.status && alive() && slots.claim("action.open", { why: "unreachable", item, action })) return;
      if (alive()) say(label, `Not sent: ${error.code || "no connection"}.`, button("Back", () => back()));
    }
  };

  const answered = (recordId, answer, asked) => {
    if (answer.state === "pending") return say(label, "The PC has not answered yet. It may be off; ask again later.");
    const summary = answer.receipt && answer.receipt.action_summary;
    if (asked === "confirm" && answer.state === "applied") {
      const jobs = (answer.receipt.job_ids || []).length;
      return say(
        `${label}: queued`,
        jobs > 1
          ? `${jobs} clips admitted on the PC. They arrive as one group.`
          : "1 job admitted on the PC. The clip appears in the inbox once it is published.",
      );
    }
    if (answer.state !== "applied" && !(answer.reason_code === "summary_changed" && summary)) {
      const settings = (answer.receipt && answer.receipt.settings && answer.receipt.settings.settings) || [];
      const tick = settings.find((setting) => setting.kind === "attest");
      return back({ text: `Not possible: ${refusalText(answer)}`, tick });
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

  await exchange({ step: "prepare", ...params }, "Asking the PC for a summary…");
}
