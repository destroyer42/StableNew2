// The three clip sheets (PHONE-CONTROL W5): Make a clip, Continue a clip and Again with changes. The engines, their
// lengths, presets and confirmations are the PC's "engines" section; the PC checks every value again.

import { bus } from "../../core/bus.js";
import { section } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { slots } from "../../core/slots.js";
import { askClip } from "./ask.js";
import { chipRow, cleanLine, field, seedControl, selectBox, tickBox, variantPicker, wordsInput } from "./form.js";

const SETTINGS_VERSION = 1; // the version of the clip sets these keys are from
const MAX_VARIANTS = 4;
const SHORT = [["2", "2 s"], ["3", "3 s"], ["5", "5 s"]];

const engines = () => section("engines")?.body?.engines || [];
const seconds = (engine, index) => engine.length.presets_frames[index] / engine.length.fps;
const lengthText = (engine, index) => `${engine.length.presets_s[index].toFixed(1)} s`;
const presets = (engine) => [["none", "None"], ...(engine?.motion_presets || []).map((p) => [p.id, p.label])];
const count = (n) => `${n} clip${n === 1 ? "" : "s"}${n > 1 ? " · one group" : ""} · runs after queued work`;

// The sheet around a form: shown again after "Back" or a refusal, with what the owner had chosen. ``fill`` sets a
// field from a suggestion ("form:apply", PHONE-CONTROL P7), by the PC's setting key.
function frame(item, action, title, fields, read, attest, fill = {}) {
  const error = el("p", { class: "error", role: "alert" });
  const applied = ({ target, values = {} }) => {
    if (!fields[0].isConnected) return bus.off("form:apply", applied);
    if (target !== action) return;
    for (const [key, value] of Object.entries(values)) fill[key]?.(value);
  };
  bus.on("form:apply", applied);
  const settings = () => read().params?.settings || {};
  const send = () => {
    error.textContent = "";
    const found = read();
    if (found.problem) {
      error.textContent = found.problem;
      return;
    }
    askClip(item, action, found.params, show);
  };
  const show = (refusal) => {
    attest.reset(refusal && refusal.tick);
    error.textContent = refusal ? refusal.text : "";
    const tools = slots.render("form.tools", { item, action, target: action, descriptors: { target: action }, read: settings });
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
  };
  show();
}

