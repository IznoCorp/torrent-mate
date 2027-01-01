// An invented listed title, for the tests of the exploration pages.
import type { ExploreTitle } from "./types";

/**
 * One title.
 *
 * @param over What differs from an absent film.
 * @returns It.
 */
export function aTitle(over: Partial<ExploreTitle> = {}): ExploreTitle {
  const tmdbId = over.tmdbId ?? 1;
  return {
    kind: "movie", tmdbId, title: `Les Marées ${tmdbId}`, year: 2020, releaseDate: "2020-05-01", poster: null, roles: ["Irène"], // french-ok: invented title and role a test reads
    group: "main", upcoming: false, state: "none", followed: false, refused: false, ids: { tmdb: tmdbId }, ...over, // french-ok: invented title and role a test reads
  };
}
