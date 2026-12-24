// The Prompt packs card on Create, the packs screen and one pack's screen: its rows to pick, a row's words to change for this run, the run's
// settings and the job count. The rows and settings are the PC's catalog sections; the PC checks everything again.

import { pcAway } from "../../core/ask.js";
import { refreshSection, section, settingsFor } from "../../core/catalog.js";
import { remember, settingFields } from "../../core/controls.js";
import { closeSheet, el, sheet, show } from "../../core/dom.js";
import { checkName, optionsLine, stepLine } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { loraPicker } from "../../core/lorapicker.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { ago } from "../../core/text.js";
import { extrasSwitch, keptValues, metaOf, modelLines, runFit } from "./packmodel.js";
import { MARKS, MARK_TITLES, MODEL_KEY, chosenModel, fitBody, fitLine, fitOf, negativeCostLine } from "./packfit.js";
import { dropDraft, hasOwnWords, ownFields, refreshWords, rowWords, withOwnWords } from "./packwords.js";
import { MAX_JOBS, askRun, queueLater } from "./run.js";
import { unitFields, unitWords, unitsParam } from "./units.js";
import { rowCount, variationFields } from "./variations.js";

const LIMITS = { positive: 4000, negative: 2000 };
const NAMES = { positive: "Prompt", negative: "Negative prompt" };
const FILTER_ABOVE = 8; // packs listed before a filter box is offered
const choices = new Map(); // pack id -> {digest, rows: Set, edits: {row: {positive?, negative?}}, values, slots: {row: {name: values}}, units: {row: {face?, pose?}}}

let reload = () => {}; // draws the open pack again from the PC's newest sections (PMF-5)

const packs = () => section("packs")?.body?.packs || [];
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

// Create: one card like Clip lab's and Learning tests' (owner, 2026-11-29: the list buried them). Nothing until the PC
// has published its packs.
export function packsCard() {
  const count = packs().length;
  return {
    id: "packs",
    order: 69,
    hook: "create.packs",
    title: t("create.packs.title"),
    summary: t("create.packs.summary"),
    reason: !canQueue() ? t("create.needs_queue") : count ? "" : t("create.packs.off"),
    count,
    open: () => (location.hash = "#/create/packs"),
  };
}

// #/create/packs: model first, then every pack the PC offers in the groups of the chosen model, with a filter when
// there are many. "Not identified" shows every pack as it is.
export async function showPacks(view) {
  await loadScopes();
  if (!view.alive()) return;
  if (!canQueue()) return show("Prompt packs", true, el("p", { class: "muted", text: "This phone may not queue work on the PC." }));
  await refreshSection("packs");
  try { await refreshSection("pack_fit"); } catch { /* an older gateway has no marks */ }
  if (!view.alive()) return;
  const listed = packs();
  if (!listed.length) return show("Prompt packs", true, el("p", { class: "muted", text: "The PC has not published its packs yet." }));
  const body = fitBody();
  const models = body?.models || [];
  const model = models.length ? chosenModel(models) : "none";
  const picker = models.length
    ? el("select", { "aria-label": "Model", hook: "create.packs.model", onchange: (event) => {
        try { localStorage.setItem(MODEL_KEY, event.target.value); } catch { /* not remembered */ }
        showPacks(view);
      } }, [
        ...models.map((entry) => el("option", { value: entry.id, text: entry.label, ...(entry.id === model ? { selected: "" } : {}) })),
        el("option", { value: "none", text: "Not identified", ...(model === "none" ? { selected: "" } : {}) }),
      ])
    : null;
  const entries = listed.map((pack) => {
    const fit = model === "none" ? null : fitOf(body, pack, model);
    const line = fitLine(fit);
    const button = el("button", { type: "button", class: "pack-open", hook: "create.pack", onclick: () => (location.hash = `#/create/pack/${pack.id}`) }, [
      el("span", { class: "pack-name", text: pack.label }),
      el("span", { class: "muted", text: plural(pack.row_count, "row") }),
      line ? el("span", { class: "muted pack-fit", text: line }) : null,
    ]);
    return { pack, fit, button };
  });
  const filter = el("input", { type: "search", placeholder: "Find a pack", "aria-label": "Find a pack" });
  filter.addEventListener("input", () => {
    const wanted = filter.value.trim().toLowerCase();
    entries.forEach(({ pack, button }) => (button.hidden = !pack.label.toLowerCase().includes(wanted)));
  });
  const groups = [];
  if (model !== "none" && entries.some((entry) => entry.fit)) {
    for (const mark of MARKS) {
      const inGroup = entries.filter((entry) => entry.fit?.mark === mark);
      if (!inGroup.length) continue;
      const title = `${MARK_TITLES[mark]} (${inGroup.length})`;
      const buttons = inGroup.map((entry) => entry.button);
      groups.push(mark === "cannot_run"
        ? el("details", { class: "pack-group" }, [el("summary", { text: title }), ...buttons])
        : el("section", { class: "pack-group", "aria-label": MARK_TITLES[mark] }, [el("h3", { text: title }), ...buttons]));
    }
    const unmarked = entries.filter((entry) => !entry.fit).map((entry) => entry.button);
    if (unmarked.length) groups.push(el("section", { class: "pack-group" }, [el("h3", { text: "Not worked out yet" }), ...unmarked]));
  } else {
    groups.push(...entries.map((entry) => entry.button));
  }
  show("Prompt packs", true, el("section", { class: "pack-list", "aria-label": "Packs" }, [
    picker ? el("label", { class: "pack-model" }, [el("span", { text: "Model " }), picker]) : null,
    listed.length > FILTER_ABOVE ? filter : null,
    ...groups,
  ]));
}

