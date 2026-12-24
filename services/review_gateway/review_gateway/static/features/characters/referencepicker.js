// CTW-2: the kept pictures to choose references from, in the grid the other pickers use. Up to ``room`` are chosen; the
// PC finds and checks each again. Pictures that are not kept yet are shown when "Only kept pictures" is switched off.

import { el } from "../../core/dom.js";
import { withInfo } from "../../core/helpinfo.js";
import { mediaUrl } from "../../core/media.js";
import { firstStartPage, startGrid } from "../../core/startpictures.js";

const isKept = (item) => item.decision?.verdict === "keep";

export function picturePicker(room, use) {
  const chosen = new Map(); // library_id -> {library_id, sha256} as it was shown
  const note = el("p", { class: "muted", role: "status", hook: "characters.reference.note", text: "Loading pictures…" });
  const grid = el("div", { role: "group", "aria-label": "Pictures" });
  const only = el("input", { type: "checkbox", hook: "characters.reference.only_kept" });
  only.checked = true;
  const add = el("button", { type: "button", class: "wide primary", hook: "characters.reference.add", onclick: () => use([...chosen.values()]) });
  const say = (text = "") => {
    add.disabled = !chosen.size;
    add.textContent = chosen.size ? `Add ${chosen.size}` : "Add";
    note.textContent = text || `${chosen.size} chosen. There is room for ${room}.`;
  };
  const tile = (item, index) => {
    const node = el(
      "button",
      {
        type: "button",
        class: "clip-pick",
        hook: "characters.reference.pick",
        "data-kept": String(isKept(item)),
        "aria-pressed": "false",
        "aria-label": `Picture ${index + 1}`,
        onclick: () => {
          if (chosen.delete(item.library_id)) node.setAttribute("aria-pressed", "false");
          else if (chosen.size >= room) return say(`There is room for ${room}. Take one off first.`);
          else {
            chosen.set(item.library_id, { library_id: item.library_id, sha256: item.sha256 });
            node.setAttribute("aria-pressed", "true");
          }
          say();
        },
      },
      [el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" })],
    );
    return node;
  };
  const node = el("div", { class: "character-picker" }, [
    note,
    withInfo(el("label", { class: "character-row" }, [only, el("span", { text: "Only kept pictures" })]), "characters.reference.only_kept"),
    grid,
    add,
  ]);
  const filter = () => {
    node.classList.toggle("only-kept", only.checked); // also for the older pages added later
    if (only.checked && node.querySelector(".clip-pick") && !node.querySelector('[data-kept="true"]'))
      say('None of these is kept yet. "Show older", or switch "Only kept pictures" off.');
    else say();
  };
  only.addEventListener("change", filter);
  filter();
  say("Loading pictures…");
  firstStartPage("image").then(
    (page) => {
      grid.replaceChildren(...startGrid("image", page, tile));
      if (page.items.length) filter();
      else say("No pictures here yet.");
    },
    () => say("The pictures could not be loaded. Close this and try again."),
  );
  return node;
}
