// NAME-INFO: the lines "More info" shows for one item, and for each side of a compare. The PC says how the item was
// made (item.info); an item published without that shows what it already has. The lines are drawn as text.
// MORE-INFO-2: when the PC says it takes "item_settings", opening the panel asks it once for the item's full prompt
// and settings, read from the job that made it; each prompt gets Copy, and the settings can be saved as a recipe.
// An older PC or gateway, or a phone that may not queue, shows the panel as before.

import { api, idempotencyKey } from "../../core/api.js";
import { pcAway, sendRequest, waitFor } from "../../core/ask.js";
import { el } from "../../core/dom.js";
import { reviewLists } from "../../core/lists.js";
import { mediaUrl } from "../../core/media.js";
import { canQueue } from "../../core/session.js";

function lines(item) {
  const info = item.info || {};
  const display = item.display || {};
  const batch = item.batch || {};
  const cell = batch.cell || {};
  const full = info.model_name || display.model || display.workflow || cell.model || "";
  const model = info.model && full && info.model !== full ? `${info.model} (${full})` : full || info.model;
  const prompt = [
    info.prompt_number ? `prompt ${info.prompt_number}` : "",
    info.variant ? `variation ${info.variant}` : "",
  ];
  const made = info.made_at || item.created_at;
  return [
    ["Path", info.stage_path],
    ["Model", model],
    ["Prompt pack", info.pack || cell.pack],
    ["Prompt", prompt.filter(Boolean).join(", ")],
    ["Made", made ? new Date(made).toLocaleString() : ""],
    ["Seed", info.seed || display.seed],
    ["Batch", info.batch || batch.name],
    ["Options from the phone", info.phone_settings],
    ["Sound", info.has_sound ? "♪ Yes" : ""],
    ["Duration", item.duration_s ? `${item.duration_s} s` : ""],
    ["File", info.file_name],
  ].filter(([, value]) => value);
}

// -- MORE-INFO-2: the full prompt and the settings used ---------------------------------------------------------------------

const MAX_KEPT = 40;
const kept = new Map(); // the PC's answers this session, by the item's digest: the job behind a file never changes
const COPIED_MS = 1500;

export const settingsClaimed = () => reviewLists()?.body?.item_settings === true;

// Copy: the clipboard where the page may write it (the gateway is served over TLS), else the text is selected and the
// browser's own copy is asked for.
async function copy(text, box, button) {
  let done = false;
  try {
    await navigator.clipboard.writeText(text);
    done = true;
  } catch {
    const range = document.createRange();
    range.selectNodeContents(box);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    try {
      done = document.execCommand("copy");
    } catch {
      done = false;
    }
  }
  button.textContent = done ? "Copied" : "Selected";
  setTimeout(() => (button.textContent = "Copy"), COPIED_MS);
}

function words(label, text) {
  if (!text) return null;
  const box = el("p", { class: "fullinfo-text", text });
  const button = el("button", { type: "button", class: "fullinfo-copy", text: "Copy", "aria-label": `Copy ${label}` });
  button.onclick = () => copy(text, box, button);
  return el("div", { class: "fullinfo-words" }, [el("p", { class: "fullinfo-label" }, [el("span", { text: label }), button]), box]);
}

const row = (name, value) => (value === undefined || value === null || value === "" ? null : el("p", { text: `${name}: ${value}` }));
const weights = (entry) => [entry.high, entry.low].filter((value) => value !== undefined).join(" / ");

function clipNodes(found) {
  const engine = [found.engine, found.workflow && found.engine ? `(${found.workflow}${found.version ? ` v${found.version}` : ""})` : found.workflow];
  const length = [
    found.seconds ? `${found.seconds} s` : "",
    found.frames ? `${found.frames} frames` : "",
    found.fps ? `at ${found.fps} fps` : "",
  ].filter(Boolean);
  const helpers = (found.helpers || []).map((entry) => (weights(entry) ? `${entry.name} ${weights(entry)}` : entry.name));
  return [
    row("Engine", engine.filter(Boolean).join(" ")),
    words("Scene words", found.prompt),
    words("Motion words", found.motion),
    words("Negative prompt", found.negative),
    ...(found.shots || []).map((shot) => words(`Shot ${shot.index + 1}`, shot.prompt)),
    row("Length", length.join(" ")),
    row("Seed", found.seed),
    row("Helpers", helpers.join(", ")),
    row("Start picture", found.source),
    row("Steps", found.steps),
    row("CFG", found.cfg),
  ];
}

