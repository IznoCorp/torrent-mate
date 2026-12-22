// Where a ladder stands (row 585, I-01 and I-09): a rung never lived is never where a card stands, and a
// search that found nothing stands on « searched » — the next rung will not run until a search finds something.
//
// WHAT MAKES THIS NON-VACUOUS. A closed card that never lived its first four rungs read « 1 sur 8 » (the
// first rung, skipped), and the card of a searched-nothing-found row read « 3 sur 8 » (« grabbed », not run).
import { describe, expect, it } from "vitest";
import { currentRung } from "./current-rung";

const KEYS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/**
 * A ladder from its states, in order.
 *
 * @param states The first rungs' states; the rest are pending.
 * @returns The ladder.
 */
function ladder(...states: string[]) {
  return KEYS.map((rung, index) => ({ rung, state: states[index] ?? "pending" }));
}

describe("the rung a ladder stands on", () => {
  it("never stands on a rung the card never lived", () => {
    const closedNeverLived = ladder("skipped", "skipped", "skipped", "skipped");
    expect(currentRung(closedNeverLived)).toBe(KEYS.indexOf("arrived"));
  });

  it("stands on the last rung passed when the search found nothing", () => {
    const searchedNothing = ladder("done", "done");
    expect(currentRung(searchedNothing)).toBe(KEYS.indexOf("grabbed"));
    expect(currentRung(searchedNothing, { foundNothing: true })).toBe(KEYS.indexOf("searched"));
  });

  it("keeps a rung in motion first, whatever the search said", () => {
    expect(currentRung(ladder("done", "now"), { foundNothing: true })).toBe(KEYS.indexOf("searched"));
  });
});
