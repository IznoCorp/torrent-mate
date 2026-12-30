// REACHING A ROW THE PAGES HAVE NOT COME TO.
//
// The listing is read page after page as the reader scrolls, so a letter far down it
// stands beyond every row held. Loading the pages before it would load the library,
// one read for every 24 titles. So once a landmark beyond the held rows is asked for, the
// list is drawn at its WHOLE length — the count is known — and only the pages on screen
// are read. The rows held from the top keep their place and their read.
//
// IT IS THE QUESTION THAT IS REACHED, and it stays reached while the document lives:
// Retour from a sheet finds the list at its whole length, so the offset it had is
// restored on rows that are there. Another filter, search or sort is another question.
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";
import { NO_MARKS, type ScrollMarks } from "../../lib/scroll-marks";
import type { Drawn, RowInView } from "../../ui/row-in-view";
import { LONG_LIST_ROWS } from "../../ui/scroll-index";
import { listingParameters, listingQueryKey, readListingPage, type LibraryQuestion } from "./queries";
import { INDEXED_SORTS } from "./sorting";
import type { LibraryRow } from "./types";
import { LIBRARY_INDEX_KEY } from "../../lib/query-keys";

/** How many rows a page of the listing carries — the server's own size. */
export const ROWS_PER_PAGE = 24;

/** How long the rows on screen must have stood still before they are read: a thumb going down the rail passes them by. */
const SETTLED_MILLISECONDS = 120;

let reachedQuestion: string | null = null;
const followers = new Set<() => void>();

/**
 * Whether the list is drawn at its whole length for a question.
 *
 * @param question The listing's question.
 * @returns True once a row beyond the held pages was asked for.
 */
export function useReached(question: LibraryQuestion): boolean {
  const key = JSON.stringify(question);
  return useSyncExternalStore(
    (moved) => {
      followers.add(moved);
      return () => void followers.delete(moved);
    },
    () => reachedQuestion === key,
    () => false,
  );
}

/**
 * Draws the list at its whole length for a question, from now on.
 *
 * @param question The listing's question.
 */
export function reach(question: LibraryQuestion): void {
  reachedQuestion = JSON.stringify(question);
  followers.forEach((moved) => moved());
}

/**
 * The landmarks of the listing a question asks for.
 *
 * @param question The listing's question.
 * @param matching How many rows it matches, once its first page says so.
 * @returns The marks, how many rows they are ranks in, and whether they are still on their way.
 */
export function useLibraryIndex(question: LibraryQuestion, matching: number | undefined): {
  index: ScrollMarks;
  total: number;
  awaited: boolean;
} {
  const wanted = (matching ?? 0) >= LONG_LIST_ROWS && INDEXED_SORTS.has(question.sort);
  const answer = useQuery({
    queryKey: [...LIBRARY_INDEX_KEY, question.query, question.category, question.sort, question.reversed],
    queryFn: () => read<Schemas["LibraryIndex"]>("/api/v1/library/index", listingParameters(question)),
    enabled: wanted,
  });
  const served = wanted ? answer.data : undefined;
  const index = useMemo<ScrollMarks>(
    () => (served?.by ? { by: served.by, marks: served.marks } : NO_MARKS), [served]);
  return { index, total: served?.matching ?? matching ?? 0, awaited: wanted && answer.isPending };
}

/**
 * The pages holding the rows drawn, those held from the top left out.
 *
 * @param drawn The first row drawn, and the rank after the last: a wide screen draws many more than a phone.
 * @param held How many rows are held from the top.
 * @param total How many rows the list has.
 * @returns The pages, in order.
 */
export function farPages([first, end]: Drawn, held: number, total: number): number[] {
  const [from, to] = [Math.max(held, first), Math.min(total, end)];
  if (to <= from) return [];
  const pages: number[] = [];
  for (let page = Math.floor(from / ROWS_PER_PAGE); page * ROWS_PER_PAGE < to; page += 1) pages.push(page);
  return pages;
}

/**
 * The rows on screen beyond the held ones, read as they are looked at.
 *
 * @param question The listing's question, its category asked of the server.
 * @param reached Whether the list is drawn at its whole length.
 * @param inView The rows on screen, as the list says them.
 * @param held How many rows are held from the top.
 * @param total How many rows the list has.
 * @returns The row at a rank, or undefined while it is read; whether a page on screen failed; its retry.
 */
export function useFarRows(question: LibraryQuestion, reached: boolean, inView: RowInView, held: number, total: number): {
  rowAt: (rank: number) => LibraryRow | undefined;
  failed: boolean;
  retry: () => void;
} {
  const [drawn, setDrawn] = useState<Drawn>(() => inView.drawn());
  useEffect(() => {
    if (!reached) return undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const settle = (): void => {
      clearTimeout(timer);
      timer = setTimeout(() => setDrawn(inView.drawn()), SETTLED_MILLISECONDS);
    };
    settle();
    const leave = inView.follow(settle);
    return () => {
      clearTimeout(timer);
      leave();
    };
  }, [reached, inView]);
  const pages = reached ? farPages(drawn, held, total) : [];
  const reads = useQueries({
    queries: pages.map((page) => ({
      // UNDER THE LISTING'S OWN KEY, in the shape its infinite read has: what refreshes the listing,
      // deletes a row from it or looks a card's medium up in it reaches these rows as well.
      queryKey: [...listingQueryKey(question), "page", page],
      queryFn: async () => ({ pages: [await readListingPage(question, page)] }),
    })),
  });
  const items = new Map(pages.map((page, rank) => [page, reads[rank]?.data?.pages[0]?.items]));
  return {
    rowAt: (rank) => items.get(Math.floor(rank / ROWS_PER_PAGE))?.[rank % ROWS_PER_PAGE],
    failed: reads.some((one) => one.isError),
    retry: () => reads.forEach((one) => {
      if (one.isError) void one.refetch();
    }),
  };
}

