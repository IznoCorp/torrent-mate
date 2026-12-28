// One medium's ladder, from the wish to Plex — the ONE list the card's strip
// and the journey sheet both read.
//
// THREE LISTS USED TO ANSWER « WHERE IS THIS MEDIUM »: the card's five-position
// strip, the journey's five stages and the pipeline's nine steps. The ladder is
// one list of eight rungs, held per medium in the layer's state, so the queue's
// card and `readJourney` answer the SAME array — and a verb that moves the
// journey moves the card with it.
import JOURNEY_STAGES from "../seeds/journey-stages.json" with { type: "json" };
import JOURNEY_ENRICHMENT from "../seeds/journey-enrichment.json" with { type: "json" };
import { mockState } from "../state.ts";
import { filingOf } from "./posed-filing.ts";
import { withheldOf } from "./posed-withheld.ts";
import type { components } from "../../contract/types";

type Rung = components["schemas"]["JourneyStage"];
type RungState = Rung["state"];

/**
 * Where a medium stands: the index of its current rung, that rung's state, and
 * — when it waits or is blocked for a reason the layer knows — the reason.
 */
export type Position = { current: number; state: RungState; reason?: Rung["reason"] };

/**
 * What of the ladder a medium's OWN row lived. A rung before it is not drawn
 * as passed: a folder dropped by hand was never asked for, searched, taken or
 * downloaded, and a rung is « done » only with the date its row carries.
 */
export type Origin = {
  /** The first rung the row lived — « attrapé » unless said otherwise. */
  from?: Rung["rung"];
  /** When it was asked for, where the row carries it: a follow's own date, epoch seconds. */
  asked?: number;
  /** Added by hand in the download client: nothing before « arrivé » was lived. */
  direct?: boolean;
  /**
   * The times its OWN row carries, rung by rung — a journey per acquisition
   * (SR4): the season's pack was taken at its own hour, not at the seed's.
   */
  times?: Partial<Record<Rung["rung"], number | null>>;
};

/**
 * The times a seeded card's own rungs carry, read off the rungs it was seeded with.
 *
 * @param card The card, as seeded.
 * @returns Its times by rung, or undefined for a card seeded with none.
 */
export function ownTimeOf(card: { ladder?: Rung[] }): Origin["times"] {
  if (card.ladder === undefined) return undefined;
  return Object.fromEntries(card.ladder.map((rung) => [rung.rung, rung.at ?? null]));
}

// The seed is ONE journey, followed from the wish to Plex; every ladder is laid
// on its rungs and takes its times from it.
const TEMPLATE = JOURNEY_STAGES as Rung[];

const DONE = "done";
const RUNNING_NOW = "now";
const BLOCKED = "blocked";
const PENDING = "pending";
const SKIPPED = "skipped";

// THE MOMENT EACH SEED WAS WRITTEN AT, epoch seconds — what its running rungs' times are counted
// from: the journey's « identifié » had been going 4 min, the enrichment's « rangé » 3 min.
const SEED_MOMENT = 1786327800;
const ENRICHMENT_MOMENT = 1786329240;

/**
 * A running rung's start, moved onto the reader's clock.
 *
 * A RUNG IN MOTION SAYS HOW LONG IT HAS BEEN GOING (K4b-G3), from its epoch and the reader's now:
 * a seed's fixed instant would read months old. So the layer serves it as long ago as the seed
 * had it going — the run list's running passage is moved the same way (B-538).
 *
 * @param at When the seed has it start, epoch seconds.
 * @param moment The moment the seed was written at.
 * @returns The start, as long before the reader's now.
 */
function onReaderClock(at: number, moment: number): number {
  return Math.floor(Date.now() / 1000) - Math.max(0, moment - at);
}

/**
 * Moves every running rung and step of a ladder onto the reader's clock, in place.
 *
 * @param rung The rung, with its steps.
 * @param moment The moment its seed was written at.
 */
function runningOnReaderClock(rung: Rung, moment: number): void {
  if (rung.state === RUNNING_NOW && rung.at != null) rung.at = onReaderClock(rung.at, moment);
  for (const step of rung.steps ?? []) runningOnReaderClock(step, moment);
}

// The card strip's five positions stand on the ladder's third to seventh rungs:
// the wish and the search come before anything is taken.
const STRIP_OFFSET = TEMPLATE.findIndex((rung) => rung.rung === "grabbed");

/**
 * The time a rung is laid with, at the state it is laid in — epoch seconds, the interface words it (K4b-G3).
 *
 * A rung the seed's own journey passed carries that journey's time; a rung not
 * reached carries none; any other carries nothing rather than a borrowed time.
 *
 * @param seeded The seed's rung.
 * @param state The state it is laid in.
 * @returns The time, or null.
 */
