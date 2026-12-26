// The resolution screen's Plex answer names the journey of the STAGED MEDIUM its card carried (rows 736, 643),
// never the first card of the folder's title.
//
// WHAT MAKES THIS NON-VACUOUS. Two folders of one title wait on a Plex match, each on its own journey. Read by
// the title, the answer of the second went to the first one's journey.
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";

const TITLE = "Invented Show (2031)";
const world = vi.hoisted(() => ({ sent: [] as string[], said: [] as string[] }));

vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void world.said.push(message) },
}));
vi.mock("../../lib/queue", () => ({
  journeyAddress: (journeyId: string, act: string) => `/journeys/${journeyId}/${act}`,
  queueNow: () => ({
    settled: [
      { title: TITLE, mediaId: "medium-1", journeyId: "tunnel-1", plexMatch: { title: "One", found: true, ids: { tvdb: 1 } } },
      { title: TITLE, mediaId: "medium-2", journeyId: "tunnel-2", plexMatch: { title: "Two", found: true, ids: { tvdb: 2 } } },
    ],
  }),
}));
vi.mock("./verb-outcome", () => ({
  sendVerb: async (_method: string, address: string) => {
    world.sent.push(address);
    return { kind: "ok" };
  },
}));

const { answerMatch, heldMatch, journeyOfMatch } = await import("./plex-verbs");

beforeEach(() => {
  world.sent = [];
  world.said = [];
});

describe("the Plex answer of a resolution screen", () => {
  it("reads the match of the staged medium the screen was opened on", () => {
    expect(heldMatch(TITLE, "medium-2")?.title).toBe("Two");
    expect(journeyOfMatch(TITLE, "medium-2")).toBe("tunnel-2");
  });

  it("is sent to that medium's journey", async () => {
    await answerMatch("confirm", TITLE, undefined, journeyOfMatch(TITLE, "medium-2"));

    expect(world.sent).toEqual(["/journeys/tunnel-2/plex-match"]);
  });

  it("answers no other medium's match when the one named waits on none", () => {
    expect(heldMatch(TITLE, "medium-3")).toBeNull();
    expect(journeyOfMatch(TITLE, "medium-3")).toBeNull();
  });

  it("still reads by the folder's title where the screen was opened from no card", () => {
    expect(journeyOfMatch(TITLE, undefined)).toBe("tunnel-1");
  });
});
