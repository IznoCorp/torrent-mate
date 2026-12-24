// How the last suggestions refresh's ask of each recommendation source ended — posed for the harness and the
// captures (row 916).
//
// A DERIVATION, SHOWN AS ONE: the refresh derives the outcome and the server stores and serves it; the layer answers
// what the real one does. By default Trakt answered; a state poses it refused (the key it holds is not accepted) or
// unreachable, with an old deck still held or with none.
import type { components } from "../../contract/types";
import { mockState } from "../state";

type Source = components["schemas"]["RecommendationSource"];

/** When the posed refresh asked, epoch seconds: the seeds' own instant (`seeds/dependencies.json`). */
const ASKED_AT = 1786347600;

/** What a posed layer answers, and whether its deck holds no card. */
type Posed = { outcome: Source["outcome"]; httpStatus: number | null; emptyDeck: boolean };

/** The layers posed, renewed by a reset like the rest of the layer's state. */
const posed = new WeakMap<object, Posed>();

/**
 * Poses Trakt's last outcome until the layer is next reset — a derivation: the server serves it.
 *
 * @param outcome How the last refresh's ask ended.
 * @param emptyDeck Whether the deck holds no card (no refresh ever stored one), rather than an older deck.
 */
export function poseSourceOutcome(outcome: Source["outcome"], emptyDeck = true): void {
  const httpStatus = outcome === "refused" ? 403 : outcome === "unreachable" ? 503 : null;
  posed.set(mockState(), { outcome, httpStatus, emptyDeck });
}

/**
 * Each source's last outcome, as the server serves it.
 *
 * @returns Trakt alone: answered unless a state posed otherwise.
 */
export function sourceOutcomes(): Source[] {
  const one = posed.get(mockState());
  if (one === undefined) return [{ provider: "trakt", outcome: "answered", httpStatus: null, at: ASKED_AT }];
  return [{ provider: "trakt", outcome: one.outcome, httpStatus: one.httpStatus, at: one.outcome === "never_asked" ? null : ASKED_AT }];
}

/**
 * Whether the posed deck holds no card.
 *
 * @returns True when a state posed an outcome over an empty deck.
 */
export function deckPosedEmpty(): boolean {
  return posed.get(mockState())?.emptyDeck === true;
}

/**
 * The source an older deck kept under a posed outcome was fed by: the posed source itself, whose earlier refresh
 * filled it before it refused or went silent (row 924) — never the seeds' provider, which would contradict the note.
 *
 * @returns `"trakt"` when a state posed an outcome over a kept deck; undefined otherwise.
 */
export function posedDeckSource(): string | undefined {
  const one = posed.get(mockState());
  return one === undefined || one.emptyDeck ? undefined : "trakt";
}
