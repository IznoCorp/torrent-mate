// A card as the layer HOLDS it, and the card it SERVES (K4b-G1, G2, G4).
//
// THE SEEDS CARRY THE FIXTURE'S COPY — a five-position strip, a chip, a sentence — and the layer
// still reads the strip to lay a card's ladder. None of it goes on the wire: the contract's card
// carries facts only (K4b-G2), and the interface words them. What the wire adds is the card's
// journey key, `journeyId` (K4b-G1): opaque, the layer's own, never a title — the interface reads
// it off the card and addresses `readJourney` and the four journey verbs by it; null until a tunnel
// carries the card. A covering season names its covered episodes' `absorbedBy` by its
// `acquisitionId`, which it serves before any tunnel (K4b-G4).
//
// REVERSIBLE, so the routes find the acquisition a key names without a registry a reset would have
// to forget: the key is the acquisition's own (`acquisitionKey`), encoded. A server's is the
// tunnel's id; the interface can tell neither from a title.
//
// TWO TUNNELS OF ONE ACQUISITION ARE TWO JOURNEYS (O-1 A): a closed tunnel not yet seen and the
// fresh one a medium back opened stand under one acquisition key, so the closed one's journey key
// carries a mark of its own.
import type { components } from "../contract/types";
import { acquisitionKey } from "../lib/arrival-slots.ts";

type QueueCard = components["schemas"]["QueueCard"];

/** A pending decision as the layer holds it: its address, its staged medium and its journey are given as they are served. */
export type HeldPendingDecision = Omit<components["schemas"]["PendingDecision"], "id" | "mediaId" | "journeyId">;

/** A settled decision as the layer holds it, its staged medium and its journey given as they are served. */
export type HeldSettledDecision = Omit<components["schemas"]["SettledDecision"], "mediaId" | "journeyId">;

/** A card as the layer holds it: the served card, its journey and acquisition keys not yet given, the seed's copy kept. */
export type HeldCard = Omit<QueueCard, "journeyId" | "acquisitionId" | "mediaId"> & {
  journeyId?: string | null;
  acquisitionId?: string | null;
  mediaId?: string | null;
  /** The seed's five positions, from which the layer lays the ladder — never served. */
  strip?: (number | string)[];
  /** The seed's chip — the fixture's words, never served. */
  chip?: { tone: string; text: string } | null;
  /** The seed's sentence — the fixture's words, never served. */
  reason?: string;
  /**
   * The staging folder the card's medium is in, where the card is titled otherwise (by its
   * acquisition): the layer's own fact, as a server's tunnel holds its `staging_path` — never served.
   * A card without one is staged in a folder named by its title.
   */
  stagedFolder?: string;
};

// What an acquisition key starts with: the layer's mark, apart from a journey's.
const ACQUISITION_PREFIX = "wanted-";

// The rungs a tunnel carries: from « arrivé » on, a medium is in the staging area and its tunnel exists.
const TUNNEL_RUNGS: ReadonlySet<string> = new Set(["arrived", "identified", "shelved", "verified"]);
// The states of a rung nothing reached.
const UNREACHED: ReadonlySet<string> = new Set(["pending", "skipped"]);

/** Why a journey asked by anything but the key its card served is refused. */
export const NO_JOURNEY = "no journey answers to that key";

// What a journey key starts with: the layer's mark, so a title is never mistaken for one.
const JOURNEY_PREFIX = "tunnel-";
const BASE64_PADDING = /=+$/;

// What tells a closed tunnel's journey from the fresh one of the same acquisition.
const CLOSED_MARK = "#closed";

// Between a title and its season or episode in the layer's acquisition key (`acquisitionKey`).
const KEY_SEPARATOR = "|";

/**
 * The title an acquisition key names — « Silo » for « Silo|S03E07 », a bare title for itself.
 *
 * THE LAYER'S OWN: its routes decode the keys they issued. The interface addresses by the ids the
 * cards serve and never reads a title out of a key (served-state P2).
 *
 * @param key An acquisition's key, or a title.
 * @returns The title before the separator.
 */
export function keyTitle(key: string): string {
  return key.split(KEY_SEPARATOR)[0];
}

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
 * The opaque id the layer gives an acquisition — what a cover is named by (K4b-G4).
 *
 * @param key The acquisition's key, « Silo|S03 » or a title.
 * @returns Its opaque acquisition id, apart from any journey key.
 */
export function acquisitionIdOf(key: string): string {
  return ACQUISITION_PREFIX + journeyIdOf(key).slice(JOURNEY_PREFIX.length);
}

/**
 * Whether a tunnel carries a card: closed, in the staging area, or past « arrivé » on its ladder.
 *
 * NULL BEFORE THE TUNNEL (K4b-G1): searching, no release, downloading — an acquisition's journey
 * is its current tunnel, and none exists until the medium arrives.
 *
 * @param card The card the layer holds.
 * @returns True once a tunnel carries it.
 */
function tunnelled(card: HeldCard): boolean {
  if (card.closure != null || card.ladder === undefined) return true;
  return card.ladder.some((rung) => TUNNEL_RUNGS.has(rung.rung) && !UNREACHED.has(rung.state));
}

/**
 * One card as the wire carries it: its journey key and its staged medium given once a tunnel carries
 * it, its acquisition named (null on an arrival no acquisition asked for), its cover named by the
 * covering acquisition, the copy dropped.
 *
 * @param card The card the layer holds.
 * @param direct Whether it arrived as a direct add in the download client: no acquisition asked for it.
 * @returns The served card.
 */
export function onTheWire(card: HeldCard, direct = false): QueueCard {
  const { strip: _strip, chip: _chip, reason: _reason, stagedFolder: _stagedFolder, ...served } = card;
  const cover = card.absorbedBy;
  const key = acquisitionKey(card);
  return {
    ...served,
    journeyId: tunnelled(card) ? journeyIdOf(card.closure != null ? closedKey(key) : key) : null,
    // A folder dropped in the staging area by hand, or a torrent added directly in the download
    // client, was asked for by no acquisition (contract): the server holds no wanted row for it.
    // THE SEED'S OWN ID, as data, when it carries one (a server's is the wanted row's, whatever the title);
    // the layer's issue, derived from the acquisition's key, only for a card the seed gave none.
    acquisitionId: card.droppedByHand === true || direct ? null : card.acquisitionId ?? acquisitionIdOf(key),
    // THE STAGED MEDIUM, once a tunnel carries the card: the layer's staging routes are addressed by
    // the folder's title, so that is the id it serves. The interface reads it off the card and never
    // composes it — a server's is the folder's own opaque id (row 106).
    mediaId: tunnelled(card) ? card.title : null,
    ...(cover == null ? {} : { absorbedBy: acquisitionIdOf(cover) }),
  };
}
