// WINDOWING A LONG LIST — P24, and it knows nothing of what it draws.
//
// VOCABULARY (invariant 10): it takes a count, a size and a function that turns
// an index into markup, and it never learns what a row IS. What stays with the
// surface is which rows exist and how one is drawn.
//
// THE LIBRARY HOLDS 1 861 TITLES. Without this, scrolling to the end leaves
// 1 861 nodes in the document — and a poster that grows after paint then moves
// the scroll position under the reader's thumb, which is why P29 is this
// property's PRECONDITION and lands before it (D-L12-2).
//
// ─────────────────────────────────────────────────────────────────────────────
// WHY A LIBRARY AND NOT TEN LINES OF ARITHMETIC. The operator reversed D9's
// rule 2 on 2026-08-31: hand-written code is for maths NOBODY has written, and a
// reliable, maintained, proven, widely used library that solves EXACTLY the
// problem is PREFERRED to re-coding it. Three candidates were surveyed with
// their registry facts and put to the operator, who named this one.
//
// `@tanstack/react-virtual` is the one rule 1 admits: it is HEADLESS — the
// registry's own description is « Headless UI for virtualizing scrollable
// elements in React » — so it returns measurements and renders nothing, and
// every drawing decision stays in the stylesheet.
//
// ─────────────────────────────────────────────────────────────────────────────
// SPACERS, NOT ABSOLUTE POSITIONING, and this is the decision that keeps the
// rendering still. The usual shape puts every item at computed coordinates
// inside a relative container, which would re-derive `.gallery`'s CSS grid and
// `.sec`'s flex column in JavaScript. Instead the window is rendered in place and two spacers stand in for
// what is not, so the grid lays the visible rows out exactly as it always did.
//
// ─────────────────────────────────────────────────────────────────────────────
// AND THE WINDOW MOVES BY ADDING AND REMOVING ROWS, NEVER BY REWRITING ITSELF.
//
// A first version set the whole window as one `dangerouslySetInnerHTML` string
// and re-applied it whenever the range moved — every row crossing, so about
// every 213px of gallery or 134px of list. That destroyed and recreated every
// visible node, and three things went with them:
//
//   * a row opened by a swipe was replaced by a closed one mid-gesture, and the
//     dying engine kept the detached node as its `openCard`;
//   * `:active` and `data-pressing` vanished from a tile under the finger;
//   * every `<img>` in the window was re-created and re-decoded — about forty
//     per crossing, in the lot whose subject is the PERFORMANCE FLOOR. Before
//     this lot, scrolling re-rendered nothing at all.
//
// So the rows are kept in a map by index and the DOM is updated at the EDGES:
// what left is removed, what arrived is inserted, and what stayed is the same
// node it was. The container therefore has no React children — it is written
// imperatively, which is what preserving identity across a scroll requires when
// the rows are strings somebody else composed.
import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useLayoutEffect, useRef, type ReactElement } from "react";
import { lineHeightsOf } from "./line-heights";
import type { RowInView } from "./row-in-view";
import { observeViewport } from "./observe-viewport";
import { stickyHead } from "./sticky-head";
import { useReaderPlace } from "./reader-place";
import { useWindowGeometry } from "./window-geometry";

/**
 * The virtualizer options that decide how its scroller is watched, apart so a test can name them.
 *
 * THE SCROLLER IS WATCHED THROUGH ITS BORDER BOX — `ui/observe-viewport.ts`
 * carries why the library's own content-box observer cannot be used here.
 */
export const SCROLLER_OBSERVERS = { observeElementRect: observeViewport } as const;

