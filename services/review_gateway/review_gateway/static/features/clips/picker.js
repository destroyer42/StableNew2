// Create > Clip lab: pick a picture to make a clip from, the newest first and older ones on asking.

import { refreshSection, section } from "../../core/catalog.js";
import { el, show } from "../../core/dom.js";
import { mediaUrl } from "../../core/media.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { firstStartPage, startGrid } from "../../core/startpictures.js";
import { uploadSpot } from "../../core/uploads.js";
import { openClipSheet } from "./sheets.js";

const note = (text) => el("p", { class: "muted", text });

export async function showClipLab(view) {
  show("Clip lab", true, note("Looking for pictures…"));
  await loadScopes();
  if (!canQueue()) return view.alive() && show("Clip lab", true, note("This phone may not queue work on the PC."));
  await refreshSection("engines");
  let pictures;
  try {
    pictures = await firstStartPage("image");
  } catch {
    return view.alive() && show("Clip lab", true, note("The PC is not reachable from this phone."));
  }
  if (!view.alive()) return;
  if (!section("engines")?.body?.engines?.length) {
    return show("Clip lab", true, note("The PC has not offered the clip lab yet."));
  }
  const tile = (item, index) =>
    el(
      "button",
      { type: "button", class: "clip-pick", "data-hook": "start.pick", "aria-label": `Make a clip from picture ${index + 1}`, onclick: () => openClipSheet(item, "make_video") },
      [el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" })],
    );
  show(
    "Clip lab",
    true,
    note(pictures.items.length || pictures.next ? "Pick a picture to make a clip from." : "There are no pictures to start from yet."),
    uploadSpot("start_picture", (item) => openClipSheet(item, "make_video")),
    ...startGrid("image", pictures, tile),
  );
}
