// design/src/app/bar-height.ts
// THE BOTTOM BAR PUBLISHES ITS OWN HEIGHT, AND EVERYTHING ABOVE IT READS THAT.
//
// The height is a MEASUREMENT and not a design constant: it is the drawn bar
// plus whatever safe area the phone reserves under it, so it is known only once
// the bar is on screen. Writing it into `--tm-bottom-bar-h` is what lets a
// list, a sheet or a floating button clear the bar without any of them knowing
// a distance — the app's own rule, « nothing positions itself by a distance to
// an edge », which the magic numbers that used to sit here broke.
//
// WHY THE SHELL AND NOT THE ENGINE. This is an application-level DOM concern —
// measure a node, write a custom property on the document — and it is exactly
// what `app/focus.ts` beside it already is. It lived in the legacy engine only
// because the engine was once the whole page. The engine is being taken apart,
// and anything that must survive it has to be somewhere else BEFORE it goes;
// left where it was, the bar's height would have been one more thing to rescue
// on the last day.
//
// THERE IS ONE PUBLISHER, and the engine keeps no copy. Two writers of one
// property agree until they do not, and the disagreement does not surface as
// anything a stack trace names: it is a strip of content sliding under the bar.
//
// THE PROPERTY IS SPELLED OUT AT THE WRITE. Its uses in the stylesheet spell it
// out too — `var(--tm-bottom-bar-h, 0px)`, eight of them — so both ends of the
// contract carry the name, which is what lets a rule find the publisher by
// searching for the write rather than by trusting a list of files.

/**
 * Publishes the bottom bar's measured height, and keeps it current.
 *
 * The value is written on the document element only when it CHANGES: the
 * observer fires on every layout that touches the bar, and a write per fire
 * would invalidate style for the whole document each time.
 *
 * Called once from the TAB BAR's own layout effect, so the first value
 * published is a drawn bar's rather than an empty one's — and so that it is
 * published at all: the bar is a component since L15 and does not exist when
 * the boot runs, where this used to be called.
 *
 * Args:
 *     changed: Told after each new value is written. The observer delivers
 *         after the layout that moved the bar, so whatever MEASURED against the
 *         reserve in between read the previous one, and nothing else tells it:
 *         the window did not resize. A reader through CSS needs no telling.
 */
export function publishBarHeight(changed: () => void): void {
  const bar = document.querySelector<HTMLElement>(".bottombar");
  if (!bar) return;
  const publish = () => {
    // AS MEASURED, fraction included: rounded down, the bar covers content;
    // rounded up, the page shows between the bar and what stands on it.
    const height = bar.getBoundingClientRect().height;
    const cur =
      document.documentElement.style.getPropertyValue("--tm-bottom-bar-h");
    if (cur !== height + "px") {
      document.documentElement.style.setProperty(
        "--tm-bottom-bar-h",
        height + "px",
      );
      changed();
    }
  };
  publish();
  if (typeof ResizeObserver !== "undefined")
    new ResizeObserver(publish).observe(bar);
}

/** What watches the connection's notice, while it is drawn. */
let noticeObserver: ResizeObserver | null = null;

/**
 * Publishes the height of the connection's notice — zero while it says nothing — and keeps it current: it lies over
 * the page's foot, and the port reserves its height after its last row. The notice's own `ref`.
 *
 * @param notice The notice as drawn; null once it is not.
 */
export function publishNoticeHeight(notice: HTMLElement | null): void {
  noticeObserver?.disconnect();
  noticeObserver = null;
  const publish = () => document.documentElement.style.setProperty(
    "--tm-notice-h", `${notice ? Math.ceil(notice.getBoundingClientRect().height) : 0}px`);
  publish();
  if (notice && typeof ResizeObserver !== "undefined") {
    noticeObserver = new ResizeObserver(publish);
    noticeObserver.observe(notice);
  }
}

// THE SAVE BAR'S HEIGHT, while it shows (C1). The bar sits over the scrolling
// port, above the tab bar, and the port reserves its height as it reserves the
// tab bar's (`index.html`'s `#port`): without it, a page scrolled to its bottom
// kept its last control UNDER the bar — C1's reader, 2026-09-30, on Réglages
// and on Trackers. A measurement for the same reason as the tab bar's: the bar
// wraps at 320 px. ONE publisher, like that one.
//
// THE LIBRARY'S SELECTION BAR IS THE SLOT'S OTHER OCCUPANT, AND THE SAME RESERVE.
// In selection mode the tab bar is hidden, so its published height falls to zero,
// and the bar that replaces it published none: the port reserved a bare margin
// under a bar taller than it, and the grid's last row ended beneath « Annuler ·
// Supprimer » (journeys 2026-12-25). The two never show together — the save bar
// is drawn over the pages that hold edits, the selection bar over the library —
// so one property carries whichever the slot draws.
let saveBarObserver: ResizeObserver | null = null;

/** The bars the bottom slot draws over the port: the settings' save bar or the restart owed, the library's selection bar. */
const SLOT_BARS = '#savebar, [data-part="restart/bar"], [data-part="selection/bar"]';

/**
 * Publishes the measured height of the bar the bottom slot draws — zero while it
 * draws none — and keeps it current while it is drawn.
 *
 * Called from the bottom slot's layout effect whenever a bar comes or goes,
 * so the value is the drawn bar's, before the paint.
 */
export function publishSaveBarHeight(): void {
  saveBarObserver?.disconnect();
  saveBarObserver = null;
  const bar = document.querySelector<HTMLElement>(SLOT_BARS);
  const publish = () => {
    const height = bar ? Math.ceil(bar.getBoundingClientRect().height) : 0;
    const cur =
      document.documentElement.style.getPropertyValue("--tm-save-bar-h");
    if (cur !== height + "px")
      document.documentElement.style.setProperty(
        "--tm-save-bar-h",
        height + "px",
      );
  };
  publish();
  if (bar && typeof ResizeObserver !== "undefined") {
    saveBarObserver = new ResizeObserver(publish);
    saveBarObserver.observe(bar);
  }
}
