// The clip sheets' Helpers choice (PHONE-HELPERS): up to the PC's number of Wan2.2 helper LoRAs, each with its two
// strengths. Names, defaults and bounds are the "engines" section's helper_loras; the PC checks every value again.

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { byLabel } from "../../core/pickerorder.js";
import { field, selectBox } from "../../core/parts.js";
import { isHelperKey } from "../../core/applied.js";

const AS_IT_WAS = "";
const NONE = "none";
export const HALVES = [["high", "High"], ["low", "Low"]];
const SLOT = /^helper_(\d+)/;

// 0 (that half unused), then the PC's minimum to its maximum in its steps.
export function strengths({ minimum, maximum, step }) {
  const found = [0];
  for (let n = 0; minimum + n * step <= maximum + 1e-9; n += 1) found.push(Math.round((minimum + n * step) * 100) / 100);
  return found;
}

// BATCH-HELPERS: the picker is offered for a selection unless one clip is known to run an engine without helpers. A clip
// that says nothing of its engine (a finished Storyboard take, from an older PC) stays in: the PC refuses a helper on
// an engine that cannot take it, for that clip alone, in its own words.
export const takesHelpers = (catalog) => (item) =>
  Boolean(item.info?.helpers?.length || !item.info?.model_name || catalog?.workflows.includes(item.info.model_name));