// Every row in full where the PC has sent the pack's pages, else the start of each row from the list.
function rowsOf(pack) {
  const full = new Map();
  for (let page = 1; page <= pack.pages; page += 1) {
    const found = section(page === 1 ? `pack/${pack.id}` : `pack/${pack.id}/${page}`)?.body;
    if (found && found.digest === pack.digest) for (const row of found.rows) full.set(row.index, row);
  }
  return withOwnWords(pack, pack.rows.map((row) => {
    const whole = full.get(row.index);
    return whole
      ? { ...whole, label: row.label, known: true }
      : { index: row.index, label: row.label, positive: row.positive, negative: "", cut: row.cut, known: false };
  }));
}

function stateOf(pack) {
  const kept = choices.get(pack.id);
  if (kept && kept.next === pack.digest) kept.digest = pack.digest; // this phone saved words in it
  if (kept && kept.digest === pack.digest) return kept;
  const fresh = { digest: pack.digest, rows: new Set(), edits: {}, values: {}, slots: {}, units: {} };
  choices.set(pack.id, fresh);
  return fresh;
}

// PHONE-UX-18C: what Create > Recent needs: the pack as the PC offers it now, and the screen set up as a run was.
export const offeredPack = (id) => packs().find((pack) => pack.id === id);

export function restorePack(id, digest, params) {
  const slots = {};
  for (const { row, name, values } of params.row_slots || []) slots[row] = { ...slots[row], [name]: values };
  const units = {};
  for (const { row, kind, picture, ...rest } of params.row_units || []) units[row] = { ...units[row], [kind]: picture, ...rest };
  const state = { digest, rows: new Set(params.rows), edits: { ...params.row_edits }, values: { ...params.settings }, slots, units };
  choices.set(id, state);
}

// The run's settings say "as the desktop has it" where the shared form says "as the image has it".
function desktopWording(node) {
  for (const option of node.querySelectorAll("option")) {
    if (option.textContent === "As the picture has it") option.textContent = "As the PC has it";
  }
  for (const input of node.querySelectorAll("input[placeholder='As the picture has it']")) {
    input.placeholder = "As the PC has it";
  }
}

