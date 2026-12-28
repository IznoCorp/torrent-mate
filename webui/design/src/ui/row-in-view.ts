// THE FIRST ROW ON SCREEN, said by the list and read by its scroll index.
//
// A STORE OF ITS OWN, never the surface's state: it moves at every line scrolled,
// and the only thing it redraws is the rail.
import { useRef } from "react";

/** The first row on screen, and who follows it. */
export type RowInView = {
  readonly read: () => number;
  readonly say: (row: number) => void;
  readonly follow: (moved: () => void) => () => void;
};

/**
 * Makes one.
 *
 * @returns The store, on the first row.
 */
export function rowInView(): RowInView {
  let row = 0;
  const followers = new Set<() => void>();
  return {
    read: () => row,
    say: (next) => {
      if (next === row) return;
      row = next;
      followers.forEach((moved) => moved());
    },
    follow: (moved) => {
      followers.add(moved);
      return () => void followers.delete(moved);
    },
  };
}

/**
 * One for the life of a component.
 *
 * @returns The store.
 */
export function useRowInView(): RowInView {
  const held = useRef<RowInView | null>(null);
  held.current ??= rowInView();
  return held.current;
}
