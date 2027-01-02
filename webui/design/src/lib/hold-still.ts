// A LIST STAYS WHERE IT IS READ, whatever draws it (operator, 2027-01-01: « les listes doivent rester immobiles »).
//
// An item that leaves or arrives ABOVE the reader moved every row under their eyes: a list written as one string and a
// windowed one both lose the node the browser was holding, and an older iPhone holds none. So the place is kept here,
// once, for every scrolling view, and the browser's own anchoring is off (`styles/base.css`): what is on screen is
// noted while nothing changes, and when the page changes, before it is painted, the view is scrolled by what its rows
// moved.
//
// IT KNOWS NO LIST: what it holds by is what can be tapped, named by the identifiers it carries, and the headings,
// folds and rows that bear none, each for as long as it is the same element saying the same thing.
//
// WHAT IT LEAVES ALONE: a view at its top, where what arrives is to be seen; a view somebody else scrolled in the same
// turn (a new drawing taken to its top); a change under the first row read, which moves nothing above; and a list put
// in another order, whose rows all go their own way.

/** What is scrolled: the shell's view, and each screen's own. */
const VIEWS = '#port, [data-part="viewport"]';

/** What a place can be held by. */
const HOLDS = 'a[href], button, [data-panel], [data-key], h1, h2, h3, summary, [data-part$="/row"]';

/** What a tap, a state or its place in the list writes on an element without making it another one. */
const PASSING = new Set(["feedback", "pressing", "loaded", "travel", "on", "open", "state", "focus", "active", "announced", "inLibrary", "dismissable"]);

/** What a tap opens or closes in place. */
const FOLDS = "summary, [aria-expanded]";

/** How long what a tap on a fold moves is the reader's own doing, in milliseconds. */
const UNFOLDING = 500;

/** How much of its words tells an element that bears no identifier. */
const WORDS = 24;

/** Under this many pixels, a move is a rounding. */
const ROUNDING = 1;

/** The elements numbered so far. */
let numbered = 0;

/** What was on screen in one view and where, when it was read at `readAt`; the view has since been scrolled to `scrolled`. */
export type Place = {
  readAt: number; scrolled: number; edge: number; foot: number; tops: Map<string, number>; sides: Map<string, Sides>;
};

/** Where a row starts and ends across the view, and its height. */
type Sides = readonly [left: number, right: number, height: number];

/** A row whose sides are not told is as wide as the view. */
const WHOLE_WIDTH: Sides = [0, 1, 0];

/** How much of a view may scroll by before it is read again: as much is read past its head and its foot. */
const READ_AGAIN = 0.5;

const places = new WeakMap<Element, Place>();
const numbers = new WeakMap<Element, number>();

/**
 * What tells one control from the others: its address, or the identifiers it carries.
 *
 * @param node The control.
 * @returns Its name; when it carries none, the element's own number and its first words, since a list drawn by place
 *   gives the same element to another row.
 */
export function nameOf(node: HTMLElement): string {
  const said = Object.entries(node.dataset).filter(([key, value]) => !PASSING.has(key) && value !== "");
  const href = node.getAttribute("href") ?? "";
  // A PART ALONE IS A KIND OF CONTROL, not one of them.
  if (href === "" && said.every(([key]) => key === "part")) {
    if (!numbers.has(node)) numbers.set(node, numbered += 1);
    return `#${numbers.get(node)} ${(node.textContent ?? "").trim().slice(0, WORDS)}`;
  }
  return [href, ...said.map(([key, value]) => `${key}=${value}`).sort()].join("|");
}

/**
 * What keeps a control on the screen by itself while its view scrolls. Asked anew each time: the same zone is pinned
 * in one of its page's layouts and scrolls in another.
 *
 * @param node The control.
 * @param view The view.
 * @param known What was answered in this reading.
 * @returns The pinned element it is in, or null.
 */
function pinOf(node: Element, view: Element, known: Map<Element, Element | null>): Element | null {
  if (node === view || node.parentElement === null) return null;
  const answered = known.get(node);
  if (answered !== undefined) return answered;
  const position = getComputedStyle(node).position;
  // PLACED BY WHAT IS OUTSIDE THE VIEW: a page's heading for a screen reader does not scroll with the page.
  const isOutside = position === "absolute" && !view.contains((node as HTMLElement).offsetParent);
  const pin = position === "sticky" || position === "fixed" || isOutside ? node : pinOf(node.parentElement, view, known);
  known.set(node, pin);
  return pin;
}

