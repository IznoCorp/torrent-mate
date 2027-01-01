// A GALLERY OF ANY LENGTH THAT DRAWS ONLY WHAT IS NEAR THE SCREEN.
//
// IT IS THE POSTER GRID, LINE BY LINE: each line drawn is a `posterGrid` of its own, so the columns are the stylesheet's
// own and are measured off it, never counted here from breakpoints. `ui/virtual-rows.tsx` is the same act for the
// surfaces still composed as markup; this one takes elements.
//
// A LINE'S MEASURED HEIGHT IS KEPT per drawing (`question`), for the way back: the scroll is restored by pixels, and an
// estimate would leave the reader somewhere else.
import { useVirtualizer } from "@tanstack/react-virtual";
import { useLayoutEffect, useRef, useState, type ReactElement, type ReactNode } from "react";

import { observeViewport } from "./observe-viewport";
import { posterGrid } from "./variants";

/** A line's height before it is drawn: a phone's poster, its three lines of words and the gap. */
const LINE_ESTIMATE = 260;
/** The lanes before the grid has said its own. */
const FIRST_LANES = 3;
/** The viewport assumed before the port is read, so the first frame draws the head of the list. */
const FIRST_VIEW = { width: 390, height: 844 };

const heightsKept = new Map<string, Map<number, number>>();
// THE COLUMNS LAST MEASURED, by grid: a list come back to draws them from its first frame.
const lastLanes = new Map<string, number>();

/**
 * The windowed gallery.
 *
 * @param props.count How many tiles.
 * @param props.tile Draws one, by its place.
 * @param props.tileKey The key of one.
 * @param props.question What the gallery shows: its line heights are kept under it.
 * @param props.grid The classes of one line: the poster grid, or the columns of a list of cards.
 * @returns The gallery.
 */
export function PosterWindow({ count, tile, tileKey, question, grid = posterGrid() }: {
  count: number;
  tile: (index: number) => ReactNode;
  tileKey: (index: number) => string;
  question: string;
  grid?: string;
}): ReactElement {
  const container = useRef<HTMLDivElement | null>(null);
  const probe = useRef<HTMLDivElement | null>(null);
  const [lanes, setLanes] = useState(lastLanes.get(grid) ?? FIRST_LANES);
  const [margin, setMargin] = useState(0);
  const port = () => container.current?.closest<HTMLElement>('[data-part="viewport"]') ?? null;

  useLayoutEffect(() => {
    const read = () => {
      const columns = probe.current && getComputedStyle(probe.current).gridTemplateColumns.split(" ").length;
      if (columns) {
        lastLanes.set(grid, columns);
        setLanes(columns);
      }
    };
    read();
    if (typeof ResizeObserver === "undefined" || !container.current) return;
    const observer = new ResizeObserver(read);
    observer.observe(container.current);
    return () => observer.disconnect();
  }, [grid]);
  // WHERE THE GALLERY STARTS IN THE PORT moves with what stands above it (a disclosure opened, a banner).
  useLayoutEffect(() => {
    const scroller = port();
    if (!scroller || !container.current) return;
    const start = Math.round(container.current.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop);
    if (start !== margin) setMargin(start);
  });

  const kept = heightsKept.get(`${question}:${lanes}`) ?? new Map<number, number>();
  heightsKept.set(`${question}:${lanes}`, kept);
  const lines = useVirtualizer({
    count: Math.ceil(count / lanes),
    getScrollElement: port,
    estimateSize: (line) => kept.get(line) ?? LINE_ESTIMATE,
    getItemKey: (line) => `${question}:${lanes}:${line}`,
    scrollMargin: margin,
    overscan: 3,
    initialRect: FIRST_VIEW,
    observeElementRect: observeViewport,
  });

  return (
    <div ref={container} data-part="poster-window">
      <div ref={probe} className={grid} aria-hidden="true" />
      <div className="relative" style={{ height: lines.getTotalSize() }}>
        {lines.getVirtualItems().map((line) => (
          <div key={line.key} data-index={line.index} className="absolute left-0 top-0 w-full pb-5"
            style={{ transform: `translateY(${line.start - margin}px)` }}
            ref={(node) => {
              if (!node) return;
              lines.measureElement(node);
              if (node.offsetHeight) kept.set(line.index, node.offsetHeight);
            }}>
            <div className={grid} data-part="grid">
              {Array.from({ length: Math.min(lanes, count - line.index * lanes) }, (_, place) => {
                const index = line.index * lanes + place;
                return <div key={tileKey(index)} className="min-w-0">{tile(index)}</div>;
              })}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
