// THE SCROLL INDEX OVER A LIST DRAWN WHOLE: every row is a node, so a landmark is
// reached through its own.
//
// The windowed list has its virtualiser to go to a row and to say which one is first
// on screen (`ui/virtual-rows.tsx`); this reads both off the rows themselves.
import { useEffect, useRef, type ReactElement, type ReactNode } from "react";
import type { ScrollMarks } from "../lib/scroll-marks";
import { useRowInView } from "./row-in-view";
import { stickyHead } from "./sticky-head";
import { isIndexed, ScrollIndexed } from "./scroll-index";

/** What is left between the lens bar and the row gone to. */
const BREATH_PIXELS = 8;

/**
 * The rank of the first row whose end is below a line, the rows standing one under the other.
 *
 * @param count How many rows there are.
 * @param endOf Where a row ends.
 * @param line The line.
 * @returns The rank; the last row's when all of them end above it.
 */
export function firstBelow(count: number, endOf: (rank: number) => number, line: number): number {
  let [low, high] = [0, Math.max(0, count - 1)];
  while (low < high) {
    const middle = (low + high) >> 1;
    if (endOf(middle) > line) high = middle;
    else low = middle + 1;
  }
  return low;
}

/**
 * A list drawn whole, and its index when it is long.
 *
 * @param props.index The list's marks, in the order drawn.
 * @param props.total How many rows it draws.
 * @param props.head How many of the list's children stand before its first row: its heading.
 * @param props.children The list: ONE element, whose children are the rows.
 * @returns The list.
 */
export function IndexedRows({ index, total, head = 0, children }: {
  index: ScrollMarks;
  total: number;
  head?: number;
  children: ReactNode;
}): ReactElement {
  const box = useRef<HTMLDivElement | null>(null);
  const inView = useRowInView();
  const drawn = isIndexed(index, total);

  /** The row at a rank, as it stands in the document now. */
  const rowAt = (rank: number): Element | undefined =>
    box.current?.querySelector('[data-part="scroll-index/list"]')?.firstElementChild?.children[head + rank];

  useEffect(() => {
    const port = box.current?.closest<HTMLElement>('[data-part="viewport"]');
    if (!drawn || !port) return undefined;
    let frame = 0;
    const look = (): void => {
      frame = 0;
      const top = port.getBoundingClientRect().top + stickyHead(port) + 1;
      inView.say(firstBelow(total, (rank) => rowAt(rank)?.getBoundingClientRect().bottom ?? Infinity, top));
    };
    const moved = (): void => {
      if (frame === 0) frame = requestAnimationFrame(look);
    };
    look();
    port.addEventListener("scroll", moved, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      port.removeEventListener("scroll", moved);
    };
  }, [drawn, total, head, inView]);

  /** Takes the reader to a row: under the lens bar, with a breath above it. */
  function goTo(row: number): void {
    const port = box.current?.closest<HTMLElement>('[data-part="viewport"]');
    const top = rowAt(row)?.getBoundingClientRect().top;
    if (!port || top === undefined) return;
    port.scrollTop += top - port.getBoundingClientRect().top - stickyHead(port) - BREATH_PIXELS;
  }

  return (
    <div ref={box}>
      <ScrollIndexed index={index} total={total} inView={inView} onGo={goTo}>
        {children}
      </ScrollIndexed>
    </div>
  );
}
