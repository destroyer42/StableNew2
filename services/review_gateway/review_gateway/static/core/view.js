// GALLERY-VIEW (owner, 2026-12-11): how a list of pictures and clips is looked at: List or Grid, how big the thumbnails
// are and, where both types are held, which type is shown. The choices are kept on this phone (core/settings.js), the
// same for every lane; a stored value that is not one of ours is the default (today's look). A screen draws its items
// through ``typed`` and ``gallery`` and its one line of controls with ``viewBar``, and draws itself again when asked.

import { el } from "./dom.js";
import { t } from "./labels.js";
import { mediaUrl } from "./media.js";
import { dataSaver } from "./prefs.js";
import { readSetting, writeSetting } from "./settings.js";

const NAMES = { mode: "rg.view.mode", size: "rg.view.size", type: "rg.view.type" };
const MODES = ["list", "grid"];
const TYPES = ["all", "image", "clip"];
export const STEPS = 4; // thumbnail sizes 0 to 3; 1 is today's
const DEFAULT = { mode: "list", size: 1, type: "all" };

// {mode: "list" | "grid", size: 0..3, type: "all" | "image" | "clip"}
export function viewState() {
  const mode = readSetting(NAMES.mode, DEFAULT.mode);
  const size = readSetting(NAMES.size, DEFAULT.size);
  const type = readSetting(NAMES.type, DEFAULT.type);
  return {
    mode: MODES.includes(mode) ? mode : DEFAULT.mode,
    size: Number.isInteger(size) && size >= 0 && size < STEPS ? size : DEFAULT.size,
    type: TYPES.includes(type) ? type : DEFAULT.type,
  };
}

// A lane's item says ``media``, a run's says ``kind``.
export const typeOf = (item) => (item.media === "clip" || item.kind === "video" ? "clip" : "image");
export const holdsBoth = (items) => items.some((item) => typeOf(item) === "image") && items.some((item) => typeOf(item) === "clip");

// ``items`` as the type filter leaves them. The filter counts only where ``all`` (the whole list) holds both types,
// which is where the control is: a lane of pictures alone is never emptied by a filter chosen in another.
export const typed = (items, all, state) => (state.type !== "all" && holdsBoth(all) ? items.filter((item) => typeOf(item) === state.type) : items);

// The thumbnail: the largest size of a picture that has a sharper rendition shows that; with data saver, never.
export function thumbUrl(item, state) {
  const sharp = !dataSaver() && state.size === STEPS - 1 && item.kind === "image" && item.variants?.includes("preview");
  return mediaUrl(item, sharp ? "preview" : "thumb");
}

// The items' container, sized by the state; ``mode`` is the state's unless the screen has only one view (a run's grid).
export const gallery = (rows, state, mode = state.mode) => el("div", { class: `gallery ${mode} size-${state.size}` }, rows);

// One compact line: List | Grid, - +, and All | Pictures | Clips (only where both types are held in ``all``).
// ``change`` draws the screen again once a choice is kept; ``list: false`` leaves out the choice of view.
export function viewBar(all, { list = true, change }) {
  const state = viewState();
  const keep = (name, value, id) => () => {
    writeSetting(NAMES[name], value);
    change();
    document.querySelector(`#view [data-view="${id}"]`)?.focus({ preventScroll: true });
  };
  const choice = (text, name, value, id) =>
    el("button", { type: "button", text, "data-view": id, hook: `core.view-${id}`, "aria-pressed": String(state[name] === value), onclick: keep(name, value, id) });
  const step = (text, label, by, id) => {
    const node = el("button", { type: "button", text, "aria-label": label, "data-view": id, hook: `core.view-${id}`, onclick: keep("size", state.size + by, id) });
    node.disabled = state.size + by < 0 || state.size + by >= STEPS;
    return node;
  };
  const group = (label, ...buttons) => el("div", { role: "group", "aria-label": label }, buttons);
  return el("div", { class: "view-bar" }, [
    list ? group(t("core.view"), choice(t("core.list"), "mode", "list", "list"), choice(t("core.grid"), "mode", "grid", "grid")) : null,
    group(t("core.thumbnail_size"), step("−", t("core.smaller_thumbnails"), -1, "smaller"), step("+", t("core.larger_thumbnails"), 1, "larger")),
    holdsBoth(all)
      ? group(t("core.show"), choice(t("core.all"), "type", "all", "all"), choice(t("core.pictures"), "type", "image", "images"), choice(t("core.clips"), "type", "clip", "clips"))
      : null,
  ]);
}

// What a filter that shows nothing says, with the way back.
export function noMatch(state, change) {
  const onclick = () => {
    writeSetting(NAMES.type, "all");
    change();
  };
  return el("div", { class: "view-none", role: "status" }, [
    el("p", { class: "muted", text: t(state.type === "clip" ? "core.no_clips" : "core.no_pictures"), hook: "core.no-match" }),
    el("button", { type: "button", text: t("core.show_all"), onclick, hook: "core.show-all" }),
  ]);
}
