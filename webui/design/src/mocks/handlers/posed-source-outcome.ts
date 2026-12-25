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

/** What a posed layer answers, whether its deck holds no card, how a second source (TMDB) ended, if one did, and who fed the kept deck. */
type Posed = {
  outcome: Source["outcome"];
  httpStatus: number | null;
  emptyDeck: boolean;
  second?: Source["outcome"];
  deckFedBy?: string;
};

/** The layers posed, renewed by a reset like the rest of the layer's state. */
const posed = new WeakMap<object, Posed>();

/**
 * Poses Trakt's last outcome until the layer is next reset — a derivation: the server serves it.
 *
 * @param outcome How the last refresh's ask ended.
 * @param emptyDeck Whether the deck holds no card (no refresh ever stored one), rather than an older deck.
 * @param second How the same refresh's ask of TMDB, listed after Trakt, ended; omitted, Trakt is the only source.
 * @param deckFedBy The provider that fed the kept deck, when it is not Trakt itself (a feeder that failed since).
 */
export function poseSourceOutcome(
  outcome: Source["outcome"],
  emptyDeck = true,
  second?: Source["outcome"],
  deckFedBy?: string,
): void {
  posed.set(mockState(), { outcome, httpStatus: statusOf(outcome), emptyDeck, second, deckFedBy });
}

/**
 * The status an outcome came with, as the server keeps it.
 *
 * @param outcome How a source's ask ended.
 * @returns 403 for a refusal, 503 for an outage, null otherwise.
 */
function statusOf(outcome: Source["outcome"]): number | null {
  return outcome === "refused" ? 403 : outcome === "unreachable" ? 503 : null;
}

/**
 * Each source's last outcome, as the server serves it.
 *
 * @returns Trakt (answered unless a state posed otherwise), then TMDB when a state posed it.
 */
export function sourceOutcomes(): Source[] {
  const one = posed.get(mockState());
  if (one === undefined) return [{ provider: "trakt", outcome: "answered", httpStatus: null, at: ASKED_AT }];
  const trakt: Source = { provider: "trakt", outcome: one.outcome, httpStatus: one.httpStatus, at: askedAt(one.outcome) };
  if (one.second === undefined) return [trakt];
  return [trakt, { provider: "tmdb", outcome: one.second, httpStatus: statusOf(one.second), at: askedAt(one.second) }];
}

/**
 * When a source was last asked, as the server keeps it.
 *
 * @param outcome How its ask ended.
 * @returns The posed refresh's instant; null for a source never asked.
 */
function askedAt(outcome: Source["outcome"]): number | null {
  return outcome === "never_asked" ? null : ASKED_AT;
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
 * @returns `"trakt"` when a state posed an outcome over a kept deck, or the feeder it named; undefined otherwise.
 */
export function posedDeckSource(): string | undefined {
  const one = posed.get(mockState());
  return one === undefined || one.emptyDeck ? undefined : (one.deckFedBy ?? "trakt");
}
