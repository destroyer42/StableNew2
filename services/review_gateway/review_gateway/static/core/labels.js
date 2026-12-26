// PHONE-UX-01: the wording of the phone, by stable key. LABELS-SPLIT: one file per area in ./labels/, named by its
// top-level key; each holds strict JSON between its two markers (the phone tests read the files too: double quotes, no
// comments, no trailing commas, no key twice). A {name} is filled in by t(). A package edits only its own area's file.
import { say } from "./labels/say.js";
import { core } from "./labels/core.js";
import { inbox } from "./labels/inbox.js";
import { triage } from "./labels/triage.js";
import { kit } from "./labels/kit.js";
import { clips } from "./labels/clips.js";
import { rating } from "./labels/rating.js";
import { status } from "./labels/status.js";
import { create } from "./labels/create.js";
import { queue } from "./labels/queue.js";
import { settings } from "./labels/settings.js";
import { flow } from "./labels/flow.js";
import { keepers } from "./labels/keepers.js";
import { download } from "./labels/download.js";
import { analytics } from "./labels/analytics.js";
import { upload } from "./labels/upload.js";
import { usepicture } from "./labels/usepicture.js";
import { lanes } from "./labels/lanes.js";
import { motionscene } from "./labels/motionscene.js";
import { prompt } from "./labels/prompt.js";
import { help } from "./labels/help.js";

export const LABELS = { say, core, inbox, triage, kit, clips, rating, status, create, queue, settings, flow, keepers, download, analytics, upload, usepicture, lanes, motionscene, prompt, help };

// The label at a dotted key ("core.reason.unknown_item"), with each {name} filled from ``values``.
export function t(key, values = {}) {
  const text = key.split(".").reduce((node, part) => node[part], LABELS);
  return text.replace(/\{(\w+)\}/g, (whole, name) => (name in values ? values[name] : whole));
}
