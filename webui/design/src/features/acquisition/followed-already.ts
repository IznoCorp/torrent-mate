// WHETHER A MEDIUM IS ALREADY FOLLOWED, told by its identity and never by its title alone.
//
// Two media share a title as often as not: « Star Wars : The Clone Wars » is a film and a series. The test compared
// titles, so once the series was followed « Ajouter » on the film did nothing at all, and said nothing.
import type { Follow } from "./types";
import { baseTitle } from "../../lib/titles";

/** What the test reads of a medium, wherever it is offered. */
export type Followable = { title: string; kind?: string | null; ids?: Record<string, number | string> | null };

/**
 * Whether two sets of provider identifiers name one medium.
 *
 * @param one The first set.
 * @param other The second set.
 * @returns True or false where a provider names both; null where none does, and nothing can be said.
 */
function sameIdentity(one: Followable["ids"], other: Followable["ids"]): boolean | null {
  if (!one || !other) return null;
  const shared = Object.keys(one).filter((provider) => one[provider] != null && other[provider] != null);
  if (shared.length === 0) return null;
  return shared.some((provider) => String(one[provider]) === String(other[provider]));
}

/**
 * The follow a medium already has, if it has one.
 *
 * THE KIND FIRST: a provider numbers its films and its series apart, so one number names two media. Then the identity,
 * where both sides name a common provider; the title, under any spelling of it, only where neither can say.
 *
 * @param follows The follows held.
 * @param medium The medium offered; one that says no kind is compared without it.
 * @returns Its follow, or undefined.
 */
export function followedAlready(follows: readonly Follow[], medium: Followable): Follow | undefined {
  const film = medium.kind === "movie";
  return follows.find((follow) => {
    if (medium.kind && (follow.kind === "movie") !== film) return false;
    return sameIdentity(follow.ids, medium.ids) ?? baseTitle(follow.title) === baseTitle(medium.title);
  });
}
