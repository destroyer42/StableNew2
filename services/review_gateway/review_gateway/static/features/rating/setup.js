// MOVE-B2: the Movement setup screen. A To Rate set with form "setup" shows this instead of rating controls: the
// picture as the video's frame, a circle on what should move, the way it goes drawn with a finger, and the motion
// words. Saving goes straight to the gateway (not the answers outbox), so a refusal is shown with its reason.

import { api } from "../../core/api.js";
import { refreshSection, section } from "../../core/catalog.js";
import { el, toast } from "../../core/dom.js";

const MIN = 4;
const MAX = 12;
const POINTS = 23; // after the circle's centre: MAX_LINE_POINTS is 24
const HOLDS = 5; // MAX_PATHS is 6, one of them the move
// The SVG namespace is read off the <svg> index.html keeps, as core/kit/icons.js does: no script holds an address.
const space = () => document.getElementById("svg-seed").content.firstElementChild.namespaceURI;
const drafts = new Map(); // task/item -> what is on the screen and not saved yet

export const isSetup = (task) => task.form === "setup";

const clamp = (value) => Math.min(1, Math.max(0, value));
const round = (value) => Math.round(value * 100000) / 100000;
const keyOf = (task, itemId) => `${task.task_id}/${itemId}`;
const saved = (task, itemId) =>
  task.answers.find((a) => a.item_id === itemId && !a.clip_id)?.values?.setup || null;
const countOf = (answer) => (answer?.use ? answer.setups.length : 0);
export const setupCount = (task) => task.items.reduce((sum, item) => sum + countOf(saved(task, item.item_id)), 0);

const emptySetup = () => ({ prompt: "", spot: null, strokes: [], holds: [] });

function fromAnswer(answer) {
  const setups = (answer?.use ? answer.setups : []).map((setup) => {
    const move = setup.paths.paths.find((path) => path.kind === "move");
    return {
      prompt: setup.prompt,
      spot: { ...move.spot },
      strokes: [move.line.slice(1)],
      holds: setup.paths.paths.filter((path) => path.kind === "hold").map((path) => ({ ...path.spot })),
    };
  });
  return { use: Boolean(answer?.use), setups: setups.length ? setups : [emptySetup()], at: 0 };
}

// The pilot's cover crop: the frame the clip has, as shares of the picture.
function frameOf(width, height) {
  const [w, h] = width > height ? [832, 480] : [480, 832];
  const scale = Math.max(w / width, h / height);
  const share = { width: Math.min(1, w / (width * scale)), height: Math.min(1, h / (height * scale)) };
  const crop = { x: (1 - share.width) / 2, y: (1 - share.height) / 2, ...share };
  return { width: w, height: h, crop: Object.fromEntries(Object.entries(crop).map(([k, v]) => [k, round(v)])) };
}

// At most POINTS points, evenly spaced along what was drawn.
function sample(points) {
  if (points.length <= POINTS) return points;
  const lengths = [0];
  for (let i = 1; i < points.length; i += 1) {
    lengths.push(lengths[i - 1] + Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y));
  }
  const out = [];
  for (let n = 1, i = 1; n <= POINTS; n += 1) {
    const target = (lengths[lengths.length - 1] * n) / POINTS;
    while (i < points.length - 1 && lengths[i] < target) i += 1;
    out.push(points[i]);
  }
  return out.filter((point, n) => n === 0 || point !== out[n - 1]);
}

function answerOf(draft, frame) {
  if (!draft.use) return { use: false };
  const setups = draft.setups.map((setup) => {
    const centre = { x: setup.spot.x, y: setup.spot.y };
    const move = { kind: "move", spot: setup.spot, line: [centre, ...sample(setup.strokes.flat())] };
    const holds = setup.holds.map((spot) => ({ kind: "hold", spot }));
    return { prompt: setup.prompt, paths: { version: 1, frame, paths: [move, ...holds] } };
  });
  return { use: true, setups };
}

function missing(draft) {
  if (!draft.use) return "";
  for (const [n, setup] of draft.setups.entries()) {
    const which = draft.setups.length > 1 ? `Setup ${n + 1}: ` : "";
    if (!setup.spot) return `${which}tap the picture to place the circle.`;
    if (!setup.strokes.flat().length) return `${which}choose Path and draw the way it goes.`;
    if (!setup.prompt.trim()) return `${which}write the motion.`;
  }
  return "";
}

