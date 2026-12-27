// Whether the restart a person asked is under way, for the frame to know what a silence means.
//
// A SERVICE THAT RESTARTS IS A SERVICE THAT DOES NOT ANSWER, and the frame said « la connexion au serveur est
// perdue » over the restart its reader had just confirmed (played on dev, 2026-12-26): two sentences, the wrong one
// in red. The feature that asks the restart says it here; the notice of the connection reads it and names no feature.
let underWay = false;
const listeners = new Set<() => void>();

/**
 * Whether a restart asked here is under way.
 *
 * @returns True from its confirmation until the service is back, or the wait given up.
 */
export function restartUnderWay(): boolean {
  return underWay;
}

/**
 * Says a restart begins or ends.
 *
 * @param under Whether it is under way.
 */
export function sayRestartUnderWay(under: boolean): void {
  if (under === underWay) return;
  underWay = under;
  for (const listener of [...listeners]) listener();
}

/**
 * Subscribes to a restart's beginning and end.
 *
 * @param listener What to call at each.
 * @returns The unsubscribe.
 */
export function subscribeToRestart(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