/**
 * Whether a control is in a closed fold: nobody reads it, and the browser gives it a place all the same, over what
 * stands under the fold.
 *
 * @param node The control.
 * @returns True when a fold above it is closed and it is not that fold's own line.
 */
function isFolded(node: Element): boolean {
  let fold = node.closest("details:not([open])");
  while (fold !== null) {
    if (!fold.querySelector(":scope > summary")?.contains(node)) return true;
    fold = fold.parentElement?.closest("details:not([open])") ?? null;
  }
  return false;
}

/**
 * Each control of a view by its name, those two bear the same name left out.
 *
 * @param view The view.
 * @param named What tells one control from the others.
 * @returns The controls, their tops and their sides.
 */
function controlsOf(view: Element, named = nameOf): Map<string, { node: HTMLElement; top: number; sides: Sides }> {
  const controls = new Map<string, { node: HTMLElement; top: number; sides: Sides }>();
  const twice = new Set<string>();
  for (const node of view.querySelectorAll<HTMLElement>(HOLDS)) {
    const box = node.getBoundingClientRect();
    if (box.height === 0 || isFolded(node)) continue;
    const name = named(node);
    if (controls.has(name)) twice.add(name);
    controls.set(name, { node, top: box.top, sides: [box.left, box.right, box.height] });
  }
  for (const name of twice) controls.delete(name);
  return controls;
}

/**
 * What is read of a view: the controls that start on the screen, under what is pinned over its head.
 *
 * @param view The view.
 * @param named What tells one control from the others.
 * @returns The top and the sides of each, by name, and the foot of what is pinned over the head of the view.
 */
function readIn(view: Element, named = nameOf): Pick<Place, "tops" | "sides" | "edge" | "foot"> {
  const { top: head, bottom: foot } = view.getBoundingClientRect();
  const known = new Map<Element, Element | null>();
  const read = new Map<string, number>();
  const across = new Map<string, Sides>();
  const reach = (foot - head) * READ_AGAIN + ROUNDING;
  let edge = head;
  for (const [name, { node, top, sides }] of controlsOf(view, named)) {
    // AS FAR AS THE VIEW MAY SCROLL before the next reading: what a scroll up uncovers is read too.
    if (top < head - reach || top >= foot + reach) continue;
    const pin = pinOf(node, view, known);
    if (pin === null) { read.set(name, top); across.set(name, sides); continue; }
    const box = pin.getBoundingClientRect();
    if (box.top <= head + ROUNDING) edge = Math.max(edge, box.bottom);
  }
  return { tops: read, sides: across, edge, foot };
}

/**
 * Where what was read stands once the view is scrolled further: scrolling moves every row alike, so nothing is measured.
 *
 * @param place What was read.
 * @returns The top of each row still on the screen, by name.
 */
export function carried({ readAt, scrolled, edge, foot, tops }: Omit<Place, "sides">): Map<string, number> {
  const by = scrolled - readAt;
  return new Map([...tops].map(([name, top]) => [name, top - by] as const).filter(([, top]) => top >= edge - ROUNDING && top < foot));
}

/** A row read, and where it stood. */
type Row = { top: number; side: Sides };

/**
 * The rows that stand at the left or at the right of all those of another group.
 *
 * @param group The rows of the group.
 * @param others The others.
 * @returns Those the group is neither over nor under.
 */
function besideOf<One extends Row>(group: readonly Row[], others: readonly One[]): One[] {
  const left = Math.min(...group.map(({ side }) => side[0]));
  const right = Math.max(...group.map(({ side }) => side[1]));
  return others.filter(({ side: [from, to] }) => to <= left || from >= right);
}

/**
 * The second column of a view, of which the first stayed: the rows that moved beside it. A button at the right of a row
 * further down is no column: what its row bears under the first group moved with it, at its height.
 *
 * @param still The rows that stayed.
 * @param gone The rows that moved.
 * @returns The rows of the second column; none in a single one.
 */
function secondColumn<One extends Row>(still: readonly Row[], gone: readonly One[]): One[] {
  const beside = besideOf(still, gone);
  const under = gone.filter((row) => !beside.includes(row));
  return beside.filter(({ top, side }) =>
    !under.some((row) => row.top < top + side[2] && top < row.top + row.side[2]));
}

/**
 * How wide the column of some rows is.
 *
 * @param rows The rows.
 * @returns From where the first starts to where the last ends, across the view; 0 when there is none.
 */
function widthOf(rows: readonly Row[]): number {
  if (rows.length === 0) return 0;
  return Math.max(...rows.map(({ side }) => side[1])) - Math.min(...rows.map(({ side }) => side[0]));
}

