// PHONE-UX-03: the app's one drawn icon set, one icon for each meaning, drawn from path data on a 24 by 24 field.
// An icon is decoration: the control it sits in says what it does in words or with aria-label.

// The SVG namespace is read off the <svg> index.html keeps for this, so that no script holds an address.
const space = () => document.getElementById("svg-seed").content.firstElementChild.namespaceURI;

export const ICONS = {
  open: "M9 5l7 7-7 7", // opens something: a sheet, a picker, a screen
  close: "M6 6l12 12M18 6L6 18",
  back: "M20 12H5M11 6l-6 6 6 6",
  previous: "M18 6l-7 6 7 6M7 6v12",
  next: "M6 6l7 6-7 6M17 6v12",
  info: "M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18M12 11v6M12 7.5v.01",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  select: "M4 4h16v16H4zM8 12l3 3 5-6",
  delete: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5",
  favorite: "M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z",
  keep: "M3 4h18v4H3zM5 8v12h14V8M10 12h4",
  undo: "M9 14L4 9l5-5M4 9h10a5.5 5.5 0 0 1 0 11h-3",
  retry: "M20 12a8 8 0 1 1-2.3-5.6M20 3v4h-4",
  warning: "M12 4L2.5 20h19zM12 10v4M12 17v.01",
  done: "M5 13l4 4L19 7",
  queue: "M4 6h16M4 12h16M4 18h10",
  settings: "M4 7h9M17 7h3M15 5v4M4 17h3M11 17h9M9 15v4",
};

export function icon(name) {
  if (!Object.hasOwn(ICONS, name)) throw new Error(`no icon called ${name}`);
  const svg = space();
  const picture = document.createElementNS(svg, "svg");
  const marks = { class: "kit-icon", viewBox: "0 0 24 24", "aria-hidden": "true", focusable: "false", "data-icon": name };
  for (const [key, value] of Object.entries(marks)) picture.setAttribute(key, value);
  const line = document.createElementNS(svg, "path");
  line.setAttribute("d", ICONS[name]);
  picture.append(line);
  return picture;
}
