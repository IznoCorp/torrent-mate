// A LIBRARY SELECTION BUILT FROM TITLES, for a named state or a rule.
//
// The selection is keyed by each row's provider identity, because two media may
// share a title. A named state or a rule names the rows it ticks by title, the
// way a reader reads them; each title is taken here to the identity its seeded
// row carries — a listing row, else an incomplete show or a recent arrival. The
// seed's titles a state names are held once, so the first row of a title is that
// title's medium.
import LIBRARY from "../mocks/seeds/library-items.json";
import INCOMPLETE from "../mocks/seeds/incomplete-shows.json";
import RECENT from "../mocks/seeds/recent.json";
import { mediaRefOf, refKey, type MediaRef } from "../lib/membership";
import type { Doomed } from "../features/library/delete-dialog";

/**
 * The selection that ticks the seeded rows of some titles.
 *
 * @param titles The titles ticked.
 * @returns The selection, keyed by each medium's identity.
 */
export function librarySelection(titles: string[]): Map<string, Doomed> {
  const seeded: { title: string; kind?: string; ids?: unknown }[] = [...LIBRARY, ...INCOMPLETE, ...RECENT];
  const selection = new Map<string, Doomed>();
  for (const title of titles) {
    const row = seeded.find((one) => one.title === title);
    const ref = mediaRefOf(row?.ids as Record<string, string | number> | undefined, row?.kind);
    if (ref !== null) selection.set(refKey(ref), { title, ref });
  }
  return selection;
}

/** The film the delete-acts states and rule invent: a title and an id no seed holds (row 718). */
const INVENTED_FILM = { title: "Invented Film", tmdb: 990718 } as const;

/**
 * The film a state or a rule acts on: one the mock layer is made to hold once, invented, so nothing drawn is a real
 * medium's title, poster or cast (row 718). Seeded on each call — a state resets the mock layer — and idempotent.
 *
 * @returns The film's title and its identity.
 */
export function inventedFilm(): { title: string; ref: MediaRef } {
  window.__mocks?.seedInventedFilm(INVENTED_FILM.title, INVENTED_FILM.tmdb);
  return { title: INVENTED_FILM.title, ref: { provider: "tmdb", providerId: String(INVENTED_FILM.tmdb) } };
}
