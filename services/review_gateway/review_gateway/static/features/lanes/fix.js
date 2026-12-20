// REVIEW-LANES 3.5 and 3.7: Fix all N and Rate these N, through the PC's two steps (RG-140). Fix all hands its pictures,
// each with its own decided fix and the settings last used for it, to the ask / summary / confirm loop that Do ▾ >
// Fix hands uses (features/batch, over "fixes:run"): N prepares, ONE combined summary, N confirms. Every request is
// still about one item with its own summary revision; one whose summary changed in between is not queued, the screen
// names it and its own Fix ▸ asks again. Rate these N is one lane_op that registers a Rate sitting.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { bus } from "../../core/bus.js";
import { refusalText } from "../../core/catalog.js";
import { remembered } from "../../core/controls.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { goButton, notSent, outcomeName, stepLine } from "../../core/flow.js";
import { t } from "../../core/labels.js";

const AT_ONCE = 50; // the lane_op bound, kept for Fix all too: one sitting or one summary at a time
// The rework actions that need nothing but their settings; a picker (Another model) is asked item by item.
const FIXES = new Set(["fix_face", "fix_hands", "fix_both"]);

export const fixable = (item) => item.laneState === "waiting" && FIXES.has(item.action);
export const ratable = (item) => item.laneState === "waiting" && !item.mark;
// PR #683: the PC rates a sitting's pictures and says how many clips it left out, so a mix is still offered; clips
// alone have nothing to rate here.
export const ratableIn = (items) => {
  const ready = items.filter(ratable);
  return ready.some((item) => item.media !== "clip") ? ready : [];
};

async function ask(body, alive) {
  const { record_id: recordId } = await sendRequest({ ...body, idempotency_key: idempotencyKey() });
  return { recordId, answer: await waitFor(recordId, alive) };
}

// Fix all: N prepares, one combined summary, then N confirms. ``finished`` redraws the lane once they are sent.
export function fixAll(items, finished) {
  bus.emit("fixes:run", {
    name: "Fix all",
    heading: (count) => `Fix all ${count}`,
    entries: items.slice(0, AT_ONCE).map((item) => ({ item, action: item.action })),
    settings: remembered,
    finished,
  });
}

// --- Rate these N ---------------------------------------------------------------------------------------------------

export async function rateThese(lane, items) {
  const chosen = items.slice(0, AT_ONCE);
  const target = { lane: lane.id, items: chosen.map((item) => ({ library_id: item.library_id, sha256: item.sha256 })) };
  const title = `Rate these ${chosen.length}`;
  const node = sheet(el("h2", { text: title }), stepLine(1, { outcome: t("flow.save") }), el("p", { class: "muted", text: t("flow.asking") }));
  const alive = () => document.getElementById("sheet") === node || document.getElementById("sheet")?.dataset.rate === "1";
  const fail = (text) => alive() && sheet(el("h2", { text: title }), el("p", { class: "error", text }), el("div", { class: "sheet-actions" }, [el("button", { type: "button", class: "primary", text: "Close", onclick: closeSheet })]));
  const control = (params) => ({ control: "lane_op", target, params: { ...params, op: "rate_sitting" } });
  const review = (recordId, summary, changed) => {
    const outcome = outcomeName(summary);
    const go = goButton(outcome, async (event) => {
      event.currentTarget.disabled = true;
      try {
        const { answer } = await ask(control({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision }), alive);
        if (!answer) return;
        const again = answer.receipt && answer.receipt.action_summary;
        if (answer.reason_code === "summary_changed" && again) return review(recordId, again, true);
        if (answer.state !== "applied") return fail(answer.state === "pending" ? t("flow.silent") : `Not possible: ${refusalText(answer)}`);
        closeSheet();
        toast("The sitting is in Rate");
        location.hash = "#/rate";
      } catch (error) {
        fail(notSent(error));
      }
    });
    const shown = sheet(
      stepLine(1, { outcome }),
      changed ? el("p", { class: "error", text: t("flow.changed") }) : null,
      ...summaryView(summary),
      el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Close", onclick: closeSheet }), go]),
    );
    shown.dataset.rate = "1";
  };
  try {
    const { recordId, answer } = await ask(control({ step: "prepare" }), alive);
    if (!answer) return;
    const summary = answer.receipt && answer.receipt.action_summary;
    if (answer.state !== "applied" || !summary) return fail(answer.state === "pending" ? t("flow.silent") : `Not possible: ${refusalText(answer)}`);
    review(recordId, summary, false);
  } catch (error) {
    fail(notSent(error));
  }
}
