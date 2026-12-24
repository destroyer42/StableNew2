// The PC's recipes as this phone keeps them (the "recipes" catalog section, and its pages recipes/<n>), the forms of
// their editor ("recipe_forms"), and asking the PC to save or delete
// one. A recipe is the PC's: an image recipe is a Custom profile of the desktop's model picker, a clip recipe sits
// beside them. The phone only shows, fills forms from and asks; the PC checks every value again.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { recipesEditable, refreshSection, refusalText, section, settingsFor } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { stepLine } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { QUEUE_KEY, changeList, flush } from "../../core/outbox.js";
import { readSetting, writeSetting } from "../../core/settings.js";

// What a screen calls each form a recipe can be for (the PC's names).
export const FORMS = {
  another_model: "Rework",
  aspect_ratio: "Make it larger",
  prompt_edit_rework: "Edit prompt (rework)",
  fix_face: "Fix face",
  fix_hands: "Fix hands",
  fix_both: "Fix face and hands",
  txt2img: "New pictures",
  prompt_edit: "Edit prompt",
  run_pack: "Run a pack",
  make_video: "Make a clip",
  rerun_clip: "Again with changes",
  continue_clip: "Continue clip",
};
const CLIP_FORMS = new Set(["make_video", "rerun_clip", "continue_clip"]);
export const isClipForm = (target) => CLIP_FORMS.has(target);
// The recipe form behind a sheet. "Make N clips" (PB-2) has Make a clip's fields, so it takes and saves that form's
// recipes; the sheet keeps its own name for "form:apply".
export const recipeForm = (sheet) => (sheet === "clip_batch" ? "make_video" : sheet);
// Never saved: a tick is given for one ask, and a moment belongs to one clip.
const NEVER = new Set(["frame_s"]);

export const editable = recipesEditable;

// More › Recipes shows one kind at a time; the tab last used is kept on this phone.
const TAB = "rg.recipes.tab";
export const tabOf = (recipe) => (recipe.kind === "clip" ? "clips" : "images");
export const keptTab = () => readSetting(TAB, "");
export const keepTab = (tab) => writeSetting(TAB, tab);
export const orderRevision = () => section("recipes")?.body?.order_revision || 0;
export const isRecipeList = (name) => name === "recipes" || String(name).startsWith("recipes/");
export const formFor = (target) => (section("recipe_forms")?.body?.forms || []).find((form) => form.target === target) || null;
const pageCount = () => section("recipes")?.body?.pages || 1;
const pageNames = () => Array.from({ length: pageCount() - 1 }, (_, n) => `recipes/${n + 1}`);

// In the PC's order. A recipe moving between pages while they are read is listed once.
export const allRecipes = () => {
  const found = new Map();
  for (const name of ["recipes", ...pageNames()]) {
    const listed = section(name)?.body?.recipes;
    for (const recipe of Array.isArray(listed) ? listed : []) if (!found.has(recipe.id)) found.set(recipe.id, recipe);
  }
  return [...found.values()];
};
export const recipeById = (id) => allRecipes().find((recipe) => recipe.id === id) || null;

// ``order``: the order revision waited for, so that its pages are read again even when just read.
// ``old``: how old this phone's copy may be before it is read again (RC-4: a picker being opened allows 10 s).
export async function sync(now = false, order = 0, old = 60000) {
  const before = section("recipes")?.revision;
  await refreshSection("recipes", now ? 0 : old);
  if (!editable()) return;
  const age = now || order > orderRevision() || section("recipes")?.revision !== before ? 0 : old;
  await Promise.all(["recipe_forms", "recipe_extras", ...pageNames()].map((name) => refreshSection(name, age)));
}

const folded = (name) => String(name).replace(/\s+/g, " ").trim().toLowerCase();
export const sameName = (one, other) => folded(one) === folded(other);

// The PC sends its recipes on a sync cycle after it applied a save or delete, so the first look may still find the
// list from before. Look again a few times until it shows ``result``; each change is "catalog:changed", which the
// forms' Recipes lists are drawn again on. Nothing waits for it.
const FOLLOW_MS = 2500;
const FOLLOW_TRIES = 16; // 40 s: an older PC sends its recipes at most every 30 s
export const extrasShown = (result) => {
  const held = section("recipe_extras")?.body?.recipes?.[result.recipe.id];
  return Boolean(held && held.revision >= result.recipe.revision && held.favorite === result.favorite);
};
const showsResult = (control, result) => {
  const id = result?.recipe?.id;
  if (!id) return true;
  if (control === "recipe_extras" && !extrasShown(result)) return false; // a favorite changes no revision
  const found = recipeById(id);
  return control === "recipe_delete" ? !found : Boolean(found && found.revision >= result.recipe.revision);
};
async function follow(control, result) {
  for (let tried = 0; tried < FOLLOW_TRIES && !showsResult(control, result); tried += 1) {
    await new Promise((resolve) => setTimeout(resolve, FOLLOW_MS));
    await sync(true);
  }
}

// A checkpoint as the PC compares it: before any "[hash]", its last part, without the weights extension.
export const modelKey = (name) =>
  String(name || "")
    .split(" [")[0]
    .trim()
    .split(/[\\/]/)
    .pop()
    .replace(/\.(safetensors|ckpt|pt|pth|gguf|bin)$/i, "")
    .toLowerCase();

