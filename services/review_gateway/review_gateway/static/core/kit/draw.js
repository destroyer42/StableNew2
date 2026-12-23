// PHONE-PICTURE-TOOLS: drawing with a finger over a picture. It knows nothing about what the drawing is for.
//
// One finger draws; two fingers zoom and move, and never draw. A drawing is strokes, not pixels: {v: 1, strokes:
// [{tool, size, points: [[x, y], ...]}]}, with points as fractions of the upright picture and ``size`` (the thickness)
// as a fraction of its shorter side. The PC draws it again at the picture's own size (src/pipeline/drawn_strokes.py,
// with the same limits), so what is seen here is what the PC gets.

import { el } from "../dom.js";
import { t } from "../labels.js";
import { button } from "./button.js";
import { segmented } from "./segmented.js";

export const LIMITS = { strokes: 60, points: 4000, bytes: 24 * 1024 };
const SIZES = { small: 0.03, medium: 0.08, large: 0.16 };
const MAX_ZOOM = 8;
const STEP_PX = 2; // a finger moves this far on the screen before the next point is kept
const SHARPEST = 2048; // the longest side of the canvas, in its own pixels

const round = (value) => Math.round(value * 10000) / 10000;
const clamp = (value, low, high) => Math.min(Math.max(value, low), high);
const middle = ([a, b]) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, gap: Math.hypot(a.x - b.x, a.y - b.y) });

// Drops the points a line does without: none of them is further than ``slack`` from what is left.
function simplify(points, slack, ratio) {
  if (points.length < 3) return points;
  const [ax, ay] = points[0];
  const [bx, by] = points[points.length - 1];
  const wide = Math.max(ratio, 1); // in units of the shorter side
  const high = Math.max(1 / ratio, 1);
  const dx = (bx - ax) * wide;
  const dy = (by - ay) * high;
  const long = dx * dx + dy * dy;
  let far = 0;
  let at = 0;
  for (let i = 1; i < points.length - 1; i += 1) {
    const px = (points[i][0] - ax) * wide;
    const py = (points[i][1] - ay) * high;
    const along = long ? clamp((px * dx + py * dy) / long, 0, 1) : 0;
    const away = Math.hypot(px - along * dx, py - along * dy);
    if (away > far) [far, at] = [away, i];
  }
  if (far <= slack) return [points[0], points[points.length - 1]];
  return [...simplify(points.slice(0, at + 1), slack, ratio).slice(0, -1), ...simplify(points.slice(at), slack, ratio)];
}

export function paintStrokes(canvas, strokes) {
  const { width, height } = canvas;
  const pen = canvas.getContext("2d");
  pen.clearRect(0, 0, width, height);
  pen.strokeStyle = pen.fillStyle = getComputedStyle(canvas).color;
  pen.lineCap = pen.lineJoin = "round";
  for (const { tool, size, points } of strokes) {
    pen.globalCompositeOperation = tool === "erase" ? "destination-out" : "source-over";
    const thick = size * Math.min(width, height);
    const [x, y] = points[0];
    pen.beginPath();
    if (points.length === 1) {
      pen.arc(x * width, y * height, thick / 2, 0, 2 * Math.PI);
      pen.fill();
      continue;
    }
    pen.lineWidth = thick;
    pen.moveTo(x * width, y * height);
    for (const [nextX, nextY] of points.slice(1)) pen.lineTo(nextX * width, nextY * height);
    pen.stroke();
  }
}