/** What the surface tells the window, and none of it names a domain. */
export type VirtualRowsProperties = {
  /** How many rows exist in total. */
  readonly count: number;
  /**
   * One row's height in pixels, gap excluded — the ESTIMATE for the first
   * frame only. The real height is measured from the rendered grid, because it
   * moves with the column count.
   */
  readonly rowHeight: number;
  /** The gap between rows, so a spacer stands in for the space too. */
  readonly gap: number;
  /** How many rows share a line, as an estimate. Measured once drawn. */
  readonly lanes: number;
  /** The scrolling ancestor. Windowing needs to know what is scrolling. */
  readonly scrollElement: () => HTMLElement | null;
  /** Turns ONE index into markup. The surface's own, and only that. */
  readonly renderRow: (index: number) => string;
  /** The container's class and naming attribute — the surface's, unchanged. */
  readonly className: string;
  readonly part: string;
  /** What the container is to a screen reader, when the rows are a table's. */
  readonly role?: "rowgroup";
  /** Remounts the container when the surface says the draw is a new one. */
  readonly drawKey: number | string;
  /** The rows' own question, when the list wants the heights it measured kept for a return to it. */
  readonly question?: string;
  /** Told the first row on screen as it moves — what a scroll index reads. */
  readonly inView?: RowInView;
  /** A row to take the reader to: each turn is one journey, made once. */
  readonly jump?: RowJump | null;
};

/** One journey to one row, asked from outside the window. */
export type RowJump = { readonly row: number; readonly turn: number };

/** Builds one row's element from the markup the surface composed. */
function elementFor(markup: string): Element | null {
  const template = document.createElement("template");
  template.innerHTML = markup.trim();
  return template.content.firstElementChild;
}

/**
 * A spacer that displaces whole lines rather than taking a cell of its own.
 *
 * ONLY THE HEIGHT IS WRITTEN HERE, and it has to be: it is the measurement the
 * window computes on every range change, and no stylesheet can hold a number
 * that changes as the reader scrolls. `grid-column: 1 / -1` is not a
 * measurement — it is a DRAWING decision, that a spacer spans the whole row
 * rather than taking a cell — so it lives in `styles/base.css`, keyed on the
 * part this emits. Written inline it was a rule the stylesheet did not have.
 */
function spacerElement(height: number): HTMLElement {
  const node = document.createElement("div");
  node.setAttribute("aria-hidden", "true");
  node.setAttribute("data-part", "window/spacer");
  node.style.height = `${height}px`;
  return node;
}

/**
 * Renders only the rows near the viewport, with spacers standing in for the rest.
 *
 * Args:
 *     properties: The count, the geometry, the scroller and the row renderer.
 *
 * Returns:
 *     The container the surface would have rendered, holding a window.
 */
