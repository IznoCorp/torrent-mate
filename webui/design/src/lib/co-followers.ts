// WHO FOLLOWS A TITLE BESIDE THE ACCOUNT, and whether the account follows it at all.
//
// ONE FOLLOW, SEVERAL FOLLOWERS (operator, 2026-12-30): « Un suivi devrait pouvoir être suivi par plusieurs personnes, // french-ok: his words
// même si une série est déjà en suivi. » A title another account follows was said followed, and nobody could join it. // french-ok: his words
//
// IN `lib/` because the media sheet, Acquisition and the library's deletion ask the same question, and no feature
// imports another.
import i18next from "i18next";
import { isRequester, type Rights } from "./rights";

/** An account as an answer names it. */
export type Named = { id: string; name: string; removed?: boolean };

/** What is read of a follow: who asked for it, and who keeps it going. */
export type Shared = { requesters?: readonly Named[]; keptGoingBy?: readonly Named[]; kind?: string | null };

/**
 * How an account is named: a deleted one keeps the name it had, said to be removed (§ 17).
 *
 * @param one The account.
 * @returns Its name, in words.
 */
export function requesterName(one: { name: string; removed?: boolean }): string {
  return one.removed ? i18next.t("surfaces.card.requester.removedAccount", { name: one.name }) : one.name;
}

/**
 * Several accounts in one phrase: « Laura et Tom ». // french-ok: an example of the output
 *
 * @param people The accounts.
 * @returns Their names.
 */
export function namesOf(people: readonly Named[]): string {
  return new Intl.ListFormat(i18next.language, { type: "conjunction" }).format(people.map(requesterName));
}

/**
 * Whether the account is one of a follow's own followers.
 *
 * A FOLLOW DRAWN AT THE TAP serves no follower yet, and is the account's own; nor is anything said of another's while
 * the account itself is unread.
 *
 * @param follow The follow.
 * @param rights What the account may do.
 * @returns True when it follows it.
 */
export function followsIt(follow: Shared, rights: Rights): boolean {
  return !rights.known || follow.requesters === undefined || isRequester(follow, rights);
}

/**
 * Who follows it beside the account.
 *
 * @param follow The follow.
 * @param rights What the account may do.
 * @returns The others.
 */
export function othersOf(follow: Shared, rights: Rights): readonly Named[] {
  return rights.known ? (follow.requesters ?? []).filter((one) => one.id !== rights.id) : [];
}

/**
 * Who follows it where the account does not: it may be followed too.
 *
 * @param follow The follow, if there is one.
 * @param rights What the account may do.
 * @returns Their names in one phrase, or null where nobody follows it or the account does.
 */
export function followedByOthers(follow: Shared | undefined, rights: Rights): string | null {
  if (follow === undefined || followsIt(follow, rights)) return null;
  const others = othersOf(follow, rights);
  return others.length === 0 ? null : namesOf(others);
}

/**
 * Who follows it beside the account, where the account follows it.
 *
 * @param follow The follow, if there is one.
 * @param rights What the account may do.
 * @returns Their names in one phrase, or null where the account follows it alone or not at all.
 */
export function followedWith(follow: Shared | undefined, rights: Rights): string | null {
  if (follow === undefined || !followsIt(follow, rights)) return null;
  const others = othersOf(follow, rights);
  return others.length === 0 ? null : namesOf(others);
}

/**
 * That others follow it still.
 *
 * @param people Who they are.
 * @param kind What the follow is of: a film, or a series.
 * @returns The sentence.
 */
export function stillFollowed(people: readonly Named[], kind?: string | null): string {
  return i18next.t(`panels.follow.leave${kind === "movie" ? "Film" : "Show"}`, { count: people.length, names: namesOf(people) });
}

/**
 * That others follow it still, and that its searches go on for them.
 *
 * @param people Who they are.
 * @param kind What the follow is of: a film, or a series.
 * @returns The sentence.
 */
export function goesOnWords(people: readonly Named[], kind?: string | null): string {
  return i18next.t(`panels.follow.goesOn${kind === "movie" ? "Film" : "Show"}`, { count: people.length, names: namesOf(people) });
}

/**
 * That the account paused a follow for itself alone, and who it goes on for.
 *
 * NOT ONCE EVERYBODY PAUSED IT, which the follow's own status says; NOR FOR AN ACCOUNT WITHOUT THE RIGHT, whose setting
 * left from a former role counts for nothing.
 *
 * @param follow The follow, with its settings.
 * @param rights What the account may do.
 * @returns The sentence, naming the others where the server serves them; null where the account paused nothing.
 */
export function ownPauseWords(follow: Shared & { ownPaused?: boolean; paused?: boolean }, rights: Rights): string | null {
  if (follow.ownPaused !== true || follow.paused === true || !rights.holds("acquisition.pause.own")) return null;
  const going = follow.keptGoingBy ?? [];
  const said = i18next.t("panels.follow.pausedOwn");
  return going.length === 0 ? said : `${said} ${goesOnWords(going, follow.kind)}`;
}
