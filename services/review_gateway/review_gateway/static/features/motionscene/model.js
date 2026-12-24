// The PC's saved movements: {id, name, parts, seconds, created_at, minutes_low?, minutes_high?, why?}, newest first.

import { section } from "../../core/catalog.js";
import { t } from "../../core/labels.js";
import { canQueue } from "../../core/session.js";

export const NAME = "motion_scenes";
export const ID = /^[A-Za-z0-9_-]{1,64}$/;

const body = () => section(NAME)?.body;
export const offered = () => canQueue() && Array.isArray(body()?.scenes);
export const scenes = () => body()?.scenes || [];
export const total = () => body()?.total ?? 0;

export function describe(scene) {
  const size = t("motionscene.size", { parts: scene.parts, seconds: scene.seconds.toFixed(1) });
  if (!scene.minutes_high) return size;
  return `${size} · ${t("motionscene.minutes", { low: scene.minutes_low, high: scene.minutes_high })}`;
}
