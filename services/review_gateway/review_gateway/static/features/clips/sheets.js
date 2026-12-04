// The three clip sheets (PHONE-CONTROL W5): Make a clip, Continue a clip and Again with changes. The engines, their
// lengths, presets and confirmations are the PC's "engines" section; the PC checks every value again.

import { bus } from "../../core/bus.js";
import { recipesEditable, section, settingsFor } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { slots } from "../../core/slots.js";
import { askClip } from "./ask.js";
import { askBatch } from "./batch.js";
import { continueSheet } from "./continue.js";
import {
  chipRow, cleanLine, confirmation, field, seedControl, selectBox, SETTINGS_VERSION, SHORT, tickBox, variantPicker, wordsInput,
} from "./form.js";
import { helperPicker } from "./helpers.js";

const MAX_VARIANTS = 4;

const engines = () => section("engines")?.body?.engines || [];
// PHONE-HELPERS: absent from an older PC or gateway, and then no sheet offers helpers.
const helperCatalog = () => section("engines")?.body?.helper_loras;
const seconds = (engine, index) => engine.length.presets_frames[index] / engine.length.fps;
const lengthText = (engine, index) => `${engine.length.presets_s[index].toFixed(1)} s`;
const presets = (engine) => [["none", "None"], ...(engine?.motion_presets || []).map((p) => [p.id, p.label])];
const count = (n) => `${n} clip${n === 1 ? "" : "s"}${n > 1 ? " · one group" : ""} · runs after queued work`;

// The sheet around a form: shown again after "Back" or a refusal, with what the owner had chosen. "form:apply" fills
// it: ``fill`` sets a field from a suggestion by the PC's setting key (PHONE-CONTROL P7); a recipe goes to
// ``apply(values)``, which also sets the length, the seed and an experimental engine, and is named in the request
// (P5). ``values()`` is what the sheet holds, for "Save as recipe"; ``shown()`` runs each time the form is drawn.
// RECIPES-2: a recipe holds everything the form holds, so ``values`` is not only what a request would send.
// PB-2: a sheet about many pictures has no ``item``; its ``ask(params, back)`` and ``context`` (``batch``: how many)
// stand in for the one picture's.
function frame(item, action, title, fields, read, attest, fill = {}, hooks = {}) {
  const { values = () => ({}), apply = () => {}, shown = () => {}, context = {} } = hooks;
  const ask = hooks.ask || ((params, back) => askClip(item, action, params, back));
  const error = el("p", { class: "error", role: "alert" });
  let recipe = null;
  const applied = ({ target, values: wanted = {}, recipe: named }) => {
    if (!fields[0].isConnected) return bus.off("form:apply", applied);
    if (target !== action) return;
    if (named) {
      apply(wanted);
      recipe = { id: named.id, revision: named.revision };
      return;
    }
    for (const [key, value] of Object.entries(wanted)) fill[key]?.(value);
  };
  bus.on("form:apply", applied);
  const send = () => {
    error.textContent = "";
    const found = read();
    if (found.problem) {
      error.textContent = found.problem;
      return;
    }
    ask(recipe ? { ...found.params, recipe } : found.params, show);
  };
  const show = (refusal) => {
    attest.reset(refusal && refusal.tick);
    error.textContent = refusal ? refusal.text : "";
    const descriptors = settingsFor(action) || { target: action };
    const tools = slots.render("form.tools", { item, action, target: action, descriptors, read: values, ...context });
    sheet(
      el("h2", { text: title }),
      ...fields,
      tools.length ? el("div", { class: "form-tools" }, tools) : null,
      error,
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", text: "Cancel", onclick: closeSheet }),
        el("button", { type: "button", class: "primary", text: "Ask the PC", onclick: send }),
      ]),
    );
    shown();
  };
  show();
}

function ready(settings, tries, attest) {
  const confirmed = attest.settings();
  if (confirmed.problem) return confirmed;
  const key = tries.key();
  const values = tries.values();
  if (key) {
    if (values.length < 2 || values.length > MAX_VARIANTS) return { problem: `Choose 2 to ${MAX_VARIANTS} values to try.` };
    delete settings[key];
  }
  const all = { ...settings, ...confirmed.settings };
  const used = Object.keys(all).length;
  return {
    params: {
      ...(used ? { settings: all, settings_version: SETTINGS_VERSION } : {}),
      ...(key ? { variants: { key, values } } : {}),
    },
  };
}

