// A whole season's recovery, as the engine holds it: ONE acquisition of the
// season, and every episode of that season it covers.
//
// THE ENGINE ALREADY ABSORBS the open episode wanteds of the season into the
// season's row, with a pointer column `absorbed_by` (`acquisition_seasons.py`,
// `_wanted_store.py`); the layer answers what the contract asks it to serve
// (demand SR1): the season's card, and `absorbedBy` on every card it covers. A
// FOLLOWED series' ask used to queue no card at all — the one-off's guard was
// the only path that queued one (DESIGN maquette-season-recovery § 0.1 item 1).
import { mockState } from "../state.ts";
import { acquisitionKey } from "../../lib/arrival-slots.ts";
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
 * the engine's own answer (a 200 there) — unless its last search ended with nothing.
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
    // ONE SEARCHED IN VAIN IS SEARCHED AGAIN, on its own card: nothing brought it.
    const inVain = state[list].find((one) => one.title === card.title && isSeason(one) && one.season === card.season
      && one.foundNothing === true);
    if (inVain !== undefined) {
      delete inVain.foundNothing;
      reused = false;
      continue;
    }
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
 * « Prendre les épisodes »: the season's card that found no pack becomes one card per episode it lacks, in every
 * world that holds it.
 *
 * @param title The medium.
 * @param season The season, 1-based.
 * @returns How many episodes are asked; null when no card of the season offers any.
 */
export function takeAloneEpisodes(title: string, season: number): number | null {
  const state = mockState();
  let asked: number | null = null;
  for (const list of [...FLIGHT_LISTS, BLOCKED] as const) {
    const offering = state[list].find((card) => card.title === title && isSeason(card) && card.season === season
      && card.searchRefusals?.episodesAlone !== undefined);
    const alone = offering?.searchRefusals?.episodesAlone;
    if (offering === undefined || alone === undefined) continue;
    const numbers = [...alone.found, ...alone.missing];
    asked = numbers.length;
    const { searchRefusals: _refusals, foundNothing: _nothing, allFiltered: _filtered, ...card } = offering;
    const episodes = numbers.map((episode): HeldCard => ({
      ...card, episode: episode as HeldCard["episode"],
      secondaryLine: `S${String(season).padStart(2, "0")}E${String(episode).padStart(2, "0")}`,
    }));
    state[list] = (state[list] as HeldCard[]).filter((one) => one !== offering);
    // ASKED, THEY ARE ON THEIR WAY: nothing of them waits on a person.
    const flying = list === BLOCKED ? FLIGHT_LISTS : [list];
    for (const one of flying) state[one] = [...episodes, ...(state[one] as HeldCard[])];
  }
  return asked;
}
