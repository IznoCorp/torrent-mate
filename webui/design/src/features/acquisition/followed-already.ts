// WHETHER A MEDIUM IS ALREADY FOLLOWED, told by its identity and never by its title alone.
//
// Two media share a title as often as not: « Star Wars : The Clone Wars » is a film and a series. The test compared
// titles, so once the series was followed « Ajouter » on the film did nothing at all, and said nothing.
import type { Follow } from "./types";
import { heldRights } from "../../lib/account";
import { followedByOthers } from "../../lib/co-followers";
import { isSameMedium, type NamedMedium } from "../../lib/adds-out";

/**
 * The follow a medium already has, if it has one that seeks it: a request another film came for seeks nothing, and
 * is asked again.
 *
 * @param follows The follows held.
 * @param medium The medium offered; one that says no kind is compared without it.
 * @returns Its follow, or undefined.
 */
export function followedAlready(follows: readonly Follow[], medium: NamedMedium): Follow | undefined {
  return follows.find((follow) => follow.answeredBy === undefined && isSameMedium(follow, medium));
}

/**
 * The follow others hold on a medium the account does not follow: it may be followed too.
 *
 * @param follows The follows held.
 * @param medium The medium offered.
 * @returns The follow and its followers' names, or null where nobody else follows it or the account does.
 */
export function followedByOthersOnly(
  follows: readonly Follow[], medium: NamedMedium,
): { follow: Follow; names: string } | null {
  const follow = followedAlready(follows, medium);
  const names = followedByOthers(follow, heldRights());
  return follow === undefined || names === null ? null : { follow, names };
}
