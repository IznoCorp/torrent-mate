// A PANEL'S READ THAT AN EVENT MADE STALE is asked again, and the panel put back on the new fact.
//
// A producer is called, not mounted: its reads have no observer, so an invalidation only marks them, and the panel
// said the old fact until the page was reloaded (« Dernière vérification », 2026-12-26). The panel opens at once on
// what is held, the stale read is asked, and the panel is drawn again when it lands.
import { hashKey, type QueryClient } from "@tanstack/react-query";

import { followsEvents, needsFor } from "../ui/panel/contract";

/** The panel on screen, as its host knows it. */
export type OpenPanel = {
  /** What is open, or null when nothing is. */
  readonly open: () => { kind: string; subject: string } | null;
  /** Draws the open panel again from the cache. */
  readonly redraw: () => void;
};

/**
 * Whether the reader is writing in one of the open panel's fields: a redraw would take it away.
 *
 * A FIELD THAT ONLY HOLDS THE FOCUS is not written in: a role's panel gives it to the name as it opens, and followed
 * no event until the reader tapped elsewhere.
 *
 * @returns True while a field of the panel that was typed in, or a list, holds the focus.
 */
function isTypingInPanel(): boolean {
  const focused = document.activeElement;
  if (focused === null || focused.closest?.("#sheet") == null) return false;
  if (focused.matches("select")) return true;
  if (!focused.matches("input, textarea")) return false;
  const field = focused as HTMLInputElement | HTMLTextAreaElement;
  return field.value !== field.defaultValue;
}

/**
 * Follows the cache for the open panel, for the kinds that ask for it (`followsEvents`).
 *
 * @param queryClient The cache the producers read.
 * @param host The panel on screen.
 * @returns What asks a panel's stale reads again, called when one opens on what is held.
 */
export function followStaleReads(queryClient: QueryClient, host: OpenPanel): (kind: string, subject: string) => void {
  const isStale = (key: readonly unknown[]) => queryClient.getQueryState(key)?.isInvalidated === true;

  function readStaleNeeds(kind: string, subject: string): void {
    const stale = needsFor(kind, subject).filter((required) => isStale(required.queryKey));
    if (stale.length === 0) return;
    void Promise.all(stale.map((required) => queryClient.prefetchQuery(required))).then(() => {
      // A READ THAT FAILED IS STILL STALE: the panel keeps what it says, and is not asked again in a loop.
      if (stale.every((required) => isStale(required.queryKey)) || isTypingInPanel()) return;
      const open = host.open();
      if (open?.kind === kind && open.subject === subject) host.redraw();
    });
  }

  queryClient.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.action.type !== "invalidate") return;
    const open = host.open();
    if (open === null || !followsEvents(open.kind)) return;
    const moved = event.query.queryHash;
    if (needsFor(open.kind, open.subject).some((required) => hashKey(required.queryKey) === moved))
      readStaleNeeds(open.kind, open.subject);
  });
  return readStaleNeeds;
}
