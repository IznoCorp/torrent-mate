// « Relancer l'étape » on the second of two cards of one title requeues the second's journey (served-state P1).
//
// WHAT MAKES THIS NON-VACUOUS. Two episodes of one show wait in « À traiter » under one title. The tap is
// run as the registry runs it, on the element of the SECOND card, which carries that card's journey: a verb
// that found its card again by the title requeued the first card's tunnel. An act carrying no journey is
// refused and sends nothing.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "../../lib/unit-words";

const sent: string[] = [];
const said: string[] = [];
const verbs = new Map<string, (subject: string, element?: HTMLElement) => void>();

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  isRequestFailure: () => false,
  send: async (method: string, path: string) => {
    sent.push(`${method} ${path}`);
    return { queued: false, runUid: null };
  },
  read: async () => [],
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  panel: { redraw: () => undefined },
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }), touch: () => undefined } }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (subject: string, element?: HTMLElement) => void) => void verbs.set(name, run),
}));

const { installQueueActions, queueKey } = await import("../../lib/queue");
const { installJourneyVerbs } = await import("./journey-verbs");

const TITLE = "Severance";
const episodes = [
  { title: TITLE, season: 2, episode: 6, journeyId: "tunnel-6", ladder: [] },
  { title: TITLE, season: 2, episode: 7, journeyId: "tunnel-7", ladder: [] },
];

/** The element a foot carries its act on, with the journey it was drawn with. */
const foot = (journeyId: string) => ({ dataset: { journeyId } }) as unknown as HTMLElement;

describe("« Relancer l'étape » on two cards of one title", () => {
  beforeEach(() => {
    sent.length = 0;
    said.length = 0;
    const client = new QueryClient();
    client.setQueryData(queueKey(""), { takeable: [], blocked: episodes, inFlight: [], arrivals: [] });
    client.setQueryData(["staging"], undefined);
    installQueueActions(client);
    installJourneyVerbs(client);
  });

  it("requeues the journey of the card tapped, the second", async () => {
    verbs.get("journey-requeue")?.(TITLE, foot("tunnel-7"));
    await new Promise((settle) => setTimeout(settle, 20));
    expect(sent).toEqual(["POST /api/v1/acquisition/journeys/tunnel-7/requeue"]);
  });

  it("sends nothing and says it was refused when the act carried no journey", async () => {
    verbs.get("journey-requeue")?.(TITLE, foot(""));
    await new Promise((settle) => setTimeout(settle, 20));
    expect(sent).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.journey.requeueRefused")]);
  });
});
