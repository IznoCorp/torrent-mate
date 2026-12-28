// What a settled search is said to have done, read from the run it recorded.
import i18next from "i18next";
import type { components } from "../../contract/types";
import { read } from "../../lib/query-client";
import { toast } from "../../lib/shell-doors";
import { baseTitle } from "../../lib/titles";

type RunDetail = components["schemas"]["RunDetail"];

/**
 * Says what a settled search really asked, from the counts its run recorded.
 *
 * A SEASON'S SEARCH MAY SPLIT IT INTO ITS EPISODES, and « le résultat arrivera » said nothing of how many were
 * searched, nor that none was. An account that may not read the runs is told nothing more.
 *
 * @param runUid The search's run.
 * @param title The follow's title.
 */
export async function saySearched(runUid: string, title: string): Promise<void> {
  const run = await read<RunDetail>(`/api/v1/pipeline/history/${encodeURIComponent(runUid)}`).catch(() => null);
  const counts = run?.steps?.find((step) => step.counts?.waiting !== undefined)?.counts;
  if (counts == null) return;
  const { available = 0, waiting = 0, unverified = 0 } = counts;
  const named = { title: baseTitle(title) };
  const said = [
    available + waiting > 0 ? i18next.t("verbs.acquisition.searchDone", { ...named, count: available + waiting, found: available }) : null,
    unverified > 0 ? i18next.t("verbs.acquisition.searchDoneUnread", { ...named, count: unverified }) : null,
  ].filter((one) => one !== null);
  toast?.show({ message: said.length > 0 ? said.join(" ") : i18next.t("verbs.acquisition.searchNone", named) });
}
