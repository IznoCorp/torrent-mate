// THE MEDIA SHEET'S READ, and what its catalogue says in words.
//
// Two features read one sheet about one medium — the media screen, and the follow panel — and features never
// import each other. Written once here, so the key the cache holds the sheet under and the sentence said of
// its catalogue are the same object on both surfaces (§ 13): a panel that said « le catalogue n'a pas encore
// été récupéré » beside a sheet that said « Catalogue connu 2 saisons · 16 épisodes » read two sources for
// one fact (row 786).
import i18next from "i18next";
import { mediaReadPath, type MediaKind, type ProviderAddress } from "./held-identity";
import { read } from "./query-client";
import { SHEETS_KEY } from "./query-keys";

/** One sheet, as the layer composes it. */
export type MediaSheetAnswer = Record<string, unknown>;

/**
 * The sheet at one address, as a query the cache and a producer share.
 *
 * @param provider The provider, as the address names it.
 * @param identifier The identifier at that provider.
 * @param kind What the address says the medium is, when it says: a film and a show can share one number.
 * @returns The query's key and function.
 */
export function mediaSheetQuery(provider: string, identifier: string, kind?: MediaKind | null) {
  return {
    queryKey: [...SHEETS_KEY, provider, identifier, kind ?? null] as const,
    queryFn: async (): Promise<MediaSheetAnswer | null> =>
      read<MediaSheetAnswer | null>(mediaReadPath({ provider, id: identifier, ...(kind ? { kind } : {}) })),
  };
}

/**
 * The same sheet, read before anyone opens it.
 *
 * NO DISK IS OPENED FOR IT: the server leaves out what a held medium's folder lacks, and the answer is marked so that
 * the sheet, once opened, asks for that part (`features/media/queries.ts`).
 *
 * @param address The medium's address.
 * @param init How the browser asks: after everything else.
 * @returns The query, under the key the opened sheet reads.
 */
export function mediaSheetAheadQuery(address: ProviderAddress, init: RequestInit) {
  return {
    queryKey: mediaSheetQuery(address.provider, address.id, address.kind).queryKey,
    queryFn: async (): Promise<MediaSheetAnswer | null> => {
      const query = new URLSearchParams({ ...(address.kind ? { kind: address.kind } : {}), ahead: "true" });
      const answered = await read<MediaSheetAnswer | null>(
        mediaReadPath({ provider: address.provider, id: address.id }), query, init);
      return answered?.folderBeingRead === true ? { ...answered, folderAwaited: true } : answered;
    },
  };
}

/** A season as the provider's catalogue lists it: its number, and how many episodes when it says. */
export type CatalogueSeason = { number: number; episodes?: number | null };

/** What a provider's catalogue is known to hold: its seasons, and their episodes when every season says. */
export type KnownCatalogue = { seasons: number; episodes: number | null };

/**
 * SEASON 0 IS THE SPECIALS, NOT A SEASON (row 599): `lib/season-rows.ts` leaves it out of every row it derives, and
 * the catalogue said in words leaves it out the same way — « 2 saisons · 9 épisodes » counted a special as a season.
 */
const SPECIALS_SEASON = 0;

/**
 * The seasons of a catalogue that are seasons: the specials left out.
 *
 * @param seasons The sheet's seasons, as served.
 * @returns The same seasons without the specials.
 */
export function catalogueSeasons<Season extends CatalogueSeason>(seasons: readonly Season[] | null | undefined): Season[] {
  return (seasons ?? []).filter((season) => season.number !== SPECIALS_SEASON);
}

/**
 * What a sheet's catalogue is known to hold, counted once.
 *
 * AN EPISODE TOTAL IS SAID ONLY WHEN EVERY SEASON GIVES ITS COUNT: a sum over the seasons that say, printed as the
 * catalogue's total, is a figure nobody served.
 *
 * @param seasons The sheet's seasons, as served.
 * @returns The seasons and episodes counted, or null where the catalogue lists no season.
 */
export function knownCatalogue(seasons: readonly CatalogueSeason[] | null | undefined): KnownCatalogue | null {
  const listed = catalogueSeasons(seasons);
  if (listed.length === 0) return null;
  const counted = listed.every((season) => season.episodes != null);
  return {
    seasons: listed.length,
    episodes: counted ? listed.reduce((total, season) => total + (season.episodes ?? 0), 0) : null,
  };
}

/**
 * A known catalogue in words: « 2 saisons · 16 épisodes », or its seasons alone where no episode total is known.
 *
 * @param known The catalogue counted (`knownCatalogue`).
 * @returns The words, the same on the sheet and on the follow panel.
 */
export function catalogueWords(known: KnownCatalogue): string {
  const seasons = i18next.t("common.catalogueSeasons", { count: known.seasons });
  return known.episodes === null ? seasons : `${seasons} · ${i18next.t("common.catalogueEpisodes", { count: known.episodes })}`;
}