// ``src``: the picture; ``tools``: "brush" and, if wanted, "erase"; ``value``: a drawing to go on with. ``onChange``
// gets the drawing, or null when there is none, after every change: whoever keeps it can draw the screen again.
export function drawOn({ src, label, tools = ["brush", "erase"], value = null, onChange }) {
  let strokes = [...(value?.strokes || [])];
  const before = []; // what Undo goes back to
  let tool = tools[0];
  let size = SIZES.medium;
  let zoom = { scale: 1, x: 0, y: 0 };
  let ratio = 0; // width over height, once the picture is there
  let stroke = null; // the one under the finger
  let last = null;
  let pinch = null;
  let resting = false; // after two fingers nothing is drawn until every finger is up
  const fingers = new Map();

  const picture = el("img", { src, alt: "", draggable: "false" });
  const canvas = el("canvas", { hook: "kit.draw-canvas" });
  const stage = el("div", { class: "kit-draw-stage" }, [picture, canvas]);
  const frame = el("div", { class: "kit-draw-frame", role: "img", "aria-label": label || t("kit.draw.label"), hook: "kit.draw-frame" }, [stage]);
  const note = el("p", { class: "muted kit-draw-note", role: "status", text: t("kit.draw.hint"), hook: "kit.draw-note" });
  const undoButton = button({ text: t("kit.undo"), iconName: "undo", onClick: () => undo(), hook: "kit.draw-undo" });
  const clearButton = button({ text: t("kit.draw.clear"), onClick: () => clear(), hook: "kit.draw-clear" });
  const whole = button({ text: t("kit.draw.whole"), onClick: () => look({ scale: 1, x: 0, y: 0 }), hook: "kit.draw-whole" });
  const names = Object.keys(SIZES).map((id) => ({ id, text: t(`kit.draw.${id}`) }));
  const brushes = segmented({ label: t("kit.draw.size"), options: names, chosen: "medium", onPick: (id) => (size = SIZES[id]), hook: "kit.draw-size" });
  const kinds = tools.map((id) => ({ id, text: t(`kit.draw.${id}`) }));
  const kind = tools.length > 1 && segmented({ label: t("kit.draw.tool"), options: kinds, chosen: tool, onPick: (id) => (tool = id), hook: "kit.draw-tool" });

  const drawing = () => (strokes.length ? { v: 1, strokes } : null);
  const redraw = () => paintStrokes(canvas, stroke ? [...strokes, stroke] : strokes);
  const buttons = () => {
    undoButton.disabled = !strokes.length && !before.length;
    clearButton.disabled = !strokes.length;
    whole.hidden = zoom.scale === 1;
  };
  const change = (next) => {
    before.push(strokes);
    strokes = next;
    settle();
  };
  const settle = () => {
    note.textContent = t("kit.draw.hint");
    redraw();
    buttons();
    onChange?.(drawing());
  };
  function undo() {
    if (!before.length && !strokes.length) return;
    strokes = before.length ? before.pop() : strokes.slice(0, -1); // a drawing gone on with: stroke by stroke
    settle();
  }
  function clear() {
    if (strokes.length) change([]);
  }

  // The canvas has the pixels of what is on the screen now, zoomed in as well.
  function fit() {
    const { clientWidth: wide, clientHeight: high } = frame;
    if (!wide || !high) return;
    const sharp = Math.min((window.devicePixelRatio || 1) * zoom.scale, SHARPEST / Math.max(wide, high));
    canvas.width = Math.round(wide * sharp);
    canvas.height = Math.round(high * sharp);
    redraw();
  }
  function look({ scale, x, y }) {
    const { clientWidth: wide, clientHeight: high } = frame;
    zoom = { scale, x: clamp(x, wide * (1 - scale), 0), y: clamp(y, high * (1 - scale), 0) };
    stage.style.transform = scale === 1 ? "" : `translate(${zoom.x}px, ${zoom.y}px) scale(${scale})`;
    buttons();
    if (!fingers.size) fit();
  }

  const inFrame = (event) => {
    const box = frame.getBoundingClientRect();
    return { x: event.clientX - box.left, y: event.clientY - box.top };
  };
  const pointAt = ({ x, y }) => [
    round(clamp((x - zoom.x) / zoom.scale / frame.clientWidth, 0, 1)),
    round(clamp((y - zoom.y) / zoom.scale / frame.clientHeight, 0, 1)),
  ];

  function down(event) {
    if (!ratio || (event.pointerType === "mouse" && event.button)) return;
    event.preventDefault();
    frame.setPointerCapture(event.pointerId);
    fingers.set(event.pointerId, inFrame(event));
    if (fingers.size === 1 && !resting) {
      last = fingers.get(event.pointerId);
      stroke = { tool, size: round(size / zoom.scale), points: [pointAt(last)] }; // zoomed in, the brush is finer
      redraw();
    } else if (fingers.size === 2) {
      stroke = null; // the first finger was the start of a pinch
      resting = true;
      pinch = { ...middle([...fingers.values()]), zoom };
      redraw();
    }
  }
  function move(event) {
    if (!fingers.has(event.pointerId)) return;
    fingers.set(event.pointerId, inFrame(event));
    if (fingers.size === 2 && pinch) {
      const now = middle([...fingers.values()]);
      const scale = clamp((pinch.zoom.scale * now.gap) / Math.max(pinch.gap, 1), 1, MAX_ZOOM);
      const grown = scale / pinch.zoom.scale; // what was between the fingers stays there
      look({ scale, x: now.x - (pinch.x - pinch.zoom.x) * grown, y: now.y - (pinch.y - pinch.zoom.y) * grown });
    } else if (stroke) {
      const passed = event.getCoalescedEvents?.() || [];
      for (const each of passed.length ? passed : [event]) {
        const here = inFrame(each);
        if (Math.hypot(here.x - last.x, here.y - last.y) < STEP_PX) continue;
        last = here;
        stroke.points.push(pointAt(here));
      }
      redraw();
    }
  }
  function up(event) {
    if (!fingers.delete(event.pointerId)) return;
    pinch = fingers.size === 2 ? { ...middle([...fingers.values()]), zoom } : null;
    const done = stroke;
    stroke = null;
    if (!fingers.size) {
      if (resting) fit(); // sharp again at the new zoom
      resting = false;
    }
    if (!done) return;
    if (event.type === "pointercancel") return redraw();
    const next = [...strokes, { ...done, points: simplify(done.points, Math.min(done.size / 20, 0.0015), ratio) }];
    const points = next.reduce((sum, one) => sum + one.points.length, 0);
    if (next.length > LIMITS.strokes || points > LIMITS.points || JSON.stringify({ v: 1, strokes: next }).length > LIMITS.bytes) {
      redraw();
      note.textContent = t("kit.draw.full");
      return;
    }
    change(next);
  }
  frame.addEventListener("pointerdown", down);
  frame.addEventListener("pointermove", move);
  frame.addEventListener("pointerup", up);
  frame.addEventListener("pointercancel", up);
  frame.addEventListener("contextmenu", (event) => event.preventDefault()); // a long press on the picture
  picture.addEventListener("load", () => {
    ratio = picture.naturalWidth / picture.naturalHeight;
    frame.style.setProperty("--ratio", ratio);
    fit();
  });
  picture.addEventListener("error", () => (note.textContent = t("kit.draw.failed")));
  new ResizeObserver(() => look({ scale: 1, x: 0, y: 0 })).observe(frame); // another width: turned, or a new text size
  buttons();

  const node = el("div", { class: "kit-draw", hook: "kit.draw" }, [
    el("div", { class: "kit-draw-picture" }, [frame]),
    note,
    el("div", { class: "kit-line" }, [kind, brushes]),
    el("div", { class: "kit-line" }, [undoButton, clearButton, whole]),
  ]);
  return { node, value: drawing, clear, undo };
}
