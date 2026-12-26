// PHONE-UX-18C: Create > Recent: what this phone asked the PC to make, newest first, each to run again with changes.
// The gateway lists only what still waits for the PC, so the phone keeps its own short list: a pack run when the PC
// admits it (or it is queued for later), and a picture's request when its "Queue" is sent. A request is listed, not
// its result. A clip request (make, continue, again; one or many) and each fix of a batch is listed when the PC admits it ("flow:admitted"),
// or when it is queued for later. A clip request is listed from the moment its "Queue" is sent ("flow:waiting"): as
// sending, and, if the PC queues nothing, with why.

import { api } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { actionLabel, refreshSection } from "../../core/catalog.js";
import { bus } from "../../core/bus.js";
import { el, show, toast } from "../../core/dom.js";
import { notQueued, notSent } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { mediaUrl } from "../../core/media.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { key } from "../../core/store.js";
import { ago } from "../../core/text.js";
import { offeredPack } from "./packs.js";
import { restorePack } from "./packstate.js";

const STORE = "rg.start.recent"; // under the saved home lists' prefix, so a new pairing forgets it
export const MAX_RECENT = 10;
// As long as core/ask.js waits for an answer.
const SILENT_AFTER_MS = 10 * 60 * 1000;
const CLIP_ACTIONS = new Set(["continue_clip", "rerun_clip"]);
const ACTIONS = new Set([
  "fix_face",
  "fix_hands",
  "fix_both",
  "fix_eyes",
  "more_like_this",
  "another_model",
  "aspect_ratio",
  "prompt_tweak",
  "prompt_edit",
  "replay_job",
  "use_picture",
  "make_video",
  ...CLIP_ACTIONS,
]);

const listed = () => {
  const found = readSetting(STORE, []);
  return Array.isArray(found) ? found : [];
};

// One entry per pack, and per picture and action: asking again moves it to the top.
const sameAs = (a) => (b) => a.kind === b.kind && (a.kind === "pack" ? a.id === b.id : a.action === b.action && key(a.item) === key(b.item));

function note(entry) {
  const kept = listed().filter((other) => !sameAs(entry)(other));
  writeSetting(STORE, [{ ...entry, at: new Date().toISOString() }, ...kept].slice(0, MAX_RECENT));
}

export const notePack = (pack, params) =>
  note({ kind: "pack", id: pack.id, digest: pack.digest, label: pack.label, params });

// PHONE-REQUEST-LOOKUP: the keys this page has sent and not yet heard of. Their requests are on the way, not lost.
const onTheWay = new Set();

// ``more``: {sending, record} while the PC has not answered, {reason} when it queued nothing; none once admitted.
// {request} is what was sent, kept until the gateway has given its number.
export function noteAction(item, action, more = {}) {
  if (!ACTIONS.has(action)) return;
  const { library_id, sha256 } = item;
  const kind = item.kind || (CLIP_ACTIONS.has(action) ? "video" : "image");
  if (more.sending && more.request) onTheWay.add(more.request.idempotency_key);
  note({ kind: "item", action, item: { library_id, sha256, kind }, ...more });
}

// Writes what is now known of every entry of one request (a batch has one per picture).
function known(sent, more) {
  writeSetting(STORE, listed().map((entry) => {
    if (entry.request?.idempotency_key !== sent) return entry;
    const { sending, record, request, reason, lost, ...kept } = entry;
    return { ...kept, ...(more.record ? {} : { request }), ...more };
  }));
}

// A request whose number the phone never got (the app was closed first): asked for by its key. A gateway without the
// lookup refuses the question, and the entry stays as it was.
async function lookUp() {
  const keys = new Set(listed().map((entry) => entry.request?.idempotency_key).filter(Boolean));
  await Promise.all(
    [...keys].map(async (sent) => {
      if (onTheWay.has(sent) && listed().some((entry) => entry.sending && entry.request?.idempotency_key === sent)) return;
      const answer = await api(`/api/actions?idempotency_key=${encodeURIComponent(sent)}`).catch(() => null);
      if (!answer || !("found" in answer)) return;
      known(sent, answer.found ? { sending: true, record: answer.found.record_id } : { lost: true });
    }),
  );
}

