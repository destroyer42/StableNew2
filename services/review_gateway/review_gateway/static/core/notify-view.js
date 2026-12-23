// PHONE-NOTIFY: the switch "Notifications on this phone" under Settings.

import { el } from "./dom.js";
import { segmented } from "./kit/segmented.js";
import { t } from "./labels.js";
import { notifyState, turnOff, turnOn } from "./notify.js";

const SENTENCES = {
  unreachable: "settings.notify_unreachable",
  unavailable: "settings.notify_unavailable",
  unsupported: "settings.notify_unsupported",
  install: "settings.notify_install",
  blocked: "settings.notify_blocked",
};

// Filled in when the gateway answers; the screen does not wait for it. An older gateway leaves it empty.
export function notifyBlock() {
  const block = el("div", { hook: "settings.notify" });
  const line = (key) => el("p", { class: "muted", text: t(key) });

  async function change(id) {
    for (const button of block.querySelectorAll("button")) button.disabled = true;
    let failed = false;
    try {
      await (id === "on" ? turnOn() : turnOff());
    } catch (error) {
      console.warn("notifications", error);
      failed = true;
    }
    await draw(failed);
  }

  async function draw(failed = false) {
    const { state, paused } = await notifyState();
    if (state === "hidden") return block.replaceChildren();
    const heading = el("h2", { class: "section-title", text: t("settings.notify") });
    if (SENTENCES[state]) return block.replaceChildren(heading, line(SENTENCES[state]));
    const choice = segmented({
      label: t("settings.notify"),
      options: ["on", "off"].map((id) => ({ id, text: t(`settings.${id}`) })),
      chosen: state,
      onPick: change,
      hook: "settings.notify-switch",
    });
    const lines = [line("settings.notify_note")];
    if (paused) lines.unshift(line("settings.notify_paused"));
    if (failed) lines.unshift(line("settings.notify_failed"));
    return block.replaceChildren(heading, choice, ...lines);
  }

  draw();
  return block;
}
