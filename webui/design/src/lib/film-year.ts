// The years a film can be of, for the field that asks one and the layer that checks it.
//
// THE SERVER'S OWN BOUNDS: from the oldest film kept to one announced for next year.

/** The year of the oldest film kept. */
export const FIRST_FILM_YEAR = 1888;

/**
 * The last year a film can be of.
 *
 * @returns Next year.
 */
export function lastFilmYear(): number {
  return new Date().getUTCFullYear() + 1;
}

/**
 * Reads a year as typed.
 *
 * @param typed What was typed.
 * @returns The year, or null for anything no film can be of.
 */
export function filmYearOf(typed: string): number | null {
  const year = /^\d{4}$/.test(typed.trim()) ? Number(typed) : NaN;
  return year >= FIRST_FILM_YEAR && year <= lastFilmYear() ? year : null;
}
