// A named state's id is unique: the driver keeps ONE state per id, so a second state posed under an id a
// first already holds silently takes its place and the rule reading the first reads the second (row 1005:
// `torrent-panel-obligation-met-ratio` was posed twice and `obligation_message.py` read the wrong panel).
import { describe, expect, it, vi } from "vitest";

vi.stubGlobal("window", { addEventListener: () => undefined, matchMedia: () => ({ matches: false }) });

describe("the Trackers named states", () => {
  it("each carry an id no other holds", async () => {
    const { trackersStates } = await import("./trackers");
    const ids = trackersStates().map(([id]) => id);
    const twice = ids.filter((id, at) => ids.indexOf(id) !== at);

    expect(twice).toEqual([]);
  });
});
