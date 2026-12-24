// REFPACK-PHONE: a pack row's ControlNet units. The row's own units are shown read only (type, model, weight, picture
// file name); "Face reference" and "Pose" add a run-only unit from a library picture, named by its SHA-256 as the PC's
// "refpack" section lists it. The pack file is not changed and nothing is uploaded. The PC picks the default model and
// weight for the face unit (``face`` in the section) and checks every digest again.

//
// INSTANTID-USE: with a "face_models" section the face picture's model can be chosen. InstantID is one choice; the PC makes
// its two units. Its numbers can be changed, and its CFG is a box the owner ticks: it then stands in the run's CFG setting.

import { section, settingsFor } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";

const TYPES = { identity: "Face reference", identity_keypoints: "Face keypoints", openpose: "Pose" };
const KINDS = { face: ["face", "library"], pose: ["pose", "library"] };
const PLACE = { face: "Face reference", pose: "Pose" };

const body = () => section("refpack")?.body || null;

// The row's own units, read only: "Face reference · ip-adapter-faceid-plusv2_sdxl · 0.8 · ann.png".
export function unitLines(row) {
  return (row.units || []).map((unit) => [TYPES[unit.type] || unit.type, unit.model, unit.weight, unit.picture].filter((part) => part !== "").join(" · "));
}

// Whether the PC offers run-only units at all (an older PC or gateway has no "refpack" section).
export const unitsOffered = () => Boolean(body());

const NUMBERS = { weight: 2, keypoints_weight: 2, keypoints_start: 1, keypoints_end: 1 }; // each with its highest value
// HELP-WIKI: one page for the two ends of the keypoint window.
const NUMBER_HELP = { weight: "faces.instantid.strength", keypoints_weight: "faces.instantid.keypoints", keypoints_start: "faces.instantid.keypoints_window" };

// The face model's own part: which one, InstantID's numbers and the CFG it was checked with. ``now`` is changed in place.
function modelFields(now, state) {
  const models = section("face_models")?.body?.models;
  if (!models) return { node: null, problem: () => "", keep() {} };
  const usual = body().face.model;
  const names = (one) => (one.available ? one.label : t("create.face.missing", { model: one.label, files: one.missing.join(", ") }));
  const select = el("select", { "aria-label": t("create.face.model"), hook: "create.face.model" }, models.map((one) => {
    const option = el("option", { value: one.id, text: names(one) });
    option.disabled = !one.available;
    return option;
  }));
  select.value = models.some((one) => one.id === now.model) ? now.model : usual;
  const chosen = () => models.find((one) => one.id === select.value);
  const boxes = {};
  const extra = el("div", { class: "pack-units" });
  let tick = null;
  const draw = () => {
    const { values, cfg } = chosen() || {};
    tick = null;
    for (const name of Object.keys(boxes)) delete boxes[name];
    if (!values) return extra.replaceChildren();
    const fields = Object.entries(NUMBERS).map(([name, max]) => {
      const label = t(`create.face.${name}`);
      boxes[name] = el("input", { type: "number", inputmode: "decimal", step: "0.05", min: "0", max: String(max), "aria-label": label, hook: `create.face.${name}` });
      boxes[name].value = String(now.values?.[name] ?? values[name]);
      return helped(el("label", { class: "pack-field" }, [el("span", { text: label }), boxes[name]]), NUMBER_HELP[name]);
    });
    const mine = state.values.cfg_scale;
    const line = mine === undefined ? t("create.face.cfg_pc", { cfg }) : t("create.face.cfg_mine", { cfg, mine });
    const nodes = [el("p", { class: "muted", text: t("create.face.about") }), ...fields, el("p", { class: "muted", text: line, hook: "create.face.cfg_line" })];
    if (settingsFor("run_pack")?.settings?.some((one) => one.key === "cfg_scale")) {
      tick = el("input", { type: "checkbox", hook: "create.face.cfg" });
      tick.checked = mine === cfg;
      nodes.push(el("label", { class: "setting" }, [el("span", { class: "setting-name", text: t("create.face.cfg_use", { cfg }) }), tick]));
    }
    extra.replaceChildren(...nodes);
  };
  select.addEventListener("change", draw);
  draw();
  const numbers = () => Object.fromEntries(Object.entries(boxes).map(([name, box]) => [name, box.value.trim() === "" ? NaN : Number(box.value)]));
  return {
    node: el("div", {}, [el("label", { class: "pack-field" }, [el("span", { text: t("create.face.model") }), select]), extra]),
    problem() {
      const found = numbers();
      const bad = Object.keys(found).find((name) => !(found[name] >= 0 && found[name] <= NUMBERS[name]));
      if (bad) return t("create.face.range", { name: t(`create.face.${bad}`), max: NUMBERS[bad] });
      return found.keypoints_start >= found.keypoints_end ? t("create.face.order") : "";
    },
    keep() {
      delete now.model;
      delete now.values;
      if (!now.face) return;
      const { values, cfg } = chosen() || {};
      if (select.value !== usual) now.model = select.value;
      const changed = Object.entries(numbers()).filter(([name, value]) => value !== values[name]);
      if (changed.length) now.values = Object.fromEntries(changed);
      if (tick?.checked) state.values.cfg_scale = cfg;
      else if (tick && state.values.cfg_scale === cfg) delete state.values.cfg_scale; // it was ticked, and is not now
    },
  };
}

