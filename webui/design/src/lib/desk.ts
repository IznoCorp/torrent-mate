// Whether the shell is drawn for a desktop, for a component whose DOCUMENT differs there. A difference of layout
// alone is a `desk:` utility, never this.
import { useSyncExternalStore } from "react";

/**
 * Whether the `desk:` variant's own condition holds.
 *
 * READ FROM THE STYLESHEET, never re-derived: `--tm-desk` is set under the very media query and selector the variant
 * is (`styles/base.css`), so a script and a utility cannot disagree.
 *
 * @returns True when the menu is pinned and the panels open at the side.
 */
export function isDesktop(): boolean {
  return getComputedStyle(document.documentElement).getPropertyValue("--tm-desk").trim() === "1";
}

/**
 * Tells a component when the window changes size, which is when the condition may change.
 *
 * @param listener What to call.
 * @returns The unsubscribe.
 */
function listen(listener: () => void): () => void {
  window.addEventListener("resize", listener);
  return () => window.removeEventListener("resize", listener);
}

/**
 * `isDesktop`, followed as the window changes.
 *
 * @returns Whether the shell is drawn for a desktop; false where nothing is drawn.
 */
export function useDesk(): boolean {
  return useSyncExternalStore(listen, isDesktop, () => false);
}
