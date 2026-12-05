// CLIP-REVIEW CR-4 (REVIEW_GATEWAY section 47): what the phone knows about keeping a clip's frame. Pure: no page, no
// storage, so the same code runs under Node. The PC checks every value again (``src/app/phone_control/frame_still.py``);
// this only builds what it takes and words what it answers, because the PC sends a code, never its own text (a tool's
// message can name a PC path).

export const CONTROL = "use_frame";
const MAX_TIME_S = 86400; // the schema's bound on a time

const WRONG_TIME = "Pause inside the clip, or use the last frame.";
// Every code ``result.use_frame.code`` can carry (``frame_still.CODES``).
export const REFUSALS = Object.freeze({
  time_outside: `That time is outside the clip. ${WRONG_TIME}`,
  frame_rate_unknown: "The PC could not tell this clip's frame rate, so it cannot pick a frame by time. Use the last frame.",
  variable_frame_rate: "This clip's frame rate varies, so a time is not one frame. Use the last frame, or re-encode the clip at a constant rate on the PC.",
  probe_failed: "The PC could not read this clip.",
  ffmpeg_unavailable: "FFmpeg is not available on the PC, so it cannot take a frame from the video.",
  clip_unreadable: "The PC could not open this clip's video.",
  frame_unavailable: "The PC could not decode that frame.",
  source_changed: "The clip changed on the PC.",
  use_frame_failed: "The PC could not save this frame.",
});

// Whether the PC takes Frame: its lists say so, so an older PC or gateway is shown no Frame chip.
export const frameClaimed = (lists) => lists?.body?.use_frame === true;

// What a pick sends. ``at`` is the time the clip was paused at, in seconds; the PC rounds it to a frame and says which.
// A whole number is sent as one (JSON has no integer type of its own, and the schema takes either). Null when it cannot
// be sent: no time, or one outside what the schema allows.
export function frameParams(pick, time) {
  if (pick === "last") return { frame: "last" };
  if (pick !== "at" || typeof time !== "number" || !Number.isFinite(time) || time < 0 || time > MAX_TIME_S) return null;
  return { frame: "at", time_s: Math.round(time * 1000) / 1000 };
}

// The phone's words for a refused request, or "" when the answer is not about a frame.
export function frameRefusal(answer) {
  const code = answer?.receipt?.result?.[CONTROL]?.code;
  if (REFUSALS[code]) return REFUSALS[code];
  return ["digest_mismatch", "unknown_item"].includes(answer?.reason_code) ? REFUSALS.source_changed : "";
}

// Where the picture came from, in the words the sheet and the toast both use.
export const sourceText = (source) => (source === "recorded" ? "from the frames the job saved" : "decoded from the video");

// What the sheet says once the picture is kept (``result`` is the receipt's ``result.use_frame``).
export function savedLines(result) {
  const where = `Frame ${result.frame} of ${result.frames}, at ${Number(result.seconds).toFixed(2)} s, ${sourceText(result.source)}.`;
  const size = result.width && result.height ? ` ${result.width} × ${result.height}.` : "";
  return [
    result.status === "existing" ? "This frame was already kept. Nothing new was written." : "Kept as a new picture on the PC.",
    `${where}${size}`,
    "The clip is not changed. The picture is offered in Review as an ordinary picture once the PC has published it.",
  ];
}

// The label of the "this frame" choice: the time the clip is paused at, or why there is none.
export const thisFrameText = (time) => (Number.isFinite(time) && time >= 0 ? `This frame · ${time.toFixed(2)} s` : "This frame");