// RECIPES-2: the negative prompt, where the PC takes one; else no box.
const negativeBox = (placeholder) => (recipesEditable() ? wordsInput("Negative prompt", placeholder, 2000, true) : null);

const put = (settings, key, value) => {
  if (value !== undefined && value !== "" && value !== false) settings[key] = value;
};

// ``batch``: the pictures of "Make clips" (PB-2), and then there is no ``item``. The sheet has the same fields, with no
// "Try variants" and no "Follow a movement"; the PC checks every picture and says which it skipped.
function makeSheet(item, batch = null, done = () => {}) {
  const many = batch ? batch.length : 0;
  const all = engines();
  const standard = all.find((engine) => engine.recommended) || all[0];
  const picker = selectBox("Engine", []);
  const showAll = tickBox("Show experimental");
  const chosen = () => all.find((engine) => engine.id === picker.value) || standard;
  const warnings = el("div", {});
  const line = el("p", { class: "muted" });
  const total = el("p", { class: "muted" });
  const attest = confirmation(many);
  const length = chipRow("Length", () => refresh());
  const preset = selectBox("Motion preset", presets(standard));
  const motion = wordsInput("Motion words", "she waves at the camera", 300);
  const prompt = wordsInput("Prompt", batch ? "Empty: each picture's own prompt" : "Empty: the picture's own prompt", 2000, true);
  const promptNote = el("p", { class: "muted", role: "status" });
  const showPromptNote = () => {
    promptNote.textContent = cleanLine(prompt.value) ? `The same prompt for all ${many} pictures.` : "Empty: each picture's own prompt.";
  };
  prompt.addEventListener("input", showPromptNote);
  showPromptNote();
  const negative = negativeBox("Empty: the engine's own");
  const seed = seedControl("Seed", false, () => {});
  const smooth = tickBox("Smooth playback");
  smooth.input.checked = true; // on unless turned off; only the "off" is sent
  const helpers = helperPicker(helperCatalog());
  const noHelpers = el("p", { class: "muted", role: "status", text: "No helpers: not every chosen engine takes them." });
  const listed = () => all.filter((engine) => showAll.input.checked || !engine.needs_show_experimental);
  const choices = (key) => {
    if (key === "workflow_id") return listed().map((engine) => [engine.id, engine.label]);
    if (key === "preset") return presets(chosen());
    if (key === "smooth") return [[true, "On"], [false, "Off"]];
    return chosen().length.presets_frames.map((_, index) => [seconds(chosen(), index), lengthText(chosen(), index)]);
  };
  const tries = batch
    ? { node: null, key: () => "", values: () => [], rebuild: () => {} } // OD-B2: no variants across many pictures
    : variantPicker(
        [
          ["workflow_id", "Engine"],
          ["duration_seconds", "Length"],
          ["preset", "Motion preset"],
          ["motion", "Motion words"],
          ["prompt", "Prompt"],
          ["seed", "Seed"],
          ["smooth", "Smooth playback"],
        ],
        choices,
        () => refresh(),
      );

  const fillEngines = () => {
    const kept = picker.value || standard.id;
    picker.replaceChildren(
      ...listed().map((engine) =>
        el("option", { value: engine.id, text: engine.experimental ? `${engine.label} ⚠` : engine.label }),
      ),
    );
    picker.value = listed().some((engine) => engine.id === kept) ? kept : standard.id;
  };
  function refresh() {
    const engine = chosen();
    const { length: lengths } = engine;
    length.fill([
      ["", `Default (${lengths.default_s.toFixed(1)} s)`],
      ...lengths.presets_frames.map((_, index) => [String(index), lengthText(engine, index)]),
    ]);
    const index = length.value();
    const frames = index === "" ? lengths.default_frames : lengths.presets_frames[Number(index)];
    line.textContent = `${(frames / lengths.fps).toFixed(1)} s · ${frames} frames at ${lengths.fps} fps`;
    warnings.replaceChildren(...engine.warnings.map((text) => el("p", { class: "muted", text: `⚠ ${text}` })));
    // Every engine that would run needs its confirmation shown, the varied ones included.
    const running = tries.key() === "workflow_id" ? tries.values().map((id) => all.find((e) => e.id === id)) : [engine];
    attest.need(running.find((candidate) => candidate && candidate.attest)?.attest);
    // Every clip of a group carries the same helpers, so every engine that would run must take them.
    const taking = (running.length ? running : [engine]).filter((candidate) => candidate?.helpers).length;
    const allTake = taking === (running.length || 1);
    helpers.show(allTake);
    noHelpers.hidden = allTake || !taking || tries.key() !== "workflow_id";
    total.textContent = count(batch ? many : tries.key() ? Math.max(tries.values().length, 1) : 1);
  }
  showAll.input.addEventListener("change", () => {
    fillEngines();
    if (tries.key() === "workflow_id") tries.rebuild();
    refresh();
  });
  picker.addEventListener("change", () => {
    if (tries.key() === "duration_seconds") tries.rebuild();
    refresh();
  });
  fillEngines();
  refresh();

  const values = () => {
    const engine = chosen();
    const settings = {};
    put(settings, "workflow_id", engine.id === standard.id ? undefined : engine.id);
    const index = length.value();
    put(settings, "duration_seconds", index === "" ? undefined : seconds(engine, Number(index)));
    put(settings, "preset", preset.value === "none" ? undefined : preset.value);
    put(settings, "motion", cleanLine(motion.value));
    put(settings, "prompt", cleanLine(prompt.value));
    if (negative) put(settings, "negative", cleanLine(negative.value));
    put(settings, "seed", seed.read());
    if (!smooth.input.checked) settings.smooth = false;
    return settings;
  };
  const read = () => ready({ ...values(), ...helpers.settings() }, tries, attest);
  // What a recipe holds: the settings left at their default too.
  const held = () =>
    recipesEditable()
      ? { ...values(), workflow_id: chosen().id, preset: preset.value, smooth: smooth.input.checked, ...helpers.all() }
      : values();
  const offers = (select, value) => typeof value === "string" && [...select.options].some((option) => option.value === value);
  // A recipe's engine (shown even when it is experimental), length, preset, words, seed and smoothing.
  const apply = (wanted) => {
    const engine = all.find((candidate) => candidate.id === wanted.workflow_id);
    if (engine) {
      if (engine.needs_show_experimental) showAll.input.checked = true;
      fillEngines();
      picker.value = engine.id;
    }
    refresh();
    if (typeof wanted.duration_seconds === "number") {
      const near = (_, i) => Math.abs(seconds(chosen(), i) - wanted.duration_seconds) < 0.07;
      const at = chosen().length.presets_frames.findIndex(near);
      if (at >= 0) length.set(String(at));
    }
    if (offers(preset, wanted.preset)) preset.value = wanted.preset;
    if (typeof wanted.motion === "string") motion.value = wanted.motion;
    if (typeof wanted.prompt === "string") prompt.value = wanted.prompt;
    if (negative && typeof wanted.negative === "string") negative.value = wanted.negative;
    // RECIPES-3 G8: a recipe that does not name smoothing leaves the toggle as the operator set it.
    if (typeof wanted.smooth === "boolean") smooth.input.checked = wanted.smooth;
    seed.set(wanted.seed);
    refresh();
    helpers.set(wanted);
  };
  const fields = [
    ...(batch ? [] : slots.render("clip.modes", { item })), // PM-3: From words | Follow a movement
    field("Engine", picker),
    showAll.node,
    warnings,
    field("Length", length.node, line),
    field("Motion preset", preset),
    field("Motion words", motion),
    field("Prompt", prompt, ...(batch ? [promptNote] : [])),
    negative && field("Negative prompt", negative),
    field("Seed", ...seed.nodes, ...(batch ? [el("p", { class: "muted", text: "New: each picture its own seed. A number: that seed for all." })] : [])),
    smooth.node,
    helpers.node,
    noHelpers,
    tries.node,
    attest.node,
    total,
  ].filter(Boolean);
  const choose = (select, value) => {
    if ([...select.options].some((option) => option.value === value)) select.value = value;
  };
  const suggested = {
    workflow_id: (value) => {
      choose(picker, value);
      refresh();
    },
    preset: (value) => choose(preset, value),
    motion: (value) => (motion.value = value),
    prompt: (value) => (prompt.value = value),
    smooth: (value) => (smooth.input.checked = value === true),
  };
  if (batch) {
    const hooks = { values: held, apply, ask: (params, back) => askBatch(batch, params, back, done), context: { batch: many } };
    return frame(null, "clip_batch", `Make ${many} clips`, fields, read, attest, suggested, hooks);
  }
  frame(item, "make_video", "Make a clip", fields, read, attest, suggested, { values: held, apply });
}

