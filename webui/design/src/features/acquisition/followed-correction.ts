// The corrections a tap of this page began, followed until the former sheet can say what became of them.
//
// « CORRIGER » GIVES THE READER BACK THE SHEET HE CAME FROM, whose medium the folder is about to leave. The server
// knows nothing of the choice while it waits out its undo, then says it by a decision that belongs to the medium
// chosen: read alone, that sheet said the choice was refused, then that nothing had ever been decided. What the tap
// knew is kept here, for the page's life; the server's answer is read over it as soon as there is one.
import { useSyncExternalStore } from "react";
import { store } from "../../lib/store-access";
import type { Identity, Subject } from "../../lib/queue";
import { decisionOf, settledNow, type Decisions } from "./decision-queries";
import { correctedOf } from "./pending-decision";
import type { SettledDecision } from "./types";

/** A medium by its provider's number, under its kind. */
type Medium = { kind: string; provider: string; id: string };

/** One correction followed. */
export type FollowedCorrection = {
  /** What the folder was held as when the choice was made: the sheet the reader comes back to. */
  former: Medium;
  /** What it was said to be. */
  chosen: Medium & { title: string };
  /** When each settled decision known at the tap was settled: one of these says nothing of this choice. */
  before: ReadonlyMap<string, number>;
  /** When the server took the choice, in this device's milliseconds; null while it has not answered. */
  answeredAt: number | null;
};

/** What a correction followed came to, with the decision that says it where one is read. */
export type FollowedStanding =
  | { state: "underway"; decision: SettledDecision | null }
  | { state: "applied"; decision: SettledDecision }
  | { state: "refused"; decision: SettledDecision };

let followed: readonly FollowedCorrection[] = [];
const listeners = new Set<() => void>();

/**
 * Replaces the corrections followed and tells whoever draws them.
 *
 * @param next The corrections followed from now on.
 */
function keep(next: readonly FollowedCorrection[]): void {
  followed = next;
  for (const listener of listeners) listener();
}

/**
 * Whether two media are one.
 *
 * @param one A medium.
 * @param other Another.
 * @returns True when they have one kind and one number at one provider.
 */
const same = (one: Medium, other: Medium): boolean =>
  one.kind === other.kind && one.provider === other.provider && one.id === other.id;

/**
 * What the folder being corrected is held as now: what the sheet « Corriger » was tapped on names, else its decision.
 *
 * @param folder The folder the arbitration was opened on.
 * @param subject What the choice answers.
 * @returns The medium; null for a staged one, or a folder no id names: no sheet of the library is left behind.
 */
function formerOf(folder: string, subject: Subject | undefined): Medium | null {
  if (subject == null || typeof subject === "string") return null;
  const target = correctedOf(folder, store.read().state.resolveCorrection);
  if (target !== null && "ref" in target)
    return { kind: target.kind, provider: target.ref.provider, id: String(target.ref.providerId) };
  const decision = decisionOf(subject);
  if (decision === undefined || !("settledBy" in decision)) return null;
  const held = decision.heldAs === undefined ? decision.choice : decision.heldAs;
  return held == null ? null : { kind: decision.kind, provider: held.provider, id: String(held.id) };
}

/** What the tap tells of the correction it began. */
export type Following = {
  /** The server took the choice. */
  answered(): void;
  /** The choice was undone, or refused: the folder is what it was. */
  forget(): void;
};

/**
 * Follows a correction from the tap that chose.
 *
 * @param folder The folder the arbitration was opened on.
 * @param subject What the choice answers.
 * @param identity The medium chosen; undefined where the tap carried none.
 * @param title Its title.
 * @returns What to tell of it; it does nothing where no sheet of the library is left behind.
 */
export function followCorrection(
  folder: string, subject: Subject | undefined, identity: Identity | undefined, title: string,
): Following {
  const former = formerOf(folder, subject);
  const chosen = former === null || identity === undefined ? null
    : { kind: former.kind, provider: identity.provider, id: String(identity.providerId), title };
  if (former === null || chosen === null || same(former, chosen)) return { answered: () => undefined, forget: () => undefined };
  let entry: FollowedCorrection = { former, chosen, before: new Map(settledNow().map((one) => [one.id, one.at])), answeredAt: null };
  // CORRECTED BACK, a medium is what its sheet says again: what had left it is no longer told there.
  keep([...followed.filter((one) => !same(one.former, former) && !same(one.former, chosen)), entry]);
  return {
    answered: () => {
      const taken = { ...entry, answeredAt: Date.now() };
      keep(followed.map((one) => (one === entry ? taken : one)));
      entry = taken;
    },
    forget: () => keep(followed.filter((one) => one !== entry)),
  };
}

/**
 * What a correction followed came to, by the decisions read.
 *
 * @param one The correction.
 * @param decisions The decisions read, both lists.
 * @param readAt When they were read, in this device's milliseconds.
 * @returns It; null where the decisions read since the server took the choice say nothing of it: another one replaced it.
 */
export function standingOf(one: FollowedCorrection, decisions: Decisions, readAt: number): FollowedStanding | null {
  const decision = decisions.settled.find((settled) =>
    settled.kind === one.chosen.kind && settled.choice?.provider === one.chosen.provider &&
    String(settled.choice.id) === one.chosen.id && one.before.get(settled.id) !== settled.at) ?? null;
  if (decision === null) return one.answeredAt !== null && readAt > one.answeredAt ? null : { state: "underway", decision };
  if (decision.heldAs === undefined) return { state: "applied", decision };
  return { state: decision.applying === true ? "underway" : "refused", decision };
}

/**
 * The correction followed from a medium's sheet, for a component: drawn again when one begins, is taken or is forgotten.
 *
 * @param kind What the medium is.
 * @param ids Its number at each provider.
 * @returns It, or null.
 */
export function useFollowedCorrection(kind: string | null | undefined, ids: readonly (readonly [string, unknown])[]): FollowedCorrection | null {
  const all = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    () => followed,
    () => followed,
  );
  return all.find(({ former }) => former.kind === kind &&
    ids.some(([provider, id]) => provider === former.provider && String(id) === former.id)) ?? null;
}

/** Forgets every correction followed: a test starts from none. */
export function forgetFollowedCorrections(): void {
  keep([]);
}