function editSheet(pack, row, state, redraw, askNow = false, reason = "") {
  const edit = state.edits[row.index] || {};
  const boxes = {};
  const fields = Object.keys(NAMES).map((name) => {
    const box = el("textarea", { hook: name === "positive" ? "create.row_positive" : "create.row_negative", maxlength: String(LIMITS[name]), rows: name === "positive" ? "6" : "3" });
    box.value = edit[name] ?? row[name];
    boxes[name] = box;
    return el("label", { class: "pack-field" }, [el("span", { text: NAMES[name] }), box]);
  });
  const kept = [row.loras ? plural(row.loras, "LoRA") : "", row.embeddings ? plural(row.embeddings, "embedding") : ""];
  const keeps = kept.filter(Boolean).join(" and ");
  const error = el("p", { class: "error", role: "alert", hook: "create.row_error", text: reason });
  const own = ownFields({
    pack, row, boxes, reload,
    say: (text) => (error.textContent = text),
    reopen: (why) => editSheet(pack, row, state, redraw, false, why),
    saved: (digest) => (state.next = digest) && delete state.edits[row.index],
  });
  const changes = state.slots[row.index];
  const variations = variationFields({ pack, meta: metaOf(pack), row, changes, boxes });
  const units = unitFields(row, state);
  const use = () => {
    const words = {};
    for (const name of Object.keys(NAMES)) {
      if (boxes[name].value.trim() !== row[name].trim()) words[name] = boxes[name].value;
    }
    if (words.positive !== undefined && !words.positive.trim()) {
      error.textContent = "The prompt cannot be empty.";
      return;
    }
    const varied = variations?.read() || { slots: {} };
    if (varied.error) {
      error.textContent = varied.error;
      return;
    }
    const wrong = units?.problem();
    if (wrong) return void (error.textContent = wrong);
    units?.keep();
    if (Object.keys(words).length) state.edits[row.index] = words;
    else delete state.edits[row.index];
    if (Object.keys(varied.slots).length) state.slots[row.index] = varied.slots;
    else delete state.slots[row.index];
    if (state.edits[row.index] || state.slots[row.index] || state.units[row.index]) state.rows.add(row.index);
    dropDraft(pack, row);
    closeSheet();
    redraw();
  };
  const cost = negativeCostLine(pickedCheckpoint(state.values));
  const reset = () => {
    dropDraft(pack, row);
    delete state.edits[row.index];
    delete state.slots[row.index];
    delete state.units[row.index];
    closeSheet();
    redraw();
  };
  sheet(
    el("h2", { text: `Row ${row.index}: words for this run` }),
    el("p", { class: "muted", text: t(own?.save ? "create.own.about" : "create.own.stays") }),
    fields[0],
    loraPicker(boxes.positive, { id: state.values.model, family: chosenModel(fitBody()?.models || []) }),
    ...fields.slice(1),
    cost ? el("p", { class: "muted", text: cost, hook: "create.negative_cost" }) : null,
    ...(own?.nodes || []),
    keeps ? el("p", { class: "muted", text: `It keeps its ${keeps} as the pack has them.` }) : null,
    row.cut ? el("p", { class: "muted", text: "This row is too long to show whole; editing it replaces all of it." }) : null,
    variations?.node,
    units?.node,
    error,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: "Close", hook: "create.row_close", onclick: closeSheet }),
      edit.positive !== undefined || edit.negative !== undefined || changes || state.units[row.index] || own?.drafted
        ? el("button", { type: "button", text: "The pack's words", onclick: reset })
        : null,
      own?.save,
      el("button", { type: "button", class: "primary", text: "Use for this run", hook: "create.row_use", onclick: use }),
    ]),
  );
  if (askNow) variations?.ask();
}

// The file name of the checkpoint picked for this run ("" when the PC's own is used).
function pickedCheckpoint(values) {
  if (!values.model) return "";
  const spec = (settingsFor("run_pack")?.settings || []).find((entry) => entry.key === "model");
  return (spec?.choices || []).find((choice) => choice.id === values.model)?.label || values.model;
}

