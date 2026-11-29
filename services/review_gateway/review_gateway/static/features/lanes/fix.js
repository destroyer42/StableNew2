// REVIEW-LANES 3.5 and 3.7: Fix all N and Rate these N, through the PC's two steps (RG-140). Fix all asks for N item
// summaries with the settings last used for each fix, shows ONE combined summary, then confirms all N: every request
// is still about one item with its own summary revision. One whose summary changed in between is not queued; the
// screen names it, and its own Fix ▸ asks again. Rate these N is one lane_op that registers a Rate sitting.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { bus } from "../../core/bus.js";
import { actionLabel, refusalText, warningBlock } from "../../core/catalog.js";
import { changeLine, remembered } from "../../core/controls.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { mediaUrl } from "../../core/media.js";

const AT_ONCE = 50; // the lane_op bound, kept for Fix all too: one sitting or one summary at a time
const ASKING = 4; // requests in flight together
// The rework actions that need nothing but their settings; a picker (Another model) is asked item by item.
const FIXES = new Set(["fix_face", "fix_hands", "fix_both"]);

export const fixable = (item) => item.laneState === "waiting" && FIXES.has(item.action);
export const ratable = (item) => item.laneState === "waiting" && !item.mark;

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const notSent = (error) => (error.status === 429 ? "Too many requests from this phone for now." : `Not sent: ${error.code || "no connection"}.`);

async function ask(body, alive) {
  const { record_id: recordId } = await sendRequest({ ...body, idempotency_key: idempotencyKey() });
  return { recordId, answer: await waitFor(recordId, alive) };
}

// Every one of ``work`` through ``step``, a few at a time, in order.
async function inTurn(work, step, progress) {
  const done = new Array(work.length);
  let next = 0;
  const worker = async () => {
    while (next < work.length) {
      const at = next++;
      done[at] = await step(work[at]);
      progress(done.filter(Boolean).length);
    }
  };
  await Promise.all(Array.from({ length: Math.min(ASKING, work.length) }, worker));
  return done;
}

const request = (item, params) => ({ library_id: item.library_id, sha256: item.sha256, action: item.action, params });

async function prepare(item, alive) {
  const settings = remembered(item.action);
  const params = { step: "prepare", ...(Object.keys(settings).length ? { settings } : {}) };
  try {
    const { recordId, answer } = await ask(request(item, params), alive);
    if (!answer) return { item, gone: true };
    const summary = answer.receipt && answer.receipt.action_summary;
    if (answer.state === "applied" && summary) return { item, recordId, summary };
    return { item, failed: answer.state === "pending" ? "The PC has not answered yet." : refusalText(answer) };
  } catch (error) {
    return { item, failed: notSent(error) };
  }
}

async function confirm(found, alive) {
  const params = { step: "confirm", prepared_record: found.recordId, summary_revision: found.summary.revision };
  try {
    const { answer } = await ask(request(found.item, params), alive);
    if (!answer) return { ...found, gone: true };
    if (answer.state === "applied") return { ...found, jobs: (answer.receipt && answer.receipt.job_ids) || [] };
    if (answer.reason_code === "summary_changed") return { ...found, changed: true };
    return { ...found, failed: answer.state === "pending" ? "The PC has not answered yet." : refusalText(answer) };
  } catch (error) {
    return { ...found, failed: notSent(error) };
  }
}

function itemLine(found, extra = null) {
  return el("div", { class: "lane-item" }, [
    el("img", { src: mediaUrl(found.item, "thumb"), alt: "" }),
    el("span", { class: "lane-item-text", text: found.failed || actionLabel(found.item.action) }),
    extra,
  ]);
}

// "9 jobs · Fix hands 5, Fix face 4 · runs after queued work"
function combinedLine(ready) {
  const jobs = ready.reduce((sum, found) => sum + found.summary.job_count, 0);
  const counts = new Map();
  for (const found of ready) counts.set(found.item.action, (counts.get(found.item.action) || 0) + 1);
  const what = counts.size === 1 ? actionLabel([...counts.keys()][0]) : [...counts].map(([action, count]) => `${actionLabel(action)} ${count}`).join(", ");
  const next = ready.every((found) => found.summary.queue_position === "next");
  return `${plural(jobs, "job")} · ${what} · ${next ? "runs next" : "runs after queued work"}`;
}

function combined(ready, failed, finished) {
  const firstOf = new Map(ready.map((found) => [found.item.action, found.summary]));
  const changes = [...firstOf.values()].flatMap((summary) => summary.changes || []);
  const warnings = new Map(ready.flatMap((found) => found.summary.warnings).map((warning) => [warning.title, warning]));
  const go = el("button", { type: "button", class: "primary", text: `Queue ${ready.length}`, onclick: () => queueAll(ready, failed, finished) });
  go.disabled = ready.length === 0;
  sheet(
    el("h2", { text: `Fix all ${ready.length}` }),
    ready.length ? el("p", { class: "lane-combined", text: combinedLine(ready) }) : null,
    changes.length ? el("p", { class: "muted", text: "Changed settings:" }) : null,
    ...[...new Set(changes.map(changeLine))].map((text) => el("p", { class: "change", text })),
    ...[...warnings.values()].map(warningBlock),
    failed.length ? el("p", { class: "error", text: `${plural(failed.length, "item")} cannot be fixed now:` }) : null,
    ...failed.map((found) => itemLine(found)),
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Cancel", onclick: closeSheet }), go]),
  );
}

