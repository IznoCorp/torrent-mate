// What a tracker counted for a download is told, on its journey's panel, to the holder of the advanced information alone.
//
// Everybody read it, and a member of the household did not understand it (operator, 2027-01-01).
import { expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { QueueCard } from "../../lib/engine-queue";
import { queueKey } from "../../lib/queue";

const held = vi.hoisted(() => ({ details: true }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({
    known: true, id: "ada", forbidden: [], holds: (right: string) => held.details || right !== "library.details", holdsAny: () => true,
  }),
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()), icons: new Proxy({}, { get: () => "" }),
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }), touch: () => undefined } }));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");

const card = {
  title: "Owl", kind: "show", ids: { tvdb: 910001 }, poster: null, mediaId: null, journeyId: "j-1", acquisitionId: null,
  requesters: [{ id: "ada", name: "Ada" }], season: 1, episode: null, ladder: [{ rung: "downloading", state: "now" }],
  releaseCost: { sizeBytes: 1024, downloadFactor: 0, costBytes: 0 },
} as unknown as QueueCard;
const queue = { arrivals: [], blocked: [], inFlight: [card], takeable: [], outages: [], lostSeeds: [], closed: [] };

it.each([[true, "told"], [false, "kept"]])("with the right held: %s, the cost is %s", async (details) => {
  await i18next.changeLanguage("fr");
  held.details = details;
  const panel = producerFor("ladder")!("j-1", {
    held: (key: readonly unknown[]) => (key[0] === queueKey("")[0] ? queue
      : key[0] === "/api/v1/acquisition/journeys" ? card.ladder : undefined) as never,
  });
  expect(panel?.title).toBe("Owl · S01");
  expect(JSON.stringify(panel).includes(i18next.t("panels.journey.takenFree"))).toBe(details);
});
