// REFPACK-PHONE: a pack row's ControlNet units. The row's own units are shown read only (type, model, weight, picture
// file name); "Face reference" and "Pose" add a run-only unit from a library picture, named by its SHA-256 as the PC's
// "refpack" section lists it. The pack file is not changed and nothing is uploaded. The PC picks the default model and
// weight for the face unit (``face`` in the section) and checks every digest again.

import { section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";

const TYPES = { identity: "Face reference", openpose: "Pose" };
const KINDS = { face: ["face", "library"], pose: ["pose", "library"] };
const PLACE = { face: "Face reference", pose: "Pose" };

const body = () => section("refpack")?.body || null;

// The row's own units, read only: "Face reference · ip-adapter-faceid-plusv2_sdxl · 0.8 · ann.png".
export function unitLines(row) {
  return (row.units || []).map((unit) => [TYPES[unit.type] || unit.type, unit.model, unit.weight, unit.picture].filter((part) => part !== "").join(" · "));
}

// Whether the PC offers run-only units at all (an older PC or gateway has no "refpack" section).
export const unitsOffered = () => Boolean(body());

// ``chosen``: {face?: digest, pose?: digest} for the row. Returns {node, read()}, read giving the new choice.
export function unitFields(row, chosen) {
  const found = body();
  if (!found) return null;
  const now = { ...chosen };
  const lines = unitLines(row);
  const pickers = Object.keys(PLACE).map((kind) => {
    const options = found.pictures.filter((picture) => KINDS[kind].includes(picture.kind));
    const select = el("select", { "aria-label": `${PLACE[kind]} picture`, hook: `create.unit.${kind}` }, [
      el("option", { value: "", text: "None" }),
      ...options.map((picture) => el("option", { value: picture.digest, text: picture.name })),
    ]);
    select.value = options.some((picture) => picture.digest === now[kind]) ? now[kind] : "";
    select.addEventListener("change", () => (select.value ? (now[kind] = select.value) : delete now[kind]));
    return el("label", { class: "pack-field" }, [el("span", { text: `${PLACE[kind]} picture, for this run only` }), select]);
  });
  const node = el("div", { class: "pack-units" }, [
    el("p", { class: "setting-name", text: "Pictures to guide the row" }),
    ...(lines.length ? lines.map((text) => el("p", { class: "muted", text, hook: "create.unit.own" })) : [el("p", { class: "muted", text: "The row has none of its own." })]),
    ...pickers,
    el("p", { class: "muted", text: `A face picture is read with ${found.face.model} at weight ${found.face.weight}. Pictures the PC does not list cannot be picked.` }),
  ]);
  return { node, read: () => ({ ...now }) };
}

// The run's ``row_units`` for the rows picked, in row order: [{row, kind, picture}].
export function unitsParam(rows, units) {
  return rows.flatMap((row) => Object.entries(units[row] || {}).map(([kind, picture]) => ({ row, kind, picture })));
}

export const unitWords = (units) => Object.keys(units || {}).map((kind) => PLACE[kind]).join(" and ");
