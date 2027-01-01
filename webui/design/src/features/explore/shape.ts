// WHAT A LIST SHOWS OF ITS TITLES, decided in one place: where each stands, what is kept, what is counted.
import { searched } from "../../lib/title-search";
import { inOrder } from "./order";
import type { ExploreTitle } from "./types";
import type { ExploreView } from "./view";

/** Where a title stands, as its badge says it. */
export type Mark = "held" | "followed" | "partial" | "missing" | "unknown";

/** Which titles the reader keeps: all, the ones he lacks, the ones he holds. */
export type Only = "all" | "missing" | "held";

/** The follows of this account, by `<kind>:<tmdb id>`; undefined while they are not read. */
export type FollowedKeys = ReadonlySet<string> | undefined;

/**
 * The key one title is followed and marked by.
 *
 * @param title The title.
 * @returns `<kind>:tmdb:<id>`.
 */
export const titleKey = (title: Pick<ExploreTitle, "kind" | "tmdbId">): string => `${title.kind}:tmdb:${title.tmdbId}`;

/**
 * Where a title stands. The follows read NOW answer for « followed »: they move at the tap and with another screen,
 * the list's own answer only at its next read.
 *
 * A DOUBT IS NEVER AN ABSENCE: `unknown` stays unknown.
 *
 * @param title The title.
 * @param followed This account's follows, undefined while unread.
 * @returns Its mark.
 */
export function markOf(title: ExploreTitle, followed: FollowedKeys): Mark {
  if (title.state === "held" || title.state === "partial" || title.state === "unknown") return title.state;
  const mine = followed === undefined ? title.followed || title.state === "followed" : followed.has(titleKey(title));
  return mine ? "followed" : "missing";
}

/**
 * The titles a filter keeps.
 *
 * @param titles The titles, in the order served.
 * @param only The filter.
 * @param followed This account's follows.
 * @returns Them, the order kept.
 */
export function kept(titles: readonly ExploreTitle[], only: Only, followed: FollowedKeys): ExploreTitle[] {
  if (only === "all") return [...titles];
  return titles.filter((title) => {
    const mark = markOf(title, followed);
    const held = mark === "held" || mark === "partial";
    return only === "held" ? held : mark === "missing" || mark === "followed";
  });
}

/** The head's figures. */
export type Tally = { held: number; followed: number; missing: number };

/**
 * The server's count, moved by what was followed or given back since it was read.
 *
 * @param tally The count served.
 * @param titles The titles loaded, each as it was served.
 * @param followed This account's follows.
 * @returns The count to draw.
 */
export function tallied(tally: Tally, titles: readonly ExploreTitle[], followed: FollowedKeys): Tally {
  let moved = 0;
  for (const title of titles) {
    const served = markOf(title, undefined);
    const now = markOf(title, followed);
    if (served === "missing" && now === "followed") moved += 1;
    if (served === "followed" && now === "missing") moved -= 1;
  }
  return { held: tally.held, followed: tally.followed + moved, missing: tally.missing - moved };
}

/**
 * What a view keeps of a list, in its order.
 *
 * @param titles The titles, newest first.
 * @param view The view.
 * @param followed This account's follows.
 * @returns The titles; under a search the best answers first, as in every list.
 */
export function viewed(titles: readonly ExploreTitle[], view: ExploreView, followed: FollowedKeys): ExploreTitle[] {
  const ofKind = view.kind === undefined ? titles : titles.filter((title) => title.kind === view.kind);
  return searched(inOrder(kept(ofKind, view.only ?? "all", followed), view.sort), (title) => [title.title], view.q ?? "");
}
