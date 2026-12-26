// A whole season's recovery, as the engine holds it: ONE acquisition of the
// season, and every episode of that season it covers.
//
// THE ENGINE ALREADY ABSORBS the open episode wanteds of the season into the
// season's row, with a pointer column `absorbed_by` (`acquisition_seasons.py`,
// `_wanted_store.py`); the layer answers what the contract asks it to serve
// (demand SR1): the season's card, and `absorbedBy` on every card it covers. A
// FOLLOWED series' ask used to queue no card at all — the one-off's guard was
// the only path that queued one (DESIGN maquette-season-recovery § 0.1 item 1).
import SEASONS from "../seeds/seasons.json" with { type: "json" };
import { mockState } from "../state.ts";
import { acquisitionKey } from "../../lib/arrival-slots.ts";
import { forgetLadder, ladderOf, rungIndex, stripPosition, ownTimeOf, type Position } from "./ladder.ts";
import type { components } from "../../contract/types";
import type { HeldCard } from "../held-card";

/** A card as the layer holds it, before the wire (K4b-G1, G2). */
type QueueCard = HeldCard;

// The lists an acquisition card lives in, one pair per world, and where an
// episode it covers can wait: in flight, or takeable.
const FLIGHT_LISTS = ["inFlight", "inFlightReel"] as const;
const COVERABLE_LISTS = [...FLIGHT_LISTS, "takeable"] as const;

// A strip's cell stopped: the card waits for his hand, in « À traiter ».
const BLOCKED = "blocked";

/**
 * Whether two cards share one provider identifier — the same series.
 *
 * @param one A card.
 * @param other Another card.
 * @returns True when an identifier is shared.
 */
function sameSeries(one: QueueCard, other: QueueCard): boolean {
  const own = (one.ids ?? {}) as Record<string, unknown>;
  const second = (other.ids ?? {}) as Record<string, unknown>;
  return Object.entries(second).some(([provider, value]) => value != null
    && own[provider] != null && String(own[provider]) === String(value));
}

/**
 * Whether a card is a whole season's acquisition.
 *
 * @param card The card.
 * @returns True for a season named with no episode.
 */
function isSeason(card: QueueCard): boolean {
  return card.season != null && card.episode == null;
}

/**
 * The season card a medium's recovery of one season holds, in flight, if any.
 *
 * @param title The medium.
 * @param season The season, 1-based.
 * @returns The card, or undefined.
 */
export function seasonCardOf(title: string, season: number): QueueCard | undefined {
  const state = mockState();
  return [...state.inFlight, ...state.inFlightReel, ...state.blocked]
    .find((card) => card.title === title && isSeason(card) && card.season === season);
}

/**
 * Whether a whole season of a medium is on its way — its card in flight, or its
 * pack arrived in the staging area — IN ONE WORLD, the lists `/to-handle` answers
 * for it: a recovery seeded in the dense world runs nowhere in the real one.
 *
 * @param title The medium.
 * @param dense Whether the dense world is asked, else the real one.
 * @returns True while one is.
 */
export function recoveringSeason(title: string, dense: boolean): boolean {
  const state = mockState();
  const lists = dense ? [...state.inFlight, ...state.moving] : [...state.inFlightReel, ...state.movingReel];
  return lists.some((card) => card.title === title && isSeason(card));
}

/**
 * Writes the pointer on every card the season's recovery covers: an episode of
 * that season of that series, in flight or takeable (the engine's rule R5).
 *
 * @param season The season's card.
 * @returns How many cards it covers now.
 */
function absorbInto(season: QueueCard): number {
  const state = mockState();
  const key = acquisitionKey(season);
  let covered = 0;
  for (const list of COVERABLE_LISTS) {
    state[list] = state[list].map((card) => {
      if (card.episode == null || card.season !== season.season || !sameSeries(card, season)) return card;
      covered += 1;
      return { ...card, absorbedBy: key };
    });
  }
  return covered;
}

/**
 * A season's recovery asked for: ONE card for the season, followed or not, and
 * the episodes of that season it covers.
 *
 * ONE ITEM, ONE CARD: a second ask queues nothing more and says so — `reused`,
 * the engine's own answer (a 200 there).
 *
 * @param card The season's card, as the ask composes it.
 * @returns Whether a live recovery of that season was already there.
 */
export function recoverSeason(card: QueueCard): { reused: boolean } {
  const state = mockState();
  // EACH WORLD HOLDS ITS OWN LISTS: the dense world's recovery of a season is
  // not the real world's, so an ask is queued in every world that lacks it, and
  // answered `reused` only where every world already held it.
  const holds = (cards: QueueCard[]) => [...cards, ...state.blocked].some((one) => one.title === card.title
    && isSeason(one) && one.season === card.season);
  let reused = true;
  for (const list of FLIGHT_LISTS) {
    if (holds(state[list])) continue;
    state[list] = [card, ...state[list]];
    reused = false;
  }
  if (!reused) absorbInto(card);
  return { reused };
}

