// The three clip sheets (PHONE-CONTROL W5): Make a clip, Continue a clip and Again with changes. The engines, their
// lengths, presets and confirmations are the PC's "engines" section; the PC checks every value again.

import { bus } from "../../core/bus.js";
import { recipesEditable, section, settingsFor } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { checkButton } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { slots } from "../../core/slots.js";
import { againSheet } from "./again.js";
import { againBatchSheet } from "./again_batch.js";
import { askClip } from "./ask.js";
import { askBatch } from "./batch.js";
import { queueClips } from "./clipbatch.js";
import { continueSheet } from "./continue.js";
import { continueBatchSheet } from "./continue_batch.js";
import { endPicker, endsOnPicture } from "./endpicture.js";
import { filePicker } from "./files.js";
import { finishingControls } from "./finishing.js";
import {
  chipRow, cleanLine, confirmation, count, engines, field, helperCatalog, ltxLoraCatalog, negativeBox, presets, put, ready, seedControl, selectBox, tickBox,
  variantPicker, variesHelpers, wordsInput, MOTION_MAX, withoutOver,
} from "./form.js";
import { helperVariants } from "./helper_variants.js";
import { helperPicker } from "./helpers.js";
import { ltxLoraPicker } from "./ltx_lora.js";
import { motionLines } from "./lines.js";
import { applyReport, cut, nearest, seconds } from "../../core/applied.js";

const frameSeconds = (engine, index) => engine.length.presets_frames[index] / engine.length.fps;
// CLIP-LENGTH-COST: about how long the PC takes, when its section says so.
const withTime = (text, time) => (time ? `${text} · ${time}` : text);
const lengthText = (engine, index) =>
  withTime(`${engine.length.presets_s[index].toFixed(1)} s`, engine.length.times?.[index]);

// What a suggestion set and what this form could not take, in one line each.
function suggestedLine({ filled, skipped }) {
  const list = (items, why, join) =>
    items.map((item) => `${item.label.toLowerCase()}${item[why] ? ` (${item[why]})` : ""}`).join(join);
  return [
    filled.length ? t("clips.suggested", { list: list(filled, "detail", ", ") }) : "",
    skipped.length ? t("clips.not_set", { list: list(skipped, "reason", "; ") }) : "",
  ]
    .filter(Boolean)
    .join(" ");
}

// The sheet around a form: shown again after "Back" or a refusal, with what the owner had chosen. "form:apply" fills
// it. A recipe or an AI suggestion goes to ``apply(values, report, suggested)``, which sets every setting this form has
// and reports what it could not; a suggestion changes only what it names, and its id goes with the request. ``fill``
// sets a field from anything else (a saved motion idea) by the PC's setting key. A recipe is named in the request
// (P5). ``values()`` is what the sheet holds, for "Save as recipe"; ``shown()`` runs each time the form is drawn.
// RECIPES-2: a recipe holds everything the form holds, so ``values`` is not only what a request would send.
// PB-2: a sheet about many pictures has no ``item``; its ``ask(params, back)`` and ``context`` (``batch``: how many)
// stand in for the one picture's.
function frame(item, action, title, fields, read, attest, fill = {}, hooks = {}) {
  const { values = () => ({}), apply = () => {}, shown = () => {}, context = {} } = hooks;
  const ask = hooks.ask || ((params, back) => askClip(item, action, params, back));
  const error = el("p", { class: "error", role: "alert", hook: "clips.problem" });
  const said = el("p", { class: "muted setting-from", role: "status", hook: "clips.suggested" });
  said.hidden = true;
  let recipe = null;
  let suggestion = ""; // as core/controls.js keeps it: every later fill replaces it
  const applied = ({ target, values: wanted = {}, recipe: named, suggestion: from, name = "" }) => {
    if (!fields[0].isConnected) return bus.off("form:apply", applied);
    if (target !== action) return;
    suggestion = typeof from === "string" ? from : "";
    said.hidden = true;
    if (named) {
      // RC-4: the form says what it set and what it could not (never a refusal); the Recipes tool shows it.
      const report = applyReport(name);
      apply(wanted, report);
      report.rest(wanted);
      recipe = { id: named.id, revision: named.revision };
      bus.emit("form:applied", { target, ...report });
      return;
    }
    if (!suggestion) {
      for (const [key, value] of Object.entries(wanted)) fill[key]?.(value);
      return;
    }
    // A movement step that is off changes nothing, so it is not something the form failed to set.
    const changes = Object.fromEntries(
      Object.entries(wanted).filter(([key, value]) => value !== false || !["more_motion", "less_motion"].includes(key)),
    );
    const report = applyReport();
    apply(changes, report, true);
    report.rest(changes);
    said.textContent = suggestedLine(report);
    said.hidden = !said.textContent;
  };
  bus.on("form:apply", applied);
  const send = () => {
    error.textContent = "";
    const found = read();
    if (found.problem) {
      error.textContent = found.problem;
      return;
    }
    const assist = suggestion ? { suggestion_id: suggestion } : null;
    ask({ ...found.params, ...(recipe ? { recipe } : {}), ...(assist ? { assist } : {}) }, show);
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
      said,
      error,
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", text: "Close", onclick: closeSheet }),
        checkButton(send),
      ]),
    );
    shown();
  };
  show();
}

