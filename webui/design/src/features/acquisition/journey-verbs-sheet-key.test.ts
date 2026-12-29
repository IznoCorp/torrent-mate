// « Relancer l'étape » moves the sheet it was pressed on: it re-reads the stages under the id that sheet is
// cached by — its card's acquisition's (`ladder:<acquisitionId>`, DESIGN § 3.2), not the journey's.
//
// WHAT MAKES THIS NON-VACUOUS. The verb the tap registry holds is driven with the card's journey id, over a card
// that also serves an acquisition id. Refetching by the journey's id alone (the code before this fix) re-reads no
// sheet at all, and the stages under the operator's eyes never move — the fault journey_verbs.py and
// acted_surface_redraws.py measured once the ladder was addressed acquisition first.
import { beforeEach, describe, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, element?: HTMLElement) => void>(),
  refetched: [] as unknown[][],
}));

vi.mock("../../lib/verbs", () => ({ registerVerb: (name: string, run: (subject: string, element?: HTMLElement) => void) => world.verbs.set(name, run) }));
vi.mock("../../lib/shell-doors", () => ({ toast: { show: () => undefined }, panel: { redraw: () => undefined } }));
vi.mock("../../lib/query-client", () => ({ HELD: Symbol("held"), send: async () => ({ queued: false, runUid: null }) }));
vi.mock("../../lib/queue", () => ({
  journeyAddress: (id: string, verb: string) => `/journeys/${id}/${verb}`,
  servedCardOfJourney: async () => ({ title: "Silo", closure: null, journeyId: "tunnel-1", acquisitionId: "wanted-1", ladder: [] }),
}));
vi.mock("./journey-reblock", () => ({ watchForReblock: () => undefined }));
vi.mock("./todo-order", () => ({ stoppedAt: () => null, stoppedRung: () => undefined }));

import { installJourneyVerbs } from "./journey-verbs";

const client = {
  refetchQueries: async ({ queryKey }: { queryKey: unknown[] }) => void world.refetched.push(queryKey),
} as never;

beforeEach(() => {
  world.refetched.length = 0;
  installJourneyVerbs(client);
});

describe("the requeue verb's sheet", () => {
  it("is re-read under its card's acquisition's id", async () => {
    world.verbs.get("journey-requeue")?.("Silo", { dataset: { journeyId: "tunnel-1" } } as unknown as HTMLElement);
    await vi.waitFor(() => expect(world.refetched).toContainEqual(["/api/v1/acquisition/journeys", "wanted-1"]));
  });
});
