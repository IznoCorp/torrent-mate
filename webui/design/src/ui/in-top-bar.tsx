// WHAT A DESKTOP STANDS IN THE TOP BAR (choice 1A of 2027-01-01): the same element, moved there in the
// document, so that Tab walks the bar as it is read. A phone draws it where it is written.
import type { ReactElement } from "react";
import { createPortal } from "react-dom";
import { useDesktop } from "../lib/desktop";

/**
 * Its child in the top bar on a desktop, in place otherwise.
 *
 * @param props.slot Which of the bar's three places (`index.html`).
 * @param props.children What stands there.
 * @returns The child, where the window wants it.
 */
export function InTopBar({ slot, children }: { slot: "title" | "tabs" | "action"; children: ReactElement }): ReactElement {
  const target = useDesktop() ? document.getElementById(`pagehead-${slot}`) : null;
  return target ? createPortal(children, target) : children;
}
