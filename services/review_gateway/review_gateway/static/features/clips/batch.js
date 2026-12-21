// PHONE-BATCH PB-2: Make clips. One clip sheet for the selected pictures, asked of the PC as one request (the
// "clip_batch" control): "prepare" for one summary of what it would queue and which pictures it skips, then "Queue"
// sends "confirm" naming that summary. With the PC away, "Queue for later" saves one "queue" step in the
// outbox instead. Nothing is queued until the PC's receipt says so; its receipt is shown as it is.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView } from "../../core/ask.js";
import { refusalText, warningBlock } from "../../core/catalog.js";
import { cancelBatchButton } from "../../core/batchcancel.js";
import { closeSheet, el } from "../../core/dom.js";
import { checkWithPc, queueForLater } from "../../core/flow.js";
import { mediaUrl } from "../../core/media.js";
import { refusal } from "./ask.js";

export const CONTROL = "clip_batch";
const LABEL = "Make clips";
const LONG_RUN_S = 3600; // above this the estimate is a warning line; it never refuses
// Why the PC skipped a picture, in the PC's closed words (src/app/phone_control/clip_batch.py ITEM_DETAILS).
// ``[one, several]``: "This picture has ..." and "2 pictures have ...".
const SKIPPED = {
  choice_unavailable: ["is not on the PC any more", "are not on the PC any more"],
  source_changed: ["changed on the PC after it was published", "changed on the PC after they were published"],
  not_an_image: ["is not a picture", "are not pictures"],
  prompt_required: ["has no recorded prompt", "have no recorded prompt"],
  no_change: ["is the same picture as another one", "are the same picture as another one"],
  compile_failed: ["could not be prepared", "could not be prepared"],
};

const button = (text, onclick, primary = false) =>
  el("button", { type: "button", text, onclick, ...(primary ? { class: "primary" } : {}) });
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const refs = (items) => items.map((item) => ({ library_id: item.library_id, sha256: item.sha256 }));
const resultOf = (answer) => (answer.receipt && answer.receipt.result && answer.receipt.result[CONTROL]) || {};

export function duration(seconds) {
  const minutes = Math.max(1, Math.round(seconds / 60));
  const hours = Math.floor(minutes / 60);
  return hours ? `${hours} h${minutes % 60 ? ` ${minutes % 60} min` : ""}` : `${minutes} min`;
}

// "About 1 h 20 min of GPU time · runs after 3 queued jobs": the PC's own numbers, never made up here.
function timeLine(result) {
  const time = result.estimate_s ? `About ${duration(result.estimate_s)} of GPU time` : "No time estimate yet";
  const ahead = result.queued_ahead ? `runs after ${plural(result.queued_ahead, "queued job")}` : "runs next in line";
  return `${time} · ${ahead}`;
}

// The pictures the PC skipped, one line each with its picture, after "See which ▸".
function skippedList(items, skipped) {
  const by = new Map(items.map((item) => [item.library_id, item]));
  const list = el("div", { class: "batch-skipped", hidden: "" }, skipped.map((entry) => {
    const item = by.get(entry.library_id);
    return el("div", { class: "batch-row" }, [
      item ? el("img", { src: mediaUrl(item, "thumb"), alt: "" }) : null,
      el("span", { class: "batch-row-text", text: SKIPPED[entry.detail] ? `This picture ${SKIPPED[entry.detail][0]}.` : "The PC skipped it." }),
    ]);
  }));
  const open = button("See which ▸", () => {
    list.hidden = !list.hidden;
    open.textContent = list.hidden ? "See which ▸" : "See which ▾";
    open.setAttribute("aria-expanded", String(!list.hidden));
  });
  open.setAttribute("aria-expanded", "false");
  return [open, list];
}

// What the owner reads before Queue: the PC's summary, then what only a batch has.
function summaryNodes(items, summary, result) {
  const skipped = Array.isArray(result.skipped) ? result.skipped : [];
  const long = result.estimate_s > LONG_RUN_S;
  return [
    ...summaryView(summary),
    el("p", { class: "muted batch-time", text: timeLine(result) }),
    long ? warningBlock({ title: `This is about ${duration(result.estimate_s)} of GPU time.`, why: "The PC runs them one after another." }) : null,
    skipped.length ? el("p", { class: "error batch-skipped-note", text: `${plural(skipped.length, "picture")} of ${items.length} skipped.` }) : null,
    ...(skipped.length ? skippedList(items, skipped) : []),
  ];
}

// Every picture refused: the PC's reason, and how many of each.
function nothingText(answer) {
  const skipped = resultOf(answer).skipped || [];
  const counts = new Map();
  for (const entry of skipped) counts.set(entry.detail, (counts.get(entry.detail) || 0) + 1);
  const why = [...counts].map(([detail, count]) => `${plural(count, "picture")} ${SKIPPED[detail]?.[count === 1 ? 0 : 1] || "were skipped"}`);
  const hint = counts.has("prompt_required") ? " Type a prompt to use for all of them." : "";
  return why.length ? `Nothing to make: ${why.join("; ")}.${hint}` : `Not possible: ${refusalText({ ...answer, control: CONTROL })}`;
}

// ``back(refusal)`` shows the form again (a refusal carries {text, tick}); ``ended()`` ends the selection once the PC
// has queued the clips or the request waits for it.
export function askBatch(items, params, back, ended = () => {}) {
  const target = { items: refs(items) };
  const result = (receipt) => resultOf({ receipt });
  return checkWithPc({
    title: `Make ${items.length} clips`,
    params,
    admitted: { items, action: "make_video" },
    probe: true,
    send: (body) => sendRequest({ control: CONTROL, target, params: body, idempotency_key: idempotencyKey() }),
    later: () => {
      queueForLater({ control: CONTROL, target }, params);
      ended();
    },
    back: () => back(),
    refused: (answer) => back(refusal({ ...answer, control: CONTROL }, resultOf(answer).skipped ? nothingText(answer) : undefined)),
    view: (summary, receipt) => summaryNodes(items, summary, result(receipt)),
    done: (_, receipt) => {
      const made = (receipt.job_ids || []).length;
      const { skipped = [], batch_id: batchId } = result(receipt);
      ended();
      return {
        title: `${LABEL}: queued`,
        text: `${plural(made, "clip")} admitted on the PC. They arrive as one group.${skipped.length ? ` ${plural(skipped.length, "picture")} skipped.` : ""}`,
        buttons: [
          cancelBatchButton(made ? batchId : ""),
          button("Open Queue", () => {
            closeSheet();
            location.hash = "#/queue";
          }),
        ],
      };
    },
  });
}
