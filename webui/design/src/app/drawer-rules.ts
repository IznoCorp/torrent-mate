// WHICH NAVIGATION GROUP DRAWS ITS LINE — the one whose heading is seen whole above the cut.
//
// The navigation scrolls, and the appearance under it draws its own line on the cut. A group whose
// top border sat just above that cut, its heading and its entries below it, showed a SECOND line,
// parallel to the appearance's, with an empty band between them: the product's « Configuration » at a
// window about 660 px tall, the maquette's group at 1280 × 800. A line that separates nothing the
// reader can see is not drawn.
//
// THE LINE FOLLOWS THE HEADING, NOT THE FIRST ENTRY. Following the first entry left a heading shown
// on the cut, its entries under it, with no line above it: at 1280 × 560, after a jump back to the top,
// « SYSTÈME » read as the end of « Découvrir », two groups merged. The heading is what names the group,
// so the line goes with it: drawn once the INK of the heading's text is seen whole above the cut, not
// drawn while the cut slices it. Not the element's box, whose padding would draw the line over an empty
// band; not the text's line box either (a range over it), whose leading under the capitals left
// « CONFIGURATION » read whole on the cut, with no line, at 1280 × 680–682. A heading the rail does not
// draw (folded) leaves the decision to the first entry.
//
// THE LINE IS MADE TRANSPARENT, NEVER REMOVED. Its width stays, so the layout does not move when the
// mark changes — a moved layout would move the heading the observer reads, and the mark would chase
// itself.
//
// THE FIRST READING IS SYNCHRONOUS. The observer reports on a later frame; the menu's first frame
// would show both lines before it. `install` reads the geometry once itself.
//
// EVERY GROUP IS READ AGAIN, FROM ITS OWN RECTS, on every observer record and on every scroll — never
// only the record's target from the ratio it reports. An observer reads « above the top » and « below
// the cut » as the same ratio 0, so a jump from one to the other in a single frame (a scrollbar drag, a
// Tab wrapping onto the first entry) crossed no threshold: no record came, and the group kept the mark
// it had above the top. The scroll listener catches that jump. The listener is passive and reads at
// most once a frame: a frame requested from a scroll event runs before that frame paints.
//
// A RESIZE IS READ FROM THE NAVIGATION'S OWN SIZE. Its height is the cut. The intersection observer
// alone missed it: a window grown from 810 to 820 px took the maquette's heading wholly above the cut
// while the heading's element (its bottom padding) and the first entry stayed cut — no ratio
// crossed 0 or 1, no record came, and the heading stayed without its line. A resize observer on the
// navigation reads every change of the cut, before the frame paints; the intersection observer stays
// for what moves the headings and entries inside an unchanged cut.

/** The attribute a navigation group carries while its line is not drawn (`drawerGroup`). */
export const UNRULED = "data-unruled";

/**
 * Says whether a group draws its line.
 *
 * Args:
 *     headBottom: The bottom of what heads the group — its heading's ink, or its first entry
 *         when the heading is not drawn — in viewport pixels.
 *     cutBottom: The bottom of the navigation's visible area, in viewport pixels.
 *
 * Returns:
 *     True when that head ends above the cut, or on it; half a pixel is forgiven, the rounding of a
 *     fractional layout.
 */
export function ruled(headBottom: number, cutBottom: number): boolean {
  return headBottom <= cutBottom + 0.5;
}

/** Marks or unmarks one group from its head's bottom and the cut's. */
function mark(group: Element, headBottom: number, cutBottom: number): void {
  if (ruled(headBottom, cutBottom)) group.removeAttribute(UNRULED);
  else group.setAttribute(UNRULED, "");
}

/** What heads one navigation group: its heading, and its first entry for a rail that hides it. */
interface Head {
  heading: Element | null;
  first: Element;
}

/** The canvas the headings' glyphs are measured on, made at the first measure. */
let measure: CanvasRenderingContext2D | null = null;

/**
 * Reads the bottom of a heading's ink: its lowest glyph, on the heading's own font.
 *
 * The glyphs' extent comes from the canvas, on the same font; it is placed on the heading's last
 * baseline — the content box's bottom, less the half-leading and the font's descent.
 *
 * Args:
 *     heading: The heading, drawn.
 *
 * Returns:
 *     The bottom of its ink, in viewport pixels.
 */
function inkBottom(heading: Element): number {
  const style = getComputedStyle(heading);
  const bottom = heading.getBoundingClientRect().bottom
    - parseFloat(style.paddingBottom) - parseFloat(style.borderBottomWidth);
  measure ??= document.createElement("canvas").getContext("2d");
  if (!measure) return bottom;
  measure.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
  const words = heading.textContent?.trim() ?? "";
  const metrics = measure.measureText(style.textTransform === "uppercase" ? words.toUpperCase() : words);
  const content = metrics.fontBoundingBoxAscent + metrics.fontBoundingBoxDescent;
  const line = style.lineHeight === "normal" ? content : parseFloat(style.lineHeight);
  const baseline = bottom - (line - content) / 2 - metrics.fontBoundingBoxDescent;
  return baseline + metrics.actualBoundingBoxDescent;
}

/**
 * Reads the bottom of what heads a group.
 *
 * Args:
 *     head: The group's heading and first entry.
 *
 * Returns:
 *     The bottom of the heading's ink, in viewport pixels, when the heading is drawn; else the
 *     bottom of the first entry.
 */
function headBottom(head: Head): number {
  if (head.heading?.getClientRects().length) return inkBottom(head.heading);
  return head.first.getBoundingClientRect().bottom;
}

/**
 * Keeps each navigation group's line drawn only while its heading is seen whole above the cut.
 *
 * Args:
 *     nav: The navigation, the scroll container whose visible area is the cut.
 *
 * Returns:
 *     The cleanup: the observers and the listener taken off, and every mark.
 */
export function installGroupRules(nav: HTMLElement): () => void {
  const heads = new Map<Element, Head>();
  for (const group of nav.querySelectorAll(":scope > .grp")) {
    const first = group.querySelector("a, button");
    if (first) heads.set(group, { heading: group.querySelector(":scope > .sect"), first });
  }
  const markAll = (): void => {
    // The visible area of a scroll container is its padding box: its top border, then its client height.
    const cutBottom = nav.getBoundingClientRect().top + nav.clientTop + nav.clientHeight;
    for (const [group, head] of heads) mark(group, headBottom(head), cutBottom);
  };
  markAll();

  // Thresholds 0 and 1: a heading or an entry moved inside the cut records as it stops, or starts, being
  // whole. Both are watched: the rail folded hides the headings, and the entries then decide.
  const observer = new IntersectionObserver(markAll, { root: nav, threshold: [0, 1] });
  for (const head of heads.values()) {
    if (head.heading) observer.observe(head.heading);
    observer.observe(head.first);
  }
  let frame = 0;
  const onScroll = (): void => {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      markAll();
    });
  };
  nav.addEventListener("scroll", onScroll, { passive: true });
  const resizer = new ResizeObserver(markAll);
  resizer.observe(nav);
  // The glyphs are measured on the heading's font: read again once the web fonts are in, in case the
  // first reading measured a fallback's.
  let live = true;
  void document.fonts?.ready.then(() => {
    if (live) markAll();
  });
  return () => {
    live = false;
    observer.disconnect();
    resizer.disconnect();
    nav.removeEventListener("scroll", onScroll);
    cancelAnimationFrame(frame);
    for (const group of heads.keys()) group.removeAttribute(UNRULED);
  };
}
