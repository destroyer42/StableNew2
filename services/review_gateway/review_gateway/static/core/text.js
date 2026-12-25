// Shared wording: reasons, section names, run names and ages.

import { LABELS, t } from "./labels.js";
import { groupName } from "./store.js";

export const REASONS = LABELS.core.reason;

// PHONE-FAST: the review sections, by the category id the PC sends. Evaluation sittings are not a section here.
export const SECTIONS = LABELS.core.section;

export const isStream = (runId) => runId === "all" || runId.startsWith("all:");
export const PICTURES_STREAM = "all:pictures"; // PHONE-UX-17A: every section's pictures
// The review section a stream or run id is limited to: none for everything or for the pictures.
export const streamSection = (runId) => (runId.startsWith("all:") && runId !== PICTURES_STREAM ? runId.slice(4) : "");

export function runName(runId) {
  if (runId === "all") return t("core.to_review");
  if (runId === PICTURES_STREAM) return t("core.to_review_in", { section: t("core.pictures") });
  if (isStream(runId)) return t("core.to_review_in", { section: SECTIONS[streamSection(runId)] || SECTIONS.other });
  if (runId.startsWith("batch:")) return groupName(runId) || t("core.batch");
  const match = /^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})\d{2}_(.*)$/.exec(runId);
  if (!match) return runId;
  const [, year, month, day, hour, minute, name] = match;
  const when = new Date(year, month - 1, day, hour, minute);
  const label = when.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
  return `${label} · ${name}`;
}

export function ago(then, now) {
  const minutes = Math.max(0, Math.round((Date.parse(now) - Date.parse(then)) / 60000));
  if (minutes < 1) return t("core.just_now");
  if (minutes < 120) return t("core.minutes_ago", { n: minutes });
  return t("core.hours_ago", { n: Math.round(minutes / 60) });
}

export function duration(milliseconds) {
  const minutes = Math.round(milliseconds / 60000);
  if (minutes < 120) return t("core.minutes", { n: minutes });
  const hours = Math.round(minutes / 60);
  return hours < 48 ? t("core.hours", { n: hours }) : t("core.days", { n: Math.round(hours / 24) });
}

export function since(milliseconds) {
  const minutes = Math.max(1, Math.round(milliseconds / 60000));
  if (minutes < 120) return t("core.minutes", { n: minutes });
  const hours = Math.round(minutes / 60);
  return hours < 48 ? t("core.hours", { n: hours }) : t("core.days", { n: Math.round(hours / 24) });
}

// A moment as this phone's clock shows it: "14:05", with the day when it is not today ("24 Dec 14:05").
export function clock(when) {
  const at = new Date(when);
  const time = at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (at.toDateString() === new Date().toDateString()) return time;
  return `${at.toLocaleDateString([], { day: "numeric", month: "short" })} ${time}`;
}