function againSheet(item) {
  const offered = presets(engines()[0]);
  const preset = selectBox("Motion preset", [["", "As it was"], ...offered]);
  const length = chipRow("Length", () => {});
  length.fill([["", "As it was"], ...SHORT]);
  const step = chipRow("Motion", () => {});
  step.fill([["", "As it was"], ["more_motion", "More motion"], ["less_motion", "Less motion"]]);
  const motion = wordsInput("Motion words", "Empty: as it was", 300);
  const prompt = wordsInput("Prompt", "Empty: as it was", 2000, true);
  const negative = negativeBox("Empty: as it was");
  const seed = seedControl("Seed", true, () => {});
  const total = el("p", { class: "muted", text: count(1) });
  const attest = confirmation();
  // The source clip's workflow must take helpers; the PC says which do, and what this clip ran.
  const catalog = helperCatalog();
  const was = item.info?.helpers?.length ? item.info.helpers : null;
  const takes = Boolean(was || catalog?.workflows.includes(item.info?.model_name));
  const helpers = helperPicker(takes ? catalog : null, { keep: true, was });
  const choices = (key) => (key === "preset" ? offered : SHORT.map(([value, text]) => [Number(value), text]));
  const tries = variantPicker(
    [
      ["preset", "Motion preset"],
      ["duration_seconds", "Length"],
      ["motion", "Motion words"],
      ["prompt", "Prompt"],
      ["seed", "Seed"],
    ],
    choices,
    () => (total.textContent = count(tries?.key() ? Math.max(tries.values().length, 1) : 1)),
  );
  const values = () => {
    const settings = {};
    put(settings, "preset", preset.value);
    put(settings, "duration_seconds", length.value() ? Number(length.value()) : undefined);
    put(settings, "motion", cleanLine(motion.value));
    put(settings, "prompt", cleanLine(prompt.value));
    if (negative) put(settings, "negative", cleanLine(negative.value));
    put(settings, "seed", seed.read());
    if (step.value()) settings[step.value()] = true;
    return settings;
  };
  const read = () => {
    // The PC refuses the two together; say which is in the way before asking.
    if (step.value() && (preset.value || tries.key() === "preset")) {
      return { problem: "Choose a motion preset or a motion step, not both." };
    }
    return ready({ ...values(), ...helpers.settings() }, tries, attest);
  };
  const held = () => (recipesEditable() ? { ...values(), ...helpers.all() } : values());
  const apply = (wanted) => {
    helpers.set(wanted);
    if (negative && typeof wanted.negative === "string") negative.value = wanted.negative;
    if (typeof wanted.preset === "string" && [...preset.options].some((o) => o.value === wanted.preset)) preset.value = wanted.preset;
    if (typeof wanted.duration_seconds === "number") length.set(String(Math.round(wanted.duration_seconds)));
    if (wanted.more_motion === true) step.set("more_motion");
    if (wanted.less_motion === true) step.set("less_motion");
    if (typeof wanted.motion === "string") motion.value = wanted.motion;
    if (typeof wanted.prompt === "string") prompt.value = wanted.prompt;
    seed.set(wanted.seed);
  };
  const fields = [
    el("p", { class: "muted", text: "Starts from this clip's own picture and settings." }),
    field("Motion preset", preset),
    field("Motion", step.node),
    field("Length", length.node),
    field("Motion words", motion),
    field("Prompt", prompt),
    negative && field("Negative prompt", negative),
    field("Seed", ...seed.nodes),
    helpers.node,
    tries.node,
    attest.node,
    total,
  ].filter(Boolean);
  const suggested = {
    preset: (value) => {
      if ([...preset.options].some((option) => option.value === value)) preset.value = value;
    },
    motion: (value) => (motion.value = value),
    prompt: (value) => (prompt.value = value),
  };
  frame(item, "rerun_clip", "Again with changes", fields, read, attest, suggested, { values: held, apply });
}

const SHEETS = { make_video: makeSheet, rerun_clip: againSheet, continue_clip: (item) => continueSheet(item, frame) };

export const openClipSheet = (item, action) => SHEETS[action](item);
export const openBatchSheet = (items, done) => makeSheet(null, items, done);
