// VARY-HELPERS: "Try variants" can differ in the helper itself, or in one helper's strengths. The values go as the
// PC's variants keys: "helper_1" (helper ids and "none") and "helper_N_strength" ("high/low" pairs). The PC checks
// every clip's choice with the desktop's validator.

import { el } from "../../core/dom.js";
import { field, selectBox, tickBox } from "../../core/parts.js";
import { HALVES, strengths } from "./helpers.js";

const WHICH = "helper_1";
const STRENGTH = "helper_strength"; // the choice in the Vary list; the sent key names the helper's place
const note = (text) => el("p", { class: "muted", text, hook: "clips.vary-note" });
const hooked = (node, name) => ((node.dataset.hook = name), node);

// ``helpers`` is the sheet's picker. Returns what ``variantPicker`` needs for its two extra choices.
export function helperVariants(helpers, catalog) {
  // Which helpers are held: the strength rows are drawn again when it changes.
  const stamp = () => helpers.slots().map((slot) => slot.id).join();

  const which = () => {
    const options = [["none", "None"], ...catalog.helpers.map((helper) => [helper.id, helper.label])];
    const boxes = options.map(([value, text]) => [value, tickBox(text)]);
    boxes.forEach(([value, box]) => (hooked(box.input, `clips.vary-pick-${value}`), (box.input.value = value)));
    return {
      nodes: [
        note("Each helper runs at its own default strengths. A second helper stays on every clip."),
        ...boxes.map(([, box]) => box.node),
      ],
      read: () => boxes.filter(([, box]) => box.input.checked).map(([value]) => value),
      key: () => WHICH,
    };
  };

  const strength = () => {
    const held = helpers.slots();
    if (!held.length) return { nodes: [note("Choose a helper first.")], read: () => [], key: () => "helper_1_strength" };
    const pick =
      held.length > 1
        ? hooked(selectBox("Vary the strength of", held.map((slot, i) => [String(i), slot.label])), "clips.vary-slot")
        : null;
    const many = selectBox("How many strengths", [["2", "2 strengths"], ["3", "3 strengths"], ["4", "4 strengths"]]);
    hooked(many, "clips.vary-count");
    const area = el("div", {});
    const place = () => (pick ? Number(pick.value) : 0);
    let rows = [];
    // Every row starts at the helper's strengths as they stand; the ones to try are changed here.
    const draw = () => {
      const slot = helpers.slots()[place()];
      rows = Array.from({ length: Number(many.value) }, (_, n) =>
        HALVES.map(([half, text]) => {
          const values = [...new Set([...strengths(catalog), slot[half]])].sort((a, b) => a - b);
          const input = selectBox(
            `Variation ${n + 1} ${half} strength`,
            values.map((value) => [String(value), value ? String(value) : "Off"]),
          );
          hooked(input, `clips.vary-value-${n + 1}-${half}`);
          input.disabled = !slot.halves.includes(half);
          input.value = String(slot[half]);
          return { input, node: el("label", {}, [el("span", { text }), input]) };
        }),
      );
      area.replaceChildren(
        ...rows.map((row, n) =>
          el("div", { class: "clip-helper" }, [
            el("span", { class: "muted", text: `Variation ${n + 1}` }),
            el("div", { class: "clip-helper-strengths" }, row.map((each) => each.node)),
          ]),
        ),
      );
    };
    pick?.addEventListener("change", draw);
    many.addEventListener("change", draw);
    draw();
    return {
      nodes: [pick ? field("Vary the strength of", pick) : note(held[0].label), many, area],
      read: () => rows.map((row) => row.map((each) => each.input.value).join("/")),
      key: () => `helper_${place() + 1}_strength`,
    };
  };

  return {
    keys: [[WHICH, "Which helper"], [STRENGTH, "Helper strength"]],
    build: (key) => (key === WHICH ? which() : key === STRENGTH ? strength() : null),
    watches: STRENGTH,
    stamp,
  };
}