function timeOf(seeded: Rung, state: RungState): number | null {
  const at = seeded.at ?? null;
  if (state === PENDING) return null;
  // A RUNG LAID DONE keeps only a DONE rung's time: the template's running rung
  // carries the moment it started running, which is no time an ended rung can wear.
  if (state === DONE) return seeded.state === DONE ? at : null;
  return seeded.state === DONE || seeded.state === RUNNING_NOW ? at : null;
}

/**
 * Lays one rung at a state — and, for the rung that merges several steps, its
 * steps: all passed when it is, the first at its state when it is current.
 *
 * @param seeded The seed's rung.
 * @param state The state it is laid in.
 * @returns The rung.
 */
function laid(seeded: Rung, state: RungState): Rung {
  const at = timeOf(seeded, state);
  const rung: Rung = { rung: seeded.rung, state, at: state === RUNNING_NOW && at !== null ? onReaderClock(at, SEED_MOMENT) : at };
  if (seeded.steps !== undefined) {
    // AND THE STEPS' OWN STEPS, laid the same way: « enrichi » carries what the
    // enrichment fetched (L24 OPEN 5 = B).
    rung.steps = seeded.steps.map((step, index) =>
      laid(step, state === DONE ? DONE : index === 0 && state !== PENDING ? state : PENDING));
  }
  return rung;
}

/**
 * Lays one medium's ladder in the middle of its enrichment: « rangé » running,
 * « trié » done, « enrichi » running — its metadata fetched, its posters being
 * fetched, its trailer still to come.
 *
 * EACH STEP WITH ITS OWN TIME, read off the seed of that moment: a done one
 * when it ended, a running one since when, one not reached « à venir ». A step
 * drawn with no time at all read « — » for all three alike.
 *
 * WITH ITS POSTERS FAILED on demand: the posters stopped on an unreachable provider, which the
 * sheet's metadata line names (row 867, the auditor's safeguard).
 *
 * @param subject The medium.
 * @param options `postersFailed`: the posters failed instead of running.
 */
export function placeInEnrichment(subject: string, options: { postersFailed?: boolean } = {}): void {
  delete mockState().journeyStages[subject];
  const ladder = ladderOf(subject, { current: rungIndex("shelved"), state: RUNNING_NOW });
  const enrichment = structuredClone(JOURNEY_ENRICHMENT as Rung);
  if (options.postersFailed === true) {
    const posters = enrichment.steps?.find((step) => step.rung === "enriched")?.steps?.find((part) => part.rung === "posters");
    if (posters !== undefined) Object.assign(posters, { state: "blocked", reason: "provider_unreachable" });
  }
  runningOnReaderClock(enrichment, ENRICHMENT_MOMENT);
  ladder[rungIndex("shelved")] = enrichment;
}

/**
 * The ladder of a medium standing at one position.
 *
 * A RUNG ITS ROW NEVER LIVED IS NOT PASSED: before the row's first rung it is
 * not reached, and drawn with no time — « demandé » is passed only on the date
 * a follow carries, and « cherché » on none the seeds hold.
 *
 * @param position Its current rung and that rung's state.
 * @param origin What its own row lived.
 * @returns The eight rungs.
 */
function positioned(position: Position, origin: Origin): Rung[] {
  const from = rungIndex(origin.from ?? "grabbed");
  const asked = rungIndex("requested");
  // A DIRECT ADD BEGINS AT « ARRIVÉ » (ruling 4) once it has arrived: the wish,
  // the search, the grab and the download were nobody's here, so they are drawn
  // never lived and carry no time — a time would be the template's, borrowed.
  const arrived = rungIndex("arrived");
  const arrivedDirect = origin.direct === true && position.current >= arrived;
  return TEMPLATE.map((seeded, index) => {
    if (arrivedDirect && index < arrived) return { rung: seeded.rung, state: SKIPPED, at: null };
    if (index < position.current && index === asked && origin.asked !== undefined && from > asked)
      return { rung: seeded.rung, state: DONE, at: origin.asked };
    if (index < position.current && index < from) return { rung: seeded.rung, state: PENDING, at: null };
    // ITS OWN TIME where its row carries one: a lived rung, at its own hour.
    const own = origin.times?.[seeded.rung];
    const source: Rung = own === undefined ? seeded : { ...seeded, at: own, state: DONE };
    const rung = laid(source, index < position.current ? DONE : index === position.current ? position.state : PENDING);
    if (index === position.current && position.reason !== undefined) rung.reason = position.reason;
    return rung;
  });
}

// The tokens a stopped rung carries when its card names no cause of its own (K4b-G8): a step that
// failed, else an identity the scrape could not settle alone.
const STEP_ERROR: Rung["reason"] = "step_error";
const IDENTITY_PENDING: Rung["reason"] = "identity_pending";

/**
 * A position with the cause a stopped rung carries, as a token (K4b-G8).
 *
 * THE SEED SAID IT IN A SENTENCE, which the card no longer carries (K4b-G2): a card stopped for
 * his hand stands on a failed step — its `failedStep` — or on an identity the scrape could not
 * settle alone. A position already naming its cause, or not stopped, is left as it is.
 *
 * @param position Where the card stands, if anywhere.
 * @param failedStep The step a tunnel error stopped it on, if any.
 * @returns The position, its cause named.
 */
