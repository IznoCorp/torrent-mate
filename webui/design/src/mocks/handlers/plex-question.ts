// The question a Plex match puts to the operator — what makes one, the settled folders it stands on,
// and the matches the layer poses.
//
// TWO QUESTIONS, NEVER AN AGREEING MATCH: Plex matched the filed folder to another identity than the
// one held (« Confirmer » or « Corriger »), or shows no item for it after the wait (`found` false:
// nothing to confirm).
import { acquisitionKey } from "../../lib/arrival-slots";
import { mockState } from "../state";
import type { components } from "../../contract/types";
import { forgetLadder } from "./ladder";
import type { HeldCard } from "../held-card";

/** A card as the layer holds it, before the wire (K4b-G1, G2). */
type QueueCard = HeldCard;

// The two lists a settled folder can be in, one per world.
const SETTLED_REAL = "settled";
const SETTLED_DENSE = "settledLoaded";
export const SETTLED_LISTS = [SETTLED_REAL, SETTLED_DENSE] as const;

/** Why a correction is refused, in the contract's own codes. */
export type CorrectionRefusal = Extract<components["schemas"]["RefusalCode"], `plex_correction.${string}`>;

// A POSED CAUSE is held against the state it was posed on: a reset forgets it with everything else.
const posedRefusals = new WeakMap<ReturnType<typeof mockState>, CorrectionRefusal>();

/**
 * Poses what Plex answers the next corrections with, until the layer is next reset — a derivation,
 * shown as one: the layer holds no Plex to be unreachable, ambiguous or refusing.
 *
 * @param code The cause the server would answer.
 */
export function poseCorrectionRefusal(code: CorrectionRefusal): void {
  posedRefusals.set(mockState(), code);
}

/**
 * Why a correction of one settled folder's match is refused, in the server's own order: another
 * identity than the one held (before Plex is asked), then what Plex answers, then the folder it
 * still shows no item for.
 *
 * @param card The settled folder, its match waiting.
 * @param identity The identity the correction carries; one naming no provider id is not judged.
 * @returns The cause, or null when the correction is taken.
 */
export function correctionRefusal(card: QueueCard, identity: { ids?: unknown }): CorrectionRefusal | null {
  const held = (card.ids ?? {}) as Record<string, unknown>;
  const named = Object.entries((identity.ids ?? {}) as Record<string, unknown>).filter(([, id]) => id != null);
  if (named.length > 0 && !named.some(([provider, id]) => String(held[provider]) === String(id))) {
    return "plex_correction.identity_not_held";
  }
  return posedRefusals.get(mockState())
    ?? (card.plexMatch?.found === false ? "plex_correction.no_match" : null);
}

/** How long the layer's check asked again lasts, as the server's: one more look, at the supervisor's next cycle. */
const RECHECK_S = 105;

// THE CHECKS UNDER WAY, by the state they were asked in and the card's key: when each began, epoch seconds.
const checks = new WeakMap<ReturnType<typeof mockState>, Map<string, number>>();

/**
 * Begins the Plex check of a settled folder again: its match is no question until the check ends, and is one again
 * then — the layer holds no Plex to change its mind.
 *
 * @param key The acquisition's key.
 */
export function beginCheck(key: string): void {
  const state = mockState();
  const held = checks.get(state) ?? new Map<string, number>();
  checks.set(state, held.set(key, Math.floor(Date.now() / 1000)));
  forgetLadder(key);
}

/**
 * When the check under way of a card began.
 *
 * @param card The settled folder.
 * @returns The instant, epoch seconds, or null when none is under way.
 */
export function checkedSince(card: QueueCard): number | null {
  const key = acquisitionKey(card);
  const held = checks.get(mockState());
  const since = held?.get(key);
  if (held === undefined || since === undefined) return null;
  if (Date.now() / 1000 < since + RECHECK_S) return since;
  held.delete(key);
  forgetLadder(key);
  return null;
}

/**
 * Whether Plex's match is a question for the operator: it disagrees with the
 * identity held (RULINGS 24), or Plex shows no item for the folder (`found`
 * false, no ids) or recognised its item as nothing. An agreeing match is no question.
 *
 * @param card The settled folder.
 * @returns True when a match is carried and names another identity, or none was found.
 */
export function disagrees(card: QueueCard): boolean {
  const match = card.plexMatch;
  if (match === undefined) return false;
  if (match.found === false || match.recognised === false) return true;
  const held = (card.ids ?? {}) as Record<string, unknown>;
  const matched = (match.ids ?? {}) as Record<string, unknown>;
  return Object.keys(matched).some((provider) => String(matched[provider]) !== String(held[provider]));
}

/**
 * A settled folder as it is served: its Plex match only when that match is a question, its check when one is under way.
 *
 * @param card The settled folder.
 * @returns The folder, without an agreeing match, nor one being checked.
 */
export function served(card: QueueCard): QueueCard {
  const since = checkedSince(card);
  if (card.plexMatch === undefined || (since === null && disagrees(card))) return card;
  const { plexMatch, ...rest } = card;
  if (plexMatch === undefined) return card;
  return since === null ? rest : { ...rest, plexCheck: { since, until: since + RECHECK_S } };
}

/**
 * Poses a DISAGREEING Plex match on a settled folder, until the layer is next
 * reset — a derivation, shown as one (RULINGS 24): no seeded row carries a
 * disagreement; the backend compares Plex's real match with the identity held.
 *
 * @param title The settled folder.
 * @param match The identity Plex is posed to have matched it to.
 */
export function poseDisagreement(title: string, match: NonNullable<QueueCard["plexMatch"]>): void {
  const state = mockState();
  for (const list of SETTLED_LISTS) {
    state[list] = state[list].map((card) => (card.title === title ? { ...card, plexMatch: match } : card));
  }
  forgetLadder(title);
}

/**
 * Whether an acquisition waits on its Plex check: a settled folder of that key
 * carries a question about its match. A check asked again does not pass it: the
 * card is under check for its time, then the question is back.
 *
 * @param key The acquisition's key.
 * @returns True while its Plex match is a question.
 */
export function waitsOnPlex(key: string): boolean {
  const state = mockState();
  return SETTLED_LISTS.some((list) => state[list].some((card) => acquisitionKey(card) === key && disagrees(card)));
}

/**
 * Poses a settled folder Plex shows NO ITEM for after the wait, until the layer is next reset — a
 * derivation, shown as one: no seeded row records it; the server serves `found` false, no ids, and
 * the title it held and looked for (contract `PlexMatch`).
 *
 * @param title The settled folder.
 * @param held The title held, the one Plex was searched for.
 */
export function posePlexNotFound(title: string, held: string): void {
  poseDisagreement(title, { title: held, found: false, ids: null });
}