/**
 * How far the rows read have moved, all together.
 *
 * ONE PLACE WHERE THEY PART is a row that left or came between them: the rows above it are held, which are read first,
 * and those under it close up. A row sent under the others, or a poster gone to the line above, is no such
 * place: then, as when they part anywhere else, they are followed when most of them went the same way.
 *
 * A ROW THAT STAYED keeps the view where it is: what changed is under it. Save in two columns, a sheet's on a desktop,
 * which cannot both be held when one alone grows: the wider is what is read, and it is the one held. Their controls do not
 * tell it: a column of texts bears few.
 *
 * @param before Where they stood.
 * @param after Where they stand.
 * @param sides Where each starts and ends across the view.
 * @returns The distance; 0 when what is read has not moved, or when the rows do not agree.
 */
export function movedBy(
  before: ReadonlyMap<string, number>, after: ReadonlyMap<string, number>, sides: ReadonlyMap<string, Sides> = new Map(),
): number {
  const runs: { moved: number; from: number; to: number; rows: Row[] }[] = [];
  const counts = new Map<number, number>();
  const still: Row[] = [];
  const gone: (Row & { moved: number })[] = [];
  for (const [name, top] of [...before].sort(([, one], [, other]) => one - other)) {
    const now = after.get(name);
    if (now === undefined) continue;
    const moved = Math.round(now - top);
    const side = sides.get(name) ?? WHOLE_WIDTH;
    if (Math.abs(moved) < ROUNDING) { still.push({ top, side }); continue; }
    gone.push({ moved, top, side });
    counts.set(moved, (counts.get(moved) ?? 0) + 1);
    const last = runs.at(-1);
    if (last?.moved === moved) { last.to = now; last.rows.push({ top, side }); }
    else runs.push({ moved, from: now, to: now, rows: [{ top, side }] });
  }
  if (still.length > 0) {
    const column = secondColumn(still, gone);
    const went = new Set(column.map(({ moved }) => moved));
    return went.size === 1 && widthOf(column) > widthOf(still) ? column[0].moved : 0;
  }
  const [first, second] = runs;
  const isOnePlace = runs.length === 2 && first.rows.length > 1 && first.to < second.from;
  if (isOnePlace && besideOf(first.rows, second.rows).length === 0) return first.moved;
  const [most, count] = [...counts].reduce((best, one) => (one[1] > best[1] ? one : best), [0, 0]);
  return count * 2 > gone.length ? most : 0;
}

/**
 * How far to scroll a view for what is read to stand where the reader has it.
 *
 * A SCROLL NOT ANNOUNCED YET is the reader's own: WebKit moves the view before it says so, and a row that left in
 * between was taken for somebody's wish. What the scroll explains is left to it, and the rest alone is given back.
 *
 * @param place What was read.
 * @param now Where each control stands.
 * @param scrolled How far the view is scrolled by now, by a finger or by code.
 * @returns The distance; 0 when the rows did not move on the screen, whoever held them.
 */
export function owed(place: Place, now: ReadonlyMap<string, number>, scrolled: number): number {
  const onScreen = carried(place);
  if (scrolled === place.scrolled) return movedBy(onScreen, now, place.sides);
  // ONE THAT STANDS WHERE IT WAS, after a scroll, is one somebody held: the scroll was made for it.
  if ([...onScreen].some(([name, top]) => Math.abs((now.get(name) ?? Infinity) - top) < ROUNDING)) return 0;
  return movedBy(carried({ ...place, scrolled }), now, place.sides);
}

/**
 * What tells one control from the others in a view drawn again, where no element is the one it was.
 *
 * @param node The control.
 * @returns Its address or identifiers, as `nameOf`; when it carries none, its part and its first words.
 */
function lastingNameOf(node: HTMLElement): string {
  const name = nameOf(node);
  return name.startsWith("#") ? `${node.dataset.part ?? node.tagName} ${(node.textContent ?? "").trim().slice(0, WORDS)}` : name;
}

/** A row of a view left: its name, how far under the head of the view it stood, and its sides. */
export type Seen = [name: string, top: number, sides: Sides];

/**
 * What is on screen in a view being left, to be found again once it is drawn anew.
 *
 * @param view The view.
 * @returns The rows read, those pinned over its head left out.
 */
export function seenIn(view: Element): Seen[] {
  const head = view.getBoundingClientRect().top;
  const { tops, sides } = readIn(view, lastingNameOf);
  return [...tops].map(([name, top]) => [name, top - head, sides.get(name)!]);
}

