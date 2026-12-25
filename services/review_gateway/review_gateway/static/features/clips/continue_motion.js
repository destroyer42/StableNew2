// STORY-MIX-2: the Continue sheet's choice of kind. Prompt-driven is the sheet as it always was. Motion-driven follows a
// movement of the PC's Motion Library: which one, where to start in it and how long. The choice is drawn only from the
// PC's own prepare answer, so an older PC is never asked for one. Strength controls stay at the PC's tested defaults.

import { refreshSection, section } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { field } from "../../core/parts.js";
import { chipRow } from "./form.js";

const DIGEST = /^[0-9a-f]{64}$/;
// Continuing keeps the person in the video, so a drawn stick figure (a ready-made movement) is not offered here.
const movements = () => (section("motions")?.body?.motions || []).filter((one) => !one.id.startsWith("ready_"));
const posterUrl = (digest) => (DIGEST.test(digest || "") ? `/motion-media/${digest}` : "");

// ``changed(motion)`` runs when the sheet's kind is drawn or chosen.
export function kindPicker(changed) {
  let picked = null; // {id, sha256} as the owner saw it: a movement changed since is refused, not swapped
  const kinds = chipRow(t("clips.kind"), () => draw());
  const lines = el("div", { hook: "clips.kind-lines" }, ["clips.line_prompt", "clips.line_motion"].map((key) => el("p", { class: "muted", text: t(key) })));
  const note = el("p", { class: "muted", hook: "clips.kind-note" });
  const list = el("div", { class: "follow-movements", role: "group", "aria-label": t("clips.movement"), hook: "clips.movements" });
  const about = el("p", { class: "muted" });
  const start = el("input", { type: "number", inputmode: "decimal", min: "0", step: "0.1", "aria-label": t("clips.movement_start"), hook: "clips.movement-start" });
  start.value = "0";
  const length = chipRow(t("clips.movement_length"), () => {});
  const choice = el("div", { hook: "clips.kind" }, [field(t("clips.kind"), kinds.node), lines]);
  const details = el("div", {}, [
    helped(field(t("clips.movement"), list, about), "motion.movement"),
    helped(field(t("clips.movement_start"), start), "motion.start"),
    el("div", { hook: "clips.movement-length" }, [helped(field(t("clips.length"), length.node), "motion.length")]),
  ]);
  const node = el("div", {}, [choice, note, details]);
  node.hidden = true;
  const motion = () => kinds.value() === "motion";

  const draw = () => {
    const found = movements();
    list.replaceChildren(
      ...found.map((movement) => {
        const poster = posterUrl(movement.poster);
        const button = el("button", {
          type: "button",
          class: "follow-movement",
          "aria-pressed": String(movement.id === picked?.id),
          "aria-label": movement.name,
          onclick: () => {
            picked = { id: movement.id, sha256: movement.sha256 };
            draw();
          },
        });
        button.append(...[poster ? el("img", { src: poster, alt: "", draggable: "false" }) : null, el("span", { text: movement.name })].filter(Boolean));
        return button;
      }),
    );
    const chosen = found.find((movement) => movement.id === picked?.id);
    about.textContent = !found.length
      ? t("clips.no_movements")
      : chosen?.seconds
        ? t("clips.movement_seconds", { name: chosen.name, seconds: chosen.seconds.toFixed(1) })
        : "";
    details.hidden = !motion();
    changed(motion());
  };

  // ``found``: the prepare answer's settings by key.
  const offer = (found) => {
    if (!found.kind) return; // an older PC: the sheet is as before
    node.hidden = false;
    note.textContent = found.kind.help || "";
    note.hidden = !note.textContent;
    const choices = found.kind.choices || [];
    choice.hidden = !choices.some((each) => each.id === "motion");
    if (choice.hidden) {
      details.hidden = true;
      return;
    }
    kinds.fill(choices.map((each) => [each.id, each.label]));
    length.fill((found.driver_frames?.choices || []).map((each) => [each.id, each.label]));
    length.set(found.driver_frames?.default);
    draw();
    refreshSection("motions").then(draw);
  };

  // What a motion-driven ask sends; nothing for a prompt-driven one, which is asked as it always was.
  const settings = () => {
    if (!motion()) return { settings: {} };
    if (!picked) return { problem: t("clips.choose_movement") };
    const from = Number(start.value || 0);
    if (!(from >= 0)) return { problem: t("clips.bad_start") };
    return {
      settings: {
        kind: "motion",
        motion_asset: picked.id,
        motion_sha256: picked.sha256,
        driver_start: Math.round(from * 1000) / 1000,
        driver_frames: length.value(),
      },
    };
  };

  return { node, offer, motion, settings };
}
