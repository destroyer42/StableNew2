// VIDEO-10A-PHONE: the file controls of the Make a clip sheet (the 1.12.0 Time-to-Move drag video and mask). The phone has
// no upload and names no PC path: each file is a Motion Library item the PC lists in its "motions" section, chosen by id
// and digest. The PC resolves it and checks the digest again when the clip is compiled, queued and sent; the keys are
// ``<control>_asset`` and ``<control>_sha256``. Shown only for an engine whose "supports" list says "clip_files".

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { field } from "./form.js";

export const SUPPORTS = "clip_files";
// The control, the library tag that offers an item for it, and its label.
export const CONTROLS = [
  { key: "ttm_video", tag: "ttm-drag", label: "clips.files_drag" },
  { key: "ttm_mask", tag: "ttm-mask", label: "clips.files_mask" },
];
const DIGEST = /^[0-9a-f]{64}$/;
const items = (tag) => (section("motions")?.body?.motions || []).filter((item) => (item.tags || []).includes(tag));
export const takesFiles = (engine) => Boolean(engine?.supports?.includes(SUPPORTS));

export function filePicker() {
  const picked = {}; // key -> {id, sha256} as the owner saw it: a file changed since is refused by the PC, not swapped
  const rows = CONTROLS.map((control) => {
    const list = el("div", { class: "follow-movements", role: "group", "aria-label": t(control.label), hook: `clips.${control.key}` });
    const note = el("p", { class: "muted", hook: `clips.${control.key}-note` });
    return { control, list, node: field(t(control.label), list, note), note };
  });
  const node = el("div", { hook: "clips.files" }, rows.map((row) => row.node));
  node.hidden = true;
  const draw = () => {
    for (const { control, list, note } of rows) {
      const found = items(control.tag);
      list.replaceChildren(
        ...found.map((item) => {
          const button = el("button", {
            type: "button",
            class: "follow-movement",
            "aria-pressed": String(item.id === picked[control.key]?.id),
            "aria-label": item.name,
            onclick: () => {
              picked[control.key] = { id: item.id, sha256: item.sha256 };
              draw();
            },
          });
          const poster = DIGEST.test(item.poster || "") ? `/motion-media/${item.poster}` : "";
          button.append(...[poster ? el("img", { src: poster, alt: "", draggable: "false" }) : null, el("span", { text: item.name })].filter(Boolean));
          return button;
        }),
      );
      note.textContent = found.length ? "" : t("clips.files_none", { tag: control.tag });
    }
  };
  // ``engine`` is the chosen engine's entry of the "engines" section.
  const show = (engine) => {
    node.hidden = !takesFiles(engine);
    if (node.hidden) return;
    draw();
    refreshSection("motions").then(draw);
  };
  // Nothing for an engine without file controls; both files are required for one with them.
  const settings = (engine) => {
    if (!takesFiles(engine)) return { settings: {} };
    const found = {};
    for (const { key, label } of CONTROLS) {
      if (!picked[key]) return { problem: t("clips.files_required", { label: t(label) }) };
      found[`${key}_asset`] = picked[key].id;
      found[`${key}_sha256`] = picked[key].sha256;
    }
    return { settings: found };
  };
  return { node, show, settings };
}
