// The sheet around a clip form (PHONE-CONTROL W5), shared by Make a clip, Continue and Again with changes.

import { applyReport, NO_FIELD } from "../../core/applied.js";
import { bus } from "../../core/bus.js";
import { settingsFor } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { draftId, draftLine, keepDraft, keepText } from "../../core/drafts.js";
import { checkButton } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { slots } from "../../core/slots.js";
import { askClip } from "./ask.js";

// The boxes of words of a form, by their labels: what is kept of it across a reload (core/drafts.js). The motion lines
// of a batch are kept by features/clips/lines.js.
function textBoxes(fields) {
  const boxes = {};
  for (const node of fields.filter(Boolean)) {
    for (const box of node.querySelectorAll('textarea, input[type="text"], input:not([type])')) {
      const name = box.getAttribute("aria-label");
      if (name && !box.closest(".motion-lines")) boxes[name] ??= box;
    }
  }
  return boxes;
}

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
// stand in for the one picture's. A "form:apply" with ``asked`` (a refused request) fills the form with all it asked
// for, ``tries`` its variants and ``restore`` what a recipe does not hold.
export function frame(item, action, title, fields, read, fill = {}, hooks = {}) {
  const { values = () => ({}), apply = () => {}, shown = () => {}, context = {}, restore = () => {}, tries = null } = hooks;
  const ask = hooks.ask || ((params, back) => askClip(item, action, params, back));
  const error = el("p", { class: "error", role: "alert", hook: "clips.problem" });
  const said = el("p", { class: "muted setting-from", role: "status", hook: "clips.suggested" });
  said.hidden = true;
  let recipe = null;
  let suggestion = ""; // as core/controls.js keeps it: every later fill replaces it
  // PHONE-TRY-AGAIN-FORM: the form as it was sent. What it cannot set is said, never left out quietly.
  const refill = ({ settings, text, variants, recipe: named, assist }) => {
    const wanted = { ...settings, ...(text && !settings?.motion ? { motion: text } : {}) };
    const report = applyReport();
    apply(wanted, report, true);
    restore(wanted, report);
    report.rest(wanted);
    if (variants && !tries?.set(variants)) report.skip("variants", NO_FIELD);
    recipe = named || null;
    suggestion = assist?.suggestion_id || "";
    said.textContent = suggestedLine({ filled: [], skipped: report.skipped });
    said.hidden = !said.textContent;
  };
  const applied = ({ target, values: wanted = {}, recipe: named, suggestion: from, name = "", asked }) => {
    if (!fields[0].isConnected) return bus.off("form:apply", applied);
    if (target !== action) return;
    touched();
    queueMicrotask(() => typed?.save()); // words a recipe or a suggestion set, not typed
    if (asked) return refill(asked);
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
  // ``id``: the picture's or clip's own; a form about many is named by ``hooks.draft``.
  const id = item ? draftId(item, action) : "";
  const textId = id || hooks.draft;
  const typed = textId ? keepText(textId, textBoxes(fields)) : null;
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
  const show = (refusal, reset) => {
    error.textContent = refusal ? refusal.text : "";
    const descriptors = settingsFor(action) || { target: action };
    const tools = slots.render("form.tools", { item, action, target: action, descriptors, read: values, ...context });
    sheet(
      el("h2", { text: title }),
      reset ? draftLine(reset) : typed?.line,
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
  // AWE-11: once something in the form was changed, the form itself is kept for this item (core/drafts.js): a tap
  // beside the sheet or Back does not cost it. ``again(reset)`` shows the same fields; "form:apply" is listened for
  // anew, because ``applied`` stops listening when it finds the sheet gone.
  const again = (reset) => {
    bus.off("form:apply", applied);
    bus.on("form:apply", applied);
    show(undefined, reset);
  };
  function touched(event) {
    if (id && (event?.type !== "click" || event.target.closest?.("[aria-pressed]"))) keepDraft(id, again);
  }
  for (const node of id ? fields.filter(Boolean) : []) {
    for (const name of ["input", "change", "click"]) node.addEventListener(name, touched);
  }
  show();
}