export function withCause(position: Position | undefined, failedStep: string | undefined): Position | undefined {
  if (position === undefined || position.state !== BLOCKED || position.reason !== undefined) return position;
  return { ...position, reason: failedStep === undefined ? IDENTITY_PENDING : STEP_ERROR };
}

/**
 * Where a card's seeded strip puts it on the ladder.
 *
 * @param strip The five positions: `1` passed, a state token where it stands, `0` not reached.
 * @returns The position, or undefined for a card that carries no strip.
 */
export function stripPosition(strip: (number | string)[] | undefined): Position | undefined {
  if (strip === undefined) return undefined;
  const standing = strip.findIndex((value) => value !== 1);
  if (standing === -1) return { current: STRIP_OFFSET + strip.length - 1, state: DONE };
  const value = strip[standing];
  const state: RungState = value === RUNNING_NOW ? RUNNING_NOW : value === BLOCKED ? BLOCKED : PENDING;
  return { current: STRIP_OFFSET + standing, state };
}

/**
 * The index of a rung on the ladder.
 *
 * @param token The rung's token.
 * @returns Its index.
 */
export function rungIndex(token: Rung["rung"]): number {
  return TEMPLATE.findIndex((rung) => rung.rung === token);
}

/**
 * One medium's ladder, laid the first time it is asked for and held after.
 *
 * THE SAME ARRAY ON EVERY CALL, so a verb that moves it moves what the card and
 * the sheet both read next. A medium no card has positioned follows the seed's
 * own journey.
 *
 * @param subject The medium.
 * @param position Where its card puts it, when a card does.
 * @param origin What its own row lived.
 * @returns Its rungs.
 */
export function ladderOf(subject: string, position?: Position, origin: Origin = {}): Rung[] {
  const state = mockState();
  const ladder = state.journeyStages[subject] ?? (position === undefined
    ? TEMPLATE.map((seeded) => laid(seeded, seeded.state))
    : positioned(position, origin));
  // AN IDENTIFICATION SETTLED BY A CHOICE is passed at the time it was made —
  // on a ladder laid before the choice as much as on one laid after it.
  const identified = ladder[rungIndex("identified")];
  const settledAt = state.identifiedAt[subject];
  if (settledAt !== undefined && identified.state === DONE && identified.at == null) identified.at = settledAt;
  state.journeyStages[subject] = ladder;
  // A DEAD DOWNLOAD'S HELD-BACK REPLACEMENT rides its running « téléchargement » rung, as the server serves it (row 954).
  const withheld = withheldOf(subject);
  const downloading = ladder[rungIndex("downloading")];
  if (withheld !== undefined && downloading.state === RUNNING_NOW) downloading.replacementWithheld = withheld;
  // A COPY UNDER WAY rides « rangé » while that rung runs, as the server serves it.
  const filing = filingOf(subject);
  const shelved = ladder[rungIndex("shelved")];
  if (filing !== undefined && shelved.state === RUNNING_NOW) {
    shelved.filing = filing;
    // THE MOVE IS THE LAST OF ITS STEPS: the others, and what they carry, are passed when a copy runs.
    shelved.steps = shelved.steps?.map((step, index, all) => index === all.length - 1
      ? { ...step, state: RUNNING_NOW }
      : { ...step, state: DONE, ...(step.steps ? { steps: step.steps.map((part) => ({ ...part, state: DONE })) } : {}) });
  }
  return ladder;
}

/**
 * Whether a medium is confirmed in the library: its last rung, « vérifié dans
 * Plex », done (ruling 3).
 *
 * @param subject The medium.
 * @returns True once that rung is done on the ladder the layer holds.
 */
export function isVerifiedInPlex(subject: string): boolean {
  const held = mockState().journeyStages[subject];
  return held !== undefined && held[held.length - 1].state === DONE;
}

/**
 * Lays one medium's ladder again, one event away from the last rung: every rung
 * before « vérifié dans Plex » done, that one pending.
 *
 * @param subject The medium.
 */
export function placeAtPlexCheck(subject: string): void {
  delete mockState().journeyStages[subject];
  ladderOf(subject, { current: TEMPLATE.length - 1, state: PENDING });
}

/**
 * Marks the last rung done — the medium confirmed in the library.
 *
 * @param subject The medium.
 */
export function confirmInPlex(subject: string): void {
  const ladder = ladderOf(subject);
  // IN PLACE: the array the card and the sheet read is the one that moves.
  TEMPLATE.forEach((seeded, index) => { ladder[index] = laid(seeded, DONE); });
}

/**
 * Forgets one medium's ladder, so the next read lays it where its card now stands.
 *
 * @param subject The medium.
 */
export function forgetLadder(subject: string): void {
  delete mockState().journeyStages[subject];
}
