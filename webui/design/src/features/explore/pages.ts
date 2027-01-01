// A list read page by page, every page of it: a person's titles are read whole, so that a filter and a count speak of
// all of them.
import { useEffect } from "react";
import { useInfiniteQuery, type UseInfiniteQueryOptions, type InfiniteData, type QueryKey } from "@tanstack/react-query";

/**
 * Reads every page of a list, one after the other.
 *
 * @param options The list's query.
 * @param enabled Whether it is wanted.
 * @returns The query's answer.
 */
export function useAllPages<Page extends { page: number; pageCount: number }, Key extends QueryKey>(
  options: UseInfiniteQueryOptions<Page, Error, InfiniteData<Page, number>, Key, number>, enabled = true,
) {
  const answer = useInfiniteQuery({ ...options, enabled });
  const { hasNextPage, isFetching, isError, fetchNextPage } = answer;
  useEffect(() => {
    if (enabled && hasNextPage && !isFetching && !isError) void fetchNextPage();
  }, [enabled, hasNextPage, isFetching, isError, fetchNextPage]);
  return answer;
}
