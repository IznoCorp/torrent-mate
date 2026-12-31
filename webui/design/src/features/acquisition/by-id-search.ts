// What the « + » screen asks a source for BY IDENTIFIER, and which identifier is the one asked.
//
// THE IDENTIFIER ASKED IS THE ADDRESS'S (`/add?by=tmdb:12180`) AND ITS ANSWER THE CACHE'S, as the typed title's are.
// Held by the screen's component they left with it: a candidate opened on its sheet to be checked, then Retour, came
// back to an empty field, no card and a panel that could not reopen, and the choice was to be started again.
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import { idQuery, validId, type IdProvider } from "./id-examples";
import type { SearchResult, SearchResults } from "./types";

/** The read's address. */
export const BY_ID = "/api/v1/acquisition/search/by-id";

/** The search parameter of `/add` that holds the identifier asked. */
export const BY_PARAMETER = "by";

/** An identifier asked of a source. */
export type AskedId = { provider: IdProvider; id: string };

/**
 * An identifier as the address writes it.
 *
 * @param asked The source and the identifier.
 * @returns `<source>:<identifier>`.
 */
export function askedIdWritten({ provider, id }: AskedId): string {
  return `${provider.toLowerCase()}:${id.trim()}`;
}

/**
 * The identifier an address names.
 *
 * @param written The parameter, as the address holds it.
 * @returns The source and the identifier; null for a source nobody knows or an identifier not in its format.
 */
export function askedIdRead(written: unknown): AskedId | null {
  if (typeof written !== "string") return null;
  const cut = written.indexOf(":");
  const provider = written.slice(0, Math.max(cut, 0)).toUpperCase();
  const id = written.slice(cut + 1);
  if (provider !== "TMDB" && provider !== "TVDB" && provider !== "IMDB") return null;
  return validId(provider, id) ? { provider, id: id.trim() } : null;
}

/**
 * The cache key of one identifier's answer.
 *
 * @param asked The source and the identifier.
 * @returns The key.
 */
export function byIdKey(asked: AskedId): readonly unknown[] {
  return [BY_ID, asked.provider, asked.id.trim()];
}

/**
 * Asks a source for the media an identifier names (B-691), and follows none of them.
 *
 * A NUMBER CAN NAME SEVERAL MEDIA: TMDB counts its films and its series apart, and 603 is a film to one and a series to
 * the other. The first answer was followed at the tap, so a film's number followed a series nobody had seen named.
 * What is found is shown, and the person chooses.
 *
 * @param asked The source, and the identifier typed in that source's format.
 * @returns The media it names, none when the source knows no such identifier.
 */
export async function askById(asked: AskedId): Promise<readonly SearchResult[]> {
  return (await read<SearchResults>(BY_ID, idQuery(asked.provider, asked.id))).results;
}

/**
 * The answer to the identifier asked.
 *
 * @param asked The identifier the address names; null asks nothing.
 * @returns The query.
 */
export function useAskedById(asked: AskedId | null) {
  return useQuery({
    queryKey: asked === null ? [BY_ID] : byIdKey(asked),
    queryFn: () => (asked === null ? [] : askById(asked)),
    enabled: asked !== null,
  });
}

/** What the identifier the address names came to, in the order its cards are drawn; filled at install. */
export let foundById: () => readonly SearchResult[] = () => [];

/**
 * Hands the cache to the acts and the panel of a card, which name it by its position in the answer.
 *
 * READ OFF THE ADDRESS, as `searchResults` reads the typed title's: a panel put back by Retour is produced before the
 * screen under it has drawn again.
 *
 * @param queryClient The cache the screen reads.
 */
export function installByIdLookup(queryClient: QueryClient): void {
  foundById = () => {
    const asked = askedIdRead(new URLSearchParams(window.location.search).get(BY_PARAMETER));
    return asked === null ? [] : queryClient.getQueryData<readonly SearchResult[]>(byIdKey(asked)) ?? [];
  };
}
