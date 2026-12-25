// PHONE-BATCH PB-3a: the ask / summary / confirm loop for fixes of many pictures, shared by Do ▾ > Fix face, Fix hands
// and Fix both (one settings sheet, the same values for every picture) and by Fix all N in a lane (each its own decided
// fix). Every request is still about ONE picture with its own prepared record and summary revision: N prepares, four at
// a time, ONE combined summary, then N confirms. A picture the PC cannot fix is named with its reason and the others
// go on; one whose summary changed in between is not queued and is asked again on its own. With the PC away the
// batch waits in the outbox as N "queue" steps. Nothing is queued until the PC's receipt says so.

import { api, idempotencyKey } from "../../core/api.js";
import { pcAway, sendRequest, waitFor } from "../../core/ask.js";
import { bus } from "../../core/bus.js";
import { REWORK, actionLabel, refusalText, section, warningBlock } from "../../core/catalog.js";
import { changeLine } from "../../core/controls.js";
import { cancelBatchButton } from "../../core/batchcancel.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { OFFER_AFTER_MS, backButton, goButton, laterButton, notSent, outcomeName, stepLine } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { mediaUrl } from "../../core/media.js";
import { QUEUE_KEY, changeList, flush, isRequest, readList } from "../../core/outbox.js";
import { MAX_ACTION } from "../../core/select.js";
import { key, markRework } from "../../core/store.js";

const ASKING = 4; // requests in flight together
const FOLLOW_MS = 90000; // how long a confirm is followed to its answer once its sheet is closed

const plural = (count, word, many = `${word}s`) => `${count} ${count === 1 ? word : many}`;
const button = (text, onclick, primary = false) => el("button", { type: "button", text, onclick, ...(primary ? { class: "primary" } : {}) });
const actions = (...buttons) => el("div", { class: "sheet-actions" }, buttons);
const openQueue = () => {
  closeSheet();
  location.hash = "#/queue";
};

// What the PC says about fixing many pictures at once (the settings section's "batch" member, sent only to a gateway
// that takes it); null for an older PC or gateway, whose phone then sends no batch reference and offers no Do ▾ fixes.
export const batchOffer = () => section("settings")?.body?.batch || null;

// A random version-4 UUID: one for the whole selection, so the PC makes its N fixes one Review batch.
export function newId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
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

const body = (entry, params) => ({ library_id: entry.item.library_id, sha256: entry.item.sha256, action: entry.action, params, idempotency_key: idempotencyKey() });
export const queuedAlready = (item, action) => (item.waiting || []).includes(action) || readList(QUEUE_KEY).some((entry) => entry.action === action && isRequest(entry) && key(entry) === key(item));

