// A card as the layer HOLDS it, and the card it SERVES (K4b-G1, G2, G4).
//
// THE SEEDS CARRY THE FIXTURE'S COPY — a five-position strip, a chip, a sentence — and the layer
// still reads the strip to lay a card's ladder. None of it goes on the wire: the contract's card
// carries facts only (K4b-G2), and the interface words them. What the wire adds is the card's
// journey key, `journeyId` (K4b-G1): opaque, the layer's own, never a title — the interface reads
// it off the card and addresses `readJourney` and the four journey verbs by it, and a covering
// season names its covered episodes' `absorbedBy` by it (K4b-G4).
//
// REVERSIBLE, so the routes find the acquisition a key names without a registry a reset would have
// to forget: the key is the acquisition's own (`acquisitionKey`), encoded. A server's is the
// tunnel's id; the interface can tell neither from a title.
//
// TWO TUNNELS OF ONE ACQUISITION ARE TWO JOURNEYS (O-1 A): a closed tunnel not yet seen and the
// fresh one a medium back opened stand under one acquisition key, so the closed one's journey key
// carries a mark of its own.
import type { components } from "../contract/types";
import { acquisitionKey } from "../lib/arrival-slots";

type QueueCard = components["schemas"]["QueueCard"];

/** A card as the layer holds it: the served card, its journey key not yet given, the seed's copy kept. */
export type HeldCard = Omit<QueueCard, "journeyId"> & {
  journeyId?: string | null;
  /** The seed's five positions, from which the layer lays the ladder — never served. */
  strip?: (number | string)[];
  /** The seed's chip — the fixture's words, never served. */
  chip?: { tone: string; text: string } | null;
  /** The seed's sentence — the fixture's words, never served. */
  reason?: string;
};

/** Why a journey asked by anything but the key its card served is refused. */
export const NO_JOURNEY = "no journey answers to that key";

// What a journey key starts with: the layer's mark, so a title is never mistaken for one.
const JOURNEY_PREFIX = "tunnel-";
const BASE64_PADDING = /=+$/;

// What tells a closed tunnel's journey from the fresh one of the same acquisition.
const CLOSED_MARK = "#closed";

/**
 * The acquisition key of a closed tunnel's journey, as `journeyIdOf` encodes it.
 *
 * @param key The acquisition's key.
 * @returns The key, marked closed.
 */
export function closedKey(key: string): string {
  return key + CLOSED_MARK;
}

/**
 * The acquisition a closed tunnel's journey key names.
 *
 * @param key A key `keyOfJourney` decoded.
 * @returns The acquisition's key when the journey is a closed tunnel's, else null.
 */
export function closedAcquisition(key: string): string | null {
  return key.endsWith(CLOSED_MARK) ? key.slice(0, -CLOSED_MARK.length) : null;
}

/**
 * The journey key the layer gives an acquisition.
 *
 * @param key The acquisition's key, « Silo|S03E07 » or a title.
 * @returns Its opaque journey key.
 */
export function journeyIdOf(key: string): string {
  const bytes = new TextEncoder().encode(key);
  const encoded = btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_");
  return JOURNEY_PREFIX + encoded.replace(BASE64_PADDING, "");
}

/**
 * The acquisition a journey key names, as the routes address it.
 *
 * @param journeyId The key the card served.
 * @returns The acquisition's key, or null for anything the layer never issued — a title among them.
 */
export function keyOfJourney(journeyId: string): string | null {
  if (!journeyId.startsWith(JOURNEY_PREFIX)) return null;
  try {
    const encoded = journeyId.slice(JOURNEY_PREFIX.length).replace(/-/g, "+").replace(/_/g, "/");
    const binary = atob(encoded);
    const key = new TextDecoder("utf-8", { fatal: true }).decode(Uint8Array.from(binary, (one) => one.charCodeAt(0)));
    return journeyIdOf(key) === journeyId ? key : null;
  } catch {
    return null;
  }
}

/**
 * One card as the wire carries it: its journey key given, its cover named by key, the copy dropped.
 *
 * @param card The card the layer holds.
 * @returns The served card.
 */
export function onTheWire(card: HeldCard): QueueCard {
  const { strip: _strip, chip: _chip, reason: _reason, ...served } = card;
  const cover = card.absorbedBy;
  return {
    ...served,
    journeyId: journeyIdOf(card.closure != null ? closedKey(acquisitionKey(card)) : acquisitionKey(card)),
    ...(cover == null ? {} : { absorbedBy: journeyIdOf(cover) }),
  };
}