// The recipes that can fill ``target``'s form: for a picture, those of its model (all of them when it names none).
export function recipesFor(target, item) {
  const model = item && item.kind !== "video" ? modelKey(item.display?.model) : "";
  return allRecipes().filter(
    (recipe) =>
      Array.isArray(recipe.applies) &&
      recipe.applies.includes(target) &&
      (recipe.kind === "clip" || !model || !recipe.model_label || modelKey(recipe.model_label) === model),
  );
}

// RECIPES-3 RC-4: the clip recipes made for other clip forms, which can fill ``target``'s form too: what fits is
// filled and the rest is said. ``own`` are the ones already listed for it.
export const otherClipRecipes = (target, own) =>
  isClipForm(target) ? allRecipes().filter((recipe) => recipe.kind === "clip" && !own.some((one) => one.id === recipe.id)) : [];

export const forLine = (recipe) =>
  [FORMS[recipe.target] || recipe.target, recipe.model_label, recipe.source === "desktop" ? "from the PC" : ""]
    .filter(Boolean)
    .join(" · ");

// The values as their form's labels say them: "Denoise 0.45 · Steps 30". ``descriptors`` are the form's, when drawn.
export function valuesLine(target, values, descriptors) {
  const specs = [...((descriptors || settingsFor(target))?.settings || []), ...(formFor(target)?.settings || [])];
  const label = (key) => specs.find((spec) => spec.key === key)?.label || key.replace(/_/g, " ");
  const shown = (value) => (value === true ? "on" : value === false ? "off" : String(value));
  return Object.entries(values || {})
    .map(([key, value]) => `${label(key)} ${shown(value).slice(0, 40)}`)
    .join(" · ");
}

// What a form holds now, for saving: a tick never.
export const saveable = (values) => Object.fromEntries(Object.entries(values || {}).filter(([key]) => !NEVER.has(key)));

const button = (text, onclick, primary = false) =>
  el("button", { type: "button", class: primary ? "primary" : "", text, onclick });

// The one request flow (core/flow.js) drawn into ``place`` under the form instead of a sheet, so the form stays: the
// PC's summary, then the button that confirms it. ``done(result)`` after the PC applied it. With no answer the request
// can be left for the PC (a ``queue`` step in the outbox).
// RC-4: ``refused(code)`` may answer a refusal with buttons (an array of nodes), as the editor does for a recipe that
// changed or was deleted on the PC; without it, or when it returns nothing, the refusal is only said.
// ``confirming()`` runs as the confirm is sent (the editor then ignores the list changing under its own save).
export async function askPc(place, { control, target, params, confirmText, done, later = true, refused = () => null, confirming = () => {} }) {
  const steps = () => stepLine(1, { outcome: confirmText });
  const status = el("p", { class: "muted", text: t("flow.asking") });
  place.replaceChildren(steps(), status);
  const alive = () => document.body.contains(place);
  // A saved recipe's tab is the one Recipes opens on next (a save under a request form never opens the recipe).
  const keep = () => control === "recipe_save" && keepTab(isClipForm(params.for) ? "clips" : "images");
  const leave = () => {
    keep();
    changeList(QUEUE_KEY, (list) => [
      ...list,
      { control, target, params: { step: "queue", ...params }, idempotency_key: idempotencyKey() },
    ]);
    flush();
    place.replaceChildren(el("p", { class: "muted", text: "Saved here; the PC does it when it is back." }));
  };
  const exchange = async (body) => {
    const { record_id: recordId } = await sendRequest({ control, target, params: body, idempotency_key: idempotencyKey() });
    const timer = later && body.step === "prepare" && setTimeout(() => alive() && place.append(button(t("flow.later"), leave)), 10000);
    const answer = await waitFor(recordId, alive);
    clearTimeout(timer);
    return { recordId, answer };
  };
  try {
    const { recordId, answer } = await exchange({ step: "prepare", ...params });
    if (!answer || !alive()) return;
    if (answer.state === "pending") return status.replaceChildren(t("flow.silent"));
    const summary = answer.receipt?.action_summary;
    if (answer.state !== "applied" || !summary) {
      const text = `Not possible: ${refusalText(answer)}`;
      return place.replaceChildren(el("p", { class: "error", text }), ...(refused(answer.receipt?.detail) || []));
    }
    const go = button(confirmText, async (event) => {
      event.currentTarget.disabled = true;
      confirming();
      const confirmed = await exchange({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision });
      if (!alive() || !confirmed.answer) return;
      const result = confirmed.answer.receipt?.result?.[control];
      if (confirmed.answer.state !== "applied" || !result) {
        return place.replaceChildren(
          el("p", { class: "error", text: `Not done: ${refusalText(confirmed.answer)}` }),
          ...(refused(confirmed.answer.receipt?.detail) || []),
        );
      }
      await sync(true);
      keep();
      done(result);
      void follow(control, result);
    }, true);
    go.dataset.hook = "flow.go";
    if (control === "recipe_delete") go.className = "kit-button kit-delete"; // PHONE-UX-06: a delete confirm is red
    place.replaceChildren(steps(), ...summaryView(summary).filter(Boolean), el("div", { class: "sheet-actions" }, [go]));
  } catch (error) {
    if (alive()) place.replaceChildren(el("p", { class: "error", text: t("flow.not_sent", { code: error.code || t("flow.no_connection") }) }));
  }
}
