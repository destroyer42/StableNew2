// RG-160: the waiting list (#/requests), and the warning before deleting what has a request waiting.

import { api } from "../../core/api.js";
import { bus } from "../../core/bus.js";
import { actionLabel, refusalText, section, settingsFor } from "../../core/catalog.js";
import { closeSheet, el, sheet, show, toast } from "../../core/dom.js";
import { mediaUrl } from "../../core/media.js";
import { changeLine, describeSettings } from "../../core/controls.js";
import { QUEUE_KEY, changeList, without } from "../../core/outbox.js";
import { route } from "../../core/router.js";
import { findItem, key } from "../../core/store.js";
import { badge, catalog, dismiss, dismissed, lastReply, presence, sync, unsent, usable } from "./queued.js";
import { sheetFor } from "./request.js";

let listing = 0;

// After a button on a row: this screen is drawn again; on the Queue tab badge() has already redrawn the rows.
const redraw = () => location.hash === "#/requests" && route();
// BUG-FORGE-WAIT: what Forge makes. Video and clip requests run on ComfyUI and never wait for Forge.
const NEEDS_FORGE = new Set([
  "fix_face",
  "fix_hands",
  "fix_both",
  "more_like_this",
  "another_model",
  "aspect_ratio",
  "prompt_tweak",
  "prompt_edit",
  "run_pack",
  "use_picture",
]);

function describe(entry, backendReady) {
  if (entry.state === "pending") {
    if (!entry.delivered) return "Sent";
    const forge = backendReady === false && NEEDS_FORGE.has(entry.control || entry.action);
    return forge ? "Waiting for Forge on the PC" : "The PC has it";
  }
  if (entry.state === "cancelled") return entry.delivered ? "Cancel sent" : "Cancelled";
  if (entry.state === "refused") {
    return entry.reason_code === "invalid_record"
      ? "Needs you: the PC does not take waiting requests. Update it."
      : `Needs you: ${refusalText(entry)}`;
  }
  if (entry.too_late) return "Queued (too late to cancel)";
  // PHONE-STUCK: past tense, since "Queued" alone was read as still waiting. A change that queues nothing names no jobs.
  const jobs = ((entry.receipt && entry.receipt.job_ids) || []).length;
  // PB-2: Make clips says how many pictures it left out.
  const left = entry.receipt?.result?.clip_batch?.skipped?.length || 0;
  const skipped = left ? `, ${left} picture${left === 1 ? "" : "s"} skipped` : "";
  return jobs ? `The PC queued ${jobs} job${jobs === 1 ? "" : "s"}${skipped}` : "Done on the PC";
}

async function cancel(recordId) {
  try {
    const { state } = await api(`/api/actions/${recordId}/cancel`, {});
    if (state === "cancelled") dismiss(recordId);
    toast(state === "cancelled" ? "Cancelled" : state === "cancel_sent" ? "Cancel sent" : "The PC already answered");
  } catch {
    toast("Could not reach the PC");
  }
  if (location.hash === "#/requests") route();
  else sync();
}

// PHONE-REWORK-KNOBS: what a waiting request changes: the PC's "original → new" once it has answered.
function changed(entry, summary) {
  if (summary && summary.changes) return summary.changes.map(changeLine).join(" · ");
  const adjustable = settingsFor(entry.control || entry.action, catalog()?.actions);
  return describeSettings(adjustable, entry.settings || (entry.params && entry.params.settings));
}

function row(entry, text, buttons, warnings = []) {
  // A control request may be about no item, and then has no picture.
  const item = entry.library_id ? entry : entry.target?.item || entry.target?.items?.[0]; // PB-2: a batch shows its first
  const id = entry.record_id || entry.idempotency_key;
  return el("section", { class: `run request-row${item ? "" : " no-item"}`, "data-entry": id }, [
    item ? el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" }) : null,
    el("div", {}, [
      el("h2", { text: actionLabel(entry.control || entry.action) }),
      el("p", { class: entry.state === "refused" ? "error" : "muted", text }),
      changed(entry, entry.receipt && entry.receipt.action_summary)
        ? el("p", { class: "change", text: changed(entry, entry.receipt && entry.receipt.action_summary) })
        : null,
      ...warnings.map((warning) => el("p", { class: "warning-title", text: `⚠ ${warning.title}` })),
      el("div", { class: "tools" }, buttons),
    ]),
  ]);
}

