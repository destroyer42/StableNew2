// The Prompt packs card on Create, the packs screen and one pack's screen: its rows to pick, a row's words to change for this run, the run's
// settings and the job count. The rows and settings are the PC's catalog sections; the PC checks everything again.

import { refreshSection, section, settingsFor } from "../../core/catalog.js";
import { settingFields } from "../../core/controls.js";
import { closeSheet, el, sheet, show } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { ago } from "../../core/text.js";
import { MAX_JOBS, askRun, pcAway, queueLater } from "./run.js";

const LIMITS = { positive: 4000, negative: 2000 };
const NAMES = { positive: "Prompt", negative: "Negative prompt" };
const FILTER_ABOVE = 8; // packs listed before a filter box is offered
const choices = new Map(); // pack id -> {digest, rows: Set, edits: {row: {positive?, negative?}}, values}

const packs = () => section("packs")?.body?.packs || [];
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

// Create: one card like Clip lab's and Learning tests' (owner, 2026-11-29: the list buried them). Nothing until the PC
// has published its packs.
export function packsCard() {
  const count = packs().length;
  if (!count || !canQueue()) return null;
  return el("button", { type: "button", class: "wide pack-card", onclick: () => (location.hash = "#/create/packs") }, [
    el("span", { text: "Prompt packs" }),
    el("span", { class: "muted", text: String(count) }),
  ]);
}

// #/create/packs: every pack the PC offers, by name, with a filter when there are many.
export async function showPacks(view) {
  await loadScopes();
  if (!view.alive()) return;
  if (!canQueue()) return show("Prompt packs", true, el("p", { class: "muted", text: "This phone may not queue work on the PC." }));
  await refreshSection("packs");
  if (!view.alive()) return;
  const listed = packs();
  if (!listed.length) return show("Prompt packs", true, el("p", { class: "muted", text: "The PC has not published its packs yet." }));
  const buttons = listed.map((pack) =>
    el("button", { type: "button", class: "pack-open", onclick: () => (location.hash = `#/create/pack/${pack.id}`) }, [
      el("span", { class: "pack-name", text: pack.label }),
      el("span", { class: "muted", text: plural(pack.row_count, "row") }),
    ]),
  );
  const filter = el("input", { type: "search", placeholder: "Find a pack", "aria-label": "Find a pack" });
  filter.addEventListener("input", () => {
    const wanted = filter.value.trim().toLowerCase();
    listed.forEach((pack, index) => (buttons[index].hidden = !pack.label.toLowerCase().includes(wanted)));
  });
  show("Prompt packs", true, el("section", { class: "pack-list", "aria-label": "Packs" }, [
    listed.length > FILTER_ABOVE ? filter : null,
    ...buttons,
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
  const fresh = { digest: pack.digest, rows: new Set(), edits: {}, values: {} };
  choices.set(pack.id, fresh);
  return fresh;
}

// The run's settings say "as the desktop has it" where the shared form says "as the image has it".
function desktopWording(node) {
  for (const option of node.querySelectorAll("option")) {
    if (option.textContent === "As the image has it") option.textContent = "As the desktop has it";
  }
  for (const input of node.querySelectorAll("input[placeholder='As the image has it']")) {
    input.placeholder = "As the desktop has it";
  }
}

function editSheet(row, state, redraw) {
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
  const use = () => {
    const words = {};
    for (const name of Object.keys(NAMES)) {
      if (boxes[name].value.trim() !== row[name].trim()) words[name] = boxes[name].value;
    }
    if (words.positive !== undefined && !words.positive.trim()) {
      error.textContent = "The prompt cannot be empty.";
      return;
    }
    if (Object.keys(words).length) {
      state.edits[row.index] = words;
      state.rows.add(row.index);
    } else delete state.edits[row.index];
    closeSheet();
    redraw();
  };
  const reset = () => {
    delete state.edits[row.index];
    closeSheet();
    redraw();
  };
  sheet(
    el("h2", { text: `Row ${row.index}: words for this run` }),
    el("p", { class: "muted", text: "The pack file stays as it is." }),
    ...fields,
    keeps ? el("p", { class: "muted", text: `It keeps its ${keeps} as the pack has them.` }) : null,
    row.cut ? el("p", { class: "muted", text: "This row is too long to show whole; editing it replaces all of it." }) : null,
    error,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: "Cancel", onclick: closeSheet }),
      edit.positive !== undefined || edit.negative !== undefined
        ? el("button", { type: "button", text: "The pack's words", onclick: reset })
        : null,
      el("button", { type: "button", class: "primary", text: "Use for this run", onclick: use }),
    ]),
  );
}

