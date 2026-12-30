// THE SCROLL INDEX of a long list: a slim rail at its end, and the landmark under
// the thumb said in large (the operator's « index de défilement », 2026-08-26;
// `docs/reference/frontend-architecture.md` § 1). french-ok: his own words
//
// IT IS NOT A SCROLLBAR, and D11 settles that the bar stays: a bar scrolls, this
// jumps. It is shaped by the list's own SORT — letters for titles, months for
// dates — and it is not drawn where no landmark serves (`by` null), nor on a list
// short enough to be scrolled with one gesture.
//
// IT KNOWS NO DOMAIN AND NO PAGING. It is told the marks and how many rows there
// are, it says which row was asked for, and the list goes there its own way: a
// windowed list by its virtualiser, a whole one by the row's own node.
//
// THE THUMB AND THE SYSTEM. The rail stands on the edge a phone reads its own
// « back » gesture from, and that gesture goes to the SIDE. So a touch goes nowhere
// until it has moved DOWN or UP the rail, or been lifted in place; one that leaves
// to the side is given up, and one the system takes (`pointercancel`) changes
// nothing. What is said at once, at the touch itself, is the landmark in large.
//
// THE KEYBOARD AND THE SCREEN READER HOLD A NATIVE RANGE over the same marks — the
// one control every reader knows how to move — which the rail draws.
import { useEffect, useLayoutEffect, useReducer, useRef, useState, useSyncExternalStore, type PointerEvent, type ReactElement, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { monthOf } from "../lib/clock";
import type { ScrollMarks } from "../lib/scroll-marks";
import type { RowInView } from "./row-in-view";
import { indexBubble, indexDot, indexedList, indexMark, indexRail, indexRange, indexTrack } from "./variants";

/** Under this many rows a list is short: a flick or two reach its end. */
export const LONG_LIST_ROWS = 40;

/** Under this many landmarks an index says nothing the list does not. */
const FEWEST_MARKS = 3;

/** How far a finger goes before it is dragging the rail, or leaving it to the side. */
const DRAG_PIXELS = 6;

/** The room one word takes on the rail, and the most one place is given. */
const WORD_PIXELS = 14;
const TALLEST_PLACE_PIXELS = 26;

/** The rail's distance from the edges of what is visible, and the lowest it may start in it. */
const EDGE_PIXELS = 8;
const LOWEST_START = 0.35;

/**
 * Whether a list draws an index.
 *
 * @param index The list's marks.
 * @param total How many rows it holds.
 * @returns True for a long list with landmarks.
 */
export function isIndexed(index: ScrollMarks, total: number): boolean {
  return index.by !== null && total >= LONG_LIST_ROWS && index.marks.length >= FEWEST_MARKS;
}

/**
 * The landmark a row stands under.
 *
 * @param index The marks.
 * @param row The row's rank.
 * @returns The mark's rank among the marks.
 */
export function markOf(index: ScrollMarks, row: number): number {
  let found = 0;
  for (const [rank, mark] of index.marks.entries()) {
    if (mark.position > row) break;
    found = rank;
  }
  return found;
}

/**
 * What is written at each landmark's place, for the room each one has.
 *
 * LETTERS ARE THINNED EVENLY when they do not all fit, the others staying a dot the thumb still
 * reaches. A MONTH'S PLACE SAYS ITS YEAR, once, at the year's first month met: twelve months of one
 * year are twelve places and one word.
 *
 * @param index The marks.
 * @param place The height of one place, in pixels.
 * @returns A word, or null for a dot, for each mark.
 */
export function railWords(index: ScrollMarks, place: number): (string | null)[] {
  const step = Math.max(1, Math.ceil(WORD_PIXELS / Math.max(place, 1)));
  if (index.by === "letter") return index.marks.map((mark, rank) => (rank % step === 0 ? mark.value : null));
  let last = -step;
  return index.marks.map((mark, rank) => {
    const year = mark.value.slice(0, 4);
    const opens = year !== "" && (rank === 0 || index.marks[rank - 1].value.slice(0, 4) !== year);
    if (!opens || rank - last < step) return null;
    last = rank;
    return year;
  });
}

/** A touch on the rail, until it is lifted, taken or given up. */
type Touch = { x: number; y: number; dragging: boolean };

/** What the rail needs of the port it stands in. */
type Place = { top: number; height: number };

/**
 * Where the rail stands: beside the visible part of the list, clear of the tab bar and of the « + ».
 *
 * THE SAME PLACE AT EVERY OFFSET: it starts where the list starts when the page is at its top, so
 * scrolling the head away moves nothing under the thumb.
 *
 * @param list The list's own box.
 * @returns The place, or null outside a port.
 */
function placeOf(list: HTMLElement): Place | null {
  const port = list.closest<HTMLElement>('[data-part="viewport"]');
  if (!port) return null;
  const visible = port.clientHeight - parseFloat(getComputedStyle(port).paddingBottom || "0");
  const starts = list.getBoundingClientRect().top - port.getBoundingClientRect().top + port.scrollTop;
  const top = Math.round(Math.min(Math.max(starts, EDGE_PIXELS), visible * LOWEST_START));
  return { top, height: Math.max(0, Math.round(visible - top - EDGE_PIXELS)) };
}

/**
 * A list, and its index when it is long enough to need one.
 *
 * @param props.index The list's marks, in its own order.
 * @param props.total How many rows it holds, loaded or not.
 * @param props.inView The first row on screen, as the list says it.
 * @param props.onGo Takes the reader to a row.
 * @param props.awaited Whether marks are on their way: their column is kept, so the list does not move when they land.
 * @param props.children The list.
 * @returns The list, its box the same with an index or without.
 */
export function ScrollIndexed({ index, total, inView, onGo, awaited = false, children }: {
  index: ScrollMarks;
  total: number;
  inView: RowInView;
  onGo: (row: number) => void;
  awaited?: boolean;
  children: ReactNode;
}): ReactElement {
  // A STATE, not a ref: mounted with its list, the rail runs its effect before React gives the list's box to a
  // ref. It then measured nothing, and stayed 0 px high until another list was drawn.
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const drawn = isIndexed(index, total);
  return (
    <div ref={setBox} className={indexedList({ railed: drawn || awaited })} data-part="scroll-index/list">
      {children}
      {drawn ? <Rail list={box} index={index} inView={inView} onGo={onGo} /> : null}
    </div>
  );
}

/** The rail itself, mounted only while it is drawn. */
function Rail({ list, index, inView, onGo }: {
  list: HTMLDivElement | null;
  index: ScrollMarks;
  inView: RowInView;
  onGo: (row: number) => void;
}): ReactElement {
  const { t } = useTranslation();
  const rail = useRef<HTMLDivElement | null>(null);
  const [place, setPlace] = useState<Place>({ top: EDGE_PIXELS, height: 0 });
  const touch = useRef<Touch | null>(null);
  // THE LANDMARK UNDER THE THUMB, said in large while it is held.
  const [held, setHeld] = useState<number | null>(null);
  // THE LANDMARK JUST ASKED FOR, until the list is scrolled by hand: near the end of a list the last
  // landmarks share one screen, and the first row on it is none of theirs.
  const chosen = useRef<number | null>(null);
  const [, redraw] = useReducer((turn: number) => turn + 1, 0);
  const inRow = useSyncExternalStore(inView.follow, inView.read, inView.read);
  const { marks, by } = index;
  // THE SAME LANDMARKS BUILT AGAIN ARE THE SAME INDEX: a list held whole derives them at every draw.
  const drawing = `${by}:${marks.map((mark) => `${mark.value}@${mark.position}`).join()}`;

  useLayoutEffect(() => {
    const port = list?.closest<HTMLElement>('[data-part="viewport"]');
    if (!list || !port) return undefined;
    const measure = (): void => {
      const next = placeOf(list);
      if (next) setPlace((was) => (was.top === next.top && was.height === next.height ? was : next));
    };
    measure();
    // The port, and what stands above the list: either moves where the rail starts. Its bottom bars too.
    const watcher = new ResizeObserver(measure);
    watcher.observe(port);
    for (let inner: Element | null = list; inner && inner !== port; inner = inner.parentElement)
      for (let above = inner.previousElementSibling; above; above = above.previousElementSibling) watcher.observe(above);
    const byHand = (event: Event): void => {
      if (rail.current?.contains(event.target as Node) || chosen.current === null) return;
      chosen.current = null;
      redraw();
    };
    port.addEventListener("wheel", byHand, { passive: true });
    port.addEventListener("pointerdown", byHand, { passive: true });
    return () => {
      watcher.disconnect();
      port.removeEventListener("wheel", byHand);
      port.removeEventListener("pointerdown", byHand);
    };
  }, [list, drawing]);

  // ANOTHER ORDER, ANOTHER LIST: what was asked of the one before says nothing of it.
  useEffect(() => {
    chosen.current = null;
  }, [drawing]);

  const height = Math.min(place.height, marks.length * TALLEST_PLACE_PIXELS);
  const words = railWords(index, height / marks.length);
  const current = held ?? Math.min(chosen.current ?? markOf(index, inRow), marks.length - 1);

  /** The mark at a height of the screen, the rail's own ends included. */
  function markAt(clientY: number): number {
    const span = rail.current?.getBoundingClientRect();
    if (!span || span.height === 0) return current;
    const rank = Math.floor(((clientY - span.top) / span.height) * marks.length);
    return Math.min(marks.length - 1, Math.max(0, rank));
  }

  function go(rank: number): void {
    chosen.current = rank;
    redraw();
    onGo(marks[rank].position);
  }

  function said(rank: number): string {
    const { value } = marks[rank];
    if (by === "letter") return /[A-Z]/.test(value) ? value : t("surfaces.scrollIndex.noLetter");
    if (value === "") return t("surfaces.scrollIndex.noDate");
    return monthOf(value);
  }

  function press(event: PointerEvent<HTMLDivElement>): void {
    if (event.button !== 0 || touch.current) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    touch.current = { x: event.clientX, y: event.clientY, dragging: false };
    setHeld(markAt(event.clientY));
  }

  function drag(event: PointerEvent<HTMLDivElement>): void {
    const from = touch.current;
    if (!from) return;
    const [aside, along] = [Math.abs(event.clientX - from.x), Math.abs(event.clientY - from.y)];
    if (!from.dragging) {
      if (aside > DRAG_PIXELS && aside > along) return letGo();
      if (along < DRAG_PIXELS) return;
      from.dragging = true;
    }
    const rank = markAt(event.clientY);
    if (rank === held && chosen.current === rank) return;
    setHeld(rank);
    go(rank);
  }

  function lift(event: PointerEvent<HTMLDivElement>): void {
    const from = touch.current;
    if (!from) return;
    if (!from.dragging) go(markAt(event.clientY));
    letGo();
  }

  /** The thumb is off the rail: nothing more is said in large. */
  function letGo(): void {
    touch.current = null;
    setHeld(null);
  }

  return (
    <div className={indexTrack()}>
      <div
        ref={rail}
        className={indexRail()}
        style={{ top: place.top, height }}
        data-part="scroll-index"
        data-by={by ?? undefined}
        data-held={held === null ? undefined : ""}
        onPointerDown={press}
        onPointerMove={drag}
        onPointerUp={lift}
        onPointerCancel={letGo}
      >
        {marks.map((mark, rank) => (
          <span key={mark.position} className={indexMark()} data-current={rank === current ? "" : undefined} aria-hidden="true">
            {words[rank] ?? <span className={indexDot()} />}
          </span>
        ))}
        <input
          type="range"
          className={indexRange()}
          min={0}
          max={marks.length - 1}
          step={1}
          value={current}
          aria-label={t(by === "letter" ? "surfaces.scrollIndex.letters" : "surfaces.scrollIndex.months")}
          aria-orientation="vertical"
          aria-valuetext={said(current)}
          onChange={(event) => go(Number(event.target.value))}
          onKeyDown={(event) => {
            // DOWN GOES DOWN THE LIST: a native range counts up on ↑, and the rail reads from the top.
            const way = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
            if (way === 0) return;
            event.preventDefault();
            const rank = Math.min(marks.length - 1, Math.max(0, current + way));
            if (rank !== current) go(rank);
          }}
        />
        {held === null ? null : (
          <span className={indexBubble({ by: by === "month" ? "month" : "letter" })} data-part="scroll-index/said" aria-hidden="true"
            style={{ top: `${((held + 0.5) / marks.length) * 100}%` }}>
            {by === "letter" ? marks[held].value : said(held)}
          </span>
        )}
      </div>
    </div>
  );
}
