// Asking the PC to run a pack: "prepare" for its summary (the jobs, the checkpoint, every changed setting and edited
// row), then "Queue" sends "confirm" naming that summary. With the PC away the same request waits in the outbox as a
// "queue" step, compiled when the PC is back (RG-160). Nothing is queued until the PC's receipt says so.

import { api, idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { QUEUE_KEY, changeList, flush } from "../../core/outbox.js";
import { STATUS_STALE_MS } from "../../core/status.js";

const CONTROL = "run_pack";
// One phone admission takes at most this many jobs (src/app/site_phone_queue.py MAX_PHONE_JOBS).
export const MAX_JOBS = 250;
// A PC that is there answers within seconds; after this long the phone offers not to wait for it.
const OFFER_AFTER_MS = 10000;
// What these refusals mean for a pack run, where the shared wording is about a picture.
const PACK_DETAILS = {
  source_changed: "The pack changed on the PC. Open it again to see its rows as they are now.",
  choice_unavailable: "The PC does not offer this pack or one of these rows now.",
  operation_unsupported: "txt2img is switched off on the desktop, so the PC cannot run a pack now.",
  size_unsupported: `The run is too large: the PC takes at most ${MAX_JOBS} jobs at once, and 64 variations in a row. Pick fewer rows, values or runs.`,
  prompt_required: "A row's prompt is empty.",
};

const button = (text, onclick, primary = false) =>
  el("button", { type: "button", text, onclick, ...(primary ? { class: "primary" } : {}) });
const actions = (...buttons) => el("div", { class: "sheet-actions" }, buttons);

function say(title, text, ...buttons) {
  return sheet(el("h2", { text: title }), el("p", { text }), actions(...buttons, button("Close", closeSheet, !buttons.length)));
}

export async function pcAway() {
  try {
    const { pc_seen_at: seen, now } = await api("/api/requests");
    return !seen || Date.parse(now) - Date.parse(seen) > STATUS_STALE_MS;
  } catch (error) {
    return !error.status; // anything the gateway answered is not "away"
  }
}

const targetOf = (pack) => ({ pack: pack.id, digest: pack.digest });

// "queue": the PC compiles and admits it when it arrives, and shows any warnings then.
export function queueLater(pack, params) {
  const entry = { control: CONTROL, target: targetOf(pack), params: { step: "queue", ...params }, idempotency_key: idempotencyKey() };
  changeList(QUEUE_KEY, (list) => [...list, entry]);
  flush();
  closeSheet();
  toast("Saved; the PC runs it when it can");
}

function refusal(answer) {
  const code = answer.receipt && answer.receipt.detail;
  return `Not possible: ${PACK_DETAILS[code] || refusalText({ ...answer, control: CONTROL })}`;
}

// ``back(text)`` shows the pack screen's error line; ``later()`` saves the request to wait for the PC.
export async function askRun(pack, params, back, later) {
  const title = `Run ${pack.label}`;
  const send = (body) => sendRequest({ control: CONTROL, target: targetOf(pack), params: body, idempotency_key: idempotencyKey() });

  const exchange = async (body, waiting) => {
    const node = say(title, waiting);
    const alive = () => document.getElementById("sheet") === node;
    try {
      const { record_id: recordId } = await send(body);
      if (body.step === "prepare") {
        setTimeout(() => {
          if (!alive()) return;
          const leave = async () => {
            await api(`/api/actions/${recordId}/cancel`, {}).catch(() => null); // a prepare admits nothing
            later();
          };
          node.querySelector(".sheet-actions").prepend(button("Queue when the PC is back", leave, true));
        }, OFFER_AFTER_MS);
      }
      const answer = await waitFor(recordId, alive);
      if (answer) answered(recordId, answer, body.step);
    } catch (error) {
      if (!alive()) return;
      if (!error.status && body.step === "prepare") {
        return say(title, "The gateway is not reachable from this phone.", button("Queue when it is back", later, true));
      }
      say(title, error.status === 429 ? "Too many requests from this phone for now." : `Not sent: ${error.code || "no connection"}.`);
    }
  };

  const answered = (recordId, answer, asked) => {
    if (answer.state === "pending") return say(title, "The PC has not answered yet. It may be off; ask again later.");
    const summary = answer.receipt && answer.receipt.action_summary;
    if (asked === "confirm" && answer.state === "applied") {
      const jobs = summary?.job_count || (answer.receipt.job_ids || []).length;
      return say(`${title}: queued`, `${jobs} job${jobs === 1 ? "" : "s"} admitted on the PC. The pictures appear in the inbox as they finish.`);
    }
    if (answer.state !== "applied" && !(answer.reason_code === "summary_changed" && summary)) {
      closeSheet();
      return back(refusal(answer));
    }
    return sheet(
      answer.state === "applied" ? null : el("p", { class: "error", text: "The PC's summary changed. Check it again." }),
      ...summaryView(summary),
      actions(
        button("Back", closeSheet),
        button(
          "Queue",
          (event) => {
            event.currentTarget.disabled = true;
            exchange({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision }, "Waiting for the PC…");
          },
          true,
        ),
      ),
    );
  };

  back("");
  await exchange({ step: "prepare", ...params }, "Asking the PC for a summary…");
}