function rowNode(row, state, changed, redraw) {
  const tick = el("input", { type: "checkbox", "aria-label": `Row ${row.index}` });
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
    onclick: () => editSheet(row, state, redraw),
  });
  editing.disabled = !row.known; // only the whole row can be edited
  return el("div", { class: `pack-row${edit ? " edited" : ""}` }, [
    tick,
    el("div", { class: "pack-row-body" }, [
      el("p", { class: "pack-row-text", text: `${row.index}. ${words || "(no words)"}` }),
      edit ? el("p", { class: "setting-from", text: "Your words, for this run only" }) : null,
      editing,
    ]),
  ]);
}

// What the owner asked for, as the request's params; ``problem`` says why it cannot be sent yet.
function paramsOf(state, adjust) {
  const rows = [...state.rows].sort((a, b) => a - b);
  if (!rows.length) return { problem: "Pick at least one row." };
  const params = { rows };
  const edits = Object.fromEntries(rows.filter((row) => state.edits[row]).map((row) => [String(row), state.edits[row]]));
  if (Object.keys(edits).length) params.row_edits = edits;
  const settings = adjust ? adjust.read() : {};
  if (Object.keys(settings).length) Object.assign(params, { settings, settings_version: adjust.version });
  const runs = settings.loop_count;
  if (runs && rows.length * runs > MAX_JOBS) return { problem: `At most ${MAX_JOBS} jobs at once: pick fewer rows or runs.` };
  return { params };
}

function countText(state, adjust) {
  const rows = state.rows.size;
  const runs = adjust?.read().loop_count;
  if (!rows) return "No rows picked.";
  if (!runs) return `${plural(rows, "row")} · batch runs as the desktop has them`;
  return `${plural(rows, "row")} × ${plural(runs, "batch run")} = ${plural(rows * runs, "job")}`;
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
  const away = await pcAway();
  if (!view.alive()) return;
  draw(pack, rowsOf(pack), stateOf(pack), away);
}

function draw(pack, rows, state, away) {
  const descriptors = settingsFor("run_pack");
  const adjust = settingFields(descriptors, state.values, {
    changed: () => {
      if (adjust) state.values = adjust.read();
      count.textContent = countText(state, adjust);
    },
    context: { action: "run_pack" },
  });
  if (adjust) desktopWording(adjust.node);
  const count = el("p", { class: "pack-count", "aria-live": "polite" });
  const changed = () => (count.textContent = countText(state, adjust));
  const redraw = () => draw(pack, rows, state, away);
  const error = el("p", { class: "error", role: "alert" });
  const pick = (all) => () => {
    state.rows = new Set(all ? rows.map((row) => row.index) : []);
    redraw();
  };
  const go = () => {
    const found = paramsOf(state, adjust);
    error.textContent = found.problem || "";
    if (found.problem) return;
    if (away) queueLater(pack, found.params);
    else askRun(pack, found.params, (refusal) => (error.textContent = refusal || ""), () => queueLater(pack, found.params));
  };
  const list = section("packs");
  const asOf = list?.received_at ? ` · updated ${ago(list.received_at, new Date().toISOString())}` : "";
  changed();
  show(
    pack.label,
    true,
    el("p", { class: "muted", text: `${plural(pack.row_count, "row")}${asOf}` }),
    pack.rows.length < pack.row_count
      ? el("p", { class: "muted", text: `The first ${pack.rows.length} rows can be run from the phone.` })
      : null,
    el("div", { class: "tools" }, [
      el("button", { type: "button", text: "All rows", onclick: pick(true) }),
      el("button", { type: "button", text: "No rows", onclick: pick(false) }),
    ]),
    el("div", { class: "pack-rows" }, rows.map((row) => rowNode(row, state, changed, redraw))),
    adjust ? el("div", { class: "pack-settings" }, [adjust.node]) : null,
    count,
    away ? el("p", { class: "muted", text: "The PC is away: it checks this when it is back and queues it with any warnings." }) : null,
    error,
    el("button", { type: "button", class: "primary wide", text: away ? "Queue when the PC is back" : "Check and queue", onclick: go }),
  );
}
