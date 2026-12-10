// A tracker that does not answer, holding searches — posed for the harness
// (ruling A of 2026-12-10).
//
// « Une seule carte pour la panne (« C411 injoignable — 9 recherches en
// attente »), avec sa cause, où la régler, et la reprise automatique ; les
// médias touchés restent dans « En cours » avec la raison sur leur carte. »
// The backend serves it: one `outages` entry per tracker whose last call went
// unanswered, and each search it left inconclusive waiting on « cherché » with
// the cause `tracker_unreachable` (`personalscraper/app/tunnels/read_model.py`).
import type { components } from "../../contract/types";
import { mockState } from "../state";
import { forgetLadder, ladderOf, rungIndex } from "./ladder";
import { trackersState } from "../trackers-state";

type Rung = components["schemas"]["JourneyStage"];
type TrackerOutage = components["schemas"]["TrackerOutage"];

// The rung a search stands on, the cause its tracker's outage holds it by.
const SEARCHED = "searched";
const TRACKER_CAUSE = "tracker_unreachable";
// The first rung a search's row lived: it was asked for.
const REQUESTED: Rung["rung"] = "requested";
// The engine lifts it on its own: the rung WAITS (DECIDED 3).
const WAITING: Rung["state"] = "waiting";
// One minute, in epoch seconds.
const MINUTE = 60;

/** The trackers posed down with searches, since when, per state of the layer — renewed by a reset. */
const posed = new WeakMap<object, Map<string, number>>();

/**
 * Poses one tracker down, and each search it holds waiting on it, until the
 * layer is next reset — a derivation, shown as one: the backend reads
 * `tracker_health` and the searches' verdicts.
 *
 * @param tracker The tracker's name.
 * @param subjects The acquisitions whose last search it left inconclusive, by key.
 * @param minutesAgo How long ago it stopped answering.
 */
export function poseTrackerOutage(tracker: string, subjects: string[], minutesAgo = 0): void {
  const since = Math.floor(Date.now() / 1000) - minutesAgo * MINUTE;
  const owner = mockState();
  const held = posed.get(owner) ?? new Map<string, number>();
  held.set(tracker, since);
  posed.set(owner, held);
  for (const subject of subjects) {
    forgetLadder(subject);
    const at = rungIndex(SEARCHED);
    // ASKED FOR, THEN SEARCHED: the wish is lived, the search waits on the tracker.
    const position = { current: at, state: WAITING, reason: TRACKER_CAUSE as Rung["reason"] };
    const rung = ladderOf(subject, position, { from: REQUESTED })[at];
    rung.resumes = "auto";
    rung.tracker = tracker;
  }
  // THE DOOR LANDS ON THE SAME CAUSE: the tracker's own entry says it does not answer.
  const entry = trackersState().trackers.find((one) => one.name === tracker);
  if (entry !== undefined) {
    entry.reachable = false;
    entry.unreachableSince = since;
  }
}

/**
 * The outages the queue serves: one per tracker posed down and still not
 * answering, counting the searches it holds now — a lift (`liftCause`) puts
 * the tracker back and the card leaves.
 *
 * @returns Them.
 */
export function servedOutages(): TrackerOutage[] {
  const held = posed.get(mockState());
  if (held === undefined) return [];
  const ladders = Object.values(mockState().journeyStages);
  return [...held]
    .filter(([tracker]) => trackersState().trackers.find((one) => one.name === tracker)?.reachable === false)
    .map(([tracker, since]) => ({
      tracker,
      since,
      waiting: ladders.filter((ladder) => ladder.some((rung) => rung.rung === SEARCHED
        && rung.reason === TRACKER_CAUSE && rung.tracker === tracker)).length,
    }));
}
