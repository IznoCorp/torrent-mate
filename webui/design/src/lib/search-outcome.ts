// What a settled search is said to have done, read from the run it recorded.
import i18next from "i18next";
import type { components } from "../contract/types";
import { neverRead, sayAsked, takeAsked } from "./asked-outcomes";
import { read, sharedQueryClient } from "./query-client";
import { panel } from "./shell-doors";
import { baseTitle } from "./titles";
import { runSettled } from "./run-settled";
import { FOLLOWS_KEY, RELEASES_KEY } from "./query-keys";

/** What a search leaves behind, read afterwards: the follow's card and the release picker. */
const SEARCH_RESULTS_READ_FROM = [FOLLOWS_KEY, RELEASES_KEY];

/** What stopped a search that did not conclude, by the count its run keeps, and the sentence each one is said with. */
const UNREAD = [
  ["unverified_no_seeders", "searchNoSeeders"],
  ["unverified_key_refused", "searchKeyRefused"],
  ["unverified_not_asked", "searchNotAsked"],
  ["unverified_silent", "searchSilent"],
  ["unverified_partly", "searchPartly"],
  ["unverified_failed", "searchFailed"],
] as const;

type RunDetail = components["schemas"]["RunDetail"];

/**
 * What a settled search really asked, from the counts its run recorded.
 *
 * A SEASON'S SEARCH MAY SPLIT IT INTO ITS EPISODES, and « le résultat arrivera » said nothing of how many were
 * searched, nor that none was. A SEARCH THAT DID NOT CONCLUDE SAYS WHY, one sentence a cause: « le tracker n'a pas
 * répondu » was said of a refused key and of a release nobody shares. An account that may not read the runs is told nothing more.
 *
 * @param run The search's run, ended.
 * @param title The follow's title.
 * @returns The sentences; null where the run counted nothing.
 */
function searchedWords(run: RunDetail, title: string): string | null {
  const counts = run.steps?.find((step) => step.counts?.waiting !== undefined)?.counts;
  if (counts == null) return null;
  const { available = 0, waiting = 0, unverified = 0 } = counts;
  // A run recorded before the causes were counted has a total and no cause.
  const unnamed = unverified - UNREAD.reduce((sum, [key]) => sum + (counts[key] ?? 0), 0);
  const named = { title: baseTitle(title) };
  // A SEARCH ASKED BY HAND TAKES WHAT IT FOUND, in the same run: said from the grab's own count, a release « to take »
  // was said of one already downloading. None counted (no torrent client, a grab refused): nothing has started.
  const grabbed = run.steps?.find((step) => step.counts?.grabbed !== undefined)?.counts?.grabbed ?? 0;
  const taken = grabbed > 0 ? i18next.t("verbs.acquisition.searchTaken", { count: grabbed }) : i18next.t("verbs.acquisition.searchNotTaken");
  const said = [
    available + waiting > 0 ? i18next.t("verbs.acquisition.searchDone", { ...named, count: available + waiting, found: available }) : null,
    available > 0 ? taken : null,
    (counts.waiting_tried ?? 0) > 0 ? i18next.t("verbs.acquisition.searchOnlyTried", { ...named, count: counts.waiting_tried }) : null,
    (counts.waiting_removed ?? 0) > 0 ? i18next.t("verbs.acquisition.searchOnlyRemoved", { ...named, count: counts.waiting_removed }) : null,
    ...UNREAD.map(([key, words]) => {
      const count = (counts[key] ?? 0) + (words === "searchFailed" ? unnamed : 0);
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
  try {
    const run = await read<RunDetail>(`/api/v1/pipeline/history/${encodeURIComponent(runUid)}`);
    if (searchedWords(run, title) === null) takeAsked(runUid);
    else sayAsked(runUid, () => searchedWords(run, title) ?? "");
  } catch (failure) {
    if (neverRead(failure)) takeAsked(runUid);
  }
}
