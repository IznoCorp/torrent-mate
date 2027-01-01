// The click that ends a drag is not a tap: a mouse sends it, a finger does not. It would open what was just thrown away.
import { PRESS_TOLERANCE_PIXELS } from "./press-arbitration";

/** What a gesture tells of itself, for its click to be stopped. */
export type DragClick = {
  /** A pointer lands: what the last gesture left is forgotten. */
  begin: () => void;
  /** A drag to the side ends, having travelled so far. */
  end: (travel: number) => void;
};

/**
 * Stops the click of each drag told to it.
 *
 * ON THE WINDOW, whose capture runs before the tap registry's on the document. A keyboard's click (`detail` 0) is never
 * one, and A THUMB'S DRIFT IS STILL A TAP, the press arbitration's own measure.
 *
 * @returns What the gesture calls as it begins and ends.
 */
export function installDragClick(): DragClick {
  let dragged = false;
  window.addEventListener("click", (event) => {
    if (!dragged || event.detail === 0) return;
    dragged = false;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, { capture: true });
  return {
    begin: () => { dragged = false; },
    end: (travel) => { dragged = Math.abs(travel) > PRESS_TOLERANCE_PIXELS; },
  };
}
