// A search whose releases all failed the quality profile, posed for the harness (rows 615, 616): the follow says
// so, and its acquisition stays in « À traiter » — only he lifts it — standing on « cherché », never « attrape ».
//
// THE BACKEND SERVES IT SO. A `pending` acquisition whose last search concluded `all_filtered` is BLOCKED
// (`personalscraper/app/tunnels/read_model.py`, `_bucket_of`: releases exist, his profile rejects them all, the
// auditor's ruling of 2026-12-22), carries `foundNothing` and `allFiltered`, and no tunnel nor staged folder
// stands behind it; its follow carries `allFiltered` (`app/acquisition/follows.py`).
import { acquisitionKey } from "../../lib/arrival-slots";
import { mockState } from "../state";
import type { HeldCard } from "../held-card";
import { ladderOf, rungIndex } from "./ladder";

// One day, in epoch seconds.
const DAY = 24 * 3600;

/** The next search of each row posed, per state of the layer — renewed by a reset. */
const posed = new WeakMap<object, Map<string, number>>();

/**
 * Poses a follow's last search as concluded with releases that all fail the profile, until the layer is next reset.
 *
 * @param title The follow's title.
 * @param nextInDays In how many days the row's own cadence searches it again.
 */
export function poseSearchFiltered(title: string, nextInDays: number): void {
  const owner = mockState();
  const held = posed.get(owner) ?? new Map<string, number>();
  held.set(title, Math.floor(Date.now() / 1000) + nextInDays * DAY);
  posed.set(owner, held);
}

/**
 * Whether a follow is posed as searched with every release failing the profile.
 *
 * @param title The follow's title.
 * @returns True when it is.
 */
export function isSearchFiltered(title: string): boolean {
  return posed.get(mockState())?.has(title) === true;
}

/**
 * The blocked cards of the follows posed: one each, on its ladder up to « cherché », no tunnel behind it.
 *
 * @returns The cards, as the layer holds them.
 */
export function filteredCards(): HeldCard[] {
  const held = posed.get(mockState());
  if (held === undefined) return [];
  return [...held].flatMap(([title, nextSearchAt]) => {
    const follow = mockState().follows.find((one) => one.title === title);
    if (follow === undefined) return [];
    const card = {
      title, kind: follow.kind, ids: follow.ids ?? null, poster: follow.poster ?? null,
      foundNothing: true, allFiltered: true, nextSearchAt,
    } as HeldCard;
    return [{ ...card, ladder: ladderOf(acquisitionKey(card), { current: rungIndex("searched"), state: "done" }) }];
  });
}
