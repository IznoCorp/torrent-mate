// What the release surfaces ask the server for.
//
// ONE RESOURCE, TWO READERS, AND THEY ARE ONE FEATURE. The release picker lists
// what a search turned up; the quality profile counts how many of the same
// releases a set of rules would keep. Both are `features/releases/`, so this
// stays here — the queue's move to `lib/` was forced by invariant 7 and is not
// a precedent for anything two surfaces of ONE feature share.
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import { followKeyOfTitle } from "../../lib/follow-key";
import { baseTitle } from "../../lib/titles";
import type { Release } from "./types";
import type { WantedItem } from "./open-items";
import { RELEASES_KEY } from "../../lib/query-keys";

/** The cache key of one title's releases, the items asked last when there are any; the empty title is every release. */
export const releasesKey = (title: string, items = "", followKey = "") =>
  followKey !== "" ? [...RELEASES_KEY, title, items, followKey]
    : items === "" ? [...RELEASES_KEY, title] : [...RELEASES_KEY, title, items];

/** The items, written as one key: `season:episode`, comma-separated. */
const itemsKey = (items: readonly WantedItem[]) => items.map((item) => `${item.season}:${item.episode ?? ""}`).join(",");

/*
 * THE ITEMS EACH TITLE'S PICKER LAST ASKED FOR: the take reads the list the screen draws, and that list is keyed by
 * the items as well as the title.
 */
const drawnItems = new Map<string, string>();

/**
 * The releases a search turned up, for one title.
 *
 * THE TITLE IS IN THE KEY, and that is not a detail. Without it the picker
 * opened on « Ted Lasso », then on « Silo », and drew one list — the second
 * served from the cache with no request made, because two different questions
 * had the same key. A list that does not depend on what it is a list OF is not
 * a list.
 *
 * THE READ IS ADDRESSED BY THE MEDIUM'S KEY (K3-G5), crossed from the title at
 * the door; a title nothing identifies has no releases to ask for.
 *
 * A SERIES IS ASKED ITEM BY ITEM (row 836, L11): with its season (and its episode), never with its key alone,
 * which the server reads as a film's and answers nothing for. The lists are joined in the items' order, each
 * release once — the first item it answers keeps it — so its season heads it.
 *
 * @param title The medium the releases are for. An empty title asks for all of
 *     them, which is what the quality profile counts against.
 * @param items The items asked for, a season before its episodes: empty for a film (asked by its key alone), null
 *     while they are not known — nothing is asked then.
 * @returns The query, holding the releases in the engine's own shape.
 */
export function useReleases(title = "", items: readonly WantedItem[] | null = [], followKey = "") {
  const asked = items === null ? "" : itemsKey(items);
  if (title !== "" && items !== null) drawnItems.set(`${title}\n${followKey}`, asked);
  return useQuery({
    queryKey: releasesKey(title, asked, followKey),
    enabled: items !== null,
    queryFn: async () => {
      // THE KEY THE ADDRESS CARRIES IS THE MEDIUM (rows 736, 643): the title is crossed only where none came.
      const key = followKey !== "" ? followKey : title === "" ? null : await followKeyOfTitle(title);
      if (title !== "" && key === null) return [] as Release[];
      const base: Record<string, string> = key === null ? {} : { followedId: key };
      if (items === null || items.length === 0)
        return read<Release[]>("/api/v1/acquisition/releases", new URLSearchParams(base));
      const lists = await Promise.all(items.map((item) => read<Release[]>("/api/v1/acquisition/releases", new URLSearchParams({
        ...base, season: String(item.season), ...(item.episode === null ? {} : { episode: String(item.episode) }),
      }))));
      const seen = new Set<string>();
      return lists.flat().filter((release) => !seen.has(release.id) && Boolean(seen.add(release.id)));
    },
  });
}

/**
 * Publishes the releases for the dying engine's « take » handler.
 *
 * It indexes into the list from a click handler that cannot await, the same
 * shape as the decision lookup and the deck's cards. It goes with the
 * delegation at L13.
 *
 * THE LIST IS ASKED BY THE TITLE ON SCREEN, never taken as the one answered
 * last: a settled search reads every cached list again, and the last to answer
 * may be another title's, or the one counting every release. A row's index read
 * against it takes a release the person never saw (O-14).
 *
 * @param queryClient The cache the surfaces read.
 */
export function installReleasesLookup(queryClient: QueryClient): void {
  releases = (title, followKey = "") => {
    const base = baseTitle(title);
    const asked = drawnItems.get(`${base}\n${followKey}`) ?? "";
    return queryClient.getQueryData<Release[]>(releasesKey(base, asked, followKey)) ?? [];
  };
}

declare global {
  interface Window {
    /** One title's releases, read synchronously by the dying engine. */
    __releases?: (title: string, followKey?: string) => Release[];
  }
}

/** One title's releases, as its picker draws them — filled at install. */
export let releases: Window["__releases"];
