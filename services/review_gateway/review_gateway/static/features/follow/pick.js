// Follow this ▸ from a movement has no start picture yet: pictures and clips are offered to choose from, the newest
// first and older ones on asking.

import { api } from "../../core/api.js";
import { MISSING, characterPicture, characterStarts } from "../../core/characterstarts.js";
import { el, show } from "../../core/dom.js";
import { mediaUrl } from "../../core/media.js";
import { startGrid, startPage } from "../../core/startpictures.js";
import { loadRun } from "../../core/store.js";

const SHOWN = 30;
const GROUPS = 8; // the newest groups looked through, where the gateway cannot list start pictures
const KINDS = "image,video";

async function recent() {
  const listed = await startPage(KINDS);
  if (listed) return listed;
  const found = [];
  const { runs } = await api("/api/runs");
  for (const run of runs.slice(0, GROUPS)) {
    found.push(...(await loadRun(run.run_id)).filter((item) => ["image", "video"].includes(item.kind)));
    if (found.length >= SHOWN) break;
  }
  return { items: found.slice(0, SHOWN), next: null };
}

const note = (text) => el("p", { class: "muted", text });

// The characters with a start picture, before the pictures.
function characterRow(chosen) {
  const starts = characterStarts();
  if (!starts.length) return [];
  const said = el("p", { class: "muted", role: "status", hook: "follow.character-note" });
  const pick = async (start) => {
    try {
      const item = await characterPicture(start);
      if (item) chosen(item);
      else said.textContent = MISSING;
    } catch {
      said.textContent = "The PC is not reachable from this phone.";
    }
  };
  return [
    note("A character's start picture:"),
    el(
      "div",
      { class: "chips", role: "group", "aria-label": "Characters" },
      starts.map((start) => el("button", { type: "button", text: start.name, hook: `follow.character.${start.id}`, onclick: () => pick(start) })),
    ),
    said,
  ];
}

// ``chosen(item)`` is called with the item the owner taps.
export async function pickStart(view, chosen) {
  show("Follow a movement", true, note("Looking for pictures…"));
  let items;
  try {
    items = await recent();
  } catch {
    return view.alive() && show("Follow a movement", true, note("The PC is not reachable from this phone."));
  }
  if (!view.alive()) return;
  const tile = (item, index) =>
    el(
      "button",
      { type: "button", class: "clip-pick", "data-hook": "start.pick", "aria-label": `Start from ${item.kind === "video" ? "clip" : "picture"} ${index + 1}`, onclick: () => chosen(item) },
      [el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" })],
    );
  show(
    "Follow a movement",
    true,
    note(items.items.length || items.next ? "Pick the picture or clip that should follow the movement." : "There are no pictures to start from yet."),
    ...characterRow(chosen),
    ...startGrid(KINDS, items, tile),
  );
}
