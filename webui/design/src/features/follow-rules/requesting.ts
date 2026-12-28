// The rules whose every proposal is being asked for, and how far each is.
//
// OUTSIDE THE SCREEN: the ask goes on when its reader leaves, and the screen come back to still says it is under way.
import { useSyncExternalStore } from "react";

/** How far one ask is. */
export type Requesting = { done: number; total: number };

const underWay = new Map<number, Requesting>();
const listeners = new Set<() => void>();
let version = 0;

/**
 * How far a rule's ask is.
 *
 * @param ruleId The rule.
 * @returns Its progress, undefined when none is under way.
 */
export const requestingOf = (ruleId: number): Requesting | undefined => underWay.get(ruleId);

/**
 * Says how far a rule's ask is, or that it ended.
 *
 * @param ruleId The rule.
 * @param progress Its progress; undefined once ended.
 */
export function sayRequesting(ruleId: number, progress: Requesting | undefined): void {
  if (progress === undefined) underWay.delete(ruleId);
  else underWay.set(ruleId, progress);
  version += 1;
  for (const listener of [...listeners]) listener();
}

/** Draws the caller again whenever an ask moves. */
export function useRequesting(): void {
  const snapshot = () => version;
  useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => void listeners.delete(listener);
  }, snapshot, snapshot);
}