function rowNode(pack, row, state, changed, redraw) {
  const askable = row.known && Boolean(metaOf(pack)?.slots);
  const tick = el("input", { type: "checkbox", "aria-label": `Row ${row.index}`, hook: "create.row_tick" });
  tick.checked = state.rows.has(row.index);
  tick.addEventListener("change", () => {
    if (tick.checked) state.rows.add(row.index);
    else state.rows.delete(row.index);
    changed();
  });
  const edit = state.edits[row.index];
  const words = edit?.positive ?? rowWords(row);
  const editing = el("button", {
    type: "button",
    class: "link",
    text: row.known ? "Edit words" : "Words not on this phone yet",
    "aria-label": `Edit row ${row.index}`,
    hook: "create.row_edit",
    onclick: () => editSheet(pack, row, state, redraw),
  });
  editing.disabled = !row.known; // only the whole row can be edited
  const varied = Object.entries(state.slots[row.index] || {});
  const slots = varied.map(([name, values]) => `[[${name}]] ${plural(values.length, "variation")}`).join(", ");
  const pictures = unitWords(state.units[row.index]);
  return el("div", { class: `pack-row${edit || slots || pictures ? " edited" : ""}` }, [
    tick,
    el("div", { class: "pack-row-body" }, [
      el("p", { class: "pack-row-text", text: `${row.index}. ${words || "(no words)"}` }),
      hasOwnWords(row) ? el("p", { class: "muted", hook: "create.own_line", text: t("create.own.line", { model: row.model.label }) }) : null,
      edit ? el("p", { class: "setting-from", text: "Your words, for this run only" }) : null,
      slots ? el("p", { class: "setting-from", text: `Your variations, for this run only: ${slots}` }) : null,
      pictures ? el("p", { class: "setting-from", text: `Your ${pictures} picture, for this run only` }) : null,
      el("div", { class: "pack-row-tools" }, [
        editing,
        askable
          ? el("button", {
              type: "button",
              class: "link",
              text: t("create.row_ask"),
              hook: "create.row_ask",
              onclick: () => editSheet(pack, row, state, redraw, true),
            })
          : null,
      ]),
    ]),
  ]);
}

// The jobs one batch run of the picked rows makes, row by row.
const perRow = (rows, state, meta) => rows.map((row) => (meta ? rowCount(meta, state.slots[row]) : 1));
const sum = (numbers) => numbers.reduce((total, number) => total + number, 0);

// What the owner asked for, as the request's params; ``problem`` says why it cannot be sent yet.
function paramsOf(state, adjust, meta) {
  const rows = [...state.rows].sort((a, b) => a - b);
  if (!rows.length) return { problem: "Pick at least one row." };
  const params = { rows };
  const edits = Object.fromEntries(rows.filter((row) => state.edits[row]).map((row) => [String(row), state.edits[row]]));
  if (Object.keys(edits).length) params.row_edits = edits;
  const slots = rows.flatMap((row) => Object.entries(state.slots[row] || {}).map(([name, values]) => ({ row, name, values })));
  if (meta && slots.length) params.row_slots = slots;
  const units = unitsParam(rows, state.units);
  if (units.length) params.row_units = units;
  if (section("recipe_extras")?.body && state.extrasShown !== undefined) params.recipe_extras = state.extrasShown;
  const settings = adjust ? adjust.read() : {};
  if (Object.keys(settings).length) Object.assign(params, { settings, settings_version: adjust.version });
  const runs = settings.loop_count;
  if (sum(perRow(rows, state, meta)) * (runs || 1) > MAX_JOBS) {
    return { problem: `At most ${MAX_JOBS} jobs at once: pick fewer rows, variations or runs.` };
  }
  return { params };
}

function countText(state, adjust, meta) {
  const rows = [...state.rows].sort((a, b) => a - b);
  const runs = adjust?.read().loop_count;
  if (!rows.length) return "No rows picked.";
  const each = perRow(rows, state, meta);
  let text = plural(rows.length, "row");
  if (each.some((number) => number !== 1)) {
    text += new Set(each).size === 1 ? ` × ${plural(each[0], "variation")}` : `, (${each.join(" + ")}) variations`;
  }
  if (!runs) return `${text} · batch runs as the PC has them`;
  return `${text} × ${plural(runs, "batch run")} = ${plural(sum(each) * runs, "job")}`;
}