// The state the pipeline is in when nothing runs: an ask then waits on nothing.
const IDLE = "idle";

/**
 * Marks a season's recovery as waiting in the queue, in every world that holds its card.
 *
 * THE SERVER SAYS IT ON THE CARD (`searchQueued`), so the layer does: the season's row reads
 * « En file » from the queue it reads everything else from, and keeps it across a reload.
 *
 * @param title The medium.
 * @param season The season, 1-based.
 */
export function queueSeasonSearch(title: string, season: number): void {
  const state = mockState();
  for (const list of [...FLIGHT_LISTS, BLOCKED] as const) {
    for (const card of state[list]) {
      if (card.title === title && isSeason(card) && card.season === season) card.searchQueued = true;
    }
  }
}

/**
 * One served card, saying its ask waits only while the machine works.
 *
 * @param card The card, as the wire carries it.
 * @returns The card, its `searchQueued` left out once the pipeline is idle: the ask is then taken.
 */
export function whileQueued(card: QueueCard): QueueCard {
  if (card.searchQueued !== true || mockState().pipelineState !== IDLE) return card;
  const { searchQueued: _taken, ...served } = card;
  return served;
}

/**
 * Lifts a season's recovery, as it stood BEFORE the ask — a derivation, shown
 * as one: the dense world holds the recovery running, and the moment before
 * the finger's ask is posed, never seeded (RULINGS 7).
 *
 * @param title The medium.
 * @param season The season, 1-based.
 */
export function poseBeforeAsk(title: string, season: number): void {
  const state = mockState();
  const lifted = seasonCardOf(title, season);
  if (lifted === undefined) return;
  const key = acquisitionKey(lifted);
  for (const list of [...FLIGHT_LISTS, "blocked", "takeable"] as const) {
    state[list] = state[list]
      .filter((card) => card !== lifted && !(isSeason(card) && acquisitionKey(card) === key))
      .map((card) => (card.absorbedBy === key ? { ...card, absorbedBy: null } : card));
  }
  forgetLadder(key);
}

/**
 * Stands a season's card at one rung, until the layer is next reset.
 *
 * @param title The medium.
 * @param season The season, 1-based.
 * @param position Where its ladder stands.
 */
export function poseSeasonAt(title: string, season: number, position: Position): void {
  const card = seasonCardOf(title, season);
  if (card === undefined) return;
  const key = acquisitionKey(card);
  forgetLadder(key);
  ladderOf(key, position, { times: ownTimeOf(card) });
}

/**
 * Stops a season's card for his hand — it leaves « En cours » for
 * « À traiter », where it waits on the rung it had reached.
 *
 * @param title The medium.
 * @param season The season, 1-based.
 */
export function poseSeasonBlocked(title: string, season: number): void {
  const state = mockState();
  const card = seasonCardOf(title, season);
  if (card === undefined) return;
  const strip = (card.strip ?? []).map((value) => (value === "now" ? BLOCKED : value));
  const { chip, ...stopped } = card;
  void chip;
  for (const list of FLIGHT_LISTS) state[list] = state[list].filter((one) => one !== card);
  state.blocked = [{ ...stopped, strip }, ...state.blocked];
  forgetLadder(acquisitionKey(card));
  const position = stripPosition(strip);
  if (position !== undefined) ladderOf(acquisitionKey(card), position, { times: ownTimeOf(card) });
}

/**
 * Makes a season's recovery the engine's own — its rule R4 launched it —
 * until the layer is next reset (demand SR5: the engine records no trigger yet).
 *
 * @param title The medium.
 * @param season The season, 1-based.
 */
export function poseAutomatic(title: string, season: number): void {
  const state = mockState();
  for (const list of [...FLIGHT_LISTS, "blocked"] as const) {
    state[list] = state[list].map((card) => (card.title === title && isSeason(card) && card.season === season
      ? { ...card, trigger: "automatic" } : card));
  }
}

/**
 * Ends a season's recovery, until the layer is next reset.
 *
 * - `closedShort`: the incomplete-pack fallback (#542) — the season's journey
 *   closes and the engine re-enqueues the episodes it is still short of, as
 *   ORDINARY cards: nothing covers them any more.
 * - `abandoned`: « Abandonner » on the season's journey — the card goes, and
 *   the episodes it covered go with it; the interface revives none of them.
 *
 * @param title The medium.
 * @param season The season, 1-based.
 * @param how How it ended.
 */
