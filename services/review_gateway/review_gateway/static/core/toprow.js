// PHONE-TOP-SPACE: a sheet or form that is taller than the screen shows its action buttons at the top as well, in a row
// that stays in view. The copies only press the real buttons and follow them (gone, disabled, renamed, busy). They have
// no hook, class or text of their own (the words are drawn by CSS), so a test or a screen reader still finds one button.

const WATCHED = { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ["hidden", "disabled", "class", "aria-busy", "open"] };

// Without these the page works as before, with its buttons at the end only.
const canFollow = () => typeof MutationObserver === "function" && typeof ResizeObserver === "function";

const shown = (node) => !node.closest("[hidden]");

function copyOf(button) {
  const copy = document.createElement("button");
  copy.type = "button";
  copy.tabIndex = -1;
  copy.disabled = button.matches(":disabled");
  if (button.getAttribute("aria-busy")) copy.setAttribute("aria-busy", button.getAttribute("aria-busy"));
  if (/primary/.test(button.className)) copy.dataset.tone = "primary";
  else if (/delete|danger/.test(button.className)) copy.dataset.tone = "danger";
  const words = button.textContent.trim();
  if (words) copy.dataset.words = words;
  else copy.append(...[...button.querySelectorAll("svg")].map((icon) => icon.cloneNode(true)));
  copy.addEventListener("mousedown", (event) => event.preventDefault()); // the focus stays where it is
  copy.addEventListener("click", () => button.click());
  return copy;
}

// Keeps ``bar`` showing the buttons of ``buttons()`` while ``tall()``; ``put`` places the bar.
function mirror(bar, buttons, tall, put) {
  let drawn = [];
  let was = "";
  return () => {
    const found = buttons();
    if (!found.length || !tall(found)) {
      bar.remove();
      was = "";
      return;
    }
    const now = JSON.stringify(found.map((b) => [b.textContent, b.className, b.matches(":disabled"), b.getAttribute("aria-busy")]));
    // Rebuilt only on a change, so a ticking line elsewhere never takes a button from under a finger.
    if (now !== was || found.some((b, at) => b !== drawn[at])) bar.replaceChildren(...found.map(copyOf));
    was = now;
    drawn = found;
    if (!bar.isConnected) put(bar);
  };
}

const newBar = (place) => {
  const bar = document.createElement("div");
  bar.className = `top-actions top-actions-${place}`;
  bar.setAttribute("aria-hidden", "true");
  return bar;
};

function follow(node, sync) {
  const changes = new MutationObserver(() => {
    sync();
    changes.takeRecords(); // our own row is not news
  });
  changes.observe(node, WATCHED);
  new ResizeObserver(() => {
    sync();
    changes.takeRecords();
  }).observe(node);
  node.addEventListener("load", () => sync(), true); // a late picture makes the content taller
}

const buttonsOf = (row) => (row ? [...row.querySelectorAll("button:not(.help-info)")].filter(shown) : []);

// A sheet's row is the last one that is its own child; a row inside a card is copied only when it is the only row, so
// that one card's buttons never stand for the whole sheet.
function sheetRow(body) {
  const rows = [...body.querySelectorAll(".sheet-actions")].filter(shown);
  const own = rows.filter((row) => row.parentElement === body);
  return own.at(-1) || (rows.length === 1 ? rows[0] : null);
}

export function watchSheet(body) {
  if (!canFollow()) return;
  const bar = newBar("sheet");
  const tall = () => {
    const extra = bar.isConnected
      ? bar.offsetHeight - parseFloat(getComputedStyle(body).paddingTop) + parseFloat(getComputedStyle(bar).marginBottom)
      : 0;
    return body.scrollHeight - extra > body.clientHeight + 1;
  };
  follow(body, mirror(bar, () => buttonsOf(sheetRow(body)), tall, (node) => body.prepend(node)));
}

// A full screen's form marks the row (or the one button) to repeat with ``data-top``.
export function watchScreen(view) {
  if (!canFollow()) return;
  const bar = newBar("screen");
  const buttons = () => {
    const marked = [...view.querySelectorAll("[data-top]")].filter(shown).at(-1);
    return marked?.matches("button") ? [marked] : buttonsOf(marked);
  };
  // Out of sight: its end lies below what the screen shows when it is not scrolled.
  const tall = (found) => {
    const end = found[0].getBoundingClientRect().bottom + window.scrollY - (bar.isConnected ? bar.offsetHeight : 0);
    return end > window.innerHeight - (document.getElementById("tabs")?.offsetHeight || 0);
  };
  const sync = mirror(bar, buttons, tall, (node) => view.before(node));
  follow(view, sync);
  window.addEventListener("resize", sync);
}
