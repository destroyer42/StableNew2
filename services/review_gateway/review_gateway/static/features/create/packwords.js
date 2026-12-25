// PMF-5: a pack's own words for the chosen model: shown in its rows, used by a run and saved in the pack on the PC. The
// PC publishes them (sections pack_sections and pack_words/<pack>), checks a save again and writes it; words typed for a
// save stay on this phone until the PC has them.

import { idempotencyKey } from "../../core/api.js";
import { pcAway, sendRequest } from "../../core/ask.js";
import { refreshSection, refusalText, section } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { checkWithPc } from "../../core/flow.js";
import { LABELS, t } from "../../core/labels.js";
import { chosenModel, fitBody } from "./packfit.js";

const CONTROL = "pack_words_save";
const DRAFTS = "rg.section.pack-words"; // wiped with the PC's sections when the pairing ends
const KEEP_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_DRAFTS = 20;
const TRIES = 10;
const PARTS = { positive: "text", negative: "negative" }; // the phone's name of a part -> the pack's

const pageName = (pack, page) => (page === 1 ? `pack_words/${pack.id}` : `pack_words/${pack.id}/${page}`);
const listedOf = (pack) => {
  const found = section("pack_sections")?.body?.packs?.find((entry) => entry.id === pack.id);
  return found?.digest === pack.digest ? found : null;
};

// The chosen model for this pack: ``why`` says why nothing can be saved for it, "" when it can; null from an older PC.
export function wordsModel(pack) {
  if (!section("pack_sections")) return null;
  const models = fitBody()?.models || [];
  const id = models.length ? chosenModel(models) : "none";
  const label = models.find((model) => model.id === id)?.label || id;
  const listed = listedOf(pack);
  let why = "";
  if (id === "none") why = t("create.own.no_model");
  else if (!listed) why = t("create.own.not_here");
  else if (listed.basic === id) why = t("create.own.is_basic", { model: label });
  else if (!listed.families.includes(id)) why = t("create.own.not_offered", { model: label });
  return { id, label, why };
}

export async function refreshWords(pack, maxAge) {
  await refreshSection("pack_sections", maxAge);
  const pages = listedOf(pack)?.pages || 0;
  await Promise.all(Array.from({ length: pages }, (_, index) => refreshSection(pageName(pack, index + 1), maxAge)));
}

// The rows as the chosen model gets them; ``basic`` keeps the pack's basic wording and ``own`` what the row has itself.
export function withOwnWords(pack, rows) {
  const model = wordsModel(pack);
  const own = new Map();
  for (let page = 1; page <= (listedOf(pack)?.pages || 0); page += 1) {
    const body = section(pageName(pack, page))?.body;
    if (body?.digest !== pack.digest) {
      if (model && !model.why) model.why = t("create.own.not_here");
      continue;
    }
    for (const entry of body.entries) if (entry.family === model?.id) own.set(entry.row, entry);
  }
  return rows.map((row) => {
    const found = own.get(row.index) || {};
    const shown = { ...row, basic: { positive: row.positive, negative: row.negative }, own: found, model };
    for (const [name, part] of Object.entries(PARTS)) {
      if (found.fixed?.includes(part)) shown[name] = "";
      else if (part in found) shown[name] = found[part];
    }
    if (found.loras !== undefined) shown.loras = found.loras;
    if (found.embeddings !== undefined) shown.embeddings = found.embeddings;
    return shown;
  });
}

const isFixed = (row, name) => Boolean(row.own.fixed?.includes(PARTS[name]));
const hasOwn = (row, name) => PARTS[name] in row.own || isFixed(row, name);
export const hasOwnWords = (row) => Object.keys(PARTS).some((name) => hasOwn(row, name));
export const rowWords = (row) => (isFixed(row, "positive") ? t("create.own.on_pc") : row.positive);

// -- words typed for a save that the PC does not have yet ---------------------------------------------------------------

function drafts() {
  try {
    const found = JSON.parse(localStorage.getItem(DRAFTS) || "[]");
    return Array.isArray(found) ? found.filter((entry) => Date.now() - entry?.at < KEEP_MS) : [];
  } catch {
    return [];
  }
}
const keyOf = (pack, row) => `${pack.id}|${row.index}|${row.model?.id}`;
function keepDraft(pack, row, draft) {
  const key = keyOf(pack, row);
  const others = drafts().filter((entry) => entry.key !== key);
  try {
    localStorage.setItem(DRAFTS, JSON.stringify(draft ? [...others, { key, at: Date.now(), digest: pack.digest, ...draft }].slice(-MAX_DRAFTS) : others));
    return true;
  } catch {
    return false; // the words are still in the open sheet
  }
}
export const dropDraft = (pack, row) => keepDraft(pack, row, null);

// -- the row's sheet ----------------------------------------------------------------------------------------------------