/**
 * How far the rows a view was left on stand from where they were.
 *
 * @param view The view, drawn again.
 * @param seen What was on screen when it was left.
 * @returns The distance; null while most of those rows are not drawn: a view still filling would be set by its head.
 */
export function offBy(view: Element, seen: readonly Seen[]): number | null {
  const head = view.getBoundingClientRect().top;
  const now = new Map([...controlsOf(view, lastingNameOf)].map(([name, { top }]) => [name, top - head]));
  if (seen.filter(([name]) => now.has(name)).length * 2 <= seen.length) return null;
  return movedBy(new Map(seen.map(([name, top]) => [name, top])), now, new Map(seen.map(([name, , sides]) => [name, sides])));
}

/**
 * Notes what is on screen in a view.
 *
 * @param view The view.
 */
function note(view: Element): void {
  if (view.scrollTop <= 0) places.delete(view);
  else places.set(view, { readAt: view.scrollTop, scrolled: view.scrollTop, ...readIn(view) });
}

/**
 * Notes that a view was scrolled. Measuring every row at every step made a list of four hundred cost a frame each time
 * on a slow phone: what was read is carried along, and read again every half screen.
 *
 * @param view The view.
 */
function follow(view: Element): void {
  const place = places.get(view);
  if (place === undefined || view.scrollTop <= 0 || Math.abs(view.scrollTop - place.readAt) > view.clientHeight * READ_AGAIN) note(view);
  else place.scrolled = view.scrollTop;
}

/**
 * Whether nobody scrolled a view since it was read: it stands where it was, or its end came up to it.
 *
 * @param view The view.
 * @param scrolled How far it was scrolled.
 * @returns False when somebody took it elsewhere, its top included.
 */
export function isLeftAlone(view: Pick<Element, "scrollTop" | "scrollHeight" | "clientHeight">, scrolled: number): boolean {
  if (Math.abs(view.scrollTop - scrolled) < ROUNDING) return true;
  const end = view.scrollHeight - view.clientHeight;
  return view.scrollTop > 0 && end < scrolled && Math.abs(view.scrollTop - end) < ROUNDING;
}

/**
 * Gives a view back the place it was read at, after the page changed in it.
 *
 * @param view The view.
 */
function hold(view: Element): void {
  const place = places.get(view);
  if (place !== undefined && view.scrollTop > 0) {
    const now = new Map([...controlsOf(view)].map(([name, { top }]) => [name, top]));
    const moved = owed(place, now, isLeftAlone(view, place.scrolled) ? place.scrolled : view.scrollTop);
    // BY SO MUCH, NEVER TO A PLACE: Firefox drops the rest of a wheel's step when the view is sent to a place.
    if (moved !== 0) view.scrollBy({ top: moved, behavior: "instant" });
  }
  note(view);
}

/** Keeps every view of the page still, from now on. */
export function installHoldStill(): void {
  const sized = new WeakSet<Element>();
  const unfolded = new WeakMap<Element, number>();
  // A FOLD THE READER OPENS pushes down what is under it, and that is what they asked: given back, its own heading left
  // by the top as soon as the head covered a part of it.
  document.addEventListener("click", (event) => {
    const view = (event.target as Element).closest?.(FOLDS)?.closest(VIEWS);
    if (view) unfolded.set(view, performance.now());
  }, { capture: true });
  const settle = (view: Element): void => {
    if (performance.now() - (unfolded.get(view) ?? -UNFOLDING) < UNFOLDING) note(view);
    else hold(view);
  };
  // WHAT GROWS OR CLOSES BY ITSELF changes no node (a picture that lands, a row that collapses): held as it goes.
  const sizes = new ResizeObserver((entries) => {
    for (const view of new Set(entries.map((entry) => entry.target.closest(VIEWS)))) if (view !== null) settle(view);
  });
  document.addEventListener("scroll", (event) => {
    if (event.target instanceof Element && event.target.matches(VIEWS)) follow(event.target);
  }, { capture: true, passive: true });
  new MutationObserver((changes) => {
    const views = new Set<Element>();
    for (const change of changes) {
      const view = (change.target instanceof Element ? change.target : change.target.parentElement)?.closest(VIEWS);
      if (view) views.add(view);
    }
    for (const view of views) {
      for (const child of view.children) if (!sized.has(child)) { sized.add(child); sizes.observe(child); }
      settle(view);
    }
  }).observe(document.documentElement, {
    // A LINE PLACED BY ITS STYLE moves with no node changed: a windowed gallery measures its lines after drawing them.
    childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ["style"],
  });
}
