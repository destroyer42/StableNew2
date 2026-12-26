// UNI3C-MORE-MOVES: the camera move of the Make clip sheet, only for an engine whose "supports" list says "camera_move".
// The phone sends the settings camera_move, camera_distance and camera_speed; an unsent distance or speed is the PC's
// own. The moves and their limits are the PC's (src/video/camera_guide.py; a test holds the two together), and the PC
// checks every value again.

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { field, selectBox } from "../../core/parts.js";

export const SUPPORTS = "camera_move";
export const MOVES = [
  { id: "dolly_in", most: 1, usual: 1 },
  { id: "dolly_out", most: 2.5, usual: 1 },
  { id: "truck_left", most: 0.65, usual: 0.65 },
  { id: "truck_right", most: 0.65, usual: 0.65 },
];
const DEFAULT_MOVE = "dolly_out";
const DISTANCES = [0.2, 0.35, 0.5, 0.65, 0.8, 1, 1.5, 2, 2.5];
const SPEEDS = [1, 1.5, 2];
export const takesCamera = (engine) => Boolean(engine?.supports?.includes(SUPPORTS));

export function cameraPicker() {
  const move = selectBox(t("clips.camera_move"), MOVES.map(({ id }) => [id, t(`clips.camera_${id}`)]));
  const far = selectBox(t("clips.camera_far"), [["", ""]]);
  const fast = selectBox(t("clips.camera_fast"), SPEEDS.map((value) => [String(value), t(`clips.camera_speed_${String(value).replace(".", "_")}`)]));
  move.value = DEFAULT_MOVE;
  move.dataset.hook = "clips.camera-move";
  far.dataset.hook = "clips.camera-far";
  fast.dataset.hook = "clips.camera-fast";
  const chosen = () => MOVES.find(({ id }) => id === move.value);
  // Only distances this move allows; a kept choice the new move does not allow falls back to its usual one.
  const distances = () => {
    const kept = far.value;
    const { most, usual } = chosen();
    far.replaceChildren(
      el("option", { value: "", text: t("clips.camera_usual", { value: usual }) }),
      ...DISTANCES.filter((value) => value <= most).map((value) => el("option", { value: String(value), text: String(value) })),
    );
    far.value = [...far.options].some((option) => option.value === kept) ? kept : "";
  };
  move.addEventListener("change", distances);
  distances();
  const node = el("div", { hook: "clips.camera" }, [field(t("clips.camera_move"), move), field(t("clips.camera_far"), far), field(t("clips.camera_fast"), fast)]);
  node.hidden = true;
  const show = (engine) => {
    node.hidden = !takesCamera(engine);
  };
  const settings = () => {
    if (node.hidden) return {};
    const found = { camera_move: move.value };
    if (far.value) found.camera_distance = Number(far.value);
    if (fast.value !== "1") found.camera_speed = Number(fast.value);
    return found;
  };
  // A refused request's choices come back into the new form.
  const restore = (wanted, report) => {
    if (MOVES.some(({ id }) => id === wanted.camera_move)) {
      move.value = wanted.camera_move;
      distances();
      report.fill("camera_move", t(`clips.camera_${move.value}`));
    }
    for (const [key, box] of [["camera_distance", far], ["camera_speed", fast]]) {
      if (![...box.options].some((option) => option.value === String(wanted[key]))) continue;
      box.value = String(wanted[key]);
      report.fill(key, box.value);
    }
  };
  return { node, show, settings, restore };
}