// The own-words part of a row's sheet. ``boxes`` are its two text boxes; ``reopen(reason)`` opens the sheet again with the
// typed words, ``saved(digest)`` is told the pack's new fingerprint, ``reload(open)`` draws the pack as the PC has it
// now, with the row's sheet open again when ``open`` is given. Null from an older PC.
export function ownFields({ pack, row, boxes, say, reopen, saved, reload }) {
  const { model } = row;
  if (!model) return null;
  if (model.why) return { nodes: [el("p", { class: "muted", hook: "create.own_why", text: model.why })], save: null, drafted: false };
  const draft = drafts().find((entry) => entry.key === keyOf(pack, row));
  const ticks = {};
  const aside = {};
  const nodes = [];
  for (const name of Object.keys(PARTS)) {
    const box = boxes[name];
    const tick = el("input", { type: "checkbox", hook: `create.own_${name}` });
    tick.checked = draft?.own?.[name] ?? hasOwn(row, name);
    if (typeof draft?.words?.[name] === "string") box.value = draft.words[name];
    const lock = () => (box.readOnly = tick.checked && isFixed(row, name));
    lock();
    tick.addEventListener("change", () => {
      if (tick.checked) box.value = aside[name] ?? (hasOwn(row, name) ? row[name] : box.value);
      else {
        aside[name] = box.value;
        box.value = row.basic[name];
      }
      lock();
    });
    box.addEventListener("input", () => (tick.checked = true));
    ticks[name] = tick;
    const own = el("label", { class: "own-tick" }, [tick, el("span", { text: t(`create.own.${name}`, { model: model.label }) })]);
    nodes.push(name === Object.keys(PARTS)[0] ? helped(own, "prompts.pack.own_words") : own);
    if (isFixed(row, name)) nodes.push(el("p", { class: "muted", text: t("create.own.fixed") }));
  }
  if (draft) nodes.unshift(el("p", { class: "setting-from", hook: "create.own_draft", text: t(draft.digest === pack.digest ? "create.own.draft" : "create.own.draft_old") }));

  // What a save changes, or why there is nothing to send.
  const changes = () => {
    const params = {};
    const basic = [];
    for (const [name, part] of Object.entries(PARTS)) {
      if (!ticks[name].checked) {
        if (hasOwn(row, name)) basic.push(part);
      } else if (!isFixed(row, name) && row.own[part] !== boxes[name].value) params[part] = boxes[name].value;
    }
    if (params.text !== undefined && !params.text.trim()) return { problem: t("create.own.empty") };
    if (basic.length) params.use_basic = basic;
    return Object.keys(params).length ? { params } : { problem: t("create.own.no_change") };
  };

  const save = async (event) => {
    const button = event.currentTarget;
    const found = changes();
    say(found.problem || "");
    if (found.problem) return;
    const node = document.getElementById("sheet");
    keepDraft(pack, row, {
      own: Object.fromEntries(Object.entries(ticks).map(([name, tick]) => [name, tick.checked])),
      words: Object.fromEntries(Object.entries(boxes).map(([name, box]) => [name, box.value])),
    });
    button.disabled = true;
    const away = await pcAway();
    if (document.getElementById("sheet") !== node) return;
    button.disabled = false;
    if (away) return say(t("create.own.away"));
    await checkWithPc({
      title: t("create.own.save", { model: model.label }),
      params: { row: row.index, family: model.id, ...found.params },
      send: (body) => sendRequest({ control: CONTROL, target: { pack: pack.id, digest: pack.digest }, params: body, idempotency_key: idempotencyKey() }),
      back: () => reopen(""),
      lost: () => {
        reopen(t("create.own.away"));
        return true;
      },
      refused: (answer) => {
        const reason = refusal(answer);
        reopen(reason);
        if (answer.receipt?.detail === "source_changed") {
          const opened = document.getElementById("sheet");
          newer(pack).then((came) => came && document.getElementById("sheet") === opened && reload({ row: row.index, reason }));
        }
      },
      done: (_summary, receipt) => {
        dropDraft(pack, row);
        saved(receipt.result?.[CONTROL]?.digest);
        newer(pack).then((came) => came && reload());
        return { title: t("create.own.saved"), text: t("create.own.saved_text", { row: row.index, model: model.label }) };
      },
    });
  };
  return {
    nodes,
    drafted: Boolean(draft),
    save: el("button", { type: "button", hook: "create.own_save", text: t("create.own.save", { model: model.label }), onclick: save }),
  };
}

function refusal(answer) {
  const code = answer.receipt?.result?.[CONTROL]?.code || answer.receipt?.detail;
  const said = LABELS.create.own.refused[code];
  return said || `Could not save: ${refusalText({ ...answer, control: CONTROL })}`;
}

// Waits a little for the pack as the PC has it after a change; false when it has not come yet.
async function newer(pack) {
  for (let left = TRIES; left; left -= 1) {
    await Promise.all(["packs", `pack/${pack.id}`, "pack_sections"].map((name) => refreshSection(name, 0)));
    const now = section("packs")?.body?.packs?.find((entry) => entry.id === pack.id);
    if (!now) return false;
    if (now.digest !== pack.digest && section(`pack/${pack.id}`)?.body?.digest === now.digest && listedOf(now)) {
      await refreshWords(now, 0);
      return true;
    }
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
  return false;
}
