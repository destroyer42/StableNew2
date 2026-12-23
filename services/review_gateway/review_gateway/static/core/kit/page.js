// PHONE-UX-03: the kit page (#/kit, linked from About): every component in every state, with fixed sample data. It
// reads and changes nothing. ("Gallery" already names the run grid.)

import { closeSheet, el, show, toast } from "../dom.js";
import { LABELS, t } from "../labels.js";
import { button } from "./button.js";
import { card } from "./card.js";
import { chip } from "./chip.js";
import { decisionBar } from "./decisionbar.js";
import { drawOn } from "./draw.js";
import { emptyState } from "./empty.js";
import { icon, ICONS } from "./icons.js";
import { row } from "./row.js";
import { segmented } from "./segmented.js";
import { openSheet } from "./sheet.js";
import { snackbar } from "./snackbar.js";
import { STATES, statusChip } from "./status.js";
import { tile } from "./tile.js";

const words = () => LABELS.kit;
const sample = () => toast(t("kit.tapped"));
const line = (...nodes) => el("div", { class: "kit-line" }, nodes);
const part = (name, ...nodes) =>
  el("section", { class: "kit-part", hook: `kit.part-${name}` }, [
    el("h2", { class: "section-title", text: words().part[name] }),
    ...nodes,
  ]);

function demoSheet(size) {
  openSheet(
    { title: words().sheet_title[size], size },
    el("p", { class: "muted", text: words().sheet_text }),
    el("input", { type: "text", "aria-label": words().field, placeholder: words().field, hook: "kit.sheet-field" }),
    el("div", { class: "sheet-actions" }, [
      button({ text: words().sheet_next, onClick: () => demoSheet("fit"), hook: "kit.sheet-replace" }),
      button({ text: words().close, iconName: "close", onClick: closeSheet, hook: "kit.sheet-close" }),
    ]),
  );
}

function deleteSample() {
  snackbar({ text: words().deleted, onUndo: () => toast(t("kit.put_back")) });
}

function buttons() {
  const kinds = ["plain", "primary", "keep", "delete", "favorite", "quiet"];
  return part(
    "button",
    line(...kinds.map((kind) => button({ text: words().kind[kind], kind, onClick: sample, hook: `kit.button-${kind}` }))),
    line(
      button({ text: words().off, disabled: true, hook: "kit.button-off" }),
      button({ label: words().more, iconName: "more", onClick: sample, hook: "kit.button-icon" }),
    ),
    button({ text: words().large, kind: "primary", large: true, onClick: sample, hook: "kit.button-large" }),
  );
}

const chips = () =>
  part(
    "chip",
    line(
      chip({ text: words().chip, pressed: false, hook: "kit.chip-off" }),
      chip({ text: words().chip_on, pressed: true, hook: "kit.chip-on" }),
      chip({ text: words().chip_opens, opens: true, onClick: () => demoSheet("half"), hook: "kit.chip-opens" }),
      chip({ text: words().off, pressed: false, disabled: true, hook: "kit.chip-disabled" }),
    ),
  );

const lists = () => [
  part(
    "row",
    row({ title: words().row, detail: words().detail, iconName: "info", hook: "kit.row-plain" }),
    row({ title: words().row_opens, detail: words().detail, onClick: () => demoSheet("half"), hook: "kit.row-opens" }),
  ),
  part("card", card({ title: words().card, hook: "kit.card" }, el("p", { class: "muted", text: words().detail }))),
  part(
    "tile",
    el("div", { class: "kit-tiles" }, [
      tile({ text: words().tile, picture: icon("info"), onClick: sample, hook: "kit.tile" }),
      tile({ text: words().tile_new, badge: words().badge, onClick: sample, hook: "kit.tile-badge" }),
      tile({ text: words().tile_chosen, selected: true, onClick: sample, hook: "kit.tile-chosen" }),
    ]),
  ),
];

const choosing = () => [
  part(
    "decisions",
    decisionBar({
      label: words().part.decisions,
      choices: ["delete", "favorite", "keep"].map((id) => ({ id, text: words().kind[id], onClick: sample })),
    }),
  ),
  part(
    "segmented",
    segmented({
      label: words().part.segmented,
      options: ["list", "grid", "large"].map((id) => ({ id, text: words().view[id] })),
      chosen: "list",
      hook: "kit.segmented",
    }),
  ),
  part("status", line(...Object.keys(STATES).map((state) => statusChip(state)))),
];

const messages = () => [
  part(
    "sheet",
    line(
      button({ text: words().open_half, onClick: () => demoSheet("half"), hook: "kit.open-half" }),
      button({ text: words().open_full, onClick: () => demoSheet("full"), hook: "kit.open-full" }),
      button({ text: words().open_fit, onClick: () => demoSheet("fit"), hook: "kit.open-fit" }),
    ),
  ),
  part("snackbar", button({ text: words().delete_sample, iconName: "delete", onClick: deleteSample, hook: "kit.snackbar-open" })),
  part(
    "empty",
    emptyState({
      title: words().empty,
      text: words().empty_text,
      iconName: "queue",
      action: button({ text: words().try_sample, iconName: "retry", onClick: sample, hook: "kit.empty-action" }),
      hook: "kit.empty",
    }),
  ),
];

const drawings = () => part("draw", drawOn({ src: document.querySelector('link[rel="icon"]').href }).node);

const icons = () =>
  part(
    "icons",
    el(
      "div",
      { class: "kit-icons" },
      Object.keys(ICONS).map((name) => el("span", { hook: "kit.icon" }, [icon(name), el("span", { text: name })])),
    ),
  );

export function showKit() {
  show(words().title, true, buttons(), chips(), ...lists(), ...choosing(), ...messages(), drawings(), icons());
}