async function queueAll(ready, failed, finished) {
  const node = sheet(el("h2", { text: `Fix all ${ready.length}` }), el("p", { class: "muted", role: "status", text: "Queuing…" }));
  const alive = () => document.getElementById("sheet") === node;
  const progress = (count) => alive() && (node.querySelector("[role=status]").textContent = `Queuing… ${count} / ${ready.length}`);
  const answers = (await inTurn(ready, (found) => confirm(found, alive), progress)).filter((found) => !found.gone);
  finished();
  if (!alive()) return;
  const queued = answers.filter((found) => found.jobs);
  const changed = answers.filter((found) => found.changed);
  const refused = [...failed, ...answers.filter((found) => found.failed)];
  const jobs = queued.reduce((sum, found) => sum + found.jobs.length, 0);
  const check = (found) =>
    el("button", {
      type: "button",
      text: "Check ▸",
      onclick: () => {
        closeSheet();
        bus.emit("item:suggest", { item: found.item, action: found.item.action, open: true });
      },
    });
  sheet(
    el("h2", { text: `Fix all: ${queued.length} queued` }),
    el("p", { text: `${plural(jobs, "job")} admitted on the PC. When the results arrive, compare each and keep one.` }),
    changed.length ? el("p", { class: "error", text: `The PC's summary changed for ${plural(changed.length, "item")}, so ${changed.length === 1 ? "it was" : "they were"} not queued:` }) : null,
    ...changed.map((found) => itemLine(found, check(found))),
    refused.length ? el("p", { class: "error", text: `${plural(refused.length, "item")} not queued:` }) : null,
    ...refused.map((found) => itemLine(found)),
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", class: "primary", text: "Close", onclick: closeSheet })]),
  );
}

// Fix all: N prepares, one combined summary, then N confirms. ``finished`` redraws the lane once they are sent.
export async function fixAll(items, finished) {
  const chosen = items.slice(0, AT_ONCE);
  const node = sheet(
    el("h2", { text: `Fix all ${chosen.length}` }),
    el("p", { class: "muted", role: "status", text: `Asking the PC for ${plural(chosen.length, "summary")}…` }),
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Cancel", onclick: closeSheet })]),
  );
  const alive = () => document.getElementById("sheet") === node;
  const progress = (count) => alive() && (node.querySelector("[role=status]").textContent = `Asking the PC… ${count} / ${chosen.length}`);
  const found = await inTurn(chosen, (item) => prepare(item, alive), progress);
  if (!alive() || found.some((one) => one.gone)) return;
  combined(found.filter((one) => one.summary), found.filter((one) => one.failed), finished);
}

// --- Rate these N ---------------------------------------------------------------------------------------------------

export async function rateThese(lane, items) {
  const chosen = items.slice(0, AT_ONCE);
  const target = { lane: lane.id, items: chosen.map((item) => ({ library_id: item.library_id, sha256: item.sha256 })) };
  const title = `Rate these ${chosen.length}`;
  const node = sheet(el("h2", { text: title }), el("p", { class: "muted", text: "Asking the PC…" }));
  const alive = () => document.getElementById("sheet") === node || document.getElementById("sheet")?.dataset.rate === "1";
  const fail = (text) => alive() && sheet(el("h2", { text: title }), el("p", { class: "error", text }), el("div", { class: "sheet-actions" }, [el("button", { type: "button", class: "primary", text: "Close", onclick: closeSheet })]));
  const control = (params) => ({ control: "lane_op", target, params: { ...params, op: "rate_sitting" } });
  const review = (recordId, summary, changed) => {
    const go = el("button", {
      type: "button",
      class: "primary",
      text: "Make the sitting",
      onclick: async (event) => {
        event.currentTarget.disabled = true;
        try {
          const { answer } = await ask(control({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision }), alive);
          if (!answer) return;
          const again = answer.receipt && answer.receipt.action_summary;
          if (answer.reason_code === "summary_changed" && again) return review(recordId, again, true);
          if (answer.state !== "applied") return fail(answer.state === "pending" ? "The PC has not answered yet." : `Not possible: ${refusalText(answer)}`);
          closeSheet();
          toast("The sitting is in Rate");
          location.hash = "#/rate";
        } catch (error) {
          fail(notSent(error));
        }
      },
    });
    const shown = sheet(
      changed ? el("p", { class: "error", text: "The PC's summary changed. Check it again." }) : null,
      ...summaryView(summary),
      el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Cancel", onclick: closeSheet }), go]),
    );
    shown.dataset.rate = "1";
  };
  try {
    const { recordId, answer } = await ask(control({ step: "prepare" }), alive);
    if (!answer) return;
    const summary = answer.receipt && answer.receipt.action_summary;
    if (answer.state !== "applied" || !summary) return fail(answer.state === "pending" ? "The PC has not answered yet." : `Not possible: ${refusalText(answer)}`);
    review(recordId, summary, false);
  } catch (error) {
    fail(notSent(error));
  }
}
