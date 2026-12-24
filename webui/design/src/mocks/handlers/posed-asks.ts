// A follow whose wanted rows were searched and found nothing, with no catalogue behind it, posed for the harness
// (row 633, row 631 finding 2): « Unknown Serial Killers of America », 18 rows, 187 searches, « Non vérifié ».
//
// THE BACKEND SERVES IT SO. A follow with no catalogue reads `unverified` and carries neither `owned` nor `aired`;
// the count per outcome of its waiting rows (`askCounts`, `app/acquisition/follows.py`) is a fact about the asks, served
// whatever the catalogue holds. The pose is a DERIVATION, shown as one: it adds the follow and the counts the rows would
// give, and the rest of the layer reads them like any other follow's.
import type { components } from "../../contract/types";
import { mockState } from "../state";

type Follow = components["schemas"]["Follow"];
type AskCounts = components["schemas"]["AskCounts"];

/** One day, in epoch seconds. */
const DAY = 24 * 3600;

/** The follows posed, per state of the layer — renewed by a reset. */
const posed = new WeakMap<object, Map<string, Follow>>();

/**
 * Poses a show with no catalogue whose wanted rows are counted per outcome, until the layer is next reset.
 *
 * @param title The show's title.
 * @param counts Its waiting rows, per outcome of their last search.
 * @param searches How many searches have run for it.
 * @param nextInDays In how many days its own cadence searches its rows again.
 * @param catalogue The catalogue the follow has, when it has one: its status token and its episodes aired and held
 *     (row 895: a show with ten episodes unheld and one ask outstanding). Without it the follow has none.
 */
export function poseAskCounts(
  title: string,
  counts: AskCounts,
  searches: number,
  nextInDays: number,
  catalogue?: { status: Follow["status"]; aired: number; owned: number },
): void {
  const owner = mockState();
  const held = posed.get(owner) ?? new Map<string, Follow>();
  held.set(title, {
    title,
    kind: "show",
    year: 2024,
    status: catalogue?.status ?? "unverified",
    showStatus: null,
    addedAt: Math.floor(Date.now() / 1000) - 40 * DAY,
    nextAirDate: null,
    searches,
    nextSearchAt: Math.floor(Date.now() / 1000) + nextInDays * DAY,
    askCounts: counts,
    ...(catalogue ? { aired: catalogue.aired, owned: catalogue.owned } : {}),
    fresh: false,
    ids: { tvdb: 9_900_633 },
    poster: null,
  });
  posed.set(owner, held);
}

/**
 * The follows posed, as the layer serves them.
 *
 * @returns The follows, none when nothing is posed.
 */
export function askedFollows(): Follow[] {
  return [...(posed.get(mockState())?.values() ?? [])];
}
