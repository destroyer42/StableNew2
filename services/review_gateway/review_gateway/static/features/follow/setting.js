// COMPOSE-SCENE-FORM: the setting picture of Follow a movement: none, the chosen one, or the pictures to choose from. It
// is named by its id and digest; the PC finds and checks it again.

import { closeSheet, el, sheet } from "../../core/dom.js";
import { mediaUrl } from "../../core/media.js";
import { firstStartPage, startGrid } from "../../core/startpictures.js";
import { uploadSpot } from "../../core/uploads.js";
import { plain } from "./model.js";

const button = (text, hook, onclick) => el("button", { type: "button", text, hook, onclick });
const thumb = (item) => el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" });

// ``done(item)`` is called with the chosen picture, or null for none.
export function settingSheet(current, done) {
  const finish = (item) => (closeSheet(), done(item && plain(item)));
  const note = el("p", { class: "muted", role: "status", hook: "follow.setting-note" });
  const body = el("div", {});
  const tile = (item, index) =>
    el(
      "button",
      { type: "button", class: "clip-pick", hook: "follow.setting-pick", "aria-label": `Setting picture ${index + 1}`, onclick: () => finish(item) },
      [thumb(item)],
    );
  const choose = async () => {
    note.textContent = "Looking for pictures…";
    const grid = el("div", { role: "group", "aria-label": "Setting picture" });
    body.replaceChildren(uploadSpot("start_picture", finish), grid);
    try {
      const page = await firstStartPage("image");
      if (!grid.isConnected) return;
      grid.replaceChildren(...startGrid("image", page, tile));
      note.textContent = page.items.length ? "Pick the picture of the place." : "There are no pictures to choose from yet.";
    } catch {
      if (grid.isConnected) note.textContent = "The PC is not reachable from this phone.";
    }
  };
  sheet(
    el("h2", { text: "Setting picture" }),
    el("p", { class: "muted", text: "Optional. The PC first makes a new picture of the person in this place, then the clip from it." }),
    note,
    body,
    el("div", { class: "sheet-actions" }, [button("Close", "follow.setting-close", closeSheet)]),
  );
  if (!current) return void choose();
  body.replaceChildren(
    el("div", { class: "follow-setting" }, [thumb(current)]),
    el("div", { class: "tools" }, [
      button("Choose another", "follow.setting-change", choose),
      button("Remove it", "follow.setting-remove", () => finish(null)),
    ]),
  );
}
