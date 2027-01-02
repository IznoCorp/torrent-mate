// THE DESKTOP, ASKED BY A COMPONENT that stands elsewhere on it: a class says how a thing is drawn, never where
// in the document it is, and Tab follows the document.
import { useSyncExternalStore } from "react";

/** The `desk:` variant's own width (`styles/theme.css`). */
export const DESKTOP_QUERY = "(min-width: 64rem)";

/**
 * Tells React when the threshold is crossed.
 *
 * @param changed What to call.
 * @returns The way to stop.
 */
function subscribe(changed: () => void): () => void {
  const media = matchMedia(DESKTOP_QUERY);
  media.addEventListener("change", changed);
  return () => media.removeEventListener("change", changed);
}

/**
 * Whether the shell is drawn for a desktop, drawn again as that changes.
 *
 * @returns True from the desktop threshold up; false where there is no window.
 */
export function useDesktop(): boolean {
  return useSyncExternalStore(subscribe, () => matchMedia(DESKTOP_QUERY).matches, () => false);
}