const button = (text, onclick, hook) => el("button", { type: "button", text, onclick, hook });

// A request built by a form of its own (a clip's variants, its settings version, the AI's help): the sheet opened by
// "Try again" cannot rebuild those, so it would ask for something else than was refused. PHONE-TRY-AGAIN-FORM: a clip's
// own form is opened instead, filled with what was asked, where the PC still offers its engines.
const fromForm = (entry) => Boolean(entry.variants || entry.assist || entry.settings_version);
const CLIP_FORMS = new Set(["make_video", "continue_clip", "rerun_clip"]);
const reopens = (entry) => CLIP_FORMS.has(entry.action) && Boolean(section("engines")?.body?.engines?.length);

function tryAgain(entry) {
  dismiss(entry.record_id);
  badge();
  const kind = entry.action === "continue_clip" || entry.action === "rerun_clip" ? "video" : "image";
  const item = { library_id: entry.library_id, sha256: entry.sha256, kind };
  if (!fromForm(entry)) return sheetFor(item, entry.action, { text: entry.text || "", settings: entry.settings || undefined });
  // The item as a list on screen holds it says more about the clip (its engine, its helpers).
  bus.emit("clip:reopen", { item: findItem(key(item))[0] || item, action: entry.action, asked: entry });
}

function entryRow(entry) {
  const forget = () => {
    dismiss(entry.record_id);
    badge();
    redraw();
  };
  const buttons =
    entry.state === "pending"
      ? [button("Cancel request", () => cancel(entry.record_id))]
      : [
          entry.state === "refused" && usable() && !entry.control && (!fromForm(entry) || reopens(entry))
            ? button("Try again", () => tryAgain(entry), "queued.retry")
            : null,
          button("Dismiss", forget, "queued.dismiss"),
        ];
  const summary = entry.state === "applied" && entry.receipt && entry.receipt.action_summary;
  return row(entry, describe(entry, lastReply().image_backend_ready), buttons, summary ? summary.warnings : []);
}

const localRow = (entry) =>
  row(entry, "Saved on this phone", [
    button("Cancel request", () => {
      changeList(QUEUE_KEY, without(entry.idempotency_key));
      badge();
      redraw();
    }),
  ]);

async function show_(view) {
  const asking = ++listing;
  await sync();
  if (!view.alive() || asking !== listing) return;
  const gone = dismissed();
  const local = unsent().map(localRow);
  const latest = lastReply();
  const remote = (latest ? latest.requests : []).filter((e) => !gone.has(e.record_id));
  // PHONE-STUCK: what the PC has answered is kept apart from what still waits, and the page is titled for what it has.
  const waiting = [...local, ...remote.filter((e) => e.state === "pending").map(entryRow)];
  const done = remote.filter((e) => e.state !== "pending").map(entryRow);
  show(
    waiting.length || !done.length ? "Sent" : "Answered by the PC",
    true,
    el("p", { class: "muted", text: presence() }),
    ...(waiting.length ? waiting : [el("p", { class: "muted", text: "Nothing is waiting." })]),
    ...(done.length
      ? [
          el("h2", { id: "answered-heading", text: `Answered by the PC (${done.length})` }),
          el("p", { class: "muted", text: "The PC has these. What it queued arrives in the inbox when it is done." }),
          ...done,
        ]
      : []),
  );
}

// Delete archives the file, so what is waiting for it cannot run: say so first.
function confirmDelete(proceed) {
  sheet(
    el("h2", { text: "Delete this picture?" }),
    el("p", { text: "A request for this picture is waiting. Deleting cancels it." }),
    el("div", { class: "sheet-actions" }, [
      button("Close", closeSheet),
      el("button", {
        type: "button",
        class: "kit-button kit-delete",
        text: "Delete",
        onclick: () => {
          closeSheet();
          proceed();
        },
      }),
    ]),
  );
}

export { confirmDelete, entryRow, localRow, show_ as show };
