// THE FIRST ROW ON SCREEN, said by the list and read by its scroll index.
//
// A STORE OF ITS OWN, never the surface's state: it moves at every line scrolled,
// and the only thing it redraws is the rail.
import { useRef } from "react";

/** The first row drawn, and the rank after the last. */
export type Drawn = readonly [from: number, to: number];

/** The first row on screen, the rows drawn around it, and who follows them. */
export type RowInView = {
  readonly read: () => number;
  /** The first row drawn and the rank after the last, the lines kept on each side of the screen included. */
  readonly drawn: () => Drawn;
  readonly say: (row: number, drawn?: Drawn) => void;
  readonly follow: (moved: () => void) => () => void;
};

/**
 * Makes one.
 *
 * @returns The store, on the first row.
 */
export function rowInView(): RowInView {
  let row = 0;
  let rows: Drawn = [0, 0];
  const followers = new Set<() => void>();
  return {
    read: () => row,
    drawn: () => rows,
    say: (next, drawn = rows) => {
      if (next === row && drawn[0] === rows[0] && drawn[1] === rows[1]) return;
      row = next;
      rows = drawn;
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
