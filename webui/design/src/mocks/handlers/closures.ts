// « Marquer comme vu » on a CLOSED tunnel — its medium vanished (Q8) or a later choice in place (Q9).
import { acquisitionKey } from "../../lib/arrival-slots";
import { mockState } from "../state";
import { POST, route } from "./shared";
import { refused, type MockRoute } from "../router";
import type { components } from "../../contract/types";
import { NO_JOURNEY, closedAcquisition, keyOfJourney, type HeldCard } from "../held-card";
import { requestersOf, signedIn, signedInId, signedInRights } from "../identity";

type Rung = components["schemas"]["JourneyStage"];

// Every list of the layer a card of the queue is served from, in both worlds.
const QUEUE_LISTS = [
  "inFlight", "inFlightReel", "moving", "movingReel", "blocked", "takeable",
  "stuck", "stuckLoaded", "settled", "settledLoaded",
] as const;

// A closure marked seen on a journey not closed: refused, as the server refuses it.
const CONFLICT = 409;
const NOT_CLOSED = "That journey is not closed.";
// Marked by an account that only reads it.
const FORBIDDEN = 403;
const NOT_THEIRS = "That account may not act on that journey.";

/**
 * The ladder a closed tunnel's card holds, as its journey answers it.
 *
 * @param subject The acquisition's key.
 * @returns The ladder, or undefined when no closed card of it is held.
 */
export function closedLadderOf(subject: string): Rung[] | undefined {
  const state = mockState();
  for (const list of [...QUEUE_LISTS, "closed"] as const) {
    const closed = state[list].find((row) => acquisitionKey(row) === subject && row.closure != null);
    if (closed !== undefined) return closed.ladder;
  }
  return undefined;
}

/** The routes of a closure: « Marquer comme vu ». */
export function closureRoutes(): MockRoute[] {
  return [
    // SEEN IS SETTLED FOR EVERYBODY (operator, 2026-12-30), in every world: the closed tunnel's card leaves the
    // lists for the queue's `closed`, saying who marked it. Refused to a mere reader. IDEMPOTENT — one already seen
    // answers the same; a journey not closed is refused, as the server refuses it.
    // BY THE KEY ITS CARD SERVED (K4b-G1): the closed tunnel's own journey, never the fresh one's.
    route("dismissClosure", POST, "/acquisition/journeys/{journeyId}/closure/seen", (request) => {
      const key = keyOfJourney(request.parameters.journeyId);
      if (key === null) return refused(400, NO_JOURNEY, "request.invalid");
      // ONLY A CLOSED TUNNEL'S JOURNEY has a closure to see; seen again, it answers the same.
      const subject = closedAcquisition(key);
      if (subject === null) return refused(CONFLICT, NOT_CLOSED, "journey.not_closed");
      const state = mockState();
      const isIt = (row: HeldCard) => acquisitionKey(row) === subject && row.closure != null;
      if (state.closed.some(isIt)) return { ok: true };
      const card = QUEUE_LISTS.flatMap((list) => state[list]).find(isIt);
      if (card?.closure != null) {
        const asked = requestersOf(card.title).some((one) => one.id === signedInId());
        if (!asked && !signedInRights().holds("acquisition.pilot.any")) return refused(FORBIDDEN, NOT_THEIRS, "right.missing");
        const seenBy = { id: signedInId(), name: signedIn().name };
        state.closed = [{ ...card, closure: { ...card.closure, seenBy, seenAt: Math.floor(Date.now() / 1000) } }, ...state.closed];
      }
      for (const list of QUEUE_LISTS) state[list] = state[list].filter((row) => !isIt(row));
      return { ok: true };
    }),
  ];
}
