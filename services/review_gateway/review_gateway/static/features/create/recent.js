// PHONE-UX-18C: Create > Recent: what this phone asked the PC to make, newest first, each to run again with changes.
// The gateway lists only what still waits for the PC, so the phone keeps its own short list: a pack run when the PC
// admits it (or it is queued for later), and a picture's request when its "Queue" is sent. A request is listed, not
// its result. A clip request (make, continue, again; one or many) and each fix of a batch is listed when the PC admits it ("flow:admitted"),
// or when it is queued for later.

import { actionLabel, refreshSection } from "../../core/catalog.js";
import { bus } from "../../core/bus.js";
import { el, show } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { mediaUrl } from "../../core/media.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { key } from "../../core/store.js";
import { ago } from "../../core/text.js";
import { offeredPack, restorePack } from "./packs.js";

const STORE = "rg.start.recent"; // under the saved home lists' prefix, so a new pairing forgets it
export const MAX_RECENT = 10;
const CLIP_ACTIONS = new Set(["continue_clip", "rerun_clip"]);
const ACTIONS = new Set([
  "fix_face",
  "fix_hands",
  "fix_both",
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

export function noteAction(item, action) {
  if (!ACTIONS.has(action)) return;
  const { library_id, sha256 } = item;
  const kind = item.kind || (CLIP_ACTIONS.has(action) ? "video" : "image");
  note({ kind: "item", action, item: { library_id, sha256, kind } });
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

function itemRow(entry) {
  const { item, action } = entry;
  const run = () => bus.emit("item:suggest", { item, action, open: true });
  const picture = el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" });
  const what = t(item.kind === "video" ? "create.recent.clip" : "create.recent.picture");
  return row(entry, actionLabel(action), what, [again(run, false)], picture, false);
}

const row = (entry, title, line, buttons, picture, gone) =>
  el("li", { class: "recent-row", hook: "create.recent-row" }, [
    picture,
    el("div", { class: "recent-body" }, [
      el("p", { class: "create-title", text: title }),
      el("p", { class: "muted", text: `${line} · ${ago(entry.at, new Date().toISOString())}` }),
      gone ? el("p", { class: "muted", text: t("create.recent.pack_changed") }) : null,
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
  const entries = listed();
  if (!entries.length) return show(heading, true, el("p", { class: "muted", text: t("create.recent.none") }));
  show(heading, true, el("ul", { class: "recent-list", "aria-label": heading }, entries.map((entry) => (entry.kind === "pack" ? packRow(entry) : itemRow(entry)))));
}
