// The Prompt packs card on Create, the packs screen and one pack's screen: its rows to pick, a row's words to change for this run, the run's
// settings and the job count. The rows and settings are the PC's catalog sections; the PC checks everything again.

import { pcAway } from "../../core/ask.js";
import { refreshSection, section, settingsFor } from "../../core/catalog.js";
import { remember, settingFields } from "../../core/controls.js";
import { closeSheet, el, sheet, show } from "../../core/dom.js";
import { checkName, optionsLine, stepLine } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { ago } from "../../core/text.js";
import { MAX_JOBS, askRun, queueLater } from "./run.js";
import { unitFields, unitWords, unitsParam } from "./units.js";
import { rowCount, variationFields } from "./variations.js";

const LIMITS = { positive: 4000, negative: 2000 };
const NAMES = { positive: "Prompt", negative: "Negative prompt" };
const FILTER_ABOVE = 8; // packs listed before a filter box is offered
const choices = new Map(); // pack id -> {digest, rows: Set, edits: {row: {positive?, negative?}}, values, slots: {row: {name: values}}, units: {row: {face?, pose?}}}

const packs = () => section("packs")?.body?.packs || [];
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
// The pack's slots as the PC published them on its first page; none from an older PC or gateway.
const metaOf = (pack) => {
  const body = section(`pack/${pack.id}`)?.body;
  return body?.digest === pack.digest && body.slots ? body : null;
};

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

// PMF-1: the marks the PC worked out for each model family (section pack_fit), in the design's order. None from an
// older PC or gateway: the list is then names only, as before.
const MARKS = ["written_for_it", "converted", "not_checked", "cannot_run"];
const MARK_TITLES = { written_for_it: "Written for it", converted: "Converted", not_checked: "Not checked", cannot_run: "Cannot run" };
const LEFT_OUT = { negative: ["negative prompt", "negative prompts"], loras: ["LoRA", "LoRAs"], embeddings: ["embedding", "embeddings"], weights: ["word weights", "word weights"] };
const MODEL_KEY = "stablenew.packs.model";
const fitBody = () => section("pack_fit")?.body || null;
export function leftOutText(items) {
  return (items || []).map(({ what, count }) => {
    const [one, many] = LEFT_OUT[what] || [what, what];
    return what === "negative" || what === "weights" ? one : `${count} ${count === 1 ? one : many}`;
  }).join(", ");
}
export function fitLine(fit) {
  if (!fit) return "";
  if (fit.mark === "cannot_run") return fit.reasons?.length ? fit.reasons[0] : "";
  return fit.left_out?.length ? `leaves out ${leftOutText(fit.left_out)}` : "";
}
function chosenModel(models) {
  let saved = "";
  try { saved = localStorage.getItem(MODEL_KEY) || ""; } catch { saved = ""; }
  return models.some((model) => model.id === saved) || saved === "none" ? saved : models[0]?.id || "none";
}
// The pack's mark for the model, when the PC worked one out for this version of the pack.
function fitOf(body, pack, model) {
  const found = body?.packs?.find((entry) => entry.id === pack.id);
  return found && found.digest === pack.digest ? found.fits?.[model] || null : null;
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
  return pack.rows.map((row) => {
    const whole = full.get(row.index);
    return whole
      ? { ...whole, label: row.label, known: true }
      : { index: row.index, label: row.label, positive: row.positive, negative: "", cut: row.cut, known: false };
  });
}

function stateOf(pack) {
  const kept = choices.get(pack.id);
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
  for (const { row, kind, picture } of params.row_units || []) units[row] = { ...units[row], [kind]: picture };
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

function editSheet(pack, row, state, redraw, askNow = false) {
  const edit = state.edits[row.index] || {};
  const boxes = {};
  const fields = Object.keys(NAMES).map((name) => {
    const box = el("textarea", { maxlength: String(LIMITS[name]), rows: name === "positive" ? "6" : "3" });
    box.value = edit[name] ?? row[name];
    boxes[name] = box;
    return el("label", { class: "pack-field" }, [el("span", { text: NAMES[name] }), box]);
  });
  const kept = [row.loras ? plural(row.loras, "LoRA") : "", row.embeddings ? plural(row.embeddings, "embedding") : ""];
  const keeps = kept.filter(Boolean).join(" and ");
  const error = el("p", { class: "error", role: "alert" });
  const changes = state.slots[row.index];
  const variations = variationFields({ pack, meta: metaOf(pack), row, changes, boxes });
  const units = unitFields(row, state.units[row.index]);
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
    const picked = units ? units.read() : {};
    if (Object.keys(picked).length) state.units[row.index] = picked;
    else delete state.units[row.index];
    if (Object.keys(words).length) state.edits[row.index] = words;
    else delete state.edits[row.index];
    if (Object.keys(varied.slots).length) state.slots[row.index] = varied.slots;
    else delete state.slots[row.index];
    if (state.edits[row.index] || state.slots[row.index] || state.units[row.index]) state.rows.add(row.index);
    closeSheet();
    redraw();
  };
  const reset = () => {
    delete state.edits[row.index];
    delete state.slots[row.index];
    delete state.units[row.index];
    closeSheet();
    redraw();
  };
  sheet(
    el("h2", { text: `Row ${row.index}: words for this run` }),
    el("p", { class: "muted", text: "The pack file stays as it is." }),
    ...fields,
    keeps ? el("p", { class: "muted", text: `It keeps its ${keeps} as the pack has them.` }) : null,
    row.cut ? el("p", { class: "muted", text: "This row is too long to show whole; editing it replaces all of it." }) : null,
    variations?.node,
    units?.node,
    error,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: "Close", onclick: closeSheet }),
      edit.positive !== undefined || edit.negative !== undefined || changes || state.units[row.index]
        ? el("button", { type: "button", text: "The pack's words", onclick: reset })
        : null,
      el("button", { type: "button", class: "primary", text: "Use for this run", hook: "create.row_use", onclick: use }),
    ]),
  );
  if (askNow) variations?.ask();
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
  const words = edit?.positive ?? row.positive;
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

