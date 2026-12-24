// A search every tracker answered by refusing the key, posed for the harness (row 948): the follow says the tracker
// refuses the key, and its acquisition stays in « À traiter », stopped on « cherché » with the refusal in words.
//
// THE BACKEND SERVES IT SO. A `pending` acquisition whose last search concluded `tracker_auth` is BLOCKED; its
// « cherché » carries the reason `tracker_key_refused`, the refusing tracker named, resumed by hand
// (`personalscraper/app/tunnels/read_model.py`, `search_hold`); its follow carries `searchInconclusive` and the
// same reason as `searchHold` (`app/acquisition/follows.py`).
import type { components } from "../../contract/types";
import { acquisitionKey } from "../../lib/arrival-slots";
import { mockState } from "../state";
import type { HeldCard } from "../held-card";
import { forgetLadder, ladderOf, rungIndex } from "./ladder";

type Follow = components["schemas"]["Follow"];

/** The reason a refused key holds a search by. */
const KEY_REFUSED = "tracker_key_refused";

/** The tracker that refuses the key, per posed follow, per state of the layer — renewed by a reset. */
const posed = new WeakMap<object, Map<string, string>>();

/**
 * Poses a follow's last search as refused the key by a tracker, until the layer is next reset.
 *
 * @param title The follow's title.
 * @param tracker The tracker that refuses the key.
 */
export function poseTrackerKeyRefused(title: string, tracker: string): void {
  const owner = mockState();
  const held = posed.get(owner) ?? new Map<string, string>();
  held.set(title, tracker);
  posed.set(owner, held);
}

/**
 * A follow as the backend serves it when its search is refused the key: inconclusive, the hold beside it.
 *
 * @param follow The follow.
 * @returns It, with the hold when posed.
 */
export function withKeyRefusal(follow: Follow): Follow {
  const tracker = posed.get(mockState())?.get(follow.title);
  if (tracker === undefined) return follow;
  return { ...follow, searchInconclusive: true, searchHold: { reason: KEY_REFUSED, tracker } };
}

/**
 * The blocked cards of the follows posed: one each, stopped on « cherché » by the refusal, no tunnel behind it.
 *
 * @returns The cards, as the layer holds them.
 */
export function keyRefusedCards(): HeldCard[] {
  const held = posed.get(mockState());
  if (held === undefined) return [];
  return [...held].flatMap(([title, tracker]) => {
    const follow = mockState().follows.find((one) => one.title === title);
    if (follow === undefined) return [];
    const card = { title, kind: follow.kind, ids: follow.ids ?? null, poster: follow.poster ?? null } as HeldCard;
    const at = rungIndex("searched");
    // THE REFUSAL STOPS « cherché »: whatever ladder the world held for it is laid again from the wish.
    forgetLadder(acquisitionKey(card));
    const ladder = ladderOf(acquisitionKey(card), { current: at, state: "blocked", reason: KEY_REFUSED }, { from: "requested" });
    ladder[at].resumes = "hand";
    ladder[at].tracker = tracker;
    return [{ ...card, ladder }];
  });
}
