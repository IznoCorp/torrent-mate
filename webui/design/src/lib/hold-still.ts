// A LIST STAYS WHERE IT IS READ, whatever draws it (operator, 2027-01-01: « les listes doivent rester immobiles »).
//
// An item that leaves or arrives ABOVE the reader moved every row under their eyes: a list written as one string and a
// windowed one both lose the node the browser was holding, and an older iPhone holds none. So the place is kept here,
// once, for every scrolling view: what is on screen is noted while nothing changes, and when the page changes, before
// it is painted, the view is scrolled by what its rows moved.
//
// IT KNOWS NO LIST: what it holds by is what can be tapped, named by the identifiers it carries, and the headings,
// folds and rows that bear none, each for as long as it is the same element.
//
// WHAT IT LEAVES ALONE: a view at its top, where what arrives is to be seen; a view somebody else scrolled in the same
// turn (a new drawing taken to its top); a change under the first row read, which moves nothing above; and a list put
// in another order, whose rows all go their own way.

/** What is scrolled: the shell's view, and each screen's own. */
const VIEWS = '#port, [data-part="viewport"]';

/** What a place can be held by. */
const HOLDS = 'a[href], button, [data-panel], [data-key], h1, h2, h3, summary, [data-part$="/row"]';

/** What a tap or a state writes on an element without making it another one. */
const PASSING = new Set(["feedback", "pressing", "loaded", "travel", "on", "open", "state", "focus", "active", "announced", "inLibrary"]);

/** Under this many pixels, a move is a rounding. */
const ROUNDING = 1;

/** The elements numbered so far. */
let numbered = 0;

/** What was on screen in one view, and where. */
type Place = { scrolled: number; tops: Map<string, number> };

const places = new WeakMap<Element, Place>();
const numbers = new WeakMap<Element, number>();
const pinned = new WeakMap<Element, Element | null>();

/**
 * What tells one control from the others: its address, or the identifiers it carries.
 *
 * @param node The control.
 * @returns Its name; the element's own number when it carries none.
 */
export function nameOf(node: HTMLElement): string {
  const said = Object.entries(node.dataset).filter(([key, value]) => !PASSING.has(key) && value !== "");
  const href = node.getAttribute("href") ?? "";
  // A PART ALONE IS A KIND OF CONTROL, not one of them.
  if (href === "" && said.every(([key]) => key === "part")) {
    if (!numbers.has(node)) numbers.set(node, numbered += 1);
    return `#${numbers.get(node)}`;
  }
  return [href, ...said.map(([key, value]) => `${key}=${value}`).sort()].join("|");
}

/**
 * What keeps a control on the screen by itself while its view scrolls.
 *
 * @param node The control.
 * @param view The view.
 * @returns The pinned element it is in, or null.
 */
function pinOf(node: Element, view: Element): Element | null {
  if (node === view || node.parentElement === null) return null;
  const known = pinned.get(node);
  if (known !== undefined) return known;
  const position = getComputedStyle(node).position;
  const pin = position === "sticky" || position === "fixed" ? node : pinOf(node.parentElement, view);
  pinned.set(node, pin);
  return pin;
}

/**
 * Where each control of a view stands, those two bear the same name left out.
 *
 * @param view The view.
 * @returns The top of each, by name, and the foot of what is pinned over the head of the view.
 */
function topsOf(view: Element): { tops: Map<string, number>; edge: number } {
  const head = view.getBoundingClientRect().top;
  const pins = new Set<Element>();
  const tops = new Map<string, number>();
  const twice = new Set<string>();
  for (const node of view.querySelectorAll<HTMLElement>(HOLDS)) {
    const box = node.getBoundingClientRect();
    if (box.height === 0) continue;
    const pin = pinOf(node, view);
    if (pin !== null) { pins.add(pin); continue; }
    const name = nameOf(node);
    if (tops.has(name)) twice.add(name);
    tops.set(name, box.top);
  }
  for (const name of twice) tops.delete(name);
  let edge = head;
  for (const pin of pins) {
    const box = pin.getBoundingClientRect();
    if (box.top <= head + ROUNDING) edge = Math.max(edge, box.bottom);
  }
  return { tops, edge };
}

/**
 * What is read of a view: the controls that start on the screen, under what is pinned over its head.
 *
 * @param view The view.
 * @returns The top of each, by name.
 */
function readIn(view: Element): Map<string, number> {
  const { tops, edge } = topsOf(view);
  const foot = view.getBoundingClientRect().bottom;
  return new Map([...tops].filter(([, top]) => top >= edge - ROUNDING && top < foot));
}

/**
 * How far the rows read have moved, all together.
 *
 * @param before Where they stood.
 * @param after Where they stand.
 * @returns The distance; 0 when one of them has not moved, or when they do not agree.
 */
export function movedBy(before: ReadonlyMap<string, number>, after: ReadonlyMap<string, number>): number {
  const counts = new Map<number, number>();
  let stayed = 0;
  for (const [name, top] of before) {
    const now = after.get(name);
    if (now === undefined) continue;
    const moved = Math.round(now - top);
    if (Math.abs(moved) < ROUNDING) return 0;
    stayed += 1;
    counts.set(moved, (counts.get(moved) ?? 0) + 1);
  }
  const [most, count] = [...counts].reduce((best, one) => (one[1] > best[1] ? one : best), [0, 0]);
  return count * 2 > stayed ? most : 0;
}

/**
 * Notes what is on screen in a view.
 *
 * @param view The view.
 */
function note(view: Element): void {
  if (view.scrollTop <= 0) places.delete(view);
  else places.set(view, { scrolled: view.scrollTop, tops: readIn(view) });
}

/**
 * Gives a view back the place it was read at, after the page changed in it.
 *
 * @param view The view.
 */
function hold(view: Element): void {
  const place = places.get(view);
  // SCROLLED IN THE SAME TURN: whoever did it has put the reader where it wanted.
  if (place !== undefined && Math.abs(view.scrollTop - place.scrolled) < ROUNDING) {
    const moved = movedBy(place.tops, topsOf(view).tops);
    if (moved !== 0) view.scrollTop += moved;
  }
  note(view);
}

/** Keeps every view of the page still, from now on. */
export function installHoldStill(): void {
  const sized = new WeakSet<Element>();
  // WHAT GROWS OR CLOSES BY ITSELF changes no node: what is on screen is noted again as it goes.
  const sizes = new ResizeObserver((entries) => {
    for (const view of new Set(entries.map((entry) => entry.target.closest(VIEWS)))) if (view !== null) note(view);
  });
  document.addEventListener("scroll", (event) => {
    if (event.target instanceof Element && event.target.matches(VIEWS)) note(event.target);
  }, { capture: true, passive: true });
  new MutationObserver((changes) => {
    const views = new Set<Element>();
    for (const change of changes) {
      const view = (change.target instanceof Element ? change.target : change.target.parentElement)?.closest(VIEWS);
      if (view) views.add(view);
    }
    for (const view of views) {
      for (const child of view.children) if (!sized.has(child)) { sized.add(child); sizes.observe(child); }
      hold(view);
    }
  }).observe(document.documentElement, {
    // A LINE PLACED BY ITS STYLE moves with no node changed: a windowed gallery measures its lines after drawing them.
    childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ["style"],
  });
}
