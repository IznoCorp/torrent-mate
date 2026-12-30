// What a season's ask flies under (`lib/acts-in-flight.ts`) — one derivation for the guard and the surfaces that draw it.

/**
 * What an ask in flight is keyed by: the medium's own key, so two media of one title are two asks.
 *
 * @param key The medium's key (`<provider>:<providerId>`), null where its act carried none.
 * @param season The season number.
 * @returns `season-grab:<key>|<season>`.
 */
export const seasonAskKey = (key: string | null, season: number): string => `season-grab:${key ?? ""}|${season}`;

/**
 * The seasons of one medium whose ask is in flight.
 *
 * @param flights The acts in flight, by their name.
 * @param key The medium's key, null where its act carries none.
 * @returns Their numbers.
 */
export function seasonsInFlight(flights: ReadonlyMap<string, string>, key: string | null): number[] {
  const mine = `season-grab:${key ?? ""}|`;
  return [...flights.keys()].filter((act) => act.startsWith(mine)).map((act) => Number(act.slice(mine.length)));
}
