// PHONE-END-PICTURE: "End on this picture". The end picture is picked from the same grid as a start picture and named by
// its id and digest; the PC finds and checks it again. Offered only for an engine whose "supports" list says so.

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { mediaUrl } from "../../core/media.js";
import { firstStartPage, startGrid } from "../../core/startpictures.js";
import { field } from "../../core/parts.js";
import { engines } from "./form.js";

export const SUPPORTS = "end_picture";
export const endsOnPicture = (engine) => Boolean(engine?.supports?.includes(SUPPORTS));
export const endEngines = () => engines().filter(endsOnPicture);

export function endPicker() {
  let picked = null; // {library_id, sha256} as the owner saw it
  let asked = false;
  const note = el("p", { class: "muted", role: "status", hook: "clips.end-note" });
  const list = el("div", { role: "group", "aria-label": t("clips.end_picture"), hook: "clips.end-pictures" });
  const node = el("div", { hook: "clips.end" }, [field(t("clips.end_picture"), note, list)]);
  node.hidden = true;
  const tile = (item, index) =>
    el(
      "button",
      {
        type: "button",
        class: "clip-pick",
        "data-hook": "clips.end-pick",
        "aria-pressed": "false",
        "aria-label": t("clips.end_pick", { number: index + 1 }),
        onclick: (event) => {
          picked = { library_id: item.library_id, sha256: item.sha256 };
          for (const other of list.querySelectorAll("[aria-pressed]")) other.setAttribute("aria-pressed", String(other === event.currentTarget));
          note.textContent = t("clips.end_chosen");
        },
      },
      [el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" })],
    );
  const load = async () => {
    asked = true;
    note.textContent = t("clips.end_loading");
    try {
      const page = await firstStartPage("image");
      list.replaceChildren(...startGrid("image", page, tile));
      note.textContent = t(page.items.length ? "clips.end_choose" : "clips.end_none");
    } catch {
      asked = false; // asked again the next time it is shown
      note.textContent = t("clips.end_unreachable");
    }
  };
  const show = (wanted) => {
    node.hidden = !wanted;
    if (wanted && !asked) load();
  };
  // Nothing while hidden; required while shown.
  const settings = () => {
    if (node.hidden) return { settings: {} };
    if (!picked) return { problem: t("clips.end_required") };
    return { settings: { end_library_id: picked.library_id, end_sha256: picked.sha256 } };
  };
  return { node, show, settings };
}
