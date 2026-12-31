// What the interface is TOLD about the connection.
//
// ITS OWN FILE BECAUSE IT IS ITS OWN SUBJECT, and the split is on that rather
// than on a line count: `relay.ts` owns a socket — opening it, holding it to a
// deadline, closing it, deciding when to try again — and this owns the reading
// a component subscribes to. Nothing here knows what a WebSocket is; nothing
// there knows what `useSyncExternalStore` is.
//
// IT KNOWS NO DOMAIN (invariant 10). A condition, an attempt count and an
// instant are the application's SHAPE.

/** What the connection is doing, as an interface may draw it. */
export type RelayCondition =
  | "connecting"
  | "connected"
  | "reconnecting"
  | "lost"
  | "refused";

/** What a reader of the connection sees. */
export type RelaySnapshot = {
  condition: RelayCondition;
  /** Failed attempts since the last success. Zero while connected. */
  attempts: number;
  /** The commit the server said it was serving, once it has said so. */
  buildCommit: string | null;
  /**
   * When this client last knew it was current, as a millisecond instant.
   *
   * THE AGE OF THE DATA, not the age of the connection. Any frame proves the
   * link is alive — a ping as much as an event — so any frame moves it.
   */
  currentSince: number | null;
  /** Whether the connection was refused by the sign-out the person asked for: nobody is told of an expiry. */
  signedOut: boolean;
};

let condition: RelayCondition = "connecting";
let attempts = 0;
let buildCommit: string | null = null;
let currentSince: number | null = null;
let signedOut = false;

// The snapshot is REBUILT ONLY WHEN SOMETHING CHANGES. `useSyncExternalStore`
// compares by identity and re-renders on every new object, so a getter that
// built a fresh one per call would re-render the shell on every unrelated
// render — and, in React's strict development double-render, loop.
let snapshot: RelaySnapshot = { condition, attempts, buildCommit, currentSince, signedOut };

const listeners = new Set<() => void>();

/** Rebuilds the snapshot and tells everyone watching. */
function publish(): void {
  snapshot = { condition, attempts, buildCommit, currentSince, signedOut };
  for (const listener of [...listeners]) listener();
}

/**
 * Records what the transport now knows, and publishes it.
 *
 * @param next The fields that changed. Anything omitted is left as it was.
 */
export function reportCondition(next: {
  condition?: RelayCondition;
  attempts?: number;
  buildCommit?: string;
  currentSince?: number;
  signedOut?: boolean;
}): void {
  if (next.condition !== undefined) {
    condition = next.condition;
    signedOut = next.signedOut === true;
  }
  if (next.attempts !== undefined) attempts = next.attempts;
  if (next.buildCommit !== undefined) buildCommit = next.buildCommit;
  if (next.currentSince !== undefined) currentSince = next.currentSince;
  publish();
}

/**
 * Counts one more failed attempt.
 *
 * @returns The new count, which is what the backoff schedule is indexed by.
 */
export function countAttempt(): number {
  attempts += 1;
  return attempts;
}


/**
 * Subscribes to the connection, for a component drawing its condition.
 *
 * @param listener What to call when the condition changes.
 * @returns The unsubscribe.
 */
export function subscribeToCondition(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Reads the connection's condition.
 *
 * @returns The snapshot, stable by identity until something changes.
 */
export function readCondition(): RelaySnapshot {
  return snapshot;
}

/**
 * Runs something each time the live connection comes back, or first opens.
 *
 * ON THE EDGE, NOT ON THE STATE: the condition is published at every frame, and a run on each « connected » read
 * would be a run an event.
 *
 * @param run What to do.
 * @returns The unsubscribe.
 */
export function onReconnection(run: () => void): () => void {
  let wasConnected = condition === "connected";
  return subscribeToCondition(() => {
    const connected = condition === "connected";
    const back = connected && !wasConnected;
    wasConnected = connected;
    if (back) run();
  });
}
