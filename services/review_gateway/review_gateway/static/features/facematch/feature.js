// REFPACK-FACE-SCREEN: how alike the face is to the picture a result was made from: one plain line in "More info", and one
// for each clip of a sitting once it is answered. It only shows: nothing here decides, orders, hides or preselects. The PC
// sends nothing about a file whose sitting is still open, so an answer cannot be led.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";

const NAME = "face_match";

function lineText(match) {
  if (match?.status === "scored") return `Face match: ${match.word} (${match.score.toFixed(2)})`;
  if (match?.status === "no_face") return "Face match: no face found";
  if (match?.status === "no_reference_face") return "Face match: the reference does not show exactly one face";
  return "";
}

const matchFor = (sha) => (section(NAME)?.body?.items || []).find((entry) => entry.sha256 === sha);

function write(node) {
  node.textContent = lineText(matchFor(node.dataset.sha));
  node.hidden = !node.textContent;
}

function line({ item, other }) {
  if (other) return null;
  const node = el("p", { class: "facematch-line", "data-sha": item.sha256 });
  write(node);
  return node;
}

// The answered sitting's lines, in its own order; nothing when the PC has said nothing about it.
function rated({ task }) {
  const found = (section(NAME)?.body?.ratings || []).filter((entry) => entry.task_id === task.task_id);
  const lines = [];
  for (const [index, item] of (task.items || []).entries()) {
    for (const clip of item.clips || []) {
      const match = found.find((entry) => entry.item_id === item.item_id && entry.clip_id === clip.clip_id);
      if (match) lines.push(el("li", { text: `${item.title || `Item ${index + 1}`}, ${clip.label}: ${lineText(match)}` }));
    }
  }
  return lines.length ? el("ul", { class: "facematch-rated" }, lines) : null;
}

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection(NAME);
}

export default {
  id: "facematch",
  order: 84, // after More info (80), whose panel takes this line
  start({ bus, slots }) {
    slots.contribute("item.info", line);
    slots.contribute("rating.done", rated);
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
    bus.on("catalog:changed", (name) => {
      if (name === NAME) document.querySelectorAll(".facematch-line").forEach(write);
    });
  },
};