function imageNodes(found) {
  const loras = (found.loras || []).map((entry) => (entry.weight !== undefined ? `${entry.name} ${entry.weight}` : entry.name));
  return [
    row("Checkpoint", found.model),
    row("Sampler", [found.sampler, found.scheduler].filter(Boolean).join(" · ")),
    row("Steps", found.steps),
    row("CFG", found.cfg),
    row("Size", found.width && found.height ? `${found.width} × ${found.height}` : ""),
    row("Seed", found.seed),
    row("Denoise", found.denoise),
    row("LoRAs", loras.join(", ")),
    row("Stages", (found.stages || []).join(" → ")),
    words("Prompt", found.prompt),
    words("Negative prompt", found.negative),
    words("Global prompt added", found.global_prompt),
    words("Global negative added", found.global_negative),
  ];
}

function settingsNodes(item, found, slots) {
  const recipe = found.recipe && slots ? slots.render("info.recipe", { item, target: found.recipe.for, values: found.recipe.values }) : [];
  return [
    el("h3", { text: "Settings used" }),
    ...(found.kind === "clip" ? clipNodes(found) : imageNodes(found)),
    ...recipe,
  ];
}

const said = (text) => [el("p", { class: "muted", text })];

// What the PC answers for one item: {found} or {text}; nothing is queued, and an ask is never left waiting for the PC.
async function ask(item, alive) {
  if (kept.has(item.sha256)) return kept.get(item.sha256);
  if (await pcAway()) return { text: "The full prompt and the settings used appear here when the PC is back." };
  try {
    const { record_id: recordId } = await sendRequest({
      control: "item_settings",
      target: { item: { library_id: item.library_id, sha256: item.sha256 } },
      params: { step: "prepare" },
      idempotency_key: idempotencyKey(),
    });
    const answer = await waitFor(recordId, alive);
    if (!answer) {
      await api(`/api/actions/${recordId}/cancel`, {}).catch(() => null);
      return null;
    }
    if (answer.state === "pending") return { text: "The PC has not answered. Open More info again later." };
    const result = answer.receipt?.result?.item_settings;
    const known = answer.state === "applied" && result?.kind ? { found: result } : null;
    const told = known || { text: result?.code ? "The PC has no record of how this was made." : "The PC could not read how this was made." };
    if (kept.size >= MAX_KEPT) kept.delete(kept.keys().next().value);
    kept.set(item.sha256, told);
    return told;
  } catch (error) {
    if (error.status === 429) return { text: "Too many requests from this phone for now." };
    return { text: "The full prompt and the settings used appear here when the PC is back." };
  }
}

// One side's block: filled the first time the panel is shown.
function settingsBlock(item, slots) {
  if (!item?.library_id || !item.sha256 || !settingsClaimed() || !canQueue()) return null;
  const block = el("div", { class: "fullinfo" });
  let asked = false;
  block.load = async () => {
    if (asked) return;
    asked = true;
    block.replaceChildren(...said("Reading the full prompt and the settings used from the PC…"));
    const told = await ask(item, () => block.isConnected);
    if (!told) {
      asked = false; // the panel was closed before the PC answered: ask again next time
      return block.replaceChildren();
    }
    block.replaceChildren(...(told.found ? settingsNodes(item, told.found, slots) : said(told.text)));
  };
  return block;
}

// NAME-INFO: "More info" for one item, or for both sides of a compare (the lines come from above).
export function infoPanel(item, other, slots = null) {
  const sides = other ? [["Original", other], [other.desk ? "Reprocess" : "Rework", item]] : [["", item]];
  const blocks = [];
  const about = ([heading, side]) => {
    const prompt = side.display && side.display.prompt_excerpt;
    const block = settingsBlock(side, slots);
    if (block) blocks.push(block);
    return [
      heading ? el("h2", { text: heading }) : null,
      ...lines(side).map(([name, value]) => el("p", { text: `${name}: ${value}` })),
      prompt ? el("p", { text: `Prompt text: ${prompt}` }) : null,
      block,
      el("a", { href: mediaUrl(side, "original"), target: "_blank", rel: "noopener", text: side.kind === "video" ? "Open original" : "Open full size", hook: "info.original" }),
    ];
  };
  const panel = el("div", { class: "info moreinfo", hidden: "", hook: "info.panel" }, [
    ...sides.flatMap(about),
    item.kind === "image" ? el("p", { class: "muted", text: "Double-tap the picture for full resolution." }) : null,
  ]);
  if (blocks.length) {
    // The screens that hold the panel only show and hide it; it asks the PC when it is shown.
    const shown = () => !panel.hidden && blocks.forEach((block) => block.load());
    new MutationObserver(shown).observe(panel, { attributes: true, attributeFilter: ["hidden"] });
  }
  return panel;
}
