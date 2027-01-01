// A LIST AND ITS DETAIL SIDE BY SIDE (choice 5A of 2027-01-01): whether they stand so, and what choosing does then.
//
// DECIDED BY THE WIDTH THE TWO HAVE, never by the window's: the menu folded or not changes it, and a detail beside a
// list narrows the list. On a desktop only: below it the interface is the phone's, one surface at a time.
import { useLayoutEffect, useState, useSyncExternalStore, type RefObject } from "react";
import { isScreenPath } from "./addresses";
import { useDesktop } from "./desktop";
import { redraw, replaceAddress } from "./shell-doors";

/** The narrowest container holding both: what 1024 leaves beside the open menu holds it. */
export const BESIDE_MIN_PIXELS = 672;

/**
 * Whether a list and its detail fit side by side.
 *
 * @param desktop Whether the shell is drawn for a desktop.
 * @param width The container's content width, in pixels.
 * @returns True when both stand.
 */
export function fitsBeside(desktop: boolean, width: number): boolean {
  return desktop && width >= BESIDE_MIN_PIXELS;
}

/**
 * The window from which the panel stands beside its list (choice 2B): under it, the panel opens over the list.
 *
 * THE WINDOW'S, where an index and its section go by their container: the panel stands on the frame's edge, outside the
 * page's own column. One place more spells it, `styles/base.css`, for the room the page leaves it.
 */
export const PANEL_BESIDE_QUERY = "(min-width: 80rem)";

/** What stands beside the list: a section of the page, or the panel. */
export type BesideUse = "section" | "panel";

/**
 * Tells React when the panel's threshold is crossed.
 *
 * @param changed What to call.
 * @returns The way to stop.
 */
function followPanelThreshold(changed: () => void): () => void {
  const media = matchMedia(PANEL_BESIDE_QUERY);
  media.addEventListener("change", changed);
  return () => media.removeEventListener("change", changed);
}

/**
 * Whether the window holds a list and the panel side by side.
 *
 * @returns True when it does.
 */
export function panelFitsBeside(): boolean {
  return globalThis.matchMedia?.(PANEL_BESIDE_QUERY).matches === true;
}

/**
 * Watches the width of an element's container.
 *
 * THE PARENT IS READ: the element itself takes no box while the two stand one at a time.
 *
 * @param ref The element standing in the container.
 * @param use What stands beside the list, which says how wide is wide enough.
 * @returns Whether the two stand side by side, drawn again as that changes.
 */
export function useBeside(ref: RefObject<HTMLElement | null>, use: BesideUse = "section"): boolean {
  const desktop = useDesktop();
  const panelFits = useSyncExternalStore(followPanelThreshold, panelFitsBeside, () => false);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const container = ref.current?.parentElement;
    if (use === "panel" || !desktop || !container) return undefined;
    const style = getComputedStyle(container);
    setWidth(container.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight));
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(container);
    return () => observer.disconnect();
  }, [desktop, ref, use]);
  return use === "panel" ? panelFits : fitsBeside(desktop, width);
}

/**
 * Whether a list stands beside its detail now — asked by a tap's verb, which no component hands it to.
 *
 * @returns True when one does.
 */
export function isBeside(): boolean {
  return document.querySelector?.('[data-split="beside"]') != null;
}

/**
 * Shows what was chosen beside its list: the address names it in place, so Retour leaves the page and never walks
 * back through what was read. Read from its top.
 */
export function showBeside(): void {
  // A PANEL'S ENTRY IS ITS OWN, AND SO IS A SCREEN'S ADDRESS: the page under one chooses what it shows without
  // writing it — rewritten, the panel could not be reopened and the screen was closed.
  const layer = (history.state as { layer?: unknown } | null)?.layer;
  if (layer === undefined && !isScreenPath(location.pathname)) replaceAddress?.();
  redraw?.();
  readFromTop();
}

/**
 * Puts the page's port at its top: what was just chosen is read from its start.
 */
export function readFromTop(): void {
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
}
