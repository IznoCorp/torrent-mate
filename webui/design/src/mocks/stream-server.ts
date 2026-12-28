// What the simulated server remembers: the log every connection replays from.
import type { StreamEntry } from "./stream-protocol";

/** The log every connection replays from, and `emit` appends to. */
export const log: { entries: StreamEntry[]; sequence: number } = {
  entries: [],
  sequence: 0,
};

/**
 * Builds the next cursor.
 *
 * @returns An id ordered after every id built before it.
 */
export function nextIdentifier(): string {
  log.sequence += 1;
  return `${log.sequence}-0`;
}
