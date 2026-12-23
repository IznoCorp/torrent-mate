// What a season ask in flight is keyed by — one derivation for the guard and the surfaces that draw it.

/**
 * What an ask in flight is keyed by: the medium's own key, so two media of one title are two asks.
 *
 * @param key The medium's key (`<provider>:<providerId>`), null where its act carried none.
 * @param season The season number.
 * @returns `<key>|<season>`.
 */
export const seasonAskKey = (key: string | null, season: number): string => `${key ?? ""}|${season}`;