const shape = (name, attributes) => {
  const node = document.createElementNS(space(), name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
};

// The picture with the cut-off part dimmed, and what is drawn on it. ``tool`` says what a touch does.
function stage(source, draft, tool, changed) {
  const svg = shape("svg", { class: "su-draw", "data-hook": "setup.draw", preserveAspectRatio: "none" });
  const image = el("img", { class: "su-picture", src: source, alt: "Source picture" });
  let frame = null;
  let box = null; // the frame in picture pixels

  const toPicture = (point) => [box.x + point.x * box.width, box.y + point.y * box.height];
  const draw = () => {
    if (!box) return;
    const [w, h] = [image.naturalWidth, image.naturalHeight];
    const setup = draft.setups[draft.at];
    const short = Math.min(box.width, box.height);
    const nodes = [
      shape("path", {
        class: "su-outside",
        "fill-rule": "evenodd",
        d: `M0 0H${w}V${h}H0Z M${box.x} ${box.y}H${box.x + box.width}V${box.y + box.height}H${box.x}Z`,
      }),
    ];
    const ring = (spot, kind) => {
      const [cx, cy] = toPicture(spot);
      return shape("circle", { class: kind, cx, cy, r: spot.radius * short, "data-hook": `setup.${kind.slice(3)}` });
    };
    if (draft.use) {
      nodes.push(...setup.holds.map((spot) => ring(spot, "su-hold")));
      if (setup.spot) {
        const line = [setup.spot, ...setup.strokes.flat()].map(toPicture);
        nodes.push(ring(setup.spot, "su-spot"));
        if (line.length > 1) {
          nodes.push(shape("polyline", { class: "su-line", points: line.join(" "), "data-hook": "setup.line" }));
          const [cx, cy] = line[line.length - 1];
          nodes.push(shape("circle", { class: "su-end", cx, cy, r: short / 60 }));
        }
      }
    }
    svg.replaceChildren(...nodes);
  };

  const at = (event) => {
    const rect = svg.getBoundingClientRect();
    const x = ((event.clientX - rect.left) / rect.width) * image.naturalWidth;
    const y = ((event.clientY - rect.top) / rect.height) * image.naturalHeight;
    return { x: round(clamp((x - box.x) / box.width)), y: round(clamp((y - box.y) / box.height)) };
  };
  let stroke = null;
  const touch = (event, start) => {
    const setup = draft.setups[draft.at];
    const point = at(event);
    if (tool.name === "circle") setup.spot = { ...point, radius: tool.radius };
    else if (tool.name === "hold") {
      if (start && setup.holds.length < HOLDS) setup.holds.push({ ...point, radius: tool.radius });
    } else if (setup.spot) {
      if (start) setup.strokes.push((stroke = []));
      const last = stroke.at(-1);
      // A finger held still gives the same place again and again.
      if (!last || Math.hypot(point.x - last.x, point.y - last.y) > 0.005) stroke.push(point);
    }
    changed();
    draw();
  };
  svg.addEventListener("pointerdown", (event) => {
    if (!box || !draft.use) return;
    event.preventDefault();
    svg.setPointerCapture(event.pointerId);
    touch(event, true);
    const move = (next) => tool.name !== "hold" && touch(next, false);
    const end = () => {
      svg.removeEventListener("pointermove", move);
      stroke = null;
    };
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerup", end, { once: true });
    svg.addEventListener("pointercancel", end, { once: true });
  });
  image.addEventListener("load", () => {
    const [w, h] = [image.naturalWidth, image.naturalHeight];
    frame = frameOf(w, h);
    box = { x: frame.crop.x * w, y: frame.crop.y * h, width: frame.crop.width * w, height: frame.crop.height * h };
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    draw();
  });
  return { node: el("div", { class: "su-stage" }, [image, svg]), draw, frame: () => frame };
}

function ideas(fill) {
  const select = el("select", { class: "su-ideas", "aria-label": "Motion ideas", hook: "setup.ideas" });
  const load = () => {
    const found = section("motion_prompts")?.body; // the lists Motion ideas shows (features/motion)
    const lines = ["saved", "kept"].flatMap((name) => (found && Array.isArray(found[name]) ? found[name] : []));
    select.hidden = !lines.length;
    select.replaceChildren(
      el("option", { value: "", text: "Motion ideas…" }),
      ...lines.map((idea) => el("option", { value: idea.text, text: idea.text })),
    );
  };
  load();
  Promise.resolve(refreshSection("motion_prompts", 60000))
    .then(load)
    .catch(() => {});
  select.addEventListener("change", () => select.value && fill(select.value));
  return select;
}

/** The screen for one picture. ``keep(answer)`` records a saved answer in the task and refreshes the footer. */
export function setupNodes(task, item, { source, keep }) {
  const key = keyOf(task, item.item_id);
  const draft = drafts.get(key) || fromAnswer(saved(task, item.item_id));
  const tool = { name: "circle", radius: 0.12 };
  const root = el("div", { class: "su" });
  const status = el("p", { class: "su-status", role: "status", hook: "setup.status" });
  const changed = () => {
    drafts.set(key, draft);
    status.textContent = "Not stored yet.";
  };
  const picture = stage(source, draft, tool, changed);

  async function save() {
    const problem = missing(draft);
    if (problem) return (status.textContent = problem);
    const answer = answerOf(draft, picture.frame());
    status.textContent = "Saving…";
    try {
      await api(`/api/rating/tasks/${encodeURIComponent(task.task_id)}/answers`, {
        item_id: item.item_id,
        clip_id: "",
        values: { setup: answer },
        notes: "",
      });
    } catch (error) {
      status.textContent = error.offline ? "Needs you: no connection." : `Needs you: ${error.reason || error.code}`;
      return;
    }
    drafts.delete(key);
    keep(answer);
    status.textContent = answer.use ? "Saved." : "Saved: this picture is left out.";
    toast("Saved");
  }

  const button = (text, hook, onclick, extra = {}) =>
    el("button", { type: "button", text, hook, onclick, ...extra });
  const controls = () => {
    const use = el("input", { type: "checkbox", hook: "setup.use", ...(draft.use ? { checked: "" } : {}) });
    use.addEventListener("change", () => {
      draft.use = use.checked;
      changed();
      render();
    });
    const nodes = [el("label", { class: "su-use" }, [use, el("span", { text: "Use this picture" })])];
    if (!draft.use) return nodes;
    const setup = draft.setups[draft.at];
    if (draft.setups.length > 1) {
      nodes.push(
        el(
          "div",
          { class: "tools" },
          draft.setups.map((_, n) =>
            button(`Setup ${n + 1}`, `setup.tab-${n + 1}`, () => ((draft.at = n), render()), {
              class: "grow",
              "aria-pressed": String(n === draft.at),
            }),
          ),
        ),
      );
    }
    const size = el("input", { type: "range", min: "0.03", max: "0.5", step: "0.01", hook: "setup.size" });
    const sized = () => (tool.name === "hold" ? setup.holds.at(-1) : setup.spot);
    size.value = String(sized()?.radius ?? tool.radius);
    size.addEventListener("input", () => {
      tool.radius = Number(size.value);
      const spot = sized();
      if (spot) {
        spot.radius = tool.radius;
        changed();
        picture.draw();
      }
    });
    tool.radius = Number(size.value);
    const choose = (name) => {
      tool.name = name;
      render();
    };
    const without = (all) => {
      const current = draft.setups[draft.at];
      if (tool.name === "hold") current.holds = all ? [] : current.holds.slice(0, -1);
      else if (tool.name === "path") current.strokes = all ? [] : current.strokes.slice(0, -1);
      else Object.assign(current, { spot: null, strokes: [] });
      changed();
      render();
    };
    nodes.push(
      el("div", { class: "tools" }, [
        ...[
          ["circle", "Circle"],
          ["path", "Path"],
          ["hold", "Hold"],
        ].map(([name, text]) =>
          button(text, `setup.tool-${name}`, () => choose(name), {
            class: "grow",
            "aria-pressed": String(tool.name === name),
          }),
        ),
        button("Undo", "setup.undo", () => without(false)),
        button("Clear", "setup.clear", () => without(true)),
      ]),
      el("label", { class: "su-size" }, [el("span", { text: "Size" }), size]),
    );
    const prompt = el("textarea", { class: "su-prompt", rows: "3", maxlength: "500", hook: "setup.prompt" });
    prompt.value = setup.prompt;
    prompt.addEventListener("input", () => {
      setup.prompt = prompt.value;
      changed();
    });
    const fill = (text) => {
      prompt.value = text;
      setup.prompt = text;
      changed();
    };
    nodes.push(el("label", { class: "su-words" }, [el("span", { text: "Motion" }), prompt]), ideas(fill));
    nodes.push(
      draft.setups.length < 2
        ? button("Add a second setup", "setup.add", () => {
            draft.setups.push({ ...emptySetup(), prompt: setup.prompt });
            draft.at = 1;
            tool.name = "circle";
            changed();
            render();
          })
        : button("Remove this setup", "setup.remove", () => {
            draft.setups.splice(draft.at, 1);
            draft.at = 0;
            changed();
            render();
          }),
    );
    return nodes;
  };
  const holder = el("div", { class: "su-controls" });
  function render() {
    holder.replaceChildren(...controls());
    picture.draw();
  }
  root.append(picture.node, holder, button("Save this picture", "setup.save", save, { class: "primary" }), status);
  if (drafts.has(key)) status.textContent = "Not stored yet.";
  render();
  return [root];
}

export function setupFooter(button, task) {
  const count = setupCount(task);
  const fits = count >= MIN && count <= MAX;
  button.disabled = !fits;
  button.textContent = fits ? `Submit ${count} setups` : `${count} setups saved (need ${MIN} to ${MAX})`;
}

/** Before Submit: the confirm sheet's words, or null when something on the screen is not saved. */
export function setupAsk(task) {
  if (task.items.some((item) => drafts.has(keyOf(task, item.item_id)))) {
    toast("Save the picture you changed first.");
    return null;
  }
  const left = task.items.filter((item) => !saved(task, item.item_id)).length;
  return {
    title: `Submit ${setupCount(task)} setups?`,
    text: left ? `The ${left} pictures you did not set up are left out.` : "They cannot be changed afterwards.",
    confirm: "Submit",
    hook: "rating.submit",
  };
}

/** Every picture needs an answer: the untouched ones are left out. */
export async function skipRest(task, keep) {
  for (const item of task.items) {
    if (saved(task, item.item_id)) continue;
    await api(`/api/rating/tasks/${encodeURIComponent(task.task_id)}/answers`, {
      item_id: item.item_id,
      clip_id: "",
      values: { setup: { use: false } },
      notes: "",
    });
    keep(item.item_id, { use: false });
  }
}
