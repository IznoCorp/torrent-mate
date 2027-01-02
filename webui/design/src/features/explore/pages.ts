// A section read for films and for shows, page by page: the server answers one kind at a time, the page draws one list.
import { useEffect } from "react";
import { useInfiniteQuery, type UseInfiniteQueryOptions, type InfiniteData, type QueryKey } from "@tanstack/react-query";

import { knownTo, nearestFirst, together } from "./order";
import { titleKey } from "./shape";
import type { ExploreTitle, Kind } from "./types";

/** What one page of any list holds. */
type Paged = { kind: Kind; page: number; pageCount: number; total: number; items: ExploreTitle[] };

/**
 * One kind's list; every page of it, one after the other, where it is wanted whole.
 *
 * @param options The list's query.
 * @param enabled Whether it is wanted.
 * @param whole Whether every page is.
 * @returns The query's answer.
 */
function usePages<Page extends Paged, Key extends QueryKey>(
  options: UseInfiniteQueryOptions<Page, Error, InfiniteData<Page, number>, Key, number>, enabled: boolean, whole: boolean,
) {
  const answer = useInfiniteQuery({ ...options, enabled });
  const { hasNextPage, isFetching, isError, fetchNextPage } = answer;
  // HOW MANY PAGES ARE HELD, beside « reading »: an answer come at once turns that on and off between two drawings, and
  // the next page was then never asked.
  const held = answer.data?.pages.length ?? 0;
  useEffect(() => {
    if (enabled && whole && hasNextPage && !isFetching && !isError) void fetchNextPage();
  }, [enabled, whole, held, hasNextPage, isFetching, isError, fetchNextPage]);
  return answer;
}

/**
 * The pages of one list as one list, a title two pages both hold kept where it is first met.
 *
 * The catalogue pages a list by date: titles of one day may come back on the next page. Drawn twice, it was also
 * counted twice by the pill and the head's figures.
 *
 * @param pages The pages read.
 * @returns The titles, in the order served.
 */
function once(pages: readonly Paged[]): ExploreTitle[] {
  const met = new Map<string, ExploreTitle>();
  for (const title of pages.flatMap((page) => page.items)) {
    if (!met.has(titleKey(title))) met.set(titleKey(title), title);
  }
  return [...met.values()];
}

/**
 * One section, films and shows together.
 *
 * @param asked The query of one kind.
 * @param kinds The kinds wanted.
 * @param enabled Whether the section is wanted.
 * @param whole Whether every page is.
 * @returns The titles as far as their order is settled, each kind's first page, and how the reading stands.
 */
export function useBothKinds<Page extends Paged, Key extends QueryKey>(
  asked: (kind: Kind) => UseInfiniteQueryOptions<Page, Error, InfiniteData<Page, number>, Key, number>,
  kinds: readonly Kind[], enabled: boolean, whole = true,
) {
  const movies = usePages(asked("movie"), enabled && kinds.includes("movie"), whole);
  const shows = usePages(asked("show"), enabled && kinds.includes("show"), whole);
  const answers = [["movie", movies] as const, ["show", shows] as const].filter(([kind]) => kinds.includes(kind)).map(([, one]) => one);
  const parts = answers.map((one) => ({
    titles: once(one.data?.pages ?? []), more: one.data === undefined || one.hasNextPage,
  }));
  const failed = answers.filter((one) => one.isError);
  const ends = parts.map((part) => knownTo(part) ?? "");
  const furthest = [...ends].sort().at(-1);
  return {
    titles: together(parts),
    firsts: answers.flatMap((one) => one.data?.pages[0] ?? []),
    total: answers.reduce((sum, one) => sum + (one.data?.pages[0]?.total ?? 0), 0),
    /** Whether both kinds have answered their first page. */
    isRead: enabled && answers.every((one) => one.data !== undefined),
    /** Whether nothing is left to read. */
    isComplete: enabled && parts.every((part) => !part.more),
    isReadingMore: answers.some((one) => one.isFetchingNextPage),
    error: failed[0]?.error ?? null,
    retry: () => failed.forEach((one) => void one.refetch()),
    /** Whether what failed is a page further on, each kind still holding what it read. */
    isCut: failed.length > 0 && failed.every((one) => one.data !== undefined),
    /** Asks again the page that failed. */
    readOn: () => failed.forEach((one) => void (one.hasNextPage ? one.fetchNextPage() : one.refetch())),
    /** Reads on the kind known the least far down: it is the one the rest waits for. */
    readMore: () => answers.forEach((one, place) => {
      if (one.hasNextPage && ends[place] === furthest) void one.fetchNextPage();
    }),
  };
}

/**
 * What is to come: the dated titles the nearest first, then those with no date.
 *
 * @param asked The query of one section and one kind.
 * @param kinds The kinds wanted.
 * @param wanted Which of the two sections are: one known to be empty is not asked.
 * @returns The titles once all are read, each kind's first pages, and how the reading stands.
 */
export function useAhead<Page extends Paged, Key extends QueryKey>(
  asked: (section: "upcoming" | "undated") => (kind: Kind) => UseInfiniteQueryOptions<Page, Error, InfiniteData<Page, number>, Key, number>,
  kinds: readonly Kind[], wanted: { upcoming: boolean; undated: boolean },
) {
  const upcoming = useBothKinds(asked("upcoming"), kinds, wanted.upcoming);
  const undated = useBothKinds(asked("undated"), kinds, wanted.undated);
  // A SECTION NOT WANTED may still be held from another list: it is left out.
  const read = [...(wanted.upcoming ? [upcoming] : []), ...(wanted.undated ? [undated] : [])];
  const isComplete = read.every((one) => one.isComplete);
  return {
    titles: isComplete ? read.flatMap((one) => nearestFirst(one.titles)) : [],
    firsts: read.flatMap((one) => one.firsts),
    isComplete,
    isRead: isComplete,
    error: read.find((one) => one.error !== null)?.error ?? null,
    retry: () => read.forEach((one) => one.retry()),
  };
}
