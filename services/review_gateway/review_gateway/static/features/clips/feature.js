// PHONE-CONTROL P4: the clip lab. "Make video", "Continue clip" and "Again with changes" open sheets with their
// settings once the PC has published its video engines; Create has the Clip lab, and a group of variants is compared
// clip by clip. Without that list (an older PC or gateway) the screens are as before. PHONE-BATCH PB-2: Do ▾ on a
// selection of pictures has Make clips (batch.js), once the PC's engines section says it takes a batch.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { laneOffered } from "../../core/lists.js";
import { t } from "../../core/labels.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { allClips } from "../../core/select.js";
import { slots } from "../../core/slots.js";
import { showClipLab } from "./picker.js";
import { clipEntries } from "./clipbatch.js";
import { openBatchSheet, openClipBatch, openClipSheet } from "./sheets.js";
import { claimVariants } from "./variants.js";

const offered = () => Boolean(section("engines")?.body?.engines?.length);
// PB-2: only a PC whose engines section says it makes clips of many pictures (an older PC or gateway has no "batch").
const batchOffered = () => offered() && section("engines").body.batch?.max_items > 0;
const OWN = new Set(["make_video", "continue_clip", "rerun_clip"]);

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection("engines");
}

// After the "queued" feature, which takes the request first when the PC is away.
function takeAction({ why, item, action }) {
  if (why !== "ask" || !OWN.has(action) || !offered()) return false;
  openClipSheet(item, action);
  return true;
}

// On the triage it is on a clip's Continue sheet with Continue clip (owner, 2026-11-29); a PC with an Again lane
// (CLIP-REVIEW CR-4) has it on that lane's own sheet instead.
function again(item, place) {
  const own = laneOffered("again", "clip");
  if (item.kind !== "video" || !canQueue() || !offered() || (place && place !== (own ? "again" : "continue"))) return null;
  return el("div", { class: "clip-again", role: "group", "aria-label": "Clip" }, [
    el("button", {
      type: "button",
      text: "Again with changes",
      onclick: () => slots.claim("action.open", { why: "ask", item, action: "rerun_clip" }),
    }),
  ]);
}

// Do ▾ → Make clips on a selection of pictures; a clip in it is not a picture and is left out (and said so).
function makeClips({ items }) {
  if (!batchOffered() || allClips(items)) return null; // a selection of only clips has no picture to make one of
  const pictures = items.filter((item) => item.kind === "image");
  const left = items.length - pictures.length;
  return {
    id: "make_clips", // PB-4: Step through finds this entry by it
    label: "Make clips",
    applies: pictures.length,
    note: left ? `${left} ${left === 1 ? "is" : "are"} not ${left === 1 ? "a picture" : "pictures"}` : "",
    run: ({ done }) => openBatchSheet(pictures, done),
  };
}

// Greyed with its reason until the PC has published its engines.
const card = () => ({
  id: "clips",
  order: 65,
  hook: "clips.lab",
  title: t("create.clips.title"),
  summary: t("create.clips.summary"),
  reason: !canQueue() ? t("create.needs_queue") : offered() ? "" : t("create.clips.off"),
  open: () => (location.hash = "#/create/clip"),
});

export default {
  id: "clips",
  order: 65,
  serves: ["item.tools@continue", "item.tools@again", "item.tools@whole"],
  shows: ["item.tools@whole", "form.tools@item", "form.tools@batch"],
  // Make clips and Continue on a selection open the sheet for many: no single item, so none of its tools.
  via: { "select.actions": ["form.tools@batch", "clip.engine"] },
  routes: [{ pattern: "#/create/clip", tab: "create", render: (params, view) => showClipLab(view), back: () => "#/create" }],
  start({ bus, slots: hooks }) {
    hooks.contribute("create.cards", card);
    hooks.contribute("action.open", takeAction);
    hooks.contribute("item.tools", ({ item, place }) => again(item, place));
    hooks.contribute("item.view", claimVariants);
    hooks.contribute("select.actions", makeClips);
    hooks.contribute("select.actions", clipEntries(openClipBatch)); // BATCH-CONTINUE: Continue / Again on a selection of clips
    // Home is the first screen after pairing, when app:started has already passed. Nothing waits for the answer.
    hooks.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