// The same request with the same key: one that arrived after all is answered with its number, not queued twice.
async function sendAgain(request, view) {
  try {
    const { record_id: record } = await sendRequest(request);
    known(request.idempotency_key, { sending: true, record, at: new Date().toISOString() });
  } catch (error) {
    toast(notSent(error));
  }
  if (view.alive()) await showRecent(view);
}

// The answers nobody waited for (the app was closed, or the PC took too long): read once, the entry keeps its place.
async function settle() {
  const records = new Set(listed().map((entry) => entry.sending && entry.record).filter(Boolean));
  await Promise.all(
    [...records].map(async (record) => {
      const answer = await api(`/api/actions/${record}`).catch(() => null);
      if (!answer || answer.state === "pending") return;
      const more = answer.state === "applied" ? {} : { reason: notQueued(answer) };
      writeSetting(STORE, listed().map((entry) => {
        if (entry.record !== record) return entry;
        const { sending, record: _, ...kept } = entry;
        return { ...kept, ...more };
      }));
    }),
  );
}

// What an entry says of a request the PC has not admitted.
function standing({ sending, reason, lost, at }) {
  if (lost) return el("p", { class: "error", hook: "create.recent-state", text: t("create.recent.lost") });
  if (reason) return el("p", { class: "error", hook: "create.recent-state", text: reason });
  if (!sending) return null;
  const silent = Date.now() - Date.parse(at) > SILENT_AFTER_MS;
  return el("p", { class: "muted", hook: "create.recent-state", text: t(silent ? "flow.silent" : "flow.sending") });
}

export const recentCard = () => ({
  id: "recent",
  order: 55,
  hook: "create.recent",
  title: t("create.recent.title"),
  summary: t("create.recent.summary"),
  reason: !canQueue() ? t("create.needs_queue") : listed().length ? "" : t("create.recent.none"),
  count: listed().length,
  open: () => (location.hash = "#/create/recent"),
});

const again = (onclick, off) => {
  const button = el("button", { type: "button", text: t("create.recent.again"), hook: "create.recent-again", onclick });
  button.disabled = off;
  return button;
};

function packRow(entry) {
  const gone = offeredPack(entry.id)?.digest !== entry.digest;
  const run = () => {
    restorePack(entry.id, entry.digest, entry.params);
    location.hash = `#/create/pack/${entry.id}`;
  };
  return row(entry, entry.label, t("create.recent.rows", { n: entry.params.rows.length }), [again(run, gone)], null, gone);
}

function itemRow(entry, view) {
  const { item, action } = entry;
  const run = () => bus.emit("item:suggest", { item, action, open: true });
  const picture = el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" });
  const what = t(item.kind === "video" ? "create.recent.clip" : "create.recent.picture");
  const resend = (event) => {
    event.currentTarget.disabled = true;
    sendAgain(entry.request, view);
  };
  const retry = entry.lost && el("button", { type: "button", text: t("create.recent.retry"), hook: "create.recent-retry", onclick: resend });
  return row(entry, actionLabel(action), what, [retry || null, again(run, false)], picture, false);
}

const row = (entry, title, line, buttons, picture, gone) =>
  el("li", { class: "recent-row", hook: "create.recent-row" }, [
    picture,
    el("div", { class: "recent-body" }, [
      el("p", { class: "create-title", text: title }),
      el("p", { class: "muted", text: `${line} · ${ago(entry.at, new Date().toISOString())}` }),
      gone ? el("p", { class: "muted", text: t("create.recent.pack_changed") }) : null,
      standing(entry),
      ...buttons,
    ]),
  ]);

export async function showRecent(view) {
  const heading = t("create.recent.title");
  await loadScopes();
  if (!view.alive()) return;
  if (!canQueue()) return show(heading, true, el("p", { class: "muted", text: t("create.needs_queue") }));
  if (listed().some((entry) => entry.kind === "pack")) await refreshSection("packs");
  if (!view.alive()) return;
  await lookUp();
  await settle();
  if (!view.alive()) return;
  const entries = listed();
  if (!entries.length) return show(heading, true, el("p", { class: "muted", text: t("create.recent.none") }));
  show(heading, true, el("ul", { class: "recent-list", "aria-label": heading }, entries.map((entry) => (entry.kind === "pack" ? packRow(entry) : itemRow(entry, view)))));
}
