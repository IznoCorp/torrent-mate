// « Relancer » tapped twice asks once, and says it once.
//
// WHAT MAKES THIS NON-VACUOUS. The taps go through the registry's own listener, on a clock the test moves, over a queue
// that keeps the stopped card until it is read again: the card stayed under the finger after the answer, and a second
// tap 200 or 800 ms later sent the relaunch again and said it again (dev, 2026-12-29).
import { beforeEach, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({ sent: [] as string[], said: [] as string[], stopped: true, drawn: true }));
const listeners = vi.hoisted(() => [] as ((event: Event) => void)[]);

vi.stubGlobal("document", { body: null, addEventListener: (_name: string, heard: (event: Event) => void) => listeners.push(heard) });
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => world.said.push(message) }, panel: { redraw: () => undefined },
}));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  send: async (_method: string, address: string) => {
    world.sent.push(address);
    await new Promise((answered) => setTimeout(answered, 30));
    world.stopped = false;
    return { queued: false, runUid: "run-1" };
  },
}));
vi.mock("../../lib/queue", () => ({
  journeyAddress: (id: string, verb: string) => `/journeys/${id}/${verb}`,
  servedCardOfJourney: async () => ({ title: "Silo", closure: null, journeyId: "tunnel-1", ladder: [] }),
}));
vi.mock("./journey-reblock", () => ({ watchForReblock: () => undefined }));
vi.mock("./todo-order", () => ({ stoppedAt: () => null, stoppedRung: () => undefined }));

import { installVerbs } from "../../lib/verbs";
import { installJourneyVerbs } from "./journey-verbs";

const client = {
  refetchQueries: async ({ queryKey }: { queryKey: string[] }) => {
    if (queryKey[0] === "/api/v1/acquisition/to-handle") world.drawn = world.stopped;
  },
} as never;
installVerbs();
installJourneyVerbs(client);

/** Taps the place of the act: its control, drawn anew each time, or nothing once the card has left. */
function tap(verb: string, journeyId: string): void {
  if (!world.drawn) return;
  const element = {
    dataset: { [verb]: "Silo", journeyId }, tagName: "BUTTON", parentElement: null, disabled: false, textContent: "",
    getAttribute: () => null, setAttribute: () => undefined, removeAttribute: () => undefined, closest: () => null,
  };
  const event = { target: element, preventDefault: () => undefined, stopPropagation: () => undefined, stopImmediatePropagation: () => undefined };
  listeners.forEach((heard) => heard(event as unknown as Event));
}

beforeEach(() => {
  vi.useFakeTimers();
  Object.assign(world, { sent: [], said: [], stopped: true, drawn: true });
});

it.each([
  ["journeyRequeue", 200], ["journeyRequeue", 800], ["journeyRescrape", 200], ["journeyRescrape", 800],
])("%s, two taps %i ms apart: one request, one sentence", async (verb, gap) => {
  const id = `${verb}-${gap}`;
  tap(verb, id);
  await vi.advanceTimersByTimeAsync(gap);
  tap(verb, id);
  await vi.advanceTimersByTimeAsync(2_000);

  expect(world.sent).toHaveLength(1);
  expect(world.said).toHaveLength(1);
});
