// WHICH NAVIGATION GROUP DRAWS ITS LINE — the one whose first entry is above the cut.
//
// The navigation scrolls, and the appearance under it draws its own line on the cut. A group whose
// top border sat just above that cut, its heading and its entries below it, showed a SECOND line,
// parallel to the appearance's, with an empty band between them: the product's « Configuration » at a
// window about 660 px tall, the maquette's group at 1280 × 800. A line that separates nothing the
// reader can see is not drawn: a group draws its line once its first entry is above the cut.
//
// THE LINE IS MADE TRANSPARENT, NEVER REMOVED. Its width stays, so the layout does not move when the
// mark changes — a moved layout would move the entry the observer reads, and the mark would chase
// itself.
//
// THE FIRST READING IS SYNCHRONOUS. The observer reports on a later frame; the menu's first frame
// would show both lines before it. `install` reads the geometry once itself.
//
// EVERY GROUP IS READ AGAIN, FROM ITS OWN RECT, on every observer record and on every scroll — never
// only the record's target from the ratio it reports. An observer reads « above the top » and « below
// the cut » as the same ratio 0, so a jump from one to the other in a single frame (a scrollbar drag, a
// Tab wrapping onto the first entry) crossed no threshold: no record came, and the group kept the line
// it had above the top — two lines again, at 1280 × 560. The scroll listener catches that jump; the
// observer still catches what moves the cut without a scroll, a resize. The listener is passive and
// reads at most once a frame: a frame requested from a scroll event runs before that frame paints.

/** The attribute a navigation group carries while its line is not drawn (`drawerGroup`). */
export const UNRULED = "data-unruled";

/**
 * Says whether a group draws its line.
 *
 * Args:
 *     entryBottom: The bottom of the group's first entry, in viewport pixels.
 *     cutBottom: The bottom of the navigation's visible area, in viewport pixels.
 *
 * Returns:
 *     True when the first entry ends above the cut, or on it; half a pixel is forgiven, the
 *     rounding of a fractional layout.
 */
export function ruled(entryBottom: number, cutBottom: number): boolean {
  return entryBottom <= cutBottom + 0.5;
}

/** Marks or unmarks one group from its first entry's bottom and the cut's. */
function mark(group: Element, entryBottom: number, cutBottom: number): void {
  if (ruled(entryBottom, cutBottom)) group.removeAttribute(UNRULED);
  else group.setAttribute(UNRULED, "");
}

/**
 * Keeps each navigation group's line drawn only while its first entry is above the cut.
 *
 * Args:
 *     nav: The navigation, the scroll container whose visible area is the cut.
 *
 * Returns:
 *     The cleanup: the observer disconnected and every mark taken off.
 */
export function installGroupRules(nav: HTMLElement): () => void {
  const owners = new Map<Element, Element>();
  for (const group of nav.querySelectorAll(":scope > .grp")) {
    const first = group.querySelector("a, button");
    if (first) owners.set(first, group);
  }
  const markAll = (): void => {
    // The visible area of a scroll container is its padding box: its top border, then its client height.
    const cutBottom = nav.getBoundingClientRect().top + nav.clientTop + nav.clientHeight;
    for (const [first, group] of owners) mark(group, first.getBoundingClientRect().bottom, cutBottom);
  };
  markAll();

  // Thresholds 0 and 1: an entry moved by a resize records as it stops, or starts, being whole.
  const observer = new IntersectionObserver(markAll, { root: nav, threshold: [0, 1] });
  for (const first of owners.keys()) observer.observe(first);
  let frame = 0;
  const onScroll = (): void => {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      markAll();
    });
  };
  nav.addEventListener("scroll", onScroll, { passive: true });
  return () => {
    observer.disconnect();
    nav.removeEventListener("scroll", onScroll);
    cancelAnimationFrame(frame);
    for (const group of owners.values()) group.removeAttribute(UNRULED);
  };
}
