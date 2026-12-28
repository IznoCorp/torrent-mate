// What is under way on the rules: every proposal of one being asked for and how far it is, or a change being written.
//
// OUTSIDE THE SCREEN: the ask goes on when its reader leaves, and the screen come back to still says it is under way. A
// change drawn at its gesture may draw its own controls anew: held by them, « being written » would be forgotten.
import { useSyncExternalStore } from "react";

/** How far one ask is. */
export type Requesting = { done: number; total: number };

const underWay = new Map<number, Requesting>();
const written = new Set<number>();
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
  tell();
}

/** Tells every drawing that an ask or a change moved. */
function tell(): void {
  version += 1;
  for (const listener of [...listeners]) listener();
}

/**
 * Whether a change of a rule is being written.
 *
 * @param ruleId The rule.
 * @returns True until the server answered.
 */
export const isSaving = (ruleId: number): boolean => written.has(ruleId);

/**
 * Says that a change of a rule is being written, or that it ended.
 *
 * @param ruleId The rule.
 * @param saving Whether it is.
 */
export function saySaving(ruleId: number, saving: boolean): void {
  if (saving) written.add(ruleId);
  else written.delete(ruleId);
  tell();
}

/** Draws the caller again whenever an ask or a change moves. */
export function useRequesting(): void {
  const snapshot = () => version;
  useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => void listeners.delete(listener);
  }, snapshot, snapshot);
}
