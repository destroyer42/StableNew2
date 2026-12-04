// Asking the PC to follow a movement: the request, its summary, then Queue (design 5.1). The PC prepares the movement
// (a minute or so of CPU: unmeasured), lines it up when asked, and shows exactly what it would queue; nothing is queued
// until its receipt says so. With the PC away the request waits on the phone (RG-160) and Queue is the same one tap.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { followRefusal, refusalText, warningBlock } from "../../core/catalog.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { QUEUE_KEY, changeList, flush } from "../../core/outbox.js";
import { ACTION, engine } from "./model.js";

const LABEL = "Follow a movement";
const AWAY = "The PC checks this when it is back and queues it with its warnings. Queue is your one tap for the experimental engine.";

const button = (text, onclick, primary = false) => el("button", { type: "button", class: primary ? "primary" : "", text, onclick });

function say(text, ...actions) {
  return sheet(
    el("h2", { text: LABEL }),
    el("p", { class: "muted", text }),
    el("div", { class: "sheet-actions" }, [...actions, button("Close", closeSheet, !actions.length)]),
  );
}

// Waiting for the PC: the same request, saved on the phone and sent when it can be.
export function later(item, params) {
  const entry = { action: ACTION, library_id: item.library_id, sha256: item.sha256, params: { step: "queue", ...params }, idempotency_key: idempotencyKey() };
  changeList(QUEUE_KEY, (list) => [...list, entry]);
  flush();
  toast("Saved; the PC runs it when it can");
  closeSheet();
}

function awaySheet(item, params, note) {
  const warnings = (engine()?.warnings || []).map((title) => warningBlock({ title }));
  sheet(
    el("h2", { text: LABEL }),
    el("p", { text: note }),
    ...warnings,
    el("p", { class: "muted", text: AWAY }),
    el("div", { class: "sheet-actions" }, [button("Cancel", closeSheet), button("Queue when the PC is back", () => later(item, params), true)]),
  );
}

// ``item``: the start picture or clip; ``params``: {settings, variants?}; ``back()`` shows the screen again.
export async function askFollow(item, params, back) {
  const request = (body) =>
    sendRequest({ library_id: item.library_id, sha256: item.sha256, action: ACTION, params: body, idempotency_key: idempotencyKey() });
  const exchange = async (body, waiting) => {
    const node = say(waiting);
    const alive = () => document.getElementById("sheet") === node;
    try {
      const { record_id: recordId } = await request(body);
      const answer = await waitFor(recordId, alive);
      if (answer) answered(recordId, answer, body.step);
    } catch (error) {
      if (alive()) {
        if (error.status) say(`Not sent: ${error.code || "no connection"}.`, button("Back", () => back()));
        else awaySheet(item, params, "The PC cannot be reached now.");
      }
    }
  };
  const refused = (answer) => {
    const code = answer.receipt?.result?.[ACTION]?.code;
    const text = followRefusal(answer) || `Not possible: ${refusalText(answer)}`;
    // A fit that cannot be done never runs unaligned unasked; the owner may ask for that (OD-M7).
    const unlined = code === "fit_failed" ? [button("Queue without lining up", () => askFollow(item, withoutFit(params), back))] : [];
    say(text, button("Back", () => back()), ...unlined);
  };
  const answered = (recordId, answer, asked) => {
    if (answer.state === "pending") return awaySheet(item, params, "The PC has not answered yet. It may be off.");
    const summary = answer.receipt?.action_summary;
    if (asked === "confirm" && answer.state === "applied") {
      const jobs = (answer.receipt.job_ids || []).length;
      return say(jobs > 1 ? `${jobs} clips admitted on the PC. They arrive as one group.` : "1 job admitted on the PC. The clip appears in the inbox once it is published.");
    }
    if (answer.state !== "applied" && !(answer.reason_code === "summary_changed" && summary)) return refused(answer);
    sheet(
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
  await exchange({ step: "prepare", ...params }, "The PC is preparing the movement…");
}

// The same request, lined up by nobody: one clip, whatever was varied in the line-up.
function withoutFit(params) {
  const { variants, settings } = params;
  const kept = variants?.key === "align" ? { settings } : params;
  return { ...kept, settings: { ...kept.settings, align: "none" } };
}
