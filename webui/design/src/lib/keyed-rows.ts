// A list written as markup, redrawn without moving what the reader is looking at.
//
// A LIST STAYS STILL (operator, 2027-01-01): « les listes doivent rester immobiles quand des éléments en sortent, et
// quand on scrolle surtout ». Written whole at each answer of the server, Découvrir replaced every row under the finger,
// dozens of times in one scroll, and the browser lost the place it was holding. Only the rows that changed are touched
// here, and the row read stays where it was on the screen. A list React draws with keys has this already.

/** One row: what tells it from the others, and its markup, a single element. */
export type KeyedRow = { key: string; markup: string };

/** What a node on screen was drawn from. */
type Drawn = { key: string; markup: string; pattern: Element };

const drawnFrom = new WeakMap<Element, Drawn>();

/** The class of a row that is leaving: it collapses by itself and whoever sent it away takes it out. */
export const LEAVING = "gone";

/**
 * Parses a row's markup.
 *
 * @param markup The markup, a single element.
 * @returns The element.
 */
function parsed(markup: string): Element {
  const template = document.createElement("template");
  template.innerHTML = markup.trim();
  return template.content.firstElementChild as Element;
}

/**
 * Draws a row's new node.
 *
 * @param row The row.
 * @returns Its node.
 */
function drawn(row: KeyedRow): Element {
  const pattern = parsed(row.markup);
  const node = pattern.cloneNode(true) as Element;
  drawnFrom.set(node, { ...row, pattern });
  return node;
}

/**
 * Says what a node put there by someone else now stands for: an animation that moves nodes by hand leaves them so, and
 * the next drawing keeps them.
 *
 * @param node The node, which has the shape of the markup.
 * @param row The row it stands for.
 */
export function adopt(node: Element, row: KeyedRow): void {
  drawnFrom.set(node, { ...row, pattern: parsed(row.markup) });
}

/**
 * Brings what is on screen from one drawing to the next, touching only what differs between the two: what the page put
 * there since (a picture's arrival, a gesture's mark) stays.
 *
 * @param live The node on screen.
 * @param before What it was drawn from.
 * @param after What it is drawn from now.
 * @returns False when the two are not the same shape, and the node has to be replaced.
 */
function carry(live: Node, before: Node, after: Node): boolean {
  if (before.isEqualNode(after)) return true;
  if (before.nodeName !== after.nodeName || live.nodeName !== after.nodeName) return false;
  if (!(before instanceof Element) || !(after instanceof Element) || !(live instanceof Element)) {
    live.nodeValue = after.nodeValue;
    return true;
  }
  if (before.childNodes.length !== after.childNodes.length || live.childNodes.length !== after.childNodes.length) return false;
  for (const name of new Set([...before.getAttributeNames(), ...after.getAttributeNames()])) {
    const value = after.getAttribute(name);
    if (value === before.getAttribute(name)) continue;
    if (value === null) live.removeAttribute(name);
    else live.setAttribute(name, value);
  }
  return [...after.childNodes].every((child, index) => carry(live.childNodes[index], before.childNodes[index], child));
}

/**
 * The node to hold still: the first one on screen that stays, and that does not go further down its list.
 *
 * @param nodes The list's nodes, in order.
 * @param places Where each key stands in the next drawing.
 * @param edge The top of the scrolling view.
 * @returns The node, or undefined when none of those on screen stays.
 */
function readOne(nodes: readonly Element[], places: ReadonlyMap<string, number>, edge: number): Element | undefined {
  const placeOf = (node: Element): number | undefined => {
    const from = drawnFrom.get(node);
    return from === undefined || node.classList.contains(LEAVING) ? undefined : places.get(from.key);
  };
  const shown = nodes.filter((node) => placeOf(node) !== undefined && node.getBoundingClientRect().bottom > edge);
  return shown.find((node, index) => {
    const next = shown[index + 1];
    return next === undefined || (placeOf(node) as number) < (placeOf(next) as number);
  });
}

/**
 * Draws a list's rows, keeping the nodes of those that stay and the reader's place.
 *
 * @param box The element the rows are in, whose children are theirs alone.
 * @param rows The rows, in order.
 * @param port The view that scrolls them.
 */
export function drawKeyedRows(box: Element, rows: readonly KeyedRow[], port: Element | null): void {
  const places = new Map(rows.map((row, index) => [row.key, index]));
  const nodes = [...box.children];
  const scrolled = port !== null && port.scrollTop > 0;
  const held = scrolled ? readOne(nodes, places, port.getBoundingClientRect().top) : undefined;
  const heldKey = held === undefined ? undefined : drawnFrom.get(held)?.key;
  const heldTop = held?.getBoundingClientRect().top ?? 0;
  const kept = new Map<string, Element>();
  for (const node of nodes) {
    if (node.classList.contains(LEAVING)) continue;
    const key = drawnFrom.get(node)?.key;
    if (key === undefined || !places.has(key) || kept.has(key)) node.remove();
    else kept.set(key, node);
  }
  let at: Element | null = box.firstElementChild;
  const past = (): void => {
    while (at !== null && at.classList.contains(LEAVING)) at = at.nextElementSibling;
  };
  for (const row of rows) {
    past();
    let node = kept.get(row.key);
    const from = node === undefined ? undefined : (drawnFrom.get(node) as Drawn);
    if (node !== undefined && from !== undefined && from.markup !== row.markup) {
      const pattern = parsed(row.markup);
      if (carry(node, from.pattern, pattern)) drawnFrom.set(node, { ...row, pattern });
      else {
        const fresh = drawn(row);
        if (at === node) at = fresh;
        node.replaceWith(fresh);
        node = fresh;
      }
    }
    node ??= drawn(row);
    // ONE ROW SENT FURTHER DOWN is taken out here, rather than every row after it moved up one by one.
    if (at !== null && at !== node && at.nextElementSibling === node) {
      const sent = at;
      at = node;
      sent.remove();
    }
    if (at === node) at = node.nextElementSibling;
    else box.insertBefore(node, at);
  }
  if (port === null || heldKey === undefined) return;
  const now = [...box.children].find((node) => !node.classList.contains(LEAVING) && drawnFrom.get(node)?.key === heldKey);
  const moved = now === undefined ? 0 : now.getBoundingClientRect().top - heldTop;
  // WHAT THE BROWSER ALREADY HELD IS NOT TAKEN UP TWICE: only what is left is, and never for a rounding.
  if (Math.abs(moved) >= 1) port.scrollTop += moved;
}
