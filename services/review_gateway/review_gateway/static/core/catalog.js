// The wording of phone actions and of the PC's answers, shared by the actions, queued and outbox screens, and the
// catalog sections the PC publishes (PHONE-CONTROL 5.1).

import { api } from "./api.js";
import { bus } from "./bus.js";
import { SECTION_NAME } from "./contract.js";
import { el } from "./dom.js";
import { LABELS, t } from "./labels.js";
import { pace } from "./live.js";
import { readSetting, writeSetting } from "./settings.js";
import { REASONS } from "./text.js";

// RG-140 phone actions. The PC compiles and decides; the phone shows its summary, warnings and receipts as text.
export const ACTIONS = [
  ["fix_face", "Fix face"],
  ["fix_hands", "Fix hands"],
  ["fix_both", "Fix both"],
  ["more_like_this", "More like this"],
  ["another_model", "Another model"],
  ["aspect_ratio", "Make it larger"],
  ["prompt_tweak", "Add words"],
  ["make_video", "Make clip"],
  ["storyboard_from_image", "Storyboard from this"],
];
// V1-6: what a video offers instead.
export const CLIP_ACTIONS = [
  ["continue_clip", "Continue clip"],
  ["storyboard_from_clip", "Storyboard from this clip"],
  ["branch_take", "Branch take"],
];
// Slice 2. A picker action first asks the PC for its options; a words action asks the owner first.
export const PICKERS = {
  another_model: "Choose a checkpoint on the PC. The picture is run through it with img2img.",
  aspect_ratio: "Choose a shape. Outpainting adds space around the picture; every original pixel is kept.",
};
export const WORDS = {
  prompt_tweak: { required: true, hint: "Words added to this picture's prompt, then img2img of the picture.", placeholder: "smiling, golden hour" },
  make_video: { required: false, hint: "What should move? Leave it empty to use the picture's own prompt.", placeholder: "she turns towards the window" },
  continue_clip: { required: false, hint: "What happens next? Your words replace the clip's motion words and the scene stays. Leave it empty to keep the clip's own prompt.", placeholder: "she sits down" },
  storyboard_from_image: { required: false, hint: "A name for the Storyboard. Leave it empty to name it from the picture's prompt.", placeholder: "the harbour at dusk" },
  storyboard_from_clip: { required: false, hint: "A name for the Storyboard. Leave it empty to name it from the clip's words.", placeholder: "the harbour at dusk" },
  branch_take: { required: false, hint: "What should move this time? Leave it empty to keep this take's prompt, with a new seed.", placeholder: "she looks back" },
};
// PHONE-FAST: actions that replace the image (the gateway holds the same list). The original then counts as reviewed
// until the result arrives and one of the two is kept.
export const REWORK = new Set(["fix_face", "fix_hands", "fix_both", "fix_eyes", "another_model", "aspect_ratio"]);
const SLICE_TWO = new Set([
  "another_model", "aspect_ratio", "prompt_tweak", "make_video", "continue_clip",
  "storyboard_from_image", "storyboard_from_clip", "branch_take",
]);
const DETAILS = {
  not_an_image: "only pictures can be fixed",
  not_a_take: "this clip is not a take in a Storyboard",
  source_changed: "the picture changed on the PC",
  provenance_unverified: "the PC cannot find the job that made this",
  recipe_not_variable: "this picture cannot be re-run with new seeds (it was made from another picture, such as a face or hands fix)",
  model_unavailable: "the checkpoint is not available",
  model_family_refused: "the checkpoint cannot run this fix",
  adetailer_unavailable: "ADetailer is not available; connect Forge on the PC",
  detector_unavailable: "Forge lists no detector for this pass",
  operation_unsupported: "the backend cannot run this",
  choice_unavailable: "that option is not on the PC any more; choose again",
  no_change: "that is what the picture already has",
  prompt_required: "there are no words to use for the prompt",
  setting_unknown: "the PC does not know one of these options",
  setting_invalid: "a setting, or a LoRA or embedding tag in the words, cannot be used",
  size_unsupported: "the new canvas would be too large",
  video_unavailable: "the PC has no approved clip workflow",
  app_busy: "the PC was busy; try again",
  app_shutting_down: "the PC is shutting down",
  compile_failed: "the PC could not prepare it",
  control_unavailable: "the PC does not offer this yet",
  settings_stale: "the settings changed on the PC; ask again",
  assist_unavailable: "the AI on the PC is not available",
  not_registered: "the model or workflow version this was made with is not registered on the PC any more",
};

