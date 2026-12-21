// BATCH-CONTINUE: Do ▾ → Continue and Again with changes on a selection of clips. Each is one sheet (continue_batch.js,
// again_batch.js) and then one request per clip through the batch loop (features/batch, reached by "fixes:run"): N
// prepares, one combined summary, N confirms. The PC decides for each clip; one it cannot do is named and the rest go on.
// Only a PC that lists the action in the settings section's "batch.actions" is offered them (an older one is not).

import { refusalText, section } from "../../core/catalog.js";
import { bus } from "../../core/bus.js";
import { SETTINGS_VERSION } from "./form.js";

// Why a clip was not done, in words about a clip (the loop's own are about a picture's fix).
const WHY = {
  attest_required: "needs the licence confirmation: do this clip on its own.",
  prompt_required: "has no prompt of its own: type the scene words to use for all.",
};

export function clipRefusal(answer) {
  const said = WHY[answer.receipt?.detail] || WHY[answer.reason_code];
  return said || refusalText(answer);
}

const offeredActions = () => section("settings")?.body?.batch?.actions || [];
const hasEngines = () => Boolean(section("engines")?.body?.engines?.length);

// The sheet's request as the loop's job. ``found``: {settings, version, recipe} from the sheet; ``back`` shows the sheet
// again. Continue joins no batch on the PC (a continuation is a take of its own), so it has no "Cancel batch".
// ``lines`` (PHONE-BATCH-MOTION): {entries(), clear()}; a clip's own line becomes its motion words.
export function queueClips({ items, action, done, back, name, found, arrival, lines }) {
  const { settings = {}, version, recipe } = found;
  const own = new Map((lines?.entries() || []).map(({ item, words }) => [item, words]));
  const ownWords = ({ item }) => own.get(item) || "";
  bus.emit("fixes:run", {
    name,
    heading: (count) => `${name}: ${count} ${count === 1 ? "clip" : "clips"}`,
    entries: items.map((item) => ({ item, action })),
    settings: (_, entry) => (ownWords(entry) ? { ...settings, motion: ownWords(entry) } : settings),
    ownWords,
    allQueued: lines?.clear,
    version: version || (own.size ? SETTINGS_VERSION : undefined),
    recipe,
    finished: done,
    back,
    revise: true,
    deferrable: false, // the PC must be there: a continuation reads the clip from its disk
    mark: false,
    listed: true, // Create > Recent lists each clip once the PC admits it
    refusal: clipRefusal,
    cannot: "cannot be done now",
    arrival,
    receipt: { check: false, queue: true, cancel: action !== "continue_clip" },
  });
}

// The select.actions contribution: Continue and Again with changes, each for the clips in the selection.
export function clipEntries(open) {
  return ({ items }) => {
    const clips = items.filter((item) => item.kind === "video");
    if (!clips.length || !hasEngines()) return [];
    const left = items.length - clips.length;
    const note = left ? `${left} ${left === 1 ? "is a picture" : "are pictures"}` : "";
    const wanted = offeredActions();
    return [
      ["continue_clip", "Continue"],
      ["rerun_clip", "Again with changes"],
    ]
      .filter(([action]) => wanted.includes(action))
      .map(([action, label]) => ({ id: action, label, applies: clips.length, note, run: ({ done }) => open(clips, action, done) }));
  };
}
