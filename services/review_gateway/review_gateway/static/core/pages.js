// PHONE-UX-22: the lists are read a page at a time. A page the phone already holds is asked for with its version, and
// an unchanged one answers short. More is read when the end of a list comes near.

import { api } from "./api.js";
import { el } from "./dom.js";
import { t } from "./labels.js";

const MOST = 500; // the gateway's page bound
const KEPT = 40; // answers held to be asked for again
const held = new Map(); // address -> the last full answer and its version

async function page(path, query, limit, after) {
  const params = new URLSearchParams({ ...query, limit, ...(after ? { after } : {}) });
  const address = `${path}?${params}`;
  const last = held.get(address);
  params.set("version", last?.version || "");
  const body = await api(`${path}?${params}`);
  // A copy either way: what is on screen is marked with the phone's own unsent decisions, which may be taken back.
  if (body.unchanged) return { ...structuredClone(last), ...body };
  held.delete(address);
  held.set(address, structuredClone(body));
  if (held.size > KEPT) held.delete(held.keys().next().value); // the one asked for longest ago
  return body;
}

// The entries under ``name``: the first ``want`` of the list (Infinity: all of it), or those after the cursor ``after``.
// The rest of the answer is the last page's: ``next`` (null at the end) and ``totals`` of the whole list.
export async function readPages(path, query, name, want, after = null) {
  const rows = [];
  let body;
  do {
    body = await page(path, query, Math.min(want - rows.length, MOST), after);
    rows.push(...body[name]);
    after = body.next;
  } while (after && rows.length < want);
  return { ...body, [name]: rows };
}

// The end of a list that goes on: when it comes near the screen, ``load(node)`` reads more. It is a button too, so a
// read that failed is tried again with a tap.
export function moreButton(load) {
  const node = el("button", { type: "button", class: "wide", text: t("core.show_more"), hook: "core.more" });
  let busy = false;
  const next = async () => {
    if (busy) return;
    busy = true;
    watch.unobserve(node);
    try {
      await load(node);
      if (node.isConnected) watch.observe(node); // asked again: it may still be near the screen
    } catch (error) {
      console.warn("more of the list", error);
    }
    busy = false;
  };
  const watch = new IntersectionObserver((entries) => entries.some((entry) => entry.isIntersecting) && next(), { rootMargin: "600px" });
  node.addEventListener("click", next);
  watch.observe(node);
  return node;
}