// PHONE-CONTROL: names a request may carry besides those on an item's action row (the lists above).
const OTHER_LABELS = {
  prompt_edit: "Edit prompt",
  rerun_clip: "Again with changes",
  clip_batch: "Make clips",
  run_pack: "Run pack",
  pack_words_save: "Save words", // PMF-5
  recipe_save: "Save recipe",
  recipe_delete: "Delete recipe",
  recipe_order: "Order recipes",
  learning_experiment: "Test a setting",
  learning_proposal: "Suggested test",
  assist: "Ask the AI",
  queue_op: "Queue change",
  learned: "Learned",
  motion_harvest: "Harvest",
  use_frame: "Use a frame",
  item_settings: "Full settings", // MORE-INFO-2
  follow_motion: "Follow a movement",
  replay_job: "Run again", // PHONE-RERUN
  use_picture: t("usepicture.title"),
  fix_eyes: t("create.item.eyes_title"), // EYE-REPAIR-PASS
  motion_scene: t("motionscene.use"),
  motion_scene_save: t("motionscene.save"),
  file_upload: t("upload.title"),
};

// PHONE-MOTION: the PC sends only a code for a harvest it refuses, since its own words can name PC paths.
const SET_END = "Set End after Start.";
const HARVEST_REFUSALS = {
  library_unavailable: "Choose a Motion Library folder on the PC first. Your marks are kept.",
  variable_frame_rate: "This clip's frame rate varies. Re-encode it at a constant rate on the PC.",
  frame_rate_unknown: "The frame rate is unknown. Harvest it on the PC by frame numbers.",
  window_invalid: SET_END,
  window_empty: SET_END,
  window_outside: SET_END,
  window_too_long: "Too long. Choose a shorter part.",
  output_too_large: "Too large at this size. Choose a shorter part.",
  source_changed: "The clip changed on the PC.",
  probe_failed: "The PC could not read this clip.",
  harvest_failed: "The PC could not save this movement.",
};

// The phone's words for a refused harvest, or "" when the answer is not about one.
export function harvestRefusal(answer) {
  const code = answer.receipt?.result?.motion_harvest?.code;
  if (HARVEST_REFUSALS[code]) return HARVEST_REFUSALS[code];
  return ["digest_mismatch", "unknown_item"].includes(answer.reason_code) ? HARVEST_REFUSALS.source_changed : "";
}

// PHONE-MOTION PM-3: the PC sends only a code for a follow it refuses; "fit_failed" adds its own short reason.
const FOLLOW_REFUSALS = {
  engine_unavailable: "The PC has no engine that can follow a movement.",
  movement_missing: "That movement is not in the PC's Motion Library any more. Choose another.",
  movement_changed: "That movement changed on the PC since you chose it. Choose it again.",
  align_unsupported: "This engine cannot line the movement up. Queue it without lining up.",
  prepare_failed: "The PC could not prepare the movement. Try another movement or a shorter length.",
  frame_failed: "The PC could not take a picture from this clip.",
  source_changed: "The picture or clip changed on the PC.",
  setting_missing: "The setting picture is not on the PC any more. Choose another.",
  setting_changed: "The setting picture changed on the PC since you chose it. Choose it again.",
};

// The phone's words for a refused follow, or "" when the answer is not about one.
export function followRefusal(answer) {
  const found = answer.receipt?.result?.follow_motion;
  if (found?.code === "fit_failed") return `The PC could not line the movement up with this picture${found.why ? `: ${found.why}` : "."}`;
  if (found?.code === "setting_unusable") return `The PC cannot make the picture in this setting${found.why ? `: ${found.why}` : "."}`;
  const code = found?.code || (answer.action === "follow_motion" ? answer.receipt?.detail : "");
  return FOLLOW_REFUSALS[code] || "";
}

// What these details mean for the actions on a video, which are about the video and the job that made it.
const clipDetails = (done, nothing) => ({
  clip_job_unfinished: `The job that made this clip did not finish on the PC, so there is nothing to ${nothing}.`,
  clip_job_unknown: `This clip is from a run that is not in the PC's job history (an evaluation or test run), so it cannot be ${done}.`,
  clip_not_generated: `No job on the PC made this clip (it is an input or evaluation file, or was added by hand), so it cannot be ${done}.`,
  provenance_unverified: `The PC cannot match this clip to what its job saved (it may have been edited or renamed), so it cannot be ${done}.`,
  source_changed: "The clip changed on the PC.",
  operation_unsupported: `This clip cannot be ${done}: it is not from a clip workflow that can be, or its job's saved clip is missing on the PC.`,
});
const CLIP_DETAILS = {
  continue_clip: clipDetails("continued", "continue from"),
  storyboard_from_clip: clipDetails("made into a Storyboard", "build on"),
  branch_take: {
    ...clipDetails("branched", "branch"),
    not_a_take: "This clip is not a take in a Storyboard, so there is no shot to branch. Use Storyboard from this clip, or Continue clip.",
  },
};

export const actionLabel = (action) => ({ ...Object.fromEntries([...ACTIONS, ...CLIP_ACTIONS]), ...OTHER_LABELS })[action];

const FAMILIES = { z_image: "Z-Image", flux: "FLUX", flux1: "FLUX", flux2_klein: "FLUX Klein", qwen_image: "Qwen-Image", ideogram4: "Ideogram" };

