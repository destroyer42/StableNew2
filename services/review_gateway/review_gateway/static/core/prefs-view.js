// PHONE-UX-19B: the Settings screen's blocks for this phone: text size, clips, data, storage and pairing.

import { el, toast } from "./dom.js";
import { row } from "./kit/row.js";
import { segmented } from "./kit/segmented.js";
import { t } from "./labels.js";
import { clearMedia } from "./media-cache.js";
import {
  autoplays, dataSaver, leftHanded, picksKeepers, setAutoplay, setDataSaver, setLeftHanded, setPicksKeepers, setTextStep,
  setUndoSeconds, setVibrates, textStep, TEXT_STEPS, undoSeconds, UNDO_STEPS, vibrates,
} from "./prefs.js";
import { readSession } from "./session.js";

const heading = (key) => el("h2", { class: "section-title", text: t(key) });
const muted = (text, hook) => el("p", { class: "muted", text, hook });

function onOff(name, on, set) {
  return el("div", {}, [
    heading(`settings.${name}`),
    segmented({
      label: t(`settings.${name}`),
      options: ["on", "off"].map((id) => ({ id, text: t(`settings.${id}`) })),
      chosen: on ? "on" : "off",
      onPick: (id) => set(id === "on"),
      hook: `settings.${name}`,
    }),
    muted(t(`settings.${name}_note`)),
  ]);
}

export const prefsBlock = () =>
  el("div", {}, [
    heading("settings.text_size"),
    segmented({
      label: t("settings.text_size"),
      options: TEXT_STEPS.map((id) => ({ id, text: t(`settings.text.${id}`) })),
      chosen: textStep(),
      onPick: setTextStep,
      hook: "settings.text",
    }),
    heading("settings.undo"),
    segmented({
      label: t("settings.undo"),
      options: UNDO_STEPS.map((seconds) => ({ id: String(seconds), text: t("settings.seconds", { n: seconds }) })),
      chosen: String(undoSeconds()),
      onPick: (id) => setUndoSeconds(Number(id)),
      hook: "settings.undo",
    }),
    muted(t("settings.undo_note")),
    onOff("left", leftHanded(), setLeftHanded),
    onOff("vibrate", vibrates(), setVibrates),
    onOff("autoplay", autoplays(), setAutoplay),
    onOff("saver", dataSaver(), setDataSaver),
    onOff("keepers", picksKeepers(), setPicksKeepers),
  ]);

// The saved phone pictures (PW-2); null when there is no worker to keep them.
const storageText = (found) =>
  found
    ? t("core.pictures_saved", {
        count: found.count,
        mb: (found.bytes / 1e6).toFixed(1),
        days: found.days,
        cap: Math.round(found.capBytes / 1e6),
      })
    : t("settings.storage_unknown");

export function storageBlock(found) {
  const line = el("p", { class: "muted", id: "about-pictures", text: storageText(found) });
  const clear = el("button", { type: "button", class: "wide", text: t("settings.clear"), hook: "settings.clear" });
  clear.addEventListener("click", async () => {
    clear.disabled = true;
    try {
      line.textContent = storageText(await clearMedia());
      toast(t("settings.cleared"));
    } finally {
      clear.disabled = false;
    }
  });
  return el("div", {}, [heading("settings.storage"), line, muted(t("settings.clear_note")), clear]);
}

const MAY = ["review", "queue", "admin"];
const SESSION_MS = 20000; // the PC may turn a grant on or off, so an older answer is asked for again

// Filled in when the gateway answers; the screen does not wait for it.
export function deviceBlock() {
  const facts = el("div", { hook: "settings.device" });
  readSession(SESSION_MS).then(
    ({ label, device_id: id, scopes }) => {
      const may = MAY.filter((scope) => scopes.includes(scope)).map((scope) => t(`settings.may_${scope}`));
      facts.replaceChildren(
        el("p", { text: t("settings.paired_as", { name: label }) }),
        muted(t("settings.may", { list: may.join(", ") })),
        muted(t("settings.device_id", { id: id.slice(0, 8) })),
      );
    },
    () => facts.replaceChildren(muted(t("settings.device_unknown"))),
  );
  return el("div", {}, [
    heading("settings.device"),
    facts,
    row({ title: t("settings.pair"), hook: "settings.pair", onClick: () => (location.hash = "#/pair") }),
  ]);
}
