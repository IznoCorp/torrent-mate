// What a settled search is said to have done, from the counts its status answers to who asked it.
import i18next from "i18next";
import type { components } from "../contract/types";
import { sayAsked, takeAsked } from "./asked-outcomes";
import { sharedQueryClient } from "./query-client";
import { panel } from "./shell-doors";
import { baseTitle } from "./titles";
import { runSettled } from "./run-settled";
import { FOLLOWS_KEY, RELEASES_KEY } from "./query-keys";

/** What a search leaves behind, read afterwards: the follow's card and the release picker. */
const SEARCH_RESULTS_READ_FROM = [FOLLOWS_KEY, RELEASES_KEY];

/** What stopped a search that did not conclude, by the count its run keeps, and the sentence each one is said with. */
const UNREAD = [
  ["unverifiedNoSeeders", "searchNoSeeders"],
  ["unverifiedKeyRefused", "searchKeyRefused"],
  ["unverifiedNotAsked", "searchNotAsked"],
  ["unverifiedSilent", "searchSilent"],
  ["unverifiedPartly", "searchPartly"],
  ["unverifiedFailed", "searchFailed"],
] as const;

/**
 * What a settled search really asked, from the counts its run recorded.
 *
 * A SEASON'S SEARCH MAY SPLIT IT INTO ITS EPISODES, and « le résultat arrivera » said nothing of how many were
 * searched, nor that none was. A SEARCH THAT DID NOT CONCLUDE SAYS WHY, one sentence a cause: « le tracker n'a pas
 * répondu » was said of a refused key and of a release nobody shares.
 *
 * @param counts What the search counted and its grab took.
 * @param title The follow's title.
 * @returns The sentences.
 */
function searchedWords(counts: components["schemas"]["SearchCounts"], title: string): string {
  const { available, waiting, unverified } = counts;
  // A run recorded before the causes were counted has a total and no cause.
  const unnamed = unverified - UNREAD.reduce((sum, [key]) => sum + counts[key], 0);
  const named = { title: baseTitle(title) };
  // A SEARCH ASKED BY HAND TAKES WHAT IT FOUND, in the same run: said from the grab's own count, a release « to take »
  // was said of one already downloading. None counted (no torrent client, a grab refused): nothing has started.
  const { grabbed } = counts;
  const taken = grabbed > 0 ? i18next.t("verbs.acquisition.searchTaken", { count: grabbed }) : i18next.t("verbs.acquisition.searchNotTaken");
  const said = [
    available + waiting > 0 ? i18next.t("verbs.acquisition.searchDone", { ...named, count: available + waiting, found: available }) : null,
    available > 0 ? taken : null,
    counts.waitingTried > 0 ? i18next.t("verbs.acquisition.searchOnlyTried", { ...named, count: counts.waitingTried }) : null,
    counts.waitingRemoved > 0 ? i18next.t("verbs.acquisition.searchOnlyRemoved", { ...named, count: counts.waitingRemoved }) : null,
    ...UNREAD.map(([key, words]) => {
      const count = counts[key] + (words === "searchFailed" ? unnamed : 0);
      return count > 0 ? i18next.t(`verbs.acquisition.${words}`, { ...named, count }) : null;
    }),
  ].filter((one) => one !== null);
  return said.length > 0 ? said.join(" ") : i18next.t("verbs.acquisition.searchNone", named);
}

/**
 * Follows a search asked for on this device until it has settled: its results are read again, drawn on the open sheet,
 * and what it did is said.
 *
 * THE SHEET IS PRODUCED ONCE FROM THE CACHE and subscribes to nothing, so it is redrawn after the reads
 * have landed. « all », because a sheet may stand over a page that reads no follows: a read nothing
 * observes is otherwise only marked stale, and the redraw would find the old answer.
 *
 * STILL GOING, OR NOT READ FOR WANT OF AN ANSWER, it stays owed: the next arrival takes it up.
 *
 * @param runUid The run the search was answered with.
 * @param title The follow's title.
 */
export async function followSearch(runUid: string, title: string): Promise<void> {
  const settled = await runSettled(runUid);
  await Promise.all(SEARCH_RESULTS_READ_FROM.map(
    (queryKey) => sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "all" })));
  panel?.redraw();
  if (!settled) return;
  const counts = settled.searchCounts;
  // NONE: the run searched nothing, or is not this account's: there is nothing to say of it.
  if (counts == null) takeAsked(runUid);
  else sayAsked(runUid, () => searchedWords(counts, title));
}