// ``batch``: the pictures of "Make clips" (PB-2), and then there is no ``item``. The sheet has the same fields, with no
// "Try variants" and no "Follow a movement"; the PC checks every picture and says which it skipped.
function makeSheet(item, batch = null, done = () => {}) {
  const many = batch ? batch.length : 0;
  const all = batch ? engines().filter((engine) => !endsOnPicture(engine)) : engines(); // an end picture belongs to one clip
  const standard = all.find((engine) => engine.recommended) || all[0];
  const picker = selectBox("Engine", []);
  const showAll = tickBox("Show experimental");
  picker.dataset.hook = "clips.engine";
  showAll.input.dataset.hook = "clips.show-experimental";
  const chosen = () => all.find((engine) => engine.id === picker.value) || standard;
  const warnings = el("div", {});
  const line = el("p", { class: "muted" });
  const total = el("p", { class: "muted", hook: "clips.total" });
  const attest = confirmation(many);
  const length = chipRow("Length", () => refresh());
  const preset = selectBox("Motion preset", presets(standard));
  const motion = wordsInput("Motion words", "she waves at the camera", MOTION_MAX, false, true);
  motion.dataset.hook = "clips.motion-words";
  const prompt = wordsInput("Prompt", batch ? "Empty: each picture's own prompt" : "Empty: the picture's own prompt", 2000, true);
  const promptNote = el("p", { class: "muted", role: "status" });
  const showPromptNote = () => {
    promptNote.textContent = cleanLine(prompt.value) ? `The same prompt for all ${many} pictures.` : "Empty: each picture's own prompt.";
  };
  prompt.addEventListener("input", showPromptNote);
  showPromptNote();
  const negative = negativeBox("Empty: the engine's own");
  // An engine that samples at CFG 1 (its "supports" says "no_negative") ignores the box: said, and the box is off.
  const negativeNote = el("p", { class: "muted", role: "status", hook: "clips.negative-no-effect" });
  const seed = seedControl("Seed", false, () => {});
  const smooth = tickBox("Smooth playback");
  smooth.input.checked = true; // on unless turned off; only the "off" is sent
  const finishing = finishingControls(); // VIDEO-13-CONTROLS: method, factor, upscale, deflicker (asked, not saved in recipes)
  const files = filePicker(); // VIDEO-10A-PHONE: the drag video and mask, only for an engine that asks for them
  const end = endPicker(); // PHONE-END-PICTURE: only for a start and end image engine
  const helpers = helperPicker(helperCatalog());
  const ltxLora = ltxLoraPicker(ltxLoraCatalog());
  const noHelpers = el("p", { class: "muted", role: "status", text: "No helpers: not every chosen engine takes them." });
  const listed = () => all.filter((engine) => showAll.input.checked || !engine.needs_show_experimental);
  const choices = (key) => {
    if (key === "workflow_id") return listed().filter((engine) => !endsOnPicture(engine)).map((engine) => [engine.id, engine.label]);
    if (key === "preset") return presets(chosen());
    if (key === "smooth") return [[true, "On"], [false, "Off"]];
    return chosen().length.presets_frames.map((_, index) => [frameSeconds(chosen(), index), lengthText(chosen(), index)]);
  };
  const tries = batch
    ? { node: null, key: () => "", values: () => [], rebuild: () => {}, offer: () => {}, sync: () => {} } // OD-B2: no variants across many pictures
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
        helperCatalog() && helperVariants(helpers, helperCatalog()),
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
      ["", `Default (${withTime(`${lengths.default_s.toFixed(1)} s`, lengths.default_time)})`],
      ...lengths.presets_frames.map((_, index) => [String(index), lengthText(engine, index)]),
    ]);
    const index = length.value();
    const frames = index === "" ? lengths.default_frames : lengths.presets_frames[Number(index)];
    line.textContent = `${(frames / lengths.fps).toFixed(1)} s · ${frames} frames at ${lengths.fps} fps`;
    const ignored = Boolean(negative) && Boolean(engine.supports?.includes("no_negative"));
    negativeNote.textContent = ignored ? "No effect on this engine" : "";
    negativeNote.hidden = !ignored;
    if (negative) negative.disabled = ignored;
    warnings.replaceChildren(...engine.warnings.map((text) => el("p", { class: "muted", text: `⚠ ${text}` })));
    // Every engine that would run needs its confirmation shown, the varied ones included.
    const running = tries.key() === "workflow_id" ? tries.values().map((id) => all.find((e) => e.id === id)) : [engine];
    attest.need(running.find((candidate) => candidate && candidate.attest)?.attest);
    // Every clip of a group carries the same helpers, so every engine that would run must take them.
    const taking = (running.length ? running : [engine]).filter((candidate) => candidate?.helpers).length;
    const allTake = taking === (running.length || 1);
    helpers.show(allTake, running.length ? running : [engine]); // a new clip's default helpers come with them
    ltxLora.show((running.length ? running : [engine]).every((candidate) => candidate?.ltx_lora));
    files.show(engine);
    const ends = endsOnPicture(engine);
    end.show(ends);
    for (const box of [preset, motion]) box.disabled = ends; // the PC's start and end form has neither
    if (!batch) prompt.placeholder = ends ? t("clips.end_prompt_empty") : "Empty: the picture's own prompt";
    tries.offer(allTake && variesHelpers(engine));
    tries.sync();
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
  helpers.node?.addEventListener("change", () => tries.sync());

  const values = () => {
    const engine = chosen();
    const settings = {};
    put(settings, "workflow_id", engine.id === standard.id ? undefined : engine.id);
    const index = length.value();
    put(settings, "duration_seconds", index === "" ? undefined : frameSeconds(engine, Number(index)));
    put(settings, "preset", preset.disabled || preset.value === "none" ? undefined : preset.value);
    if (!motion.disabled) put(settings, "motion", cleanLine(motion.value));
    put(settings, "prompt", cleanLine(prompt.value));
    if (negative && !negative.disabled) put(settings, "negative", cleanLine(negative.value));
    put(settings, "seed", seed.read());
    if (!smooth.input.checked) settings.smooth = false;
    return settings;
  };
  // PHONE-BATCH-MOTION: only with a PC and gateway that take a line for each picture.
  const lines = batch && section("engines")?.body?.batch?.item_motion === true ? motionLines(batch, "make_video", "picture") : null;
  const read = () => {
    const filed = files.settings(chosen());
    if (filed.problem) return filed;
    const ending = end.settings();
    if (ending.problem) return ending;
    if (endsOnPicture(chosen()) && tries.key() === "workflow_id") return { problem: t("clips.end_no_engines") };
    const found = ready({ ...values(), ...filed.settings, ...ending.settings, ...finishing.settings(smooth.input.checked), ...helpers.settings(tries.key() === "helper_1"), ...ltxLora.settings() }, tries, attest, motion);
    const own = (lines?.entries() || []).map(({ item, words }) => ({ library_id: item.library_id, sha256: item.sha256, motion: words }));
    if (own.length && found.params) found.params.item_motion = own;
    return found;
  };
  // What a recipe holds: the settings left at their default too.
  // PHONE-END-PICTURE: a recipe is for any picture, so it names no engine that asks for an end picture.
  const held = () => {
    const all = allHeld();
    if (endsOnPicture(chosen())) delete all.workflow_id;
    return all;
  };
  const allHeld = () =>
    recipesEditable()
      ? withoutOver({ ...values(), workflow_id: chosen().id, preset: preset.value, smooth: smooth.input.checked, ...helpers.all() }, ["motion", motion])
      : withoutOver(values(), ["motion", motion]);
  const offers = (select, value) => typeof value === "string" && [...select.options].some((option) => option.value === value);
  // A recipe's engine (shown even when it is experimental), length, preset, words, seed and smoothing.
  // RC-4: what the recipe holds and this sheet can use is set; ``report`` names the rest (the desktop's rule).
  const apply = (wanted, report, suggested = false) => {
    if (wanted.workflow_id !== undefined) {
      const engine = all.find((candidate) => candidate.id === wanted.workflow_id);
      if (!engine) report.skip("workflow_id", `engine “${wanted.workflow_id}” is not offered by this PC`);
      else {
        if (engine.needs_show_experimental) showAll.input.checked = true;
        fillEngines();
        picker.value = engine.id;
        report.fill("workflow_id", engine.label, engine.needs_show_experimental ? "Show experimental turned on" : "");
      }
    }
    refresh();
    const asked = wanted.duration_seconds;
    if (typeof asked === "number" && asked > 0) {
      const lengths = chosen().length.presets_frames.map((_, index) => frameSeconds(chosen(), index));
      const at = nearest(lengths, asked);
      length.set(String(at));
      report.fill("duration_seconds", seconds(lengths[at]), Math.abs(lengths[at] - asked) > 0.07 ? `moved from ${seconds(asked)} to the nearest length the engine offers` : "");
    } else if (asked !== undefined) report.skip("duration_seconds", "not a length in seconds");
    if (wanted.preset !== undefined) {
      if (offers(preset, wanted.preset)) {
        preset.value = wanted.preset;
        report.fill("preset", preset.selectedOptions[0]?.text);
      } else report.skip("preset", `motion preset “${wanted.preset}” is not offered on this PC`);
    }
    for (const [key, box, limit] of [["motion", motion, MOTION_MAX], ["prompt", prompt, 2000], ["negative", negative, 2000]]) {
      if (typeof wanted[key] !== "string") continue;
      if (!box) report.skip(key, "this PC's form has no negative prompt");
      else {
        const [text, note] = key === "motion" ? [wanted[key], ""] : cut(wanted[key], limit);
        box.value = text;
        box.recount?.();
        report.fill(key, "", note);
      }
    }
    showPromptNote();
    // RECIPES-3 G8: a recipe that does not name smoothing leaves the toggle as the operator set it.
    if (typeof wanted.smooth === "boolean") {
      smooth.input.checked = wanted.smooth;
      report.fill("smooth", wanted.smooth ? "on" : "off");
    } else if (wanted.smooth !== undefined) report.skip("smooth", "not on or off");
    const given = seed.set(wanted.seed);
    if (given?.why) report.skip("seed", given.why);
    // A batch keeps its own rule: a number is that seed for every clip, so a recipe's number is said to be.
    else if (given) report.fill("seed", given.shown, batch && seed.read() !== undefined ? `the same for all ${many} clips` : "");
    for (const key of ["frame", "more_motion", "less_motion"]) {
      if (wanted[key] !== undefined) report.skip(key, key === "frame" ? "this form has no start frame" : "only Again with changes moves the movement by a step");
    }
    refresh();
    report.helpers(suggested ? helpers.suggest(wanted) : helpers.set(wanted));
    tries.sync();
  };
  const fields = [
    ...(batch ? [] : slots.render("clip.modes", { item })), // PM-3: From words | Follow a movement
    helped(field("Engine", picker), "video.engine"),
    ...slots.render("clip.engine", { item, engineId: () => chosen().id }), // PHONE-ENGINE: About this engine
    helped(showAll.node, "video.engine.experimental"),
    warnings,
    helped(field("Length", length.node, line), "video.length"),
    helped(field("Motion preset", preset), "video.motion_preset"),
    field("Motion words", motion),
    field("Prompt", prompt, ...(batch ? [promptNote] : [])),
    negative && helped(field("Negative prompt", negative, negativeNote), "video.negative_prompt"),
    field("Seed", ...seed.nodes, ...(batch ? [el("p", { class: "muted", text: "New: each picture its own seed. A number: that seed for all." })] : [])),
    helped(smooth.node, "video.smoothing"),
    ...finishing.nodes,
    files.node,
    helped(end.node, "video.end_picture"),
    helped(helpers.node, "video.helpers"), helped(ltxLora.node, "video.ltx_lora"),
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
    motion: (value) => {
      motion.value = value;
      motion.recount();
    },
    prompt: (value) => {
      prompt.value = value;
      showPromptNote();
    },
    smooth: (value) => (smooth.input.checked = value === true),
  };
  if (batch) {
    const queued = () => {
      lines?.clear();
      done();
    };
    const hooks = { values: held, apply, ask: (params, back) => askBatch(batch, params, back, queued), context: { batch: many, lines } };
    return frame(null, "clip_batch", `Make ${many} clips`, fields, read, attest, suggested, hooks);
  }
  frame(item, "make_video", "Make a clip", fields, read, attest, suggested, { values: held, apply });
}

const SHEETS = { make_video: makeSheet, rerun_clip: (item) => againSheet(item, frame), continue_clip: (item) => continueSheet(item, frame) };

export const openClipSheet = (item, action) => SHEETS[action](item);
export const openBatchSheet = (items, done) => makeSheet(null, items, done);

// BATCH-CONTINUE: Do ▾ → Continue / Again with changes on clips. The sheet's request is handed to the batch loop.
const CLIP_BATCH = {
  continue_clip: [continueBatchSheet, "Continue", "Each new clip appears in the inbox once it is published."],
  rerun_clip: [againBatchSheet, "Again with changes", "They arrive as one group."],
};
export function openClipBatch(items, action, done) {
  const [open, name, arrival] = CLIP_BATCH[action];
  const lines = motionLines(items, action, "clip"); // PHONE-BATCH-MOTION: no wire change, each clip is its own request
  const ask = (params, back) =>
    queueClips({ items, action, done, back, name, arrival, lines, found: { settings: params.settings, version: params.settings_version, recipe: params.recipe } });
  open(items, frame, ask, lines);
}
