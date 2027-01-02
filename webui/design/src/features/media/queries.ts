// What the media sheet asks the server for.
//
// IT ASKS BY ADDRESS, which is the whole point of DOIT-11: a sheet is reachable
// at `/media/:provider/:id` and that identity is what the request carries. The
// engine looked its sheet up BY TITLE, out of a fixture keyed by title, and the
// two are not the same question — twenty identities are carried by two title
// keys at once, which is how nine season lists came back empty.
//
// THE SEASONS ARE THEIR OWN READ. A sheet is what a provider says about a title;
// the seasons are that crossed with what we HOLD, and the layer answers both
// halves — the catalogue and the owned numbers — so the crossing happens in one
// place rather than once per surface (§13).
import { useEffect, useMemo } from "react";
import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { currentEntryState } from "../../lib/navigate";
import { carriedBy } from "../../lib/navigation-entry";
import type { MediaKind } from "../../lib/held-identity";
import { followKeyOf } from "../../lib/follow-key";
import { mediaSheetQuery } from "../../lib/media-sheet";
import { apartOf, asksOf, comingBySeason, completenessHeld, completenessQuery, offCatalogueBySeason, seasonTally, seasonsHeld, seasonsQuery, type SeasonsAnswer } from "../../lib/season-rows";
import { mediaFilesObserved, mediaFilesQuery, releaseFilesRead } from "../../lib/media-files";
import type { MediaRef } from "../../lib/membership";

/** How soon a sheet whose folder is still being read is asked again. */
const FOLDER_READ_AGAIN_MS = 4_000;

/** One sheet, as the layer composes it. */
export type MediaSheetPayload = Record<string, unknown>;

/** What the seasons read answers — written once, in `lib/season-rows.ts`. */
export type MediaSeasons = SeasonsAnswer;
export { apartOf, asksOf, comingBySeason, completenessHeld, offCatalogueBySeason, seasonTally, seasonsHeld };

/**
 * What the current entry carries about the sheet at one address.
 *
 * ONLY WHEN IT IS ABOUT THIS ADDRESS. An entry opened on one medium must not
 * prime a read about another, which a panel over the screen can issue.
 *
 * @param provider The provider, as the address names it.
 * @param identifier The identifier at that provider.
 * @returns What the tap knew, in the sheet's own names, or undefined.
 */
export function carriedSheet(provider: string, identifier: string): MediaSheetPayload | undefined {
  const carried = carriedBy(currentEntryState());
  const ids = carried?.ids as Record<string, unknown> | null | undefined;
  if (carried === undefined || !ids || String(ids[provider] ?? "") !== identifier) return undefined;
  return { ...carried };
}

/**
 * The sheet at one address.
 *
 * @param provider The provider, as the address names it.
 * @param identifier The identifier at that provider.
 * @param kind What the address says the medium is, when it says: a film and a show can share one number.
 * @returns The query.
 */
export function useMediaSheet(provider: string, identifier: string, kind?: MediaKind | null) {
  // OPTIMISTIC PRIMING — « A généralisée + amorçage optimiste » (operator,
  // 2026-08-31), which is the optimistic-answer property's discipline applied to an ARRIVAL: the screen
  // opens with what the tap already knows, in real content, on the first frame.
  // A dead tap becomes impossible by construction rather than by being fast.
  //
  // WHAT THE TAP KNEW TRAVELS ON THE ENTRY. The item a card is drawn from carries
  // its title, its poster and its provider identity; the crossing writes those
  // three onto the navigation entry, and this reads them back — so a Back or a
  // reload onto the entry primes the same way the tap did. An address typed or
  // pasted carries nothing, and the screen then waits for its read with no
  // placeholder at all: its ids are the address, its title a skeleton.
  //
  // `placeholderData`, not `initialData`: initial data is written INTO the cache
  // and would be indistinguishable from a served answer forever after — a
  // screen that never enriched would look identical to one that did. Placeholder
  // data stays outside the cache and is flagged `isPlaceholderData`, which is
  // what lets a rule tell PRIMED content from SERVED content. A rule that cannot
  // is green on a screen that never enriches.
  const sheet = useQuery({
    // THE KEY AND THE READ ARE THE SHARED ONES (`lib/media-sheet.ts`): the follow panel reads the same entry.
    ...mediaSheetQuery(provider, identifier, kind),
    placeholderData: () => carriedSheet(provider, identifier),
    // A LONG SHOW'S FOLDER IS STILL BEING READ: the sheet came without waiting for it, and is asked again until it says
    // what the folder lacks.
    refetchInterval: (query) => query.state.data?.folderBeingRead === true ? FOLDER_READ_AGAIN_MS : false,
    enabled: provider !== "" && identifier !== "",
  });
  // READ AHEAD, IT CAME WITHOUT ITS FOLDER (`app/read-ahead.ts`): opened, it is asked for what the folder lacks.
  const awaited = folderAwaited(sheet) && !sheet.isFetching;
  const { refetch } = sheet;
  useEffect(() => {
    if (awaited) void refetch();
  }, [awaited, refetch]);
  return sheet;
}

/**
 * Whether a sheet read ahead still waits for what its folder lacks.
 *
 * @param sheet The sheet's read.
 * @returns True until the read that opens the folder has answered, or failed.
 */
export function folderAwaited(sheet: { data?: unknown; isError: boolean }): boolean {
  return !sheet.isError && (sheet.data as { folderAwaited?: boolean } | null | undefined)?.folderAwaited === true;
}

