// An answer to a Plex match that is being checked again waits its turn: « En file » is said, never « confirmé ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { answerMatch } from "./plex-verbs";

const world = vi.hoisted(() => ({ said: [] as string[], queued: [] as unknown[][], watched: 0 }));

vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void world.said.push(message) },
}));
vi.mock("../../lib/queue", () => ({
  journeyAddress: () => "/api/v1/acquisition/journeys/tunnel-1/plex-match",
  queueNow: () => ({ settled: [] }),
}));
vi.mock("../../lib/queued-acts", () => ({ sayQueued: (...told: unknown[]) => void world.queued.push(told) }));
vi.mock("./plex-check-watch", () => ({ watchPlexCheck: () => void (world.watched += 1) }));
vi.mock("./verb-outcome", async (original) => ({
  ...(await original<object>()),
  sendVerb: async () => ({ kind: "done", answer: { act: "a1" } }),
}));

beforeEach(async () => {
  Object.assign(world, { said: [], queued: [], watched: 0 });
  await i18next.changeLanguage("fr");
});

describe("an answer the server queued", () => {
  it.each([["confirm", "confirm_plex"], ["correct", "correct_plex"]] as const)("says « En file » for %s, and nothing is said done", async (outcome, verb) => {
    expect(await answerMatch(outcome, "Voyage", { title: "Voyage", ids: { tmdb: 7 } }, "tunnel-1")).toBe(true);
    expect(world.queued).toEqual([[verb, "Voyage", "a1"]]);
    expect(world.said).toEqual([]);
    expect(world.watched).toBe(0);
  });
});