// The owner's confirmation (LTX-2.5): the PC's sentence, ticked for this one ask and never remembered.
function confirmation() {
  const node = el("div", {});
  let wanted = null; // {version, text}
  let box = null;
  const need = (attest) => {
    if (attest?.version === wanted?.version) return;
    wanted = attest || null;
    box = wanted ? tickBox(wanted.text) : null;
    node.replaceChildren(...(box ? [box.node] : []));
  };
  return {
    node,
    need,
    // After a refusal that names the sentence (the sheet could not know it), and always unticked again.
    reset: (refused) => {
      if (refused) need({ version: refused.version, text: refused.help });
      if (box) box.input.checked = false;
    },
    settings: () => {
      if (!wanted) return { settings: {} };
      if (!box.input.checked) return { problem: "Tick the confirmation first." };
      return { settings: { licence_attestation: true, attestation_version: wanted.version } };
    },
  };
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

const put = (settings, key, value) => {
  if (value !== undefined && value !== "" && value !== false) settings[key] = value;
};

function makeSheet(item) {
  const all = engines();
  const standard = all.find((engine) => engine.recommended) || all[0];
  const picker = selectBox("Engine", []);
  const showAll = tickBox("Show experimental");
  const chosen = () => all.find((engine) => engine.id === picker.value) || standard;
  const warnings = el("div", {});
  const line = el("p", { class: "muted" });
  const total = el("p", { class: "muted" });
  const attest = confirmation();
  const length = chipRow("Length", () => refresh());
  const preset = selectBox("Motion preset", presets(standard));
  const motion = wordsInput("Motion words", "she waves at the camera", 300);
  const prompt = wordsInput("Prompt", "Empty: the picture's own prompt", 2000, true);
  const seed = seedControl("Seed", false, () => {});
  const smooth = tickBox("Smooth playback");
  const listed = () => all.filter((engine) => showAll.input.checked || !engine.needs_show_experimental);
  const choices = (key) => {
    if (key === "workflow_id") return listed().map((engine) => [engine.id, engine.label]);
    if (key === "preset") return presets(chosen());
    if (key === "smooth") return [[true, "On"], [false, "Off"]];
    return chosen().length.presets_frames.map((_, index) => [seconds(chosen(), index), lengthText(chosen(), index)]);
  };
  const tries = variantPicker(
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
    total.textContent = count(tries.key() ? Math.max(tries.values().length, 1) : 1);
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

  const read = () => {
    const engine = chosen();
    const settings = {};
    put(settings, "workflow_id", engine.id === standard.id ? undefined : engine.id);
    const index = length.value();
    put(settings, "duration_seconds", index === "" ? undefined : seconds(engine, Number(index)));
    put(settings, "preset", preset.value === "none" ? undefined : preset.value);
    put(settings, "motion", cleanLine(motion.value));
    put(settings, "prompt", cleanLine(prompt.value));
    put(settings, "seed", seed.read());
    put(settings, "smooth", smooth.input.checked);
    return ready(settings, tries, attest);
  };
  const fields = [
    field("Engine", picker),
    showAll.node,
    warnings,
    field("Length", length.node, line),
    field("Motion preset", preset),
    field("Motion words", motion),
    field("Prompt", prompt),
    field("Seed", ...seed.nodes),
    smooth.node,
    tries.node,
    attest.node,
    total,
  ];
  const choose = (select, value) => {
    if ([...select.options].some((option) => option.value === value)) select.value = value;
  };
  frame(item, "make_video", "Make a clip", fields, read, attest, {
    workflow_id: (value) => {
      choose(picker, value);
      refresh();
    },
    preset: (value) => choose(preset, value),
    motion: (value) => (motion.value = value),
    prompt: (value) => (prompt.value = value),
    smooth: (value) => (smooth.input.checked = value === true),
  });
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
  const seed = seedControl("Seed", true, () => {});
  const total = el("p", { class: "muted", text: count(1) });
  const attest = confirmation();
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
  const read = () => {
    // The PC refuses the two together; say which is in the way before asking.
    if (step.value() && (preset.value || tries.key() === "preset")) {
      return { problem: "Choose a motion preset or a motion step, not both." };
    }
    const settings = {};
    put(settings, "preset", preset.value);
    put(settings, "duration_seconds", length.value() ? Number(length.value()) : undefined);
    put(settings, "motion", cleanLine(motion.value));
    put(settings, "prompt", cleanLine(prompt.value));
    put(settings, "seed", seed.read());
    if (step.value()) settings[step.value()] = true;
    return ready(settings, tries, attest);
  };
  const fields = [
    el("p", { class: "muted", text: "Starts from this clip's own picture and settings." }),
    field("Motion preset", preset),
    field("Motion", step.node),
    field("Length", length.node),
    field("Motion words", motion),
    field("Prompt", prompt),
    field("Seed", ...seed.nodes),
    tries.node,
    attest.node,
    total,
  ];
  frame(item, "rerun_clip", "Again with changes", fields, read, attest, {
    preset: (value) => {
      if ([...preset.options].some((option) => option.value === value)) preset.value = value;
    },
    motion: (value) => (motion.value = value),
    prompt: (value) => (prompt.value = value),
  });
}

function continueSheet(item) {
  const next = wordsInput("Continue clip", "she sits down", 200);
  const length = chipRow("Length", () => {});
  length.fill([["", "The clip's own"], ...SHORT]);
  const read = () => {
    const text = cleanLine(next.value);
    const asked = length.value();
    return {
      params: {
        ...(text ? { text } : {}),
        ...(asked ? { settings: { duration_seconds: Number(asked) }, settings_version: SETTINGS_VERSION } : {}),
      },
    };
  };
  const fields = [
    el("p", { class: "muted", text: "What happens next? Leave it empty to keep the clip's own prompt." }),
    next,
    field("Length to add", length.node),
  ];
  // MOTION-PROMPTS: a picked motion idea fills what happens next.
  frame(item, "continue_clip", "Continue clip", fields, read, { reset: () => {} }, { motion: (value) => (next.value = String(value).slice(0, 200)) });
}

const SHEETS = { make_video: makeSheet, rerun_clip: againSheet, continue_clip: continueSheet };

export const openClipSheet = (item, action) => SHEETS[action](item);
