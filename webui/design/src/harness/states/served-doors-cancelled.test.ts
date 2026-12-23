// A named state that opens its panel off a served read lets no cancellation escape (CI run 51275873705).
//
// WHAT MAKES THIS NON-VACUOUS. persistence.py drives the states back to back, and `__go`'s reset clears the cache
// under the read a previous state still waits on: `ladderOf` / `servedCardOf` reject with `CancelledError`, and a
// `void …then(…)` with no catch throws it at the page. Every such call in the states' sources is read here, and
// each must end in `.catch(quietWhenCancelled)` — the states at torrent-mate#1416's first head carried none.
import { describe, expect, it } from "vitest";

/** The states' sources, by file, as the bundler reads them. */
const STATES = import.meta.glob<string>(["./*.ts", "!./*.test.ts"], { query: "?raw", import: "default", eager: true });

/** Every `void ladderOf(…)` or `void servedCardOf(…)` statement of the states, with its file. */
function servedDoorCalls(): { file: string; statement: string }[] {
  return Object.entries(STATES)
    .flatMap(([file, source]) => [...source.matchAll(/void (?:ladderOf|servedCardOf)\([^\n]*/g)]
      .map((match) => ({ file, statement: match[0] })));
}

describe("a state's served read, cleared under it", () => {
  it("is read by some state at all", () => {
    expect(servedDoorCalls().length).toBeGreaterThan(0);
  });

  it("is caught as a cancellation by every state", () => {
    expect(servedDoorCalls().filter((call) => !call.statement.includes(".catch(quietWhenCancelled)"))).toEqual([]);
  });
});