export function poseSeasonEnded(title: string, season: number, how: "closedShort" | "abandoned"): void {
  const state = mockState();
  const card = seasonCardOf(title, season);
  if (card === undefined) return;
  const key = acquisitionKey(card);
  for (const list of [...FLIGHT_LISTS, "blocked", "takeable"] as const) {
    state[list] = state[list]
      .filter((one) => one !== card && (how === "closedShort" || one.absorbedBy !== key))
      .map((one) => (one.absorbedBy === key ? { ...one, absorbedBy: null } : one));
  }
  forgetLadder(key);
}

/**
 * The season pack reaches the staging area — it JOINS the season's card, one
 * medium, one card (L22's merge), until the layer is next reset.
 *
 * @param title The medium.
 * @param season The season, 1-based.
 * @param release The pack's release name, its line's tail.
 */
export function poseSeasonArrived(title: string, season: number, release: string): void {
  const state = mockState();
  const card = seasonCardOf(title, season);
  if (card === undefined) return;
  const { requester, chip, ...pack } = card;
  void requester;
  void chip;
  forgetLadder(acquisitionKey(card));
  state.moving = [{ ...pack, secondaryLine: `${card.secondaryLine} · ${release}`, strip: [1, 1, "now", 0, 0] },
    ...state.moving];
}

// WHAT A SHELVED SEASON ADDED TO THE LIBRARY, keyed by the layer's state so a
// reset forgets it with everything else: per series, per season, its episodes.
const shelvedIn = new WeakMap<object, Map<string, Record<string, number[]>>>();

/**
 * The episodes a shelved recovery added to one series' library, per season.
 *
 * @param titles Every title the series is known under.
 * @returns The episodes by season, empty when nothing was shelved.
 */
export function shelvedEpisodes(titles: string[]): Record<string, number[]> {
  const held = shelvedIn.get(mockState());
  if (held === undefined) return {};
  const title = titles.find((one) => held.has(one)) ?? [...held.keys()].find((one) =>
    titles.some((known) => known.startsWith(`${one} (`)));
  return title === undefined ? {} : held.get(title) ?? {};
}

/**
 * The season reaches the library — its card's rung « rangé » done: the card
 * leaves, the episodes it covered with it, and the library holds every episode
 * of the season that aired, until the layer is next reset.
 *
 * @param title The medium.
 * @param season The season, 1-based.
 */
export function poseSeasonShelved(title: string, season: number): void {
  // THE EPISODES IT COVERED KEEP THEIR POINTER: covered, then shelved with their
  // season — their journey says where the season went (DESIGN § 1.4).
  const card = seasonCardOf(title, season);
  if (card !== undefined) {
    const state = mockState();
    for (const list of [...FLIGHT_LISTS, "blocked"] as const) state[list] = state[list].filter((one) => one !== card);
    forgetLadder(acquisitionKey(card));
  }
  const aired = ((SEASONS as Record<string, { season: number; aired: number }[]>)[title] ?? [])
    .find((one) => one.season === season)?.aired ?? 0;
  const state = mockState();
  const held = shelvedIn.get(state) ?? new Map<string, Record<string, number[]>>();
  shelvedIn.set(state, held);
  held.set(title, { ...held.get(title), [String(season)]: Array.from({ length: aired }, (_, index) => index + 1) });
}

/**
 * Takes one release out of a title's list — tried and abandoned, so the
 * release read no longer offers it (§14.1) — until the layer is next reset.
 *
 * @param title The medium.
 * @param name The release's name.
 */
export function poseReleaseTried(title: string, name: string): void {
  const state = mockState();
  state.triedReleases[title] = [...(state.triedReleases[title] ?? []), name];
}

/**
 * Marks a show's episode list as not known — a one-off season of it is then
 * refused, as a server refuses it — until the layer is next reset.
 *
 * @param title The medium.
 */
export function poseUncatalogued(title: string): void {
  const state = mockState();
  state.uncataloguedShows = [...state.uncataloguedShows, title];
}

/**
 * Poses a show's seasons read with held files OUTSIDE its count (row 754) — until the layer is next reset: every season
 * after the first loses its air dates (the catalogue lists its episodes and dates none), and one file is held in a season
 * the catalogue does not list. The shape of a show with undated seasons and a show with an unlisted season on the preprod.
 *
 * @param title The medium.
 */
export function poseHeldBeyondCount(title: string): void {
  const state = mockState();
  state.heldBeyondCountShows = [...state.heldBeyondCountShows, title];
}

/** The rung a season's card is searched on, while no release is found yet. */
export const SEARCHING: Position = { current: rungIndex("searched"), state: "now" };
