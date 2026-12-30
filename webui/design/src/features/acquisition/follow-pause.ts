// THE PAUSE OF A FOLLOW, as every surface that shows one offers it: the follow's panel and the full sheet of a show.
//
// One act pauses the follow and resumes a paused one, for every requester (`pause`, Suivis's own); beside other
// requesters an account sets its own aside (`pause-own`). Which of the two an account is offered is said here once.
import i18next from "i18next";

import type { Schemas } from "../../lib/contract-schemas";
import { FOLLOW_KEY, carriedId, idOffered } from "../../lib/act-ids";
import { followKeyOf } from "../../lib/follow-key";
import type { Rights } from "../../lib/rights";
import { heldRights } from "../../lib/account";
import { followsIt, othersOf, type Named } from "../../lib/co-followers";
import { icons } from "../../lib/shell-doors";
import type { Action } from "../../ui/panel/contract";
import { pauseOffer } from "./acquisition-settings";
import { actOffered, offeredActs } from "./act-rights";

// The status of a follow its requesters paused, as the contract names it.
export const PAUSED = "disabled";

/**
 * What a follow's acts turn, for « one gesture is one act » (`lib/one-gesture.ts`): « Suivre » leaves its place to the
 * pause, and the pause to the resumption, so a second tap of one gesture never does the next act.
 *
 * @param key The follow's key, or null when the control carries none.
 * @returns The subject, the same for the three acts; null without a key.
 */
export function followTurned(key: string | null): string | null {
  return key === null ? null : `follow:${key}`;
}

/** The suffix of the generic pause's words when the follow has more than one requester. */
const FOR_ALL = "ForAll";

/** A follow, as its pause reads it. */
export type PausableFollow = Pick<Schemas["Follow"], "title"> & Partial<Pick<Schemas["Follow"], "kind" | "ownPaused" | "paused">> & {
  ids?: Record<string, string | number> | null;
  status?: string;
  requesters?: readonly Named[];
  keptGoingBy?: readonly Named[];
};

/**
 * The suffix that makes the generic pause say it acts for every requester.
 *
 * @param follow The follow, with its requesters when the server serves them.
 * @param rights What the account may do.
 * @returns « ForAll » when anybody else asked for it, else nothing.
 */
function forAll(follow: { requesters?: readonly Named[] }, rights: Rights): string {
  return (follow.requesters?.length ?? 0) > 1 || othersOf(follow, rights).length > 0 ? FOR_ALL : "";
}

/**
 * Whether the account is the follow's one requester, as the follow serves them.
 *
 * @param follow The follow, with its requesters when the read serves them.
 * @param rights What the account may do.
 * @returns True when requesters are served and every one is the account.
 */
function soleRequester(follow: { requesters?: readonly { id: string }[] }, rights: { id?: string | null }): boolean {
  return follow.requesters !== undefined && follow.requesters.length > 0
    && follow.requesters.every((one) => one.id === rights.id);
}

/**
 * The generic pause of a follow, its words saying which way it goes.
 *
 * THE ACT TOGGLES, AND ITS LABEL SAYS WHICH WAY (row 817): on a paused follow it resumes, and « Mettre en pause »
 * there named the opposite of what a tap does. The verb, its target and its key are the same either way.
 * AND WHOM IT PAUSES (row 875): with several requesters it stops the follow for every one of them, drawn beside
 * « Mettre en pause pour moi », and the two read alike unless this one says « pour tous ».
 *
 * @param follow The follow.
 * @param followKey Its key.
 * @param isFilm Whether it is a film's.
 * @param rights What the account may do.
 * @returns The act.
 */
export function pauseAct(
  follow: { title: string; status?: string; requesters?: readonly Named[] }, followKey: string | null, isFilm: boolean,
  rights: Rights = heldRights(),
): Action {
  const paused = follow.status === PAUSED;
  const words = paused ? (isFilm ? "resumeSearchingFilm" : "resumeSeries") : isFilm ? "stopSearchingFilm" : "pauseSeries";
  return {
    text: i18next.t(`panels.follow.${words}${forAll(follow, rights)}`), icone: paused ? icons.play : icons.pause,
    target: { pause: follow.title, [FOLLOW_KEY]: carriedId(followKey) },
  };
}

/**
 * The account's own pause of a follow, where it is another act than the generic one.
 *
 * Offered under `acquisition.pause.own`, on a follow the account asked for (round 10 Q6) — and NOT BESIDE THE GENERIC
 * PAUSE on a follow the account alone asked for (row 836, L4): there the generic pause IS its own pause (the server
 * writes the same setting), and « Reprendre » beside « Reprendre pour moi » was one fact said by two acts. NOR WHERE
 * THE REQUESTERS ARE NOT SERVED YET: nothing says that anyone else asked for it.
 *
 * @param follow The follow.
 * @param rights What the account may do.
 * @returns The act, or none.
 */
export function ownPauses(follow: PausableFollow, rights: Rights): Action[] {
  if (!followsIt(follow, rights)) return [];
  if ((follow.requesters === undefined || soleRequester(follow, rights)) && actOffered("pause", follow, rights)) return [];
  return offeredActs([pauseOffer(follow, rights).act], follow, rights);
}

/**
 * The pauses an account is offered on a follow, away from its panel.
 *
 * ITS OWN FIRST, WHERE OTHERS FOLLOW IT TOO (operator, 2026-12-30): it stops nothing for them. The one that stops the
 * follow for everybody comes second, and says so.
 *
 * @param follow The follow.
 * @param rights What the account may do.
 * @returns The acts; none for a follow serving no identity, which no act may name.
 */
export function offeredPauses(follow: PausableFollow, rights: Rights): Action[] {
  const key = followKeyOf(follow);
  if (!idOffered(key)) return [];
  return [...ownPauses(follow, rights), ...offeredActs([pauseAct(follow, key, follow.kind === "movie", rights)], follow, rights)];
}
