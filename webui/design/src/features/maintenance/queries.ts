// What Maintenance asks the server for.
//
// FOUR READS. What the filed media miss (`owed.tsx`), what the quarantine holds (`quarantine.tsx`), the actions it offers, and the journal of what has been deleted,
// overwritten, rewritten or moved. The rubrics (`page.tsx`) and `RISQUES` are not read here: the register
// classifies them `interface` — a rubric's name and the sentence warning what a
// rubric DELETES are the interface's own words, and routing them through a mock
// would have the interface asking a server for its own copy.
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";
import type { DeletionJournal, MaintenanceAction } from "./types";
import { DESTRUCTIVE_LOG_KEY, MAINTENANCE_ACTIONS_KEY, OWED_KEY, QUARANTINE_KEY } from "../../lib/query-keys";

/**
 * The actions maintenance offers, as a query DEFINITION.
 *
 * A DEFINITION AND NOT ONLY A HOOK because two readers want it and only one of
 * them renders: the page subscribes, and the command PANEL is produced from a
 * click — and from a cold load at `?panel=action:<id>`, where no page has
 * mounted at all. Asking through the same definition is what stops the two from
 * drifting into two shapes of one answer (§13).
 */
export const maintenanceActionsQuery = {
  queryKey: MAINTENANCE_ACTIONS_KEY,
  right: "system.view" as const,
  queryFn: async () =>
    read<MaintenanceAction[]>("/api/v1/maintenance/actions"),
};

/** The actions maintenance offers. */
export function useMaintenanceActions() {
  return useQuery(maintenanceActionsQuery);
}

/** What the staging's quarantine holds, as a query DEFINITION: the act reads it again. */
export const quarantineQuery = {
  queryKey: QUARANTINE_KEY,
  queryFn: async () => read<{ entries: Schemas["QuarantinedEntry"][]; disksAway: string[] }>("/api/v1/staging/quarantine"),
};

/** What the staging's quarantine holds. */
export function useQuarantine() {
  return useQuery(quarantineQuery);
}

/** What the filed media still miss, and the deleted ones Plex still lists. */
export function useOwedMedia() {
  return useQuery({
    queryKey: OWED_KEY,
    queryFn: async () => read<{ media: Schemas["OwedMedium"][]; stillInPlex: Schemas["StillInPlex"][] }>("/api/v1/maintenance/owed"),
  });
}

/** The rows one page of the journal asks for: the server's own default. */
const JOURNAL_PAGE = 50;

/** The journal, one page at a time, as a query DEFINITION. */
export const deletionJournalQuery = {
  queryKey: DESTRUCTIVE_LOG_KEY,
  initialPageParam: 0,
  queryFn: async ({ pageParam }: { pageParam: number }) =>
    read<DeletionJournal>(
      "/api/v1/maintenance/destructive-log",
      new URLSearchParams({ limit: String(JOURNAL_PAGE), offset: String(pageParam) }),
    ),
  // MORE WHILE THE ROWS HELD ARE FEWER THAN THE JOURNAL'S TOTAL, and the last
  // page answered some: an empty one is the end, whatever the total says.
  getNextPageParam: (last: DeletionJournal, pages: DeletionJournal[]) => {
    const held = pages.reduce((count, page) => count + page.rows.length, 0);
    return last.rows.length > 0 && held < last.total ? held : undefined;
  },
};

/**
 * Whether the pages held were read from a journal of two lengths: a row
 * journalled between two reads shifts every offset after it.
 *
 * @param pages The pages held, in order.
 * @returns True when they disagree on the total.
 */
export function journalShifted(pages: DeletionJournal[]): boolean {
  return pages.length > 0 && pages[pages.length - 1].total !== pages[0].total;
}

/**
 * Reads the held pages again when they are shifted, so no row stays held twice
 * and the new one is held. A refused read is not asked again by itself.
 *
 * @param journal The journal's query.
 */
export function rereadIfShifted(journal: {
  data?: { pages: DeletionJournal[] };
  isFetching: boolean;
  isError: boolean;
  refetch: () => unknown;
}): void {
  if (journal.isFetching || journal.isError) return;
  if (journalShifted(journal.data?.pages ?? [])) void journal.refetch();
}

/**
 * Asks the next page, unless a read is in flight: asking would cancel it.
 *
 * @param journal The journal's query.
 */
export function askNextPage(journal: { isFetching: boolean; fetchNextPage: () => unknown }): void {
  if (!journal.isFetching) void journal.fetchNextPage();
}

/** What has been done to the library's files, newest first. */
export function useDeletionJournal() {
  return useInfiniteQuery(deletionJournalQuery);
}
