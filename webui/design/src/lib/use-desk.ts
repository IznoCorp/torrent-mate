// Whether the shell is drawn for a desktop, for a component that must not even ASK for what a phone does not draw:
// a class can hide an element, it cannot keep its request from going out. The condition is the `desk:` variant's
// own (`styles/theme.css`).
import { useSyncExternalStore } from "react";

const DESK = "(min-width: 64rem)";

/**
 * Subscribes to the threshold being crossed.
 *
 * @param changed Called when it is.
 * @returns What unsubscribes.
 */
function subscribe(changed: () => void): () => void {
  const query = matchMedia(DESK);
  query.addEventListener("change", changed);
  return () => query.removeEventListener("change", changed);
}

/**
 * Whether the window is a desktop's.
 *
 * @returns True from the threshold up; false where there is no window to ask.
 */
export function useDesk(): boolean {
  return useSyncExternalStore(subscribe, () => matchMedia(DESK).matches, () => false);
}
