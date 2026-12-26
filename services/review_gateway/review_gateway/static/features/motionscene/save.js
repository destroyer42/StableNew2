// "Save this movement": a name, then the PC's own summary of the row, then Save. The PC copies the clips it needs into
// its Motion Library; it queues nothing.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { refreshSection, refusalText } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { draftId, dropDraft, keepText } from "../../core/drafts.js";
import { checkButton, checkWithPc, goButton, queueForLater, stepLine } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { NAME, offered } from "./model.js";

const CONTROL = "motion_scene_save";
const MAX_NAME = 120;
const PLACES = new Set(["continue", "storyboard"]); // a clip's Continue sheet, and More on the review screen

export const saveButton = ({ item, place }) =>
  item.kind === "video" && PLACES.has(place) && offered()
    ? el("div", { class: "motionscene-open" }, [
        el("button", { type: "button", text: t("motionscene.save"), hook: "motionscene.save", onclick: () => nameSheet(item) }),
      ])
    : null;

function nameSheet(item, typed = "", problem = "") {
  const name = el("input", { type: "text", maxlength: String(MAX_NAME), autocomplete: "off", hook: "motionscene.name" });
  name.value = typed;
  const error = el("p", { class: "error", role: "alert", text: problem });
  name.addEventListener("input", () => (error.textContent = ""));
  const kept = keepText(draftId(item, "motionscene"), { name }, { base: { name: "" } });
  const go = () => {
    const wanted = name.value.replace(/\s+/g, " ").trim();
    if (!wanted) return void (error.textContent = t("motionscene.name_needed"));
    check(item, wanted);
  };
  sheet(
    el("h2", { text: t("motionscene.save") }),
    stepLine(0, { outcome: t("flow.save") }),
    el("p", { class: "muted", text: t("motionscene.save_intro") }),
    kept.line,
    el("label", { class: "motionscene-field" }, [el("span", { text: t("motionscene.name") }), name]),
    error,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: t("core.close"), onclick: closeSheet, hook: "motionscene.close" }),
      checkButton(go),
    ]),
  );
}

function check(item, name) {
  const request = { control: CONTROL, target: { item: { library_id: item.library_id, sha256: item.sha256 } } };
  const params = { name };
  return checkWithPc({
    title: t("motionscene.save"),
    params,
    probe: true,
    slow: t("motionscene.copying"),
    send: (step) => sendRequest({ ...request, params: step, idempotency_key: idempotencyKey() }),
    later: () => (dropDraft(draftId(item, "motionscene")), queueForLater(request, params)),
    back: () => nameSheet(item, name),
    refused: (answer) => nameSheet(item, name, t("motionscene.refused", { why: refusalText(answer) })),
    done: (summary, receipt) => {
      dropDraft(draftId(item, "motionscene"));
      void refreshSection(NAME, 0);
      const use = () => {
        closeSheet();
        location.hash = "#/create/scenes";
      };
      return {
        title: t("motionscene.save"),
        text: t("motionscene.saved", { name: receipt?.result?.[CONTROL]?.name || name }),
        buttons: [goButton(t("motionscene.use_now"), use)],
      };
    },
  });
}
