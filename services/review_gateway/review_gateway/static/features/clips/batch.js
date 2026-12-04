// PHONE-BATCH PB-2: Make clips. One clip sheet for the selected pictures, asked of the PC as one request (the
// "clip_batch" control): "prepare" for one summary of what it would queue and which pictures it skips, then "Queue"
// sends "confirm" naming that summary. With the PC away, "Queue when the PC is back" saves one "queue" step in the
// outbox instead. Nothing is queued until the PC's receipt says so; its receipt is shown as it is.

import { api, idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { refusalText, warningBlock } from "../../core/catalog.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { mediaUrl } from "../../core/media.js";
import { QUEUE_KEY, changeList, flush } from "../../core/outbox.js";
import { STATUS_STALE_MS } from "../../core/status.js";

export const CONTROL = "clip_batch";
const LABEL = "Make clips";
// A PC that is there answers a summary within seconds; after this long the phone offers not to wait for it.
const OFFER_AFTER_MS = 10000;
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
const actions = (...buttons) => el("div", { class: "sheet-actions" }, buttons);
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const refs = (items) => items.map((item) => ({ library_id: item.library_id, sha256: item.sha256 }));
const resultOf = (answer) => (answer.receipt && answer.receipt.result && answer.receipt.result[CONTROL]) || {};

// True when the PC has not been seen lately (or the gateway cannot be reached): asking it would only wait.
async function pcAway() {
  try {
    const { pc_seen_at: seen, now } = await api("/api/requests");
    return !seen || Date.parse(now) - Date.parse(seen) > STATUS_STALE_MS;
  } catch (error) {
    return !error.status; // anything the gateway answered is not "away"
  }
}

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

// ``back(refusal)`` shows the form again (a refusal carries {text, tick}); ``done()`` ends the selection once the PC
// has queued the clips or the request waits for it.
export async function askBatch(items, params, back, done = () => {}) {
  const title = `Make ${items.length} clips`;
  const target = { items: refs(items) };
  const say = (heading, text, ...extra) =>
    sheet(el("h2", { text: heading }), el("p", { class: "muted", text }), actions(...extra, button("Close", closeSheet, !extra.length)));
  const later = () => {
    // "queue": the PC compiles and admits it when it arrives, and shows the skipped pictures and warnings then.
    changeList(QUEUE_KEY, (list) => [...list, { control: CONTROL, target, params: { ...params, step: "queue" }, idempotency_key: idempotencyKey() }]);
    flush();
    closeSheet();
    toast("Saved; the PC runs it when it can");
    done();
  };
  const send = (body) => sendRequest({ control: CONTROL, target, params: body, idempotency_key: idempotencyKey() });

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
        return say(title, "The gateway is not reachable from this phone.", button("Queue when it is back", later, true), button("Back", () => back()));
      }
      say(title, error.status === 429 ? "Too many requests from this phone for now." : `Not sent: ${error.code || "no connection"}.`, button("Back", () => back()));
    }
  };

  const answered = (recordId, answer, asked) => {
    if (answer.state === "pending") return say(title, "The PC has not answered yet. It may be off; ask again later.");
    const summary = answer.receipt && answer.receipt.action_summary;
    const result = resultOf(answer);
    if (asked === "confirm" && answer.state === "applied") {
      const made = (answer.receipt.job_ids || []).length;
      done();
      return sheet(
        el("h2", { text: `${LABEL}: queued` }),
        el("p", { text: `${plural(made, "clip")} admitted on the PC. They arrive as one group.` }),
        result.skipped && result.skipped.length ? el("p", { class: "muted", text: `${plural(result.skipped.length, "picture")} skipped.` }) : null,
        actions(
          button("Open Queue", () => {
            closeSheet();
            location.hash = "#/queue";
          }),
          button("Close", closeSheet, true),
        ),
      );
    }
    if (answer.state !== "applied" && !(answer.reason_code === "summary_changed" && summary)) {
      const settings = (answer.receipt && answer.receipt.settings && answer.receipt.settings.settings) || [];
      const tick = settings.find((setting) => setting.kind === "attest");
      const text = result.skipped ? nothingText(answer) : `Not possible: ${refusalText({ ...answer, control: CONTROL })}`;
      return back({ text, tick });
    }
    return sheet(
      answer.state === "applied" ? null : el("p", { class: "error", text: "The PC's summary changed. Check it again." }),
      ...summaryNodes(items, summary, result),
      actions(
        button("Cancel", closeSheet),
        button("Back", () => back()),
        button(
          `Queue ${summary.job_count}`,
          (event) => {
            event.currentTarget.disabled = true;
            exchange({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision }, "Waiting for the PC…");
          },
          true,
        ),
      ),
    );
  };

  const node = say(title, "Checking that the PC is there…");
  if (await pcAway()) {
    if (document.getElementById("sheet") !== node) return;
    return say(
      title,
      "The PC is away. It checks the pictures when it is back and queues what it can, with any warnings.",
      button("Queue when the PC is back", later, true),
      button("Back", () => back()),
    );
  }
  if (document.getElementById("sheet") === node) await exchange({ step: "prepare", ...params }, "Asking the PC for a summary…");
}