// ``keep``: "Again with changes". ``was`` is the source clip's [{id, high, low}] when the PC said it, else null (the
// sheet then starts at "As it was" and sends nothing unless it is changed).
export function helperPicker(catalog, { keep = false, was = null } = {}) {
  if (!catalog?.helpers?.length) {
    const none = { key: "helpers", label: "Helper LoRAs", reason: "this PC offers no helper LoRAs here" };
    const set = (wanted) => ({ filled: false, skipped: Object.keys(wanted).some(isHelperKey) ? [none] : [] });
    return { node: null, show: () => {}, settings: () => ({}), all: () => ({}), slots: () => [], set, suggest: set };
  }
  const unknown = keep && !was;
  const known = (id) => catalog.helpers.find((helper) => helper.id === id);

  const row = (position) => {
    const before = was?.[position];
    const name = `Helper ${position + 1}`;
    const options = [
      ...(unknown && position === 0 ? [[AS_IT_WAS, "As it was"]] : []),
      [NONE, "None"],
      ...byLabel(catalog.helpers).map((helper) => [helper.id, helper.label]),
      ...(before && !known(before.id) ? [[before.id, before.id]] : []),
    ];
    const select = selectBox(name, options);
    const halves = HALVES.map(([half, text]) => {
      const values = [...new Set([...strengths(catalog), ...(before ? [before[half]] : [])])].sort((a, b) => a - b);
      const input = selectBox(
        `${name} ${half} strength`,
        values.map((value) => [String(value), value ? String(value) : "Off"]),
      );
      return { half, input, node: el("label", {}, [el("span", { text }), input]) };
    });
    const tune = el("div", { class: "clip-helper-strengths" }, halves.map((each) => each.node));
    const node = el("div", { class: "clip-helper" }, [select, tune]);
    const held = () => select.value !== NONE && select.value !== AS_IT_WAS;
    // A newly picked helper starts at the PC's default on each half it has.
    const reset = (strength) => {
      const helper = known(select.value);
      for (const { half, input } of halves) {
        const has = !helper || helper.halves.includes(half);
        input.disabled = !has;
        input.value = String(strength ? strength[half] : has && helper ? helper.default : 0);
      }
    };
    select.value = before ? before.id : unknown && position === 0 ? AS_IT_WAS : NONE;
    reset(before);
    const read = () => ({ id: select.value, ...Object.fromEntries(halves.map((h) => [h.half, Number(h.input.value)])) });
    // A recipe's helper and strengths (a half it does not name keeps the helper's default).
    const set = (id, given) => {
      if (![...select.options].some((option) => option.value === id)) return false;
      select.value = id;
      reset();
      for (const { half, input } of halves) {
        const value = given[half];
        if (typeof value !== "number" || input.disabled) continue;
        if (![...input.options].some((option) => Number(option.value) === value)) input.append(el("option", { value: String(value), text: String(value) }));
        input.value = String(value);
      }
      return true;
    };
    return { node, select, tune, held, reset, read, set };
  };

  const rows = Array.from({ length: catalog.slots }, (_, position) => row(position));
  const draw = () => {
    rows.forEach((each, position) => {
      each.tune.hidden = !each.held();
      // The next one is offered once the one before holds a helper.
      each.node.hidden = position > 0 && !each.held() && !rows[position - 1].held();
    });
  };
  for (const each of rows) {
    each.select.addEventListener("change", () => {
      // A helper is used once: picking one the other row holds moves it here.
      for (const other of rows) {
        if (other !== each && each.held() && other.select.value === each.select.value) {
          other.select.value = NONE;
          other.reset();
        }
      }
      each.reset();
      draw();
    });
  }
  draw();
  // A new clip's rows start at the PC's default helpers until something else says what they hold.
  let fresh = !keep;
  // ``engines``: the ones that would run; every one must start a new clip with helpers.
  const show = (visible, engines) => {
    node.hidden = !visible;
    if (!fresh || !engines) return;
    const defaults = visible && engines.every((engine) => engine?.supports?.includes("default_helpers"));
    rows.forEach((each, position) => {
      const helper = defaults ? catalog.helpers[position] : null;
      each.select.value = helper ? helper.id : NONE;
      each.reset();
    });
    draw();
  };

  const value = () => (unknown && rows[0].select.value === AS_IT_WAS ? null : rows.filter((r) => r.held()).map((r) => r.read()));
  const start = JSON.stringify(value());
  const node = field(
    "Helpers",
    ...rows.map((each) => each.node),
    el("p", {
      class: "muted",
      text: `Strength ${catalog.minimum}–${catalog.maximum} or Off; two together at most ${catalog.combined_maximum} each for high and low.`,
    }),
  );
  node.addEventListener("change", () => (fresh = false));
  const keys = (now) => {
    if (!now.length) return { helper_1: NONE };
    return Object.fromEntries(
      now.flatMap((slot, position) => {
        const key = `helper_${position + 1}`;
        const has = known(slot.id)?.halves;
        const given = HALVES.filter(([half]) => !has || has.includes(half));
        return [[key, slot.id], ...given.map(([half]) => [`${key}_${half}`, slot[half]])];
      }),
    );
  };
  // The whole choice as it stands (what a recipe holds); nothing while it is "As it was" or not offered.
  const all = () => (node.hidden || value() === null ? {} : keys(value()));
  // Unchanged says nothing: the PC keeps a source clip's own, and a new clip has none.
  // VARY-HELPERS: ``places`` keeps each helper in its own place (an empty first one says "none"), for variants of the
  // first place.
  const settings = (places = false) => {
    if (JSON.stringify(value()) === start) return {};
    const found = all();
    if (!places || node.hidden || rows.length < 2 || rows[0].held() || !rows[1].held()) return found;
    const moved = Object.entries(found).map(([key, each]) => [key.replace(/^helper_1/, "helper_2"), each]);
    return { helper_1: NONE, ...Object.fromEntries(moved) };
  };
  // VARY-HELPERS: the helpers held, in the order they are sent.
  const slots = () =>
    node.hidden
      ? []
      : (value() || []).map((slot) => ({
          ...slot,
          label: known(slot.id)?.label || slot.id,
          halves: known(slot.id)?.halves || HALVES.map(([half]) => half),
        }));
  // RC-4: ``{filled, skipped}``: what a recipe's helpers did, and why a slot or the whole choice was not applied.
  const set = (wanted) => {
    const given = Object.keys(wanted).filter(isHelperKey);
    if (!given.length || !Object.hasOwn(wanted, "helper_1")) return { filled: false, skipped: [] }; // says nothing
    if (node.hidden) return { filled: false, skipped: [{ key: "helpers", label: "Helper LoRAs", reason: "this engine takes no helper LoRAs" }] };
    fresh = false;
    const skipped = [];
    let applied = 0;
    rows.forEach((each, position) => {
      const key = `helper_${position + 1}`;
      const id = wanted[key] || NONE;
      const half = Object.fromEntries(HALVES.map(([name]) => [name, wanted[`${key}_${name}`]]));
      if (!each.set(id, half)) skipped.push({ key, label: `Helper ${position + 1}`, reason: `helper “${id}” is not one of this PC's pinned helpers` });
      else if (wanted[key]) applied += 1;
    });
    for (const key of given) {
      const number = Number(SLOT.exec(key)[1]);
      if (number > rows.length) skipped.push({ key, label: `Helper ${number}`, reason: `this PC takes at most ${rows.length} helpers` });
    }
    draw();
    return { filled: applied > 0, skipped };
  };
  // A suggestion names only what it changes, so the rest of the choice stays (a recipe replaces the whole choice).
  const suggest = (wanted) => {
    const given = Object.keys(wanted).filter(isHelperKey);
    if (!given.length || node.hidden) return set(wanted);
    const merged = all(); // nothing while it is "As it was"
    for (const key of given) {
      // Another helper in a place takes its own strengths, not the last one's.
      if (/^helper_\d+$/.test(key) && wanted[key] !== merged[key]) for (const [half] of HALVES) delete merged[`${key}_${half}`];
    }
    for (const key of given) merged[key] = wanted[key];
    const lost = (key, reason) => ({ key, label: `Helper ${SLOT.exec(key)[1]}`, reason });
    if (!merged.helper_1) return { filled: false, skipped: [lost("helper_1", t("clips.helper_first"))] };
    // A strength with no helper to have it.
    const loose = given.filter((key) => (merged[`helper_${SLOT.exec(key)[1]}`] || NONE) === NONE && !/^helper_\d+$/.test(key));
    const found = set(merged);
    const only = loose.length === given.length;
    return { filled: found.filled && !only, skipped: [...found.skipped, ...loose.map((key) => lost(key, t("clips.no_helper")))] };
  };
  return { node, show, settings, all, slots, set, suggest };
}
