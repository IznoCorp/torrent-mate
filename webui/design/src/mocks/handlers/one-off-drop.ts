// A one-off request: read by its key for its quality page, and dropped by its asker — what `deleteFollow` does to a
// season asked once (row 1016).
//
// The server holds a one-off as a follow of scope `request`: the caller leaves it, the last one leaving removes it
// softly, and the queue lists its card no more while nothing was grabbed (`app/acquisition/follows.py`, `remove`). The
// layer holds no follow for a one-off — its card stands in the flight lists alone (`acquisition-verbs.ts`,
// `seasonCard`) — so the leave takes that card out of both worlds' flights, the covered episodes freed.
import type { Schemas } from "../../lib/contract-schemas";
import { mockState } from "../state";
import { keyOfMedium } from "../follow-key";
import { acquisitionKey } from "../../lib/arrival-slots";

// The flight lists of both worlds, where a season asked once stands.
const FLIGHT_LISTS = ["inFlight", "inFlightReel"] as const;

// Where a request asks that no standing follow of the layer holds: a one-off, and one whose follow or request was
// removed (the contract's own `via` tokens).
const ENDED_ALONE: ReadonlySet<string> = new Set(["request", "followRemoved", "requestRemoved"]);

/**
 * The one-off request a show's key names, as its quality page reads and writes it: the server holds it as a follow of
 * scope `request`, this layer as the season card asked once.
 *
 * @param key The show's key.
 * @returns It, read as a follow, or undefined when no card asked once answers to the key.
 */
export function oneOffRequest(key: string): Schemas["Follow"] | undefined {
  const state = mockState();
  const card = [...state.blocked, ...FLIGHT_LISTS.flatMap((list) => state[list])]
    .find((one) => one.requester?.via === "request" && keyOfMedium(one) === key);
  return card === undefined ? undefined : {
    title: card.title, kind: "show", year: null, ids: card.ids ?? {}, poster: card.poster ?? null, status: "pending",
    showStatus: null, addedAt: 0, nextAirDate: null, searches: 0,
  };
}

/**
 * Takes the signed-in asker off the one-off request a key names, its card out of the flights.
 *
 * @param key The medium's key, as `deleteFollow`'s address carries it.
 * @returns True when a one-off card answered to the key and left, false when none did.
 */
export function dropOneOffRequest(key: string): boolean {
  const state = mockState();
  const dropped = new Set<string>();
  for (const list of FLIGHT_LISTS) {
    state[list] = state[list].filter((card) => {
      const leaves = ENDED_ALONE.has(card.requester?.via ?? "") && keyOfMedium(card) === key;
      if (leaves) dropped.add(acquisitionKey(card));
      return !leaves;
    });
  }
  // WHAT THE SEASON COVERED is nobody's cover any more: each episode it absorbed stands as its own card again.
  for (const list of FLIGHT_LISTS) {
    state[list] = state[list].map((card) => (card.absorbedBy != null && dropped.has(card.absorbedBy)
      ? { ...card, absorbedBy: null } : card));
  }
  return dropped.size > 0;
}
