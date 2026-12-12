/**
 * ``useFreshEvents`` — hand each WS event of the app-wide ring to a consumer once.
 *
 * The ring ({@link useEventStreamContext}) is capped: past the cap every new
 * event evicts the oldest, so its LENGTH stops growing. A consumer that
 * remembered how many events it had seen (the former « fresh-slice by index »)
 * saw nothing new from then on, and every live invalidation of a long-open tab
 * fell silent. The cursor here is the last event handed over, found again by
 * reference, or — once it has been evicted — by its stream id.
 *
 * - {@link freshSince} — the events after a cursor event (pure, tested alone).
 * - {@link useFreshEvents} — run a callback with each render's new events.
 */

import { useEffect, useRef } from "react";

import type { EventMessage } from "@/api/events";
import { useEventStreamContext } from "@/hooks/useEventStreamContext";
import { isNewerStreamId } from "@/hooks/useEventStream";

/**
 * Return the events of ``events`` that come after ``last``.
 *
 * Args:
 *   events: The current ring, oldest first.
 *   last: The last event already handled, or ``null`` when none was.
 *
 * Returns:
 *   Every event when ``last`` is ``null``; the events after ``last`` when it is
 *   still in the ring; otherwise (evicted past the cap, or the ring replaced)
 *   the events whose stream id is newer than its id.
 */
export function freshSince(
  events: readonly EventMessage[],
  last: EventMessage | null,
): readonly EventMessage[] {
  if (last === null) {
    return events;
  }
  const at = events.lastIndexOf(last);
  if (at !== -1) {
    return events.slice(at + 1);
  }
  return events.filter(
    (event) =>
      typeof event.id === "string" &&
      typeof last.id === "string" &&
      isNewerStreamId(event.id, last.id),
  );
}

/**
 * Call ``onFresh`` with the events appended to the ring since the last call.
 *
 * Args:
 *   onFresh: Receives the new events, oldest first, never an empty list. Read
 *     from a ref, so an inline callback does not re-run the effect.
 */
export function useFreshEvents(
  onFresh: (fresh: readonly EventMessage[]) => void,
): void {
  const { events } = useEventStreamContext();
  const lastRef = useRef<EventMessage | null>(null);
  const onFreshRef = useRef(onFresh);
  onFreshRef.current = onFresh;

  useEffect(() => {
    const fresh = freshSince(events, lastRef.current);
    if (fresh.length === 0) {
      return;
    }
    lastRef.current = fresh[fresh.length - 1] ?? lastRef.current;
    onFreshRef.current(fresh);
  }, [events]);
}