// ``open`` ({row, reason}): that row's sheet is opened again (PMF-5).
export async function showPack(id, view, open = null, maxAge = undefined) {
  await loadScopes();
  if (!view.alive()) return;
  if (!canQueue()) return show("Run a pack", true, el("p", { class: "muted", text: "This phone may not queue work on the PC." }));
  await refreshSection("packs");
  const pack = packs().find((found) => found.id === id);
  if (!pack) return view.alive() && show("Run a pack", true, el("p", { class: "muted", text: "The PC does not offer this pack now." }));
  const pages = Array.from({ length: pack.pages }, (_, index) => (index ? `pack/${id}/${index + 1}` : `pack/${id}`));
  await Promise.all(pages.map((name) => refreshSection(name, maxAge)));
  try { await refreshSection("pack_fit"); await refreshWords(pack); } catch { /* an older gateway: the basic words, as before */ }
  try { await refreshSection("pack_settings"); } catch { /* an older gateway: the whole list, as before */ }
  try { await refreshSection("step_choices"); } catch { /* an older gateway or PC: the Steps number, as before */ }
  const away = await pcAway();
  if (!view.alive()) return;
  reload = (again) => view.alive() && showPack(id, view, again, 0);
  const rows = rowsOf(pack);
  const state = stateOf(pack);
  draw(pack, rows, state, away);
  const row = open && rows.find((found) => found.index === open.row && found.known);
  if (row) editSheet(pack, row, state, () => draw(pack, rows, state, away), false, open.reason);
}

function draw(pack, rows, state, away) {
  const all = settingsFor("run_pack");
  const models = Object.entries(section("pack_settings")?.body?.models || {}).map(([id]) => ({ id }));
  const { fit, stepsChanged } = runFit(all, models.length ? chosenModel(models) : "none", state.values);
  const descriptors = fit.descriptors;
  const kept = keptValues(state.values, fit);
  const meta = metaOf(pack);
  const adjust = settingFields(descriptors, state.values, {
    changed: () => {
      if (adjust) state.values = { ...kept, ...adjust.read() };
      if (stepsChanged(state.values)) return redraw(); // another checkpoint: Steps changes kind
      changed();
    },
    context: { action: "run_pack" },
  });
  if (adjust) desktopWording(adjust.node);
  const count = el("p", { class: "pack-count", "aria-live": "polite" });
  const options = el("p", { class: "muted", hook: "create.options" });
  const changed = () => {
    count.textContent = countText(state, adjust, meta);
    options.textContent = adjust ? optionsLine("run_pack", descriptors, adjust.read()) : "";
  };
  const redraw = () => draw(pack, rows, state, away);
  const error = el("p", { class: "error", role: "alert" });
  const pick = (all) => () => {
    state.rows = new Set(all ? rows.map((row) => row.index) : []);
    redraw();
  };
  const go = () => {
    const found = paramsOf(state, adjust, meta);
    error.textContent = found.problem || "";
    if (found.problem) return;
    remember("run_pack", found.params.settings || {});
    if (away) queueLater(pack, found.params);
    else askRun(pack, found.params, (text) => (error.textContent = text));
  };
  const list = section("packs");
  const asOf = list?.received_at ? ` · updated ${ago(list.received_at, new Date().toISOString())}` : "";
  changed();
  show(
    pack.label,
    true,
    stepLine(0, { away }),
    el("p", { class: "muted", text: `${plural(pack.row_count, "row")}${asOf}` }),
    pack.rows.length < pack.row_count
      ? el("p", { class: "muted", text: `The first ${pack.rows.length} rows can be run from the phone.` })
      : null,
    el("div", { class: "tools" }, [
      el("button", { type: "button", text: "All rows", onclick: pick(true) }),
      el("button", { type: "button", text: "No rows", onclick: pick(false) }),
    ]),
    el("div", { class: "pack-rows" }, rows.map((row) => rowNode(pack, row, state, changed, redraw))),
    adjust ? el("div", { class: "pack-settings" }, [...modelLines(all, fit, kept), adjust.node, options]) : null,
    extrasSwitch(state),
    count,
    away ? el("p", { class: "muted", text: t("flow.away") }) : null,
    error,
    el("button", { type: "button", class: "primary wide", text: checkName(away), hook: "create.go", onclick: go }),
  );
}