// ``job``: {name, heading(n), entries: [{item, action}], settings(action, entry), recipe?, finished(queued, not) with the pictures that were queued or saved to send, and the others, back?, deferrable?, mark?,
// batch? ({id, offset, count}: the reference of a step-through, shared by its fixes, so they are one Review batch),
// review?({ready, failed, queue(chosen)}) shows the summary in place of the combined one (Tweak prompt lists each picture),
// refusal?(answer) words a refusal, arrival? says where the results arrive, again? lets a picture have the same action
// waiting twice (words differ), unit? is the noun of a saved request, version? the settings_version the sheet was drawn
// from; BATCH-CONTINUE (clips): revise? adds Back to the summary, cannot? words "cannot be fixed now", and receipt?
// ({check: false, cancel: false, queue: true}) leaves out Check ▸ and Cancel waiting jobs and adds Open Queue;
// PHONE-BATCH-MOTION: ownWords?(entry) is the motion words only that one has, listed with its picture in the summary,
// and allQueued?() runs when every one was queued or saved for the PC}
export async function runFixes(job) {
  const chosen = job.entries.slice(0, Math.min(MAX_ACTION, batchOffer()?.max_items || MAX_ACTION));
  const shared = job.batch;
  const batchId = batchOffer() ? shared?.id || newId() : "";
  const refs = (index) => {
    if (!batchId) return {};
    return { batch: shared ? { id: batchId, index: shared.offset + index, count: shared.count } : { id: batchId, index, count: chosen.length } };
  };
  const flows = chosen.map((entry, index) => ({ ...entry, ...refs(index) }));
  const sent = new Set(); // prepares the PC may still be working on
  const refuse = job.refusal || refusalText;

  const request = (flow, step) => {
    const settings = job.settings(flow.action, flow);
    const used = Object.keys(settings).length > 0;
    const extra = { ...(used ? { settings, ...(job.version ? { settings_version: job.version } : {}) } : {}), ...(job.recipe ? { recipe: job.recipe } : {}), ...(flow.batch ? { batch: flow.batch } : {}) };
    return body(flow, { step, ...extra });
  };
  const ask = async (payload, alive) => {
    const { record_id: recordId } = await sendRequest(payload);
    if (payload.params.step === "prepare") sent.add(recordId);
    return { recordId, answer: await waitFor(recordId, alive) };
  };

  async function prepare(flow, alive) {
    try {
      const { recordId, answer } = await ask(request(flow, "prepare"), alive);
      if (!answer) return { ...flow, gone: true };
      const summary = answer.receipt && answer.receipt.action_summary;
      if (answer.state === "applied" && summary) {
        const result = answer.receipt.result?.[flow.action];
        return { ...flow, recordId, summary, before: result?.runs_before, notes: result?.notes || [], settings: answer.receipt.settings };
      }
      return { ...flow, failed: answer.state === "pending" ? t("flow.silent") : refuse(answer) };
    } catch (error) {
      return { ...flow, failed: notSent(error) };
    }
  }

  async function confirm(found, alive) {
    const payload = body(found, { step: "confirm", prepared_record: found.recordId, summary_revision: found.summary.revision });
    try {
      const { answer } = await ask(payload, alive);
      if (!answer) return { ...found, gone: true };
      if (answer.state === "applied") bus.emit("flow:admitted", { items: [found.item], action: found.action });
      if (answer.state === "applied") return { ...found, jobs: (answer.receipt && answer.receipt.job_ids) || [] };
      if (answer.reason_code === "summary_changed") return { ...found, changed: true };
      return { ...found, failed: answer.state === "pending" ? t("flow.silent") : refuse(answer) };
    } catch (error) {
      if (error.status) return { ...found, failed: notSent(error) };
      // Without an answer it may or may not have arrived: it waits in the send list with its key, which the PC takes once.
      changeList(QUEUE_KEY, (list) => [...list, payload]);
      flush();
      return { ...found, saved: true };
    }
  }

  const itemLine = (found, extra = null, text = found.failed || actionLabel(found.action)) =>
    el("div", { class: "lane-item" }, [
      el("img", { src: mediaUrl(found.item, "thumb"), alt: "" }),
      el("span", { class: "lane-item-text", text }),
      extra,
    ]);

  // "9 jobs · Fix hands 5, Fix face 4 · runs before 3 queued jobs"
  function combinedLine(ready) {
    const jobs = ready.reduce((sum, found) => sum + found.summary.job_count, 0);
    const counts = new Map();
    for (const found of ready) counts.set(found.action, (counts.get(found.action) || 0) + 1);
    const what = counts.size === 1 ? actionLabel([...counts.keys()][0]) : [...counts].map(([action, count]) => `${actionLabel(action)} ${count}`).join(", ");
    // Fixes keep HIGH priority (OD-B9): when the PC says how many queued jobs they pass, so does the line.
    const passed = Math.max(0, ...ready.map((found) => (Number.isInteger(found.before) ? found.before : 0)));
    const next = ready.every((found) => found.summary.queue_position === "next");
    const where = !next ? "runs after queued work" : passed ? `runs before ${plural(passed, "queued job")}` : "runs next";
    return `${plural(jobs, "job")} · ${what} · ${where}`;
  }

  function combined(ready, failed) {
    // Words that are one entry's alone are listed with its picture, not among the changes that hold for all.
    const own = (found) => job.ownWords?.(found) || "";
    const firstOf = new Map(ready.map((found) => [`${found.action} ${Boolean(own(found))}`, found]));
    const changes = [...firstOf.values()].flatMap((found) => (found.summary.changes || []).filter((change) => !(own(found) && change.key === "motion")));
    const spoken = ready.filter(own);
    const warnings = new Map(ready.flatMap((found) => found.summary.warnings).map((warning) => [warning.title, warning]));
    const name = outcomeName({ job_count: ready.length });
    const go = goButton(name, () => queueAll(ready, failed));
    go.disabled = ready.length === 0;
    sheet(
      stepLine(1, { outcome: name }),
      el("h2", { text: job.heading(ready.length) }),
      ready.length ? el("p", { class: "lane-combined", text: combinedLine(ready) }) : null,
      changes.length ? el("p", { class: "muted", text: "Changed options:" }) : null,
      ...[...new Set(changes.map(changeLine))].map((text) => el("p", { class: "change", text })),
      spoken.length ? el("p", { class: "muted", text: "Own motion words:" }) : null,
      ...spoken.map((found) => itemLine(found, null, own(found))),
      ...[...warnings.values()].map(warningBlock),
      failed.length ? el("p", { class: "error", text: `${plural(failed.length, "item")} ${job.cannot || "cannot be fixed now"}:` }) : null,
      ...failed.map((found) => itemLine(found)),
      actions(...(job.revise && job.back ? [backButton(() => job.back())] : []), button("Close", closeSheet), go),
    );
  }

  async function queueAll(ready, failed) {
    const node = sheet(el("h2", { text: job.heading(ready.length) }), el("p", { class: "muted", role: "status", text: "Queuing…" }));
    const alive = () => document.getElementById("sheet") === node;
    const progress = (count) => alive() && (node.querySelector("[role=status]").textContent = `Queuing… ${count} / ${ready.length}`);
    // A confirm is followed to its answer for a while after the sheet is closed, so what was not queued is still said.
    let closed = 0;
    const follow = () => {
      if (alive()) return true;
      closed ||= Date.now();
      return Date.now() - closed < FOLLOW_MS;
    };
    // Once the following has ended nothing more is sent: what is left was not queued, and that can be said for sure.
    const all = await inTurn(ready, (found) => (follow() ? confirm(found, follow) : { ...found, failed: "Not sent" }), progress);
    const answers = all.filter((found) => !found.gone);
    if (job.mark) for (const found of answers.filter((one) => (one.jobs || one.saved) && REWORK.has(one.action))) markRework(found.item, true);
    const queued = answers.filter((found) => found.jobs);
    const changed = answers.filter((found) => found.changed);
    const refused = [...failed, ...answers.filter((found) => found.failed)];
    const saved = answers.filter((found) => found.saved);
    const unknown = all.length - answers.length; // sent, and no answer was seen
    const watching = alive(); // ``finished`` ends the selection, which closes this sheet: the receipt follows it
    // ``late``: the sheet was closed a while ago, so the screen may be on something else by now.
    // What was sent, or saved to be sent, is done with; what was refused, unticked or left out is not, and keeps its mark.
    const gone = [...queued, ...saved, ...all.filter((found) => found.gone)];
    const done = new Set(gone.map((found) => key(found.item)));
    job.finished(gone.map((found) => found.item), job.entries.map((entry) => entry.item).filter((item) => !done.has(key(item))), !watching);
    if (!watching) {
      const not = answers.length - queued.length - saved.length + failed.length;
      const rest = `${not ? `, ${not} not` : ""}${saved.length ? `, ${saved.length} saved to send again` : ""}${unknown ? `, ${unknown} not known: look in Queue` : ""}`;
      return toast(`${job.name}: ${queued.length} queued${rest}`);
    }
    const jobs = queued.reduce((sum, found) => sum + found.jobs.length, 0);
    if (queued.length === flows.length) job.allQueued?.();
    const receipt = job.receipt || {};
    const check = (found) =>
      button("Check ▸", () => {
        closeSheet();
        bus.emit("item:suggest", { item: found.item, action: found.action, open: true });
      });
    sheet(
      el("h2", { text: `${job.name}: ${queued.length} queued` }),
      el("p", { text: `${plural(jobs, "job")} admitted on the PC. ${job.arrival || "When the results arrive, compare each and keep one."}` }),
      changed.length ? el("p", { class: "error", text: `The PC's summary changed for ${plural(changed.length, "item")}, so ${changed.length === 1 ? "it was" : "they were"} not queued:` }) : null,
      ...changed.map((found) => itemLine(found, job.review || receipt.check === false ? null : check(found))), // a reviewed batch asks again as a whole
      saved.length ? el("p", { class: "error", text: t("flow.saved_again"), hook: "flow.saved-again" }) : null,
      ...saved.map((found) => itemLine(found)),
      refused.length ? el("p", { class: "error", text: `${plural(refused.length, "item")} not queued:` }) : null,
      ...refused.map((found) => itemLine(found)),
      actions(
        receipt.cancel === false ? null : cancelBatchButton(queued.length ? batchId : ""),
        receipt.queue ? button("Open Queue", openQueue) : null,
        button("Close", closeSheet, true),
      ),
    );
  }

  // The batch left in the outbox as N "queue" steps, for the PC to compile and admit when it is back; a picture that
  // already waits for the same fix is left out.
  function later() {
    const fresh = job.again ? flows : flows.filter((flow) => !queuedAlready(flow.item, flow.action));
    changeList(QUEUE_KEY, (list) => [...list, ...fresh.map((flow) => request(flow, "queue"))]);
    if (job.mark) for (const flow of fresh.filter((one) => REWORK.has(one.action))) markRework(flow.item, true);
    flush();
    job.allQueued?.();
    closeSheet();
    const left = flows.length - fresh.length;
    toast(`Saved ${plural(fresh.length, ...(job.unit || ["fix", "fixes"]))}${left ? `, ${left} already waiting` : ""}; the PC runs them when it can`);
    job.finished(flows.map((flow) => flow.item), job.entries.slice(flows.length).map((entry) => entry.item));
  }

  const heading = job.heading(flows.length);
  const say = (text, ...buttons) => sheet(el("h2", { text: heading }), stepLine(1), el("p", { class: "muted", role: "status", text }), actions(...(buttons.length ? buttons : [button("Close", closeSheet)])));
  const away = (text) =>
    say(text, laterButton(later), ...(job.back ? [backButton(() => job.back())] : []), button("Close", closeSheet));

  if (job.deferrable) {
    const checking = say(t("flow.looking"));
    if (await pcAway()) {
      if (document.getElementById("sheet") !== checking) return;
      return away(t("flow.away"));
    }
    if (document.getElementById("sheet") !== checking) return;
  }
  const node = say(`Asking the PC for ${plural(flows.length, "summary", "summaries")}…`);
  const alive = () => document.getElementById("sheet") === node;
  if (job.deferrable) {
    setTimeout(() => {
      if (!alive()) return;
      const leave = async () => {
        await Promise.all([...sent].map((id) => api(`/api/actions/${id}/cancel`, {}).catch(() => null))); // a prepare admits nothing
        later();
      };
      node.querySelector(".sheet-actions").prepend(laterButton(leave));
    }, OFFER_AFTER_MS);
  }
  const progress = (count) => alive() && (node.querySelector("[role=status]").textContent = `Asking the PC… ${count} / ${flows.length}`);
  const found = await inTurn(flows, (flow) => prepare(flow, alive), progress);
  if (!alive() || found.some((one) => one.gone)) return;
  const ready = found.filter((one) => one.summary);
  const failed = found.filter((one) => one.failed);
  if (job.review) job.review({ ready, failed, queue: (chosen) => queueAll(chosen, failed) });
  else combined(ready, failed);
}
