// A list written as markup, redrawn by touching only the rows that changed.
//
// A LIST STAYS STILL (operator, 2027-01-01): « les listes doivent rester immobiles quand des éléments en sortent, et
// quand on scrolle surtout ». Written whole at each answer of the server, Découvrir replaced every row under the finger,
// dozens of times in one scroll, and the browser lost the place it was holding. Only the rows that changed are touched
// here. A list React draws with keys has this already, and the place read is `lib/hold-still.ts`'s, for both.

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
 * Draws a list's rows, keeping the nodes of those that stay. The reader's place is kept for every view, apart from
 * who draws it (`lib/hold-still.ts`).
 *
 * @param box The element the rows are in, whose children are theirs alone.
 * @param rows The rows, in order.
 */
export function drawKeyedRows(box: Element, rows: readonly KeyedRow[]): void {
  const wanted = new Set(rows.map((row) => row.key));
  const nodes = [...box.children];
  const kept = new Map<string, Element>();
  for (const node of nodes) {
    if (node.classList.contains(LEAVING)) continue;
    const key = drawnFrom.get(node)?.key;
    if (key === undefined || !wanted.has(key) || kept.has(key)) node.remove();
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
}