export async function showPack(id, view) {
  await loadScopes();
  if (!view.alive()) return;
  if (!canQueue()) return show("Run a pack", true, el("p", { class: "muted", text: "This phone may not queue work on the PC." }));
  await refreshSection("packs");
  const pack = packs().find((found) => found.id === id);
  if (!pack) return view.alive() && show("Run a pack", true, el("p", { class: "muted", text: "The PC does not offer this pack now." }));
  const pages = Array.from({ length: pack.pages }, (_, index) => (index ? `pack/${id}/${index + 1}` : `pack/${id}`));
  await Promise.all(pages.map((name) => refreshSection(name)));
  try { await refreshSection("pack_settings"); } catch { /* an older gateway: the whole list, as before */ }
  const away = await pcAway();
  if (!view.alive()) return;
  draw(pack, rowsOf(pack), stateOf(pack), away);
}

// PMF-2: the run settings the chosen model uses (section pack_settings, from the PC's model policy). Hidden ones stay
// in the screen's values and are never sent; switching model and back shows them again as they were. No section, an
// older one or "Not identified": the whole list, as before.
export function modelSettings(descriptors, body, model) {
  const entry = descriptors && body?.settings_version === descriptors.settings_version ? body.models?.[model] : null;
  if (!entry) return { descriptors, entry: null, hidden: new Set() };
  const hidden = new Set(entry.hidden);
  const ids = new Set(entry.checkpoints || []);
  const settings = descriptors.settings
    .filter((spec) => !hidden.has(spec.key))
    .map((spec) => (spec.key === "model" && ids.size ? { ...spec, choices: (spec.choices || []).filter((choice) => ids.has(choice.id ?? choice)) } : spec));
  return { descriptors: { ...descriptors, settings }, entry, hidden, ids };
}
// Saved values the chosen model does not use: hidden settings, and a checkpoint of another family.
export function keptValues(values, fit) {
  const kept = {};
  for (const [key, value] of Object.entries(values || {})) {
    if (fit.hidden.has(key) || (key === "model" && fit.ids?.size && !fit.ids.has(value))) kept[key] = value;
  }
  return kept;
}
const shownValue = (all, key, value) => {
  const choice = (all?.settings || []).find((spec) => spec.key === key)?.choices?.find((found) => (found.id ?? found) === value);
  return String(choice?.label ?? choice ?? value);
};
function modelLines(all, fit, kept) {
  if (!fit.entry) return [];
  const labels = Object.fromEntries((all?.settings || []).map((spec) => [spec.key, spec.label]));
  const fixed = fit.entry.fixed.map((item) => `${item.label} ${item.value}`).join(", ");
  const unused = [...new Set([...fit.hidden, ...Object.keys(kept)])];
  const count = unused.length;
  return [
    el("p", { class: "muted", hook: "create.pack_model" }, [
      el("span", { text: `Model ${fit.entry.label} ` }),
      el("a", { href: "#/create/packs", text: "(change)" }),
    ]),
    fixed ? el("p", { class: "muted", hook: "create.pack_fixed", text: `Fixed: ${fixed}` }) : null,
    count
      ? el("details", { class: "pack-unused", hook: "create.pack_unused" }, [
          el("summary", { text: `${plural(count, "setting")} do${count === 1 ? "es" : ""} not apply to this model` }),
          ...unused.map((key) => el("p", { class: "muted", text: key in kept ? `${labels[key] || key}: ${shownValue(all, key, kept[key])}, kept for another model` : labels[key] || key })),
        ])
      : null,
  ];
}

function draw(pack, rows, state, away) {
  const all = settingsFor("run_pack");
  const models = Object.entries(section("pack_settings")?.body?.models || {}).map(([id]) => ({ id }));
  const fit = modelSettings(all, section("pack_settings")?.body, models.length ? chosenModel(models) : "none");
  const descriptors = fit.descriptors;
  const kept = keptValues(state.values, fit);
  const meta = metaOf(pack);
  const adjust = settingFields(descriptors, state.values, {
    changed: () => {
      if (adjust) state.values = { ...kept, ...adjust.read() };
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
    count,
    away ? el("p", { class: "muted", text: t("flow.away") }) : null,
    error,
    el("button", { type: "button", class: "primary wide", text: checkName(away), hook: "create.go", onclick: go }),
  );
}
