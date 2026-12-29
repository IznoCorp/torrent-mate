// When an acting button that stands under late blocks may be drawn.
//
// A BLOCK THAT LANDS PUSHES WHAT STANDS UNDER IT, and its height is known only by its answer: a button drawn before
// it slid from under the finger. It is drawn once every block above it has answered or failed; until then its place is
// an inert placeholder.
import { useEffect, useState } from "react";

/** How long a button waits at most for the blocks above it: a read that never answers does not keep it away. */
const LONGEST_WAIT_MS = 5_000;

/**
 * Whether what stands under some blocks may be drawn, once and for the whole visit: a later re-read takes nothing away.
 *
 * @param landed Whether every one of those blocks has answered or failed.
 * @returns True from then on, and at the latest once the longest wait has passed.
 */
export function useDrawnUnder(landed: boolean): boolean {
  const [drawn, setDrawn] = useState(landed);
  if (landed && !drawn) setDrawn(true);
  useEffect(() => {
    const bound = setTimeout(() => setDrawn(true), LONGEST_WAIT_MS);
    return () => clearTimeout(bound);
  }, []);
  return drawn || landed;
}
