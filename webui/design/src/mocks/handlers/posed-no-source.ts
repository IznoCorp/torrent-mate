// A deck with no recommendation source — posed for the harness and the captures (dev audit D25).
//
// A DERIVATION, SHOWN AS ONE: the seeded deck holds cards, so a deck that cannot be refilled is posed. The layer then
// answers what the real one does on a deck's first page when no provider that recommends is able to run: no card, and
// why — each recommender with what it lacks.
import type { components } from "../../contract/types";
import { mockState } from "../state";

type Unavailable = components["schemas"]["SuggestionsUnavailable"];

/** The layers posed with no source, renewed by a reset like the rest of the layer's state. */
const posed = new WeakSet<object>();

/**
 * What the first page says: Trakt and TMDB, the providers that recommend (row 924), each with its key but not listed.
 * OMDb is never named: it answers no recommendation, so its key is no remedy (dev audit r874).
 */
const NO_SOURCE: Unavailable = {
  reason: "no_source",
  sources: [
    { provider: "trakt", secret: "TRAKT_CLIENT_ID", cause: "not_configured" },
    { provider: "tmdb", secret: "TMDB_API_KEY", cause: "not_configured" },
  ],
};

/** Poses the deck with no source, until the layer is next reset — a derivation: the backend serves the reason. */
export function poseNoSuggestionSource(): void {
  posed.add(mockState());
}

/**
 * Why the deck cannot be refilled, when it was posed so.
 *
 * @returns The reason the first page carries, or undefined while the deck has a source.
 */
export function noSuggestionSource(): Unavailable | undefined {
  return posed.has(mockState()) ? NO_SOURCE : undefined;
}