export function VirtualRows(properties: VirtualRowsProperties): ReactElement {
  const { count, rowHeight, gap, lanes, scrollElement, renderRow } = properties;
  const containerRef = useRef<HTMLDivElement | null>(null);
  // THE NODE AND THE STRING IT WAS BUILT FROM, per live index. The string is
  // what says whether a row that is still in range has to be redrawn — see
  // the effect below.
  const liveRows = useRef(new Map<number, { node: Element; markup: string }>());
  const spacers = useRef<{ before: HTMLElement | null; after: HTMLElement | null }>(
    { before: null, after: null });
  const lastDraw = useRef<number | string | null>(null);

  // THE GEOMETRY IS THE GRID'S OWN, measured rather than believed —
  // `ui/window-geometry.ts` carries why each of its three numbers had to be.
  const { lanes: activeLanes, lineHeight, gap: activeGap, measuredFor, scrollMargin } = useWindowGeometry(
    containerRef, scrollElement, { rowHeight, gap, lanes },
    { count, drawKey: properties.drawKey });
  const lineCount = Math.ceil(count / activeLanes);

  // HOW FAR BELOW THE PORT'S TOP A JOURNEY STOPS. Set by a journey and cleared by a restore, which
  // puts a row back where it was read.
  const stopsBelow = useRef(0);
  const journey = useRef<number | null>(null);
  const knownHeights = () => properties.question === undefined ? null
    : lineHeightsOf(`${properties.question}:${properties.drawKey}:${activeLanes}:${scrollElement()?.clientWidth ?? 0}`);
  const virtualizer = useVirtualizer({
    count: lineCount,
    getScrollElement: scrollElement,
    estimateSize: (index) => knownHeights()?.get(index) ?? lineHeight,
    // A LINE'S SIZE IS KEYED BY ITS DRAWING: a size measured in one drawing
    // (a selection row, a card) is never read back in another.
    getItemKey: (index) => `${properties.drawKey}:${index}`,
    scrollMargin,
    scrollPaddingStart: stopsBelow.current,
    // Enough rendered beyond the viewport that a fast flick never shows a gap,
    // and few enough that the node count stays a small constant.
    overscan: 4,
    ...SCROLLER_OBSERVERS,
  });

  // THE MEASUREMENTS ARE RE-TAKEN WHEN THE PITCH MOVES, and nothing else does
  // it. `@tanstack/virtual-core` memoises `getMeasurements()` on the options it
  // considers geometry — count, padding, scroll margin, key, lanes, gap — and
  // `estimateSize` is NOT among them, so a new pitch is read by this component
  // and ignored by the virtualiser until one of those others moves.
  //
  // WHAT THAT COST, measured through the real controls: a selection row is
  // about 60 px against a card's 126. Enter « Sélectionner » on a list scrolled
  // past a page and leave it again, and the browse window is placed with the
  // SELECTION pitch: the spacer reads 5 620 px, the first row sits 2 807 px
  // below the port, and the library is BLANK. It stays blank through a scroll
  // in either direction, because scrolling changes no memoised option either.
  // Entering the mode looked healthy only because the shorter rows brought the
  // paging sentinel into view and a page landing moved `count`.
  //
  // AND THE READER KEEPS THEIR PLACE ACROSS IT, which is `ui/reader-place.ts`'s
  // whole subject: what a place is, and how long one lives.
  const place = useReaderPlace(
    properties.drawKey, lineHeight, measuredFor, () => virtualizer.measure());

  const lines = virtualizer.getVirtualItems();
  const firstLine = lines.length ? lines[0].index : 0;
  const lastLine = lines.length ? lines[lines.length - 1].index : -1;
  // THE FIRST VISIBLE ROW, asked of the measurements, and the question is the
  // ROW'S BOX rather than the LINE's. A line is a row plus the gap under it, so
  // a row entirely above the port still counted as visible while its trailing
  // gap crossed the port's top — which is why the last row of the list came
  // back one row up. The gap is subtracted, and one pixel of tolerance is left
  // on top: the pitch is fractional (60.39 in selection, 213.34 in the
  // gallery), so a line restored to the top of the port starts a fifth of a
  // pixel below it and the row above would otherwise be « visible » by that
  // fifth.
  const offset = virtualizer.scrollOffset ?? 0;
  const firstSeen = lines.find((line) => line.end - activeGap > offset + 1);
  const firstRow = (firstSeen ? firstSeen.index : firstLine) * activeLanes;
  place.remember({
    item: firstRow,
    scrolled: offset > scrollMargin + 1,
  });

  // THE SPACERS ARE THEMSELVES ITEMS, AND THE CONTAINER PUTS A GAP BESIDE EACH.
  // Measured, exactly +16px: the un-windowed list
  // has N rows and N-1 gaps, three children make it N+1. Each spacer gives one
  // gap back, and a spacer with nothing to displace is not rendered at all —
  // a zero-height child still brings its gap with it.
  const linesBefore = firstLine;
  const linesAfter = Math.max(0, lineCount - 1 - lastLine);
  // LINES ARE NOT ONE HEIGHT: a title is never cut (§ 12), so a card or a tile
  // whose title wraps is taller than its neighbour. Each spacer is read from the
  // virtualiser's own measurements — the lines it has measured, the estimate
  // for the rest — never as a count times one pitch.
  // Before the first frame the window holds no line at all, and everything is after.
  const drawnEnd = lines.length ? lines[lines.length - 1].end - scrollMargin : 0;
  const before = linesBefore && lines.length ? lines[0].start - scrollMargin - gap : 0;
  const after = linesAfter ? virtualizer.getTotalSize() - drawnEnd - gap : 0;

  const start = firstLine * activeLanes;
  const end = Math.min(count, (lastLine + 1) * activeLanes);

  // THE WINDOW MOVES AT ITS EDGES. Rows that stay in range keep the very nodes
  // they had, so an open swipe, a pressed state and a decoded image survive a
  // scroll.
  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    // THE RESET LIVES HERE, NOT IN AN EFFECT OF ITS OWN, and that is not
    // tidiness. It WAS its own effect, declared after this one — so on mount
    // React ran them in order, this one filled the container and the reset then
    // emptied it. Measured: a page 310px tall where it
    // is 3 557. Two effects that must happen in an order are one effect.
    if (lastDraw.current !== properties.drawKey) {
      lastDraw.current = properties.drawKey;
      liveRows.current = new Map();
      spacers.current = { before: null, after: null };
      container.replaceChildren();
    }
    const live = liveRows.current;

    for (const [index, held] of [...live]) {
      if (index < start || index >= end) {
        held.node.remove();
        live.delete(index);
      }
    }

    if (!spacers.current.before || !spacers.current.before.isConnected) {
      spacers.current.before = spacerElement(0);
      container.prepend(spacers.current.before);
    }
    if (!spacers.current.after || !spacers.current.after.isConnected) {
      spacers.current.after = spacerElement(0);
      container.append(spacers.current.after);
    }

    // INSERTED FROM THE BOTTOM OF THE RANGE UPWARDS, and the direction is the
    // whole correctness of this loop.
    //
    // Each new row is placed before the row that FOLLOWS it, so that the DOM
    // order is the data order — which the grid's auto-placement then follows.
    // Walking the range upwards, the follower of a new row is itself new and
    // not yet in the tree, so those rows fell through to « append before the
    // tail spacer » and landed at the END of the window. Scrolling UP by one
    // line in a three-lane gallery moved two rows to the bottom of the window;
    // a flick moved all but one. The list mode was immune by arithmetic — one
    // lane means the last new index always has a live follower — which is why
    // a rule driving only the list saw nothing.
    //
    // Descending, the follower is ALWAYS resolved: either it was already live,
    // or this loop inserted it one step earlier.
    //
    // AND A ROW STILL IN RANGE IS REDRAWN WHEN ITS MARKUP CHANGED, which is the
    // only thing that says a kept node has stopped telling the truth. « Keep
    // every index already live » was the first form and it is wrong in one
    // direction: a delete rewrites the rows under the window — the source's own
    // optimistic write — and the row the reader just deleted stayed on screen,
    // because nothing here asked whether its string had moved. Making the whole
    // window depend on a KEY instead was wrong in the other direction: a key
    // coarse enough to catch that empties the window on writes that changed
    // nothing, which is what destroys a tap. The string is the exact question,
    // asked per row, and it costs one comparison against markup already
    // composed.
    for (let index = end - 1; index >= start; index -= 1) {
      const markup = renderRow(index);
      // A NODE THE DOCUMENT NO LONGER HOLDS cannot be replaced: `replaceWith`
      // on a parentless node is a no-op, so a detached row whose markup then
      // changed stayed dead in the map until its index left the window. It is
      // forgotten here, BEFORE the unchanged-markup skip, so the row is drawn
      // again whether or not its string moved.
      const standing = live.get(index);
      if (standing && !standing.node.isConnected) live.delete(index);
      const held = live.get(index);
      if (held && held.markup === markup) continue;
      const node = elementFor(markup);
      if (!node) continue;
      if (held) {
        // REPLACED IN PLACE, so the row keeps its position without the tail of
        // the window being rebuilt around it — AND THE READER'S PLACE IN IT
        // SURVIVES. A row whose markup changes under a finger is a row somebody
        // is using: toggling a checkbox in selection mode rewrites its
        // `aria-pressed` and therefore its string, and the replacement threw
        // keyboard focus to the document root on every toggle of the mode built
        // for going through a library. Focus is restored onto the node that
        // takes the old one's place, which is where the reader left it.
        // WHERE THE READER'S FOCUS IS INSIDE THE ROW, not merely that it is.
        // Restoring onto the row's ROOT loses a focused child — and in browse
        // mode the root is a `<div>` with no tabindex, so `focus()` on it is a
        // no-op and the place goes to the document root. The child is found
        // again by its position among the row's focusable elements.
        const active = document.activeElement;
        const focusable = 'button, [tabindex], a[href], input';
        const focusedAt = held.node.contains(active) && active !== held.node
          ? [...held.node.querySelectorAll(focusable)].indexOf(active as Element)
          : -1;
        const focused = held.node.contains(active);
        {
          held.node.replaceWith(node);
          live.set(index, { node, markup });
          if (focused) {
            // PREVENT SCROLL, and it is not a detail. A live row is not
            // necessarily visible — the window keeps four lines beyond each
            // edge — and a row's markup moves for reasons that have nothing to
            // do with the reader: a delete above it shifts every row. Without
            // this the port scrolled back to the row being replaced, 593 px
            // measured, landing the reader somewhere they never asked to be.
            const heir = focusedAt >= 0
              ? node.querySelectorAll(focusable)[focusedAt]
              : node;
            if (heir instanceof HTMLElement) heir.focus({ preventScroll: true });
          }
          continue;
        }
      }
      live.set(index, { node, markup });
      const following = live.get(index + 1);
      if (following && following.node.isConnected) {
        container.insertBefore(node, following.node);
      } else {
        container.insertBefore(node, spacers.current.after);
      }
    }

    spacers.current.before.style.height = `${before}px`;
    spacers.current.before.style.display = before > 0 ? "" : "none";
    spacers.current.after.style.height = `${after}px`;
    spacers.current.after.style.display = after > 0 ? "" : "none";

    // EVERY DRAWN LINE IS MEASURED, as the grid lays it: the height of its
    // tallest row, and the gap under it. A line whose size moved is handed to
    // the virtualiser, which re-renders once with the spacers above; a line
    // that did not move costs a rectangle read and nothing else.
    //
    // ONLY ONCE THE GEOMETRY IS THIS DRAWING'S. The first frames of a new
    // drawing still carry the previous one's lanes: the gallery's tiles read
    // as one-row lines, each resized as a line, and the virtualiser moved the
    // port — and the reader's place with it — by the difference.
    if (measuredFor !== properties.drawKey) return;
    const heights = knownHeights();
    for (let line = firstLine; line <= lastLine; line += 1) {
      let drawnHeight = 0;
      let awaited = false;
      for (let index = line * activeLanes; index < Math.min(count, (line + 1) * activeLanes); index += 1) {
        const held = live.get(index);
        if (held) drawnHeight = Math.max(drawnHeight, held.node.getBoundingClientRect().height);
        if (held?.node.hasAttribute("data-skeleton")) awaited = true;
      }
      if (drawnHeight && !awaited) heights?.set(line, drawnHeight + activeGap);
      const known = virtualizer.measurementsCache[line]?.size;
      if (drawnHeight && known !== undefined && Math.abs(known - (drawnHeight + activeGap)) > 0.5) {
        virtualizer.resizeItem(line, drawnHeight + activeGap);
      }
    }
  });

  // THE RESTORE IS DECLARED AFTER THE DRAW, and the order is the fix. Effects
  // run in the order their hooks were called: restoring first put the port at
  // the new offset and THEN let the draw insert the range computed for the old
  // one — five rows above the browser's anchor node — and scroll anchoring
  // moved the port 368 px on top of the restore. Drawn first, the scroll is the
  // last word of the commit.
  //
  // AND THE PORT'S `overflow-anchor` IS LEFT ALONE, which was not the first
  // answer. Holding anchoring off for the frame the swap takes was written
  // beside this, on the reasoning that the next draw replaces the rows above
  // the reader and anchoring would compensate for a move they asked for. Built
  // both ways and measured over the eight walks — the two mode changes, the
  // gallery switch, the end of the list, a page landing mid-selection, a sort,
  // a search and a bulk delete — the reader's row and the port's offset are
  // identical to the pixel. Machinery that changes nothing measurable is
  // machinery nobody can later justify deleting, so it is not kept.
  useLayoutEffect(() => {
    const held = place.take();
    if (held === null || journey.current !== null) return;
    if (held.item > 0 || held.scrolled) {
      stopsBelow.current = 0;
      virtualizer.options.scrollPaddingStart = 0;
      virtualizer.scrollToIndex(Math.floor(held.item / activeLanes), { align: "start" });
    }
  });

  const { inView, jump } = properties;
  // THE ROW THE READER WAS TAKEN TO, until they touch anything else. The rows around it are often still
  // being read: as they land, the lines take their real heights and the pitch is measured again, and each
  // of those moved the row away from where it was put.
  useEffect(() => {
    const end = (event: Event): void => {
      if (!(event.target instanceof Element && event.target.closest('[data-part="scroll-index"]'))) journey.current = null;
    };
    const acts = ["pointerdown", "wheel", "keydown", "popstate"] as const;
    acts.forEach((act) => window.addEventListener(act, end, { capture: true, passive: true }));
    return () => acts.forEach((act) => window.removeEventListener(act, end, { capture: true }));
  }, []);
  useLayoutEffect(() => {
    if (!inView) return;
    const read = offset + stickyHead(scrollElement());
    const first = lines.find((line) => line.end - activeGap > read + 1);
    inView.say(first ? first.index * activeLanes : firstRow, [start, end]);
  });

  // A JOURNEY IS MADE AFTER THE DRAW, for the reason the restore is: the rows it goes to may have
  // entered the count in this very commit, and the spacer that stands for them is written above.
  const lastTurn = useRef(jump?.turn ?? 0);
  useLayoutEffect(() => {
    if (jump && jump.turn !== lastTurn.current) {
      lastTurn.current = jump.turn;
      journey.current = jump.row;
      stopsBelow.current = stickyHead(scrollElement()) + activeGap;
    } else if (journey.current === null) return;
    virtualizer.options.scrollPaddingStart = stopsBelow.current;
    const line = Math.floor(journey.current / activeLanes);
    const [landing] = virtualizer.getOffsetForIndex(line, "start") ?? [];
    if (landing === undefined || Math.abs(landing - (scrollElement()?.scrollTop ?? 0)) <= 1) return;
    virtualizer.scrollToIndex(line, { align: "start" });
  });

  // NO `key` ON THE CONTAINER, and removing it is what put the scroll position
  // back. The key existed so a new draw got a NEW node, discarding the inline
  // transforms the engine writes onto rows — and that job belongs to the reset
  // above now, which empties the same node instead of replacing it.
  //
  // Keyed, React swapped in an EMPTY div at commit and filled it in the layout
  // effect afterwards: `#port`'s scrollHeight collapsed for that moment, the
  // browser clamped scrollTop to 0, and R94 fell — « scrolled to 300 with a
  // layer open and came back to 0 ». The old whole-innerHTML form never showed
  // it because React created the node WITH its content in one commit.
  return (
    <div
      ref={containerRef}
      id="libitems"
      className={properties.className}
      data-part={properties.part}
      role={properties.role}
      data-virtualised={String(count)}
      data-lanes={String(activeLanes)}
    />
  );
}
