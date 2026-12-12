/**
 * ``useWsInvalidation`` — the one WS-event → query-invalidation map.
 *
 * Live domain events on the app-wide WebSocket must invalidate the caches they
 * affect so the UI reflects new state before the next poll tick. That mapping
 * was implemented in two divergent idioms across five-plus sites
 * (FRONTEND-DATA-03): a "newest-event-only" idiom in three hooks (which drops a
 * relevant event buried in a batched replay burst) and the correct "fresh-slice
 * ref" idiom in the shell. This hook is the single implementation, built on
 * {@link useFreshEvents}, driven by a declarative list of rules.
 *
 * Each rule maps a set of event ``type`` values → the query keys to invalidate.
 * The event-name sets live once in ``@/api/events`` (e.g.
 * {@link PIPELINE_LIFECYCLE_EVENT_TYPES}), so no site re-declares them.
 *
 * - {@link WsInvalidationRule} — one ``{types, keys}`` rule.
 * - {@link useWsInvalidation} — subscribe + invalidate on matching events,
 *   throttled per key ({@link WS_INVALIDATION_WINDOW_MS}).
 */

import { useEffect, useRef } from "react";
import { hashKey, useQueryClient, type QueryKey } from "@tanstack/react-query";

import { isEvent } from "@/api/events";
import { useFreshEvents } from "@/hooks/useFreshEvents";

/**
 * Shortest gap, in ms, between two invalidations of one key by one hook.
 *
 * An invalidation of a key that is already loading CANCELS that request and
 * starts a new one. A reconnect replays every event missed since the cursor —
 * thousands after a night asleep — one frame each, and each frame re-renders:
 * unthrottled, every frame cost a request per mapped key (prod, 2026-12-12:
 * ~1,000 GET /api/acquisition/followed in two minutes, until the 15 s request
 * budget ran out and Suivis showed « signal timed out »).
 */
export const WS_INVALIDATION_WINDOW_MS = 1_000;

/** A single WS-event → invalidation rule. */
export interface WsInvalidationRule {
  /** Event ``type`` values that trigger this rule. */
  readonly types: ReadonlySet<string>;
  /** The query keys to invalidate when a matching event arrives. */
  readonly keys: readonly QueryKey[];
}

/** One key's throttle: the open window's timer, and whether events wait. */
interface KeyWindow {
  readonly key: QueryKey;
  readonly timer: ReturnType<typeof setTimeout>;
  pending: boolean;
}

/**
 * Invalidate the mapped query keys whenever a fresh WS event matches a rule.
 *
 * Every event appended to the ring since the last render is inspected — not
 * just the newest one, which would drop a relevant event buried in a batch
 * ({@link useFreshEvents} hands each event over once, even past the ring's
 * cap). A key is invalidated at once, then at most once per
 * {@link WS_INVALIDATION_WINDOW_MS}: events matched inside the window are
 * covered by one trailing invalidation when it closes, never dropped.
 *
 * Args:
 *   rules: The declarative event-type → query-key invalidation rules. Read from
 *     a ref so the effect depends only on the event ring, never on inline-rule
 *     identity (which changes every render).
 */
export function useWsInvalidation(rules: readonly WsInvalidationRule[]): void {
  const queryClient = useQueryClient();
  // Keep the latest rules in a ref so only new events drive invalidation.
  const rulesRef = useRef(rules);
  rulesRef.current = rules;
  const windowsRef = useRef(new Map<string, KeyWindow>());

  useEffect(() => {
    const windows = windowsRef.current;
    return (): void => {
      for (const open of windows.values()) {
        clearTimeout(open.timer);
      }
      windows.clear();
    };
  }, []);

  useFreshEvents((fresh) => {
    const windows = windowsRef.current;

    // Open a window on `key`; when it closes, events held during it earn one
    // trailing invalidation, which opens the next window.
    const openWindow = (hash: string, key: QueryKey): void => {
      const timer = setTimeout(() => {
        const closing = windows.get(hash);
        windows.delete(hash);
        if (closing?.pending === true) {
          void queryClient.invalidateQueries({ queryKey: key });
          openWindow(hash, key);
        }
      }, WS_INVALIDATION_WINDOW_MS);
      windows.set(hash, { key, timer, pending: false });
    };

    for (const rule of rulesRef.current) {
      const matched = fresh.some(
        (event) => isEvent(event) && rule.types.has(event.type),
      );
      if (!matched) {
        continue;
      }
      for (const key of rule.keys) {
        const hash = hashKey(key);
        const open = windows.get(hash);
        if (open !== undefined) {
          open.pending = true;
          continue;
        }
        void queryClient.invalidateQueries({ queryKey: key });
        openWindow(hash, key);
      }
    }
  });
}
