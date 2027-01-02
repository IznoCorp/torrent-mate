// Whether the shell is drawn for a desktop, for a component whose DOCUMENT differs there. A difference of layout
// alone is a `desk:` utility, never this.
import { DESKTOP_QUERY } from "./desktop";

export { useDesktop as useDesk } from "./desktop";

/**
 * Whether the `desk:` variant's own condition holds.
 *
 * ASKED OF THE WINDOW, never of a computed style: a style read between two writes makes the browser restyle the whole
 * page there and then, and a panel opening over a long list paid it twice.
 *
 * @returns True when the menu is pinned and the panels open at the side; false where there is no window.
 */
export function isDesktop(): boolean {
  return typeof matchMedia === "function" && matchMedia(DESKTOP_QUERY).matches;
}
