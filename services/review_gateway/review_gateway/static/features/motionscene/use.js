// "Use a movement": the saved movements, then the pictures, then one sheet with the box for an experimental run. The PC
// prepares the whole movement for the picture, says what it would queue, and queues it as one job.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { closeSheet, el, sheet, show } from "../../core/dom.js";
import { backButton, checkButton, checkWithPc, queueForLater, stepLine } from "../../core/flow.js";
import { actionCard } from "../../core/kit/card.js";
import { t } from "../../core/labels.js";
import { mediaUrl } from "../../core/media.js";
import { firstStartPage, startGrid } from "../../core/startpictures.js";
import { describe, offered, scenes, total } from "./model.js";

const ACTION = "motion_scene";
const note = (key, values) => el("p", { class: "muted", text: t(`motionscene.${key}`, values) });
const title = () => t("motionscene.use");

export const useCard = () =>
  offered()
    ? {
        id: "motionscene",
        order: 74,
        hook: "create.scenes",
        title: title(),
        summary: t("motionscene.summary"),
        reason: scenes().length ? "" : t("motionscene.none"),
        open: () => (location.hash = "#/create/scenes"),
      }
    : null;

export function showScenes() {
  const listed = scenes();
  if (!offered() || !listed.length) return show(title(), true, note("none"));
  show(
    title(),
    true,
    note("pick_movement"),
    el("div", { class: "motionscene-list", hook: "motionscene.list" },
      listed.map((scene) =>
        actionCard({
          title: scene.name,
          summary: describe(scene),
          reason: scene.why || "",
          hook: `motionscene.scene-${scene.id}`,
          open: () => (location.hash = `#/create/scene/${scene.id}`),
        }),
      ),
    ),
    total() > listed.length ? note("not_all", { shown: listed.length, total: total() }) : null,
  );
}

export async function showPictures(id, view) {
  const scene = scenes().find((one) => one.id === id);
  if (!offered() || !scene) return show(title(), true, note("gone"));
  show(scene.name, true, note("looking"));
  let page;
  try {
    page = await firstStartPage("image");
  } catch {
    return view.alive() && show(scene.name, true, note("offline"));
  }
  if (!view.alive()) return;
  const tile = (item, index) =>
    el(
      "button",
      { type: "button", class: "clip-pick", "data-hook": "start.pick", "aria-label": t("motionscene.picture", { n: index + 1 }), onclick: () => setUp(scene, item) },
      [el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" })],
    );
  show(scene.name, true, note(page.items.length || page.next ? "pick_picture" : "no_pictures"), ...startGrid("image", page, tile));
}

function setUp(scene, item, agreed = false, problem = "") {
  const box = el("input", { type: "checkbox", hook: "motionscene.consent" });
  box.checked = agreed;
  const error = el("p", { class: "error", role: "alert", text: problem });
  box.addEventListener("change", () => (error.textContent = ""));
  const go = () => (box.checked ? check(scene, item) : void (error.textContent = t("motionscene.consent_needed")));
  sheet(
    el("div", { class: "from-head" }, [el("img", { src: mediaUrl(item, "thumb"), alt: "" }), el("h2", { text: title() })]),
    stepLine(0),
    el("p", { text: scene.name }),
    el("p", { class: "muted", text: describe(scene) }),
    el("label", { class: "motionscene-consent" }, [box, el("span", { text: t("motionscene.consent") })]),
    error,
    el("div", { class: "sheet-actions" }, [backButton(closeSheet), checkButton(go)]),
  );
}

function check(scene, item) {
  const request = { action: ACTION, library_id: item.library_id, sha256: item.sha256 };
  const params = { settings: { scene: scene.id, experimental: true } };
  return checkWithPc({
    title: title(),
    params,
    probe: true,
    slow: t("motionscene.lining_up"),
    send: (step) => sendRequest({ ...request, params: step, idempotency_key: idempotencyKey() }),
    later: () => queueForLater(request, params),
    back: () => setUp(scene, item, true),
    refused: (answer) => setUp(scene, item, true, t("motionscene.refused", { why: refusalText(answer) })),
    done: () => ({ title: title(), text: t("motionscene.queued") }),
  });
}
