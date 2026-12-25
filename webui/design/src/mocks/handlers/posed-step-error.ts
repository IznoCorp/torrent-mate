// A tunnel stopped by a step that crashed, posed for the harness on a rung no pipeline step names (row 597).
//
// THE BACKEND SERVES IT SO. A tunnel whose Plex check raised is BLOCKED on that rung with the token `step_error`
// and no `failedStep` (the check is no pipeline step; `personalscraper/app/tunnels/blocks.py`). Only a hand lifts
// it — a relaunch or an abandon, never an identification — and its card is in the queue's blocked list.
import { acquisitionKey } from "../../lib/arrival-slots";
import { mockState } from "../state";
import type { HeldCard } from "../held-card";
import { forgetLadder, ladderOf, rungIndex } from "./ladder";
import type { components } from "../../contract/types";
import POSTERS from "../seeds/posters.json" with { type: "json" };

type Rung = components["schemas"]["JourneyStage"];

/** The step a crash stopped at and the reason it gave, as the backend serves them on the card. */
export type Failed = Pick<components["schemas"]["QueueCard"], "failedStep" | "failedReason">;

/** The cards posed, per state of the layer — renewed by a reset. */
const posed = new WeakMap<object, HeldCard[]>();

/**
 * Poses a film whose tunnel a crashed step stopped on one rung, until the layer is next reset.
 *
 * @param title The film, one of the seeds: its sheet and its poster are the seed's.
 * @param tmdb Its identity at TMDB, the one its sheet carries.
 * @param rung The rung the step crashed on.
 * @param failed The pipeline step it crashed in and the reason that step gave, where it gave one (row 949): the
 *   backend serves `failedStep` for a step the pipeline names, and `failedReason` beside it.
 */
export function poseStepError(title: string, tmdb: number, rung: Rung["rung"], failed?: Failed): void {
  const owner = mockState();
  const poster = (POSTERS as Record<string, string>)[title] ?? null;
  const card = { title, kind: "movie", ids: { tmdb }, poster, ...failed } as HeldCard;
  const key = acquisitionKey(card);
  forgetLadder(key);
  const ladder = ladderOf(key, { current: rungIndex(rung), state: "blocked", reason: "step_error" });
  posed.set(owner, [...(posed.get(owner) ?? []).filter((one) => one.title !== title), { ...card, ladder }]);
}

/**
 * The blocked cards posed on a crashed step: each on its own rung, its tunnel behind it.
 *
 * @returns The cards, as the layer holds them.
 */
export function stepErrorCards(): HeldCard[] {
  return posed.get(mockState()) ?? [];
}