/**
 * The season catalogue at one address, and what we hold of it.
 *
 * NEVER ASKED OF A FILM. A film has no seasons: the server answers its address 404
 * `media.not_found`, a failure printed in the console of a healthy screen, so the caller
 * says when the medium is a film (its address or its sheet said so) and the read is not made.
 *
 * @param provider The provider, as the address names it.
 * @param identifier The identifier at that provider.
 * @param kind What the address says the medium is, when it says.
 * @param wanted Whether the read is made at all: false for a medium known to be a film.
 * @returns The query.
 */
export function useMediaSeasons(
  provider: string,
  identifier: string,
  kind?: MediaKind | null,
  wanted = true,
) {
  return useQuery({
    ...seasonsQuery(provider, identifier, kind),
    enabled: wanted && provider !== "" && identifier !== "",
  });
}

/** What a read says of its refusals. */
type RefusalState = { data?: unknown; isError: boolean; isPlaceholderData?: boolean; errorUpdateCount?: number };

/**
 * Whether a read was refused and has answered nothing since.
 *
 * IT HOLDS WHILE THE READ IS ASKED AGAIN (`lib/unread.ts`, the same rule): the query library then says « pending », as
 * of a read never made, and a page that took it for one went back to its waiting lines, and the reader to its top.
 * What a tap knew stands in for an answer and is none.
 *
 * @param read The read.
 * @returns True from its refusal until it has answered.
 */
export function refusedSince(read: RefusalState): boolean {
  return read.isError || ((read.errorUpdateCount ?? 0) > 0 && (read.data === undefined || read.isPlaceholderData === true));
}

/** What a read says of itself, as far as the sheet's episodes are concerned. */
type Landed = { data?: unknown; dataUpdatedAt: number };

/**
 * Whether a sheet opened before its episodes were read, and they have been since.
 *
 * THE SERVER DOES NOT HOLD A SHEET FOR A SLOW PROVIDER: of a show nobody holds it answers without the episodes, and
 * the seasons read waits for them. Once that one has landed, the sheet read again carries them.
 *
 * @param sheet The sheet's read.
 * @param seasons The seasons' read.
 * @returns True when the sheet is worth reading again; false once it has been, whatever it then carries.
 */
export function sheetLacksItsEpisodes(sheet: Landed, seasons: Landed): boolean {
  const held = sheet.data as { owned?: boolean | null; episodes?: unknown } | null | undefined;
  const listed = (seasons.data as SeasonsAnswer | null | undefined)?.seasons ?? [];
  return held?.owned === false && held.episodes == null && listed.length > 0
    && seasons.dataUpdatedAt > sheet.dataUpdatedAt;
}

/**
 * Read a sheet again where its episodes came after it (`sheetLacksItsEpisodes`).
 *
 * @param sheet The sheet's read.
 * @param seasons The seasons' read.
 */
export function useSheetEpisodesAfterwards(sheet: UseQueryResult<unknown>, seasons: UseQueryResult<unknown>): void {
  const lacks = sheetLacksItsEpisodes(sheet, seasons);
  const { refetch } = sheet;
  useEffect(() => {
    if (lacks) void refetch();
  }, [lacks, refetch]);
}

/**
 * The files the library holds of one medium, measured by the server.
 *
 * ASKED ONLY OF A MEDIUM THE LIBRARY HOLDS: the server answers any other 404.
 *
 * @param provider The provider, as the address names it.
 * @param identifier The identifier at that provider.
 * @param wanted Whether the sheet needs it: a film the library holds.
 * @returns The query.
 */
export function useMediaFiles(provider: string, identifier: string, wanted: boolean) {
  const ref = { provider, providerId: identifier } as MediaRef;
  // A SHEET OPENED AFRESH ASKS AGAIN: what a past deletion held back belongs to the sheet it left.
  useMemo(() => releaseFilesRead(mediaFilesQuery(ref).queryKey), [provider, identifier]);
  return useQuery(mediaFilesObserved(ref, wanted && provider !== "" && identifier !== ""));
}

/**
 * The episode numbers held of one season, as the seasons read answered them.
 *
 * NULL WHEN THE LIBRARY KNOWS NOTHING OF THE SERIES: an answer naming no season
 * at all claims nothing, and the caller falls back to the count. A series the
 * library knows but whose season it holds nothing of is an EMPTY set, which is
 * a claim — every episode of that season is missing.
 *
 * @param owned The seasons read's `owned` answer, when it has landed.
 * @param season The season number.
 * @returns The held numbers, or null.
 */
export function ownedSeason(
  owned: MediaSeasons["owned"] | undefined,
  season: number,
): Set<number> | null {
  if (owned === undefined || Object.keys(owned).length === 0) return null;
  return new Set(owned[String(season)] ?? []);
}

/**
 * The dates of a season's episodes announced after today, earliest first.
 *
 * What has not aired is INFORMATION: it cannot be held, so it is never counted
 * missing and offers no act — the sheet draws it beside the fraction (B-380).
 *
 * @param episodes The season's episode list, when the sheet has one.
 * @param today The referential's today.
 * @returns The announced dates, sorted.
 */
export function announcedAfter(
  episodes: { airDate?: string | null }[] | null,
  today: string,
): string[] {
  return (episodes ?? [])
    .map((episode) => episode.airDate)
    .filter((air): air is string => Boolean(air) && String(air) > today)
    .sort();
}


/**
 * A follow's completeness, the season figures of a FOLLOWED series (NE-DOIT-PAS-1).
 *
 * NEVER ASKED OF A FILM: it has no season, and its address answers 404.
 *
 * @param follow The follow, or undefined for a medium nobody follows — then nothing is asked.
 * @returns The query.
 */
export function useFollowCompleteness(follow: Parameters<typeof followKeyOf>[0] & { kind?: string | null } | undefined) {
  return useQuery({ ...completenessQuery(follow === undefined ? null : followKeyOf(follow)), enabled: follow !== undefined && follow.kind !== "movie" });
}