// ``state``: the pack screen's, its ``units[row]`` being {face?: digest, pose?: digest, model?, values?}. Returns
// {node, problem(), keep()}: what is wrong with the choice, and keeping it in ``state``.
export function unitFields(row, state) {
  const found = body();
  if (!found) return null;
  const now = { ...state.units[row.index] };
  const lines = unitLines(row);
  const model = modelFields(now, state);
  const show = () => model.node && (model.node.hidden = !now.face);
  const pickers = Object.keys(PLACE).flatMap((kind) => {
    const options = found.pictures.filter((picture) => KINDS[kind].includes(picture.kind));
    const select = el("select", { "aria-label": `${PLACE[kind]} picture`, hook: `create.unit.${kind}` }, [
      el("option", { value: "", text: "None" }),
      ...options.map((picture) => el("option", { value: picture.digest, text: picture.name })),
    ]);
    select.value = options.some((picture) => picture.digest === now[kind]) ? now[kind] : "";
    select.addEventListener("change", () => {
      if (select.value) now[kind] = select.value;
      else delete now[kind];
      show();
    });
    const field = el("label", { class: "pack-field" }, [el("span", { text: `${PLACE[kind]} picture, for this run only` }), select]);
    return kind === "face" ? [field, model.node] : [field];
  });
  show();
  const read = `${model.node ? "Unless you choose another model, a" : "A"} face picture is read with ${found.face.model} at weight ${found.face.weight}.`;
  const node = el("div", { class: "pack-units" }, [
    el("p", { class: "setting-name", text: "Pictures to guide the row" }),
    ...(lines.length ? lines.map((text) => el("p", { class: "muted", text, hook: "create.unit.own" })) : [el("p", { class: "muted", text: "The row has none of its own." })]),
    ...pickers,
    el("p", { class: "muted", text: `${read} Pictures the PC does not list cannot be picked.` }),
  ]);
  return {
    node,
    problem: () => (now.face ? model.problem() : ""),
    keep() {
      model.keep();
      if (Object.keys(now).length) state.units[row.index] = now;
      else delete state.units[row.index];
    },
  };
}

// The run's ``row_units`` for the rows picked, in row order: [{row, kind, picture, model?, values?}].
export function unitsParam(rows, units) {
  return rows.flatMap((row) => {
    const { model, values, ...pictures } = units[row] || {};
    const face = { ...(model && { model }), ...(values && { values }) };
    return Object.entries(pictures).map(([kind, picture]) => ({ row, kind, picture, ...(kind === "face" && face) }));
  });
}

export const unitWords = (units) => Object.keys(PLACE).filter((kind) => units?.[kind]).map((kind) => PLACE[kind]).join(" and ");
