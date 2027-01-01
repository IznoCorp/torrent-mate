// « Découvrir » reads films and series together, one kind alone, or the titles the
// reader put aside on Plex, which are no suggestion: the filter's
// choices, the device's memory of it, and the one in force.
//
// APART FROM ITS PANEL (`./discover-kind-verbs`): the deck's read asks it too,
// and the panel asks the deck's read.
import { tabMemory } from "../../lib/tab-memory";

/** What the filter offers, the whole first. */
export const DISCOVER_KINDS = ["all", "movie", "show", "plex"] as const;

/** One choice of the filter. */
export type DiscoverKind = (typeof DISCOVER_KINDS)[number];

/** The device's memory of the filter. */
export const DISCOVER_KIND_MEMORY = tabMemory("discover-filter", DISCOVER_KINDS[0], new Set(DISCOVER_KINDS));

// The words each choice is said with, in the order of `DISCOVER_KINDS`: « Suivis »' own.
const KIND_WORDS = ["pillAll", "pillMovies", "pillSeries", "pillPlexList"];

/**
 * The key of the words a choice is said with.
 *
 * @param kind The choice.
 * @returns Its i18n key.
 */
export function discoverKindWord(kind: DiscoverKind): string {
  return `screens.acquisition.${KIND_WORDS[DISCOVER_KINDS.indexOf(kind)]}`;
}

/**
 * The filter in force: the one chosen in this document, else the one this
 * device remembers.
 *
 * @param state The interface's state.
 * @returns The choice.
 */
export function discoverKindInForce(state: Record<string, unknown>): DiscoverKind {
  const chosen = state.sugKind;
  return (typeof chosen === "string" && (DISCOVER_KINDS as readonly string[]).includes(chosen)
    ? chosen : DISCOVER_KIND_MEMORY.remembered()) as DiscoverKind;
}