// Why some Rework actions are greyed for a picture: {family, actions} as the PC's lanes section names them.
export function unavailableText({ family, actions }) {
  const model = FAMILIES[family] || "This picture's model";
  const what = actions.includes("prompt_tweak") ? "rework an existing picture" : "run face or hands fixes";
  return `Greyed: ${model} can't ${what} yet.`;
}

// PHONE-UPLOAD: why a file was not taken, by the code the page, the gateway or the PC gave.
export const uploadRefusal = (code) => LABELS.upload.refused[code] || LABELS.upload.refused.other;

export function refusalText(answer) {
  if (answer.control === "file_upload") return uploadRefusal(answer.receipt?.result?.file_upload?.code || answer.reason_code);
  // A PC from before RG-140 slice 2 knows only the first four actions: it refuses the others as invalid.
  if (answer.reason_code === "invalid_record" && SLICE_TWO.has(answer.action)) {
    return "The PC does not offer this action yet. Update it and try again.";
  }
  const code = answer.receipt && answer.receipt.detail;
  const harvest = answer.control === "motion_harvest" && harvestRefusal(answer);
  if (harvest) return harvest;
  // STORY-MIX-2: a continuation, a branch or Again with changes may say why in the PC's words (a movement that changed, for one).
  const hint = answer.receipt?.settings?.hint;
  if (hint && ["continue_clip", "branch_take", "rerun_clip"].includes(answer.action)) return hint;
  if (CLIP_DETAILS[answer.action]?.[code]) return CLIP_DETAILS[answer.action][code];
  const why = answer.receipt?.result?.[answer.control || answer.action]?.why; // LOOP-3: the PC's own words
  if (why) return why;
  // PHONE-HELPERS: a refused setting may say why in the PC's words.
  if (code === "setting_invalid" && answer.receipt.settings?.hint) return answer.receipt.settings.hint;
  const reason = REASONS[answer.reason_code] || "no reason given";
  const detail = DETAILS[code];
  // A control has no image for the reason to be about: its detail says it all.
  if (answer.control && detail) return `${detail}.`;
  return detail ? `${reason}: ${detail}.` : `${reason}.`;
}

// --- catalog sections ---------------------------------------------------------------------------------------------
// Each is the PC's own document, kept on the phone so that a form can be drawn while the PC is away:
// {name, revision, published_at, received_at, truncated, body}. "catalog:changed" says a name's copy changed.

const SECTION = "rg.section.";
const asked = new Map(); // name -> when the gateway was last asked for it
const unanswered = new Set(); // the names it gave no answer for that time

// The copy kept on this phone, or null.
export const section = (name) => readSetting(SECTION + name, null);

// Reads the section again, at most once in ``maxAgeMs``. No answer, or any refusal but "there is none", keeps the copy.
export async function refreshSection(name, maxAgeMs = 60000) {
  const at = asked.get(name) ?? -Infinity;
  const age = maxAgeMs && pace(maxAgeMs, unanswered.has(name) ? -Infinity : at); // 0: ask now
  if (!SECTION_NAME.test(name) || Date.now() - at < age) return;
  asked.set(name, Date.now());
  unanswered.add(name);
  let found = null;
  try {
    found = await api(`/api/catalog/${name}`);
  } catch (error) {
    if (error.status !== 404) return; // 404: an older PC or gateway has none, so the screens are as before
  }
  unanswered.delete(name);
  const kept = section(name);
  if ((kept?.revision ?? null) === (found?.revision ?? null)) return;
  writeSetting(SECTION + name, found);
  bus.emit("catalog:changed", name);
}

// PHONE-UX-20: a section this phone uses is read again as soon as the gateway says it changed. When it cannot say which
// one did, all of them are due at the refresh that follows (router.js).
bus.on("live:changed", (topics) => {
  for (const topic of topics) {
    const name = topic === "queue" ? topic : topic.replace(/^catalog\//, "");
    if (topic === "catalog") for (const one of asked.keys()) asked.set(one, -Infinity);
    else if (asked.has(name)) refreshSection(name, 0);
  }
});

// RECIPES-2: a PC (and gateway) that keeps the recipes' order also takes whole recipes, a negative prompt on the
// clip sheets and helpers on Continue. An older one gets none of those.
export const recipesEditable = () => Number.isInteger(section("recipes")?.body?.order_revision);

// The descriptors for one target: the "settings" section's, else the choice catalog's list (PHONE-CONTROL 5.9).
export function settingsFor(target, choices) {
  const sets = section("settings")?.body?.sets;
  const found = Array.isArray(sets) && sets.find((set) => set.target === target);
  return found || (choices || []).find((entry) => entry.action === target);
}

export function warningBlock(warning) {
  return el("div", { class: "warning" }, [
    el("p", { class: "warning-title", text: `⚠ ${warning.title}` }),
    warning.why ? el("p", { text: warning.why }) : null,
    warning.fix ? el("p", { class: "muted", text: warning.fix }) : null,
  ]);
}
