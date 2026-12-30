// What the stream has announced, and how far this client has got.
//
// ITS OWN SUBJECT: `relay.ts` holds a CONNECTION — opening it, holding it to a
// deadline, deciding when to try again — and this holds the EVENTS that came
// down it and the cursor that says where they stopped. Neither needs to know
// how the other works.
//
// IT KNOWS NO DOMAIN (invariant 10). An event's type is a string; what any of
// them MEANS lives in `features/<domain>/live.ts`.
import { isNewerCursor } from "./stream-cursor";

/** One event, as the server writes it onto the stream. */
export type RelayEvent = {
  id: string;
  type: string;
  data: Record<string, unknown>;
  /**
   * Set by `announce`, never by the transport: the event is part of the replay a
   * reconnect asked for, not something that happened since the hello.
   */
  replay?: true;
};

/** What a listener is handed for every event that arrives. */
type EventListener = (event: RelayEvent) => void;

const listeners = new Set<EventListener>();
const gapListeners = new Set<() => void>();

/** How far this client has got, and what a reconnect asks to resume from. */
let cursor: string | null = null;
// Whether an event has failed to reach every listener. Once one has, the cursor
// STOPS — see `announce`.
let blocked = false;
// The newest entry the server named at the hello of a connection that is
// replaying: an event up to it is part of the replay, one after it is live.
let replayUntil: string | null = null;

/**
 * Hands one event to everyone listening, then records where we got to.
 *
 * EVERY EVENT, ONE AT A TIME, as it arrives. A reconnect replays a burst
 * synchronously, and a listener that inspected only the newest of them would
 * drop the rest — production lived that defect in three separate hooks
 * (FRONTEND-DATA-03). Here the shape cannot occur, and R93 emits a burst and
 * asserts it anyway, because « cannot occur » is a claim and a rule is a proof.
 *
 * EACH LISTENER IS ISOLATED. There is one today, and this module exports the
 * entry point so there will be more: without the isolation, one listener's
 * throw skips every listener after it AND escapes into the page.
 *
 * THE CURSOR STOPS AT THE LAST EVENT DELIVERED IN FULL, and « stops » is the
 * word. A first attempt moved it only when the current event succeeded, which
 * is not the same thing at all: the NEXT event to succeed carried it straight
 * past the failed one, and the reconnect skipped that event exactly as before.
 * The property wanted is a high-water mark of what really landed, so a single
 * failure freezes the cursor until a reconnect replays from there.
 *
 * THE COST IS STATED: after a failure the replay window grows, and it grows
 * until the connection is remade — which is now TRUE. A first version froze the
 * cursor and cleared it only on a reset that nothing called, so a reconnect
 * replayed from the frozen id, `announce` returned before advancing, and every
 * later reconnect re-requested the whole stream from there, each burst larger
 * than the last, for the life of a tab nobody reloads for days. That is the deliberate trade — a replayed
 * event is idempotent work, a lost invalidation is a screen stale for the life
 * of the process (B-154), and only one of the two can be undone.
 *
 * And it only ever moves FORWARD: two briefly-overlapping sockets could
 * otherwise hand it an older id than the one already reached.
 *
 * @param event What arrived.
 */
export function announce(event: RelayEvent): void {
  // A REPLAY IS TOLD APART HERE, where the cursor is, so no listener has to
  // know what a hello is. Listeners still see every event once; they may now
  // also see that it is a replayed one, which is the fact that lets a burst of
  // thousands be answered once per read instead of once per event.
  const stamped: RelayEvent =
    replayUntil !== null && !isNewerCursor(event.id, replayUntil) ? { ...event, replay: true } : event;
  let delivered = true;
  for (const listener of [...listeners]) {
    try {
      listener(stamped);
    } catch {
      delivered = false;
    }
  }
  if (!delivered) blocked = true;
  if (blocked) return;
  if (cursor === null || isNewerCursor(event.id, cursor)) cursor = event.id;
}

/**
 * Subscribes to the events.
 *
 * @param listener What to call for every event, one at a time, in order.
 * @returns The unsubscribe.
 */
export function subscribeToEvents(listener: EventListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Subscribes to the gaps: events were lost, and no replay will bring them.
 *
 * @param listener What to call for each one said.
 * @returns The unsubscribe.
 */
export function subscribeToGaps(listener: () => void): () => void {
  gapListeners.add(listener);
  return () => {
    gapListeners.delete(listener);
  };
}

/** Tells everyone listening that events were lost: what they would have refreshed is stale, and nothing names it. */
export function announceGap(): void {
  for (const listener of [...gapListeners]) listener();
}

/**
 * Reads how far this client has got.
 *
 * @returns The last cursor announced, or null before the first event.
 */
export function readCursor(): string | null {
  return cursor;
}

/**
 * Takes the position the server names, when this client has none of its own: a
 * connection dropped before any event then asks for what happened meanwhile. A
 * cursor already held is the truth of what reached this client, and stays.
 *
 * @param position The id of the stream's newest entry, as the hello names it.
 */
export function adoptCursor(position: string): void {
  if (cursor === null) cursor = position;
}

/**
 * Says that the events now arriving, up to a position, are a replay.
 *
 * Called at a hello, and only when this client held a cursor older than the
 * position the hello names: a client with none is not replayed, it is told
 * where the stream stands.
 *
 * @param head The id of the stream's newest entry, as the hello names it.
 */
export function beginReplay(head: string): void {
  replayUntil = head;
}

/**
 * Lets the cursor advance again, because a fresh connection is replaying.
 *
 * Called when a hello arrives. The replay from the frozen id re-delivers the
 * event that failed; if it fails again the next `announce` freezes it again, so
 * the window is bounded by one connection rather than by the tab's lifetime.
 */
export function unblockCursor(): void {
  blocked = false;
}

/** Forgets where we got to, so a reset starts from the whole stream. */
export function resetCursor(): void {
  cursor = null;
  blocked = false;
  replayUntil = null;
}
