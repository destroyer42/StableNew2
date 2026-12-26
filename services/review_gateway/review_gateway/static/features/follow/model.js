// PHONE-MOTION PM-3: what the Follow screen holds. The engine is the PC's "follow_engine" section (null when the PC has
// none: nothing is offered), the movements are PM-2's "motions" section, and the owner's unfinished choices are kept
// on this phone, so a reload, or a look at another screen, loses nothing.

import { section, settingsFor } from "../../core/catalog.js";
import { readSetting, writeSetting } from "../../core/settings.js";

export const NAME = "follow_engine";
export const ACTION = "follow_motion";
export const MAX_VARIANTS = 4;
const DRAFT = "rg.follow-draft";
const DIGEST = /^[0-9a-f]{64}$/;

export const engine = () => section(NAME)?.body?.engine || null;
export const movements = () => section("motions")?.body?.motions || [];
export const find = (id) => movements().find((movement) => movement.id === id);
// The address of a movement's preview or poster; nothing for a digest that is not one.
export const motionUrl = (digest) => (DIGEST.test(digest || "") ? `/motion-media/${digest}` : "");
export const settingsVersion = () => settingsFor(ACTION)?.version ?? 1;

export const ALIGN = { fit: "Fit to the picture", none: "Not lined up" };
const EMPTY = { item: null, movement: "", align: "fit", frame: "last", seconds: 0, words: "", seed: null, finishing: {}, setting: null, vary: "", varied: [], from: "" };

// An older PC lists no finishing keys for this action: nothing is offered and nothing is sent.
export const finishingOffered = () => Boolean(settingsFor(ACTION)?.settings?.some((setting) => setting.key === "upscale"));

// COMPOSE-SCENE-FORM: the PC says whether it can put the person into a setting picture first. An older or unready one does
// not: nothing is offered and nothing is sent.
export const SETTING = "follow_setting";
export const settingOffered = () => section(SETTING)?.body?.offered === true;
export const chosenSetting = (held) => (settingOffered() ? held.setting : null);

export const draft = () => ({ ...EMPTY, ...readSetting(DRAFT, {}) });
export const keep = (changes) => writeSetting(DRAFT, { ...draft(), ...changes });

// What the screen needs of an item, and nothing the PC could mistake for a path.
export const plain = (item) => ({ library_id: item.library_id, sha256: item.sha256, kind: item.kind, variants: item.variants || [] });

const trim = (value) => String(Number(value.toFixed(1)));
export const secondsText = (seconds) => (seconds ? `${trim(seconds)} s` : "Whole movement");

// The lengths offered: the movement as it is, then a few lengths inside what the engine can make.
export function lengths() {
  const found = engine()?.length;
  if (!found) return [];
  const wanted = [found.min_s, 1.5, 2, 2.5, 3, found.max_s].filter((seconds) => seconds >= found.min_s - 1e-6 && seconds <= found.max_s + 1e-6);
  return [...new Set(wanted.map((seconds) => Number(seconds.toFixed(1))))];
}

// The request's settings and variants for the draft, as the PC's form takes them (design 5.2).
export function request(held, at) {
  const item = held.item;
  const settings = { motion_asset: held.movement, align: held.align };
  const movement = find(held.movement);
  if (movement?.sha256) settings.motion_sha256 = movement.sha256;
  if (item.kind === "video") {
    settings.frame = held.frame;
    if (held.frame === "at") settings.frame_s = Math.max(0, Math.round(at * 1e6) / 1e6);
  }
  if (held.seconds) settings.duration_seconds = held.seconds;
  if (held.words) settings.prompt = held.words;
  if (held.seed !== null) settings.seed = held.seed;
  if (finishingOffered()) Object.assign(settings, held.finishing);
  const setting = chosenSetting(held);
  if (setting) Object.assign(settings, { setting_library_id: setting.library_id, setting_sha256: setting.sha256 });
  const params = { settings, settings_version: settingsVersion() };
  if (held.vary === "align") {
    delete settings.align;
    params.variants = { key: "align", values: ["fit", "none"] };
  } else if (held.vary === "motion_asset") {
    delete settings.motion_asset;
    delete settings.motion_sha256;
    params.variants = { key: "motion_asset", values: held.varied };
  }
  return params;
}

export function variantProblem(held) {
  if (held.vary && chosenSetting(held)) return "A setting picture makes one clip. Remove it, or choose no variations.";
  const few = held.vary === "motion_asset" && (held.varied.length < 2 || held.varied.length > MAX_VARIANTS);
  return few ? `Choose 2 to ${MAX_VARIANTS} movements to try.` : "";
}
