// KLEIN-EDIT-LEFT: "Made with" and the second reference picture of a Klein edit. The PC says in its form whether
// ComfyUI can make the edit: a choice, or a fixed "Forge" with the reason. A PC from before this has no such entry and
// nothing is drawn. The second picture is named by its id and digest; the PC finds and checks it again.

import { el } from "../../core/dom.js";
import { withInfo } from "../../core/helpinfo.js";
import { t } from "../../core/labels.js";
import { mediaUrl } from "../../core/media.js";
import { firstStartPage, startGrid } from "../../core/startpictures.js";
import { uploadSpot } from "../../core/uploads.js";

export const ENGINE = "engine";
const TAKES_SECOND = "comfyui";

export const engineEntry = (set) => set?.settings.find((entry) => entry.key === ENGINE) || null;

// What differs from the PC's own choice: nothing else is sent.
export function kleinSettings({ entry, klein }) {
  if (!entry || entry.kind !== "choice" || !klein?.engine || klein.engine === entry.default) return {};
  const second = klein.engine === TAKES_SECOND && klein.second;
  return { engine: klein.engine, ...(second ? { second_library_id: second.library_id, second_sha256: second.sha256 } : {}) };
}

const thumb = (item) => el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" });
const button = (hook, text, onclick) => el("button", { type: "button", class: "wide", hook, text, onclick });

// The second picture: none, the chosen one, or the grid to choose from.
function secondPicture(state) {
  const body = el("div", {});
  const note = el("p", { class: "muted", role: "status", hook: "prompt.second-note" });
  const use = (item) => {
    state.klein.second = item;
    draw();
  };
  const tile = (item, index) =>
    el(
      "button",
      { type: "button", class: "clip-pick", hook: "prompt.second-pick", "aria-label": t("prompt.second_pick", { number: index + 1 }), onclick: () => use(item) },
      [thumb(item)],
    );
  const choose = async () => {
    note.textContent = t("prompt.second_loading");
    const grid = el("div", { role: "group", "aria-label": t("prompt.second") });
    body.replaceChildren(uploadSpot("start_picture", use), grid, button("prompt.second-none", t("prompt.second_without"), () => use(null)));
    try {
      const page = await firstStartPage("image");
      if (!grid.isConnected) return;
      grid.replaceChildren(...startGrid("image", page, tile));
      note.textContent = t(page.items.length ? "prompt.second_choose" : "prompt.second_empty");
    } catch {
      if (grid.isConnected) note.textContent = t("prompt.second_unreachable");
    }
  };
  function draw() {
    const { second } = state.klein;
    note.textContent = t(second ? "prompt.second_chosen" : "prompt.second_none");
    body.replaceChildren(
      ...(second
        ? [
            el("div", { class: "prompt-second", hook: "prompt.second-chosen" }, [thumb(second)]),
            button("prompt.second-change", t("prompt.second_change"), choose),
            button("prompt.second-remove", t("prompt.second_remove"), () => use(null)),
          ]
        : [button("prompt.second-open", t("prompt.second_open"), choose)]),
    );
  }
  draw();
  const title = withInfo(el("p", { text: t("prompt.second") }), "image.edit.klein_second");
  return el("div", { hook: "prompt.second" }, [title, note, body]);
}

export function kleinEngine(state) {
  const { entry } = state;
  if (!entry) return null;
  if (entry.kind !== "choice") {
    return el("div", { hook: "prompt.made-with-fixed" }, [
      withInfo(el("p", { text: `${entry.label}: ${entry.default}` }), "image.edit.klein_engine"),
      entry.help ? el("p", { class: "muted", text: entry.help }) : null,
    ]);
  }
  state.klein ||= { engine: entry.default, second: null };
  const select = el("select", { hook: "prompt.made-with" }, entry.choices.map(({ id, label }) => el("option", { value: id, text: label })));
  select.value = state.klein.engine;
  const second = secondPicture(state);
  const show = () => (second.hidden = state.klein.engine !== TAKES_SECOND);
  select.addEventListener("change", () => {
    state.klein.engine = select.value;
    show();
  });
  show();
  return el("div", {}, [
    withInfo(el("label", { class: "prompt-field" }, [el("span", { text: entry.label }), select]), "image.edit.klein_engine"),
    entry.help ? el("p", { class: "muted", text: entry.help }) : null,
    second,
  ]);
}
