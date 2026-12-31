// The one card « À traiter » draws for a folder several journeys stopped on names each of them, and so does what it opens.
//
// WHAT MAKES THIS NON-VACUOUS. The two seasons are served as the server serves them, and the card, the panel and the
// count are the real ones: the card read « S01 » alone, and nothing on any screen said that S02 waited too (2026-12-31).
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { setAsideCards } from "../../lib/arrival-slots";
import type { QueueCard } from "../../lib/engine-queue";
import { queueKey, type AcquisitionQueue } from "../../lib/queue";
import type { Rights } from "../../lib/rights";

const rights = { known: true, id: "ada", forbidden: [], holds: () => true, holdsAny: () => true } as Rights;
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()), heldRights: () => rights,
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()), icons: new Proxy({}, { get: () => "" }),
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }), touch: () => undefined } }));

const { todoCount, todoList } = await import("./todo-list");
const { mediumCardMarkup } = await import("./card-markup");
const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");

const HOLDS = ["S01E01", "S01E02", "S02E01"];
const both = (last: number | null = 2) =>
  [{ journeyId: "j-1", season: 1, episode: null }, { journeyId: "j-2", season: last, episode: null }];
const stopped = (journeyId: string, more: object): QueueCard => ({
  title: "Owl", kind: "show", ids: { tvdb: 910001 }, poster: null, mediaId: "0123456789abcdef", journeyId, acquisitionId: null,
  requesters: [{ id: "ada", name: "Ada" }], episode: null, folderHolds: HOLDS, folderJourneys: both(),
  ladder: [{ rung: "identified", state: "blocked", reason: "identity" }], ...more,
}) as unknown as QueueCard;
const first = stopped("j-1", { season: 1 });
const second = stopped("j-2", { season: 2 });
const queueOf = (...arrivals: QueueCard[]) =>
  ({ arrivals, blocked: [], inFlight: [], takeable: [], outages: [], lostSeeds: [], closed: [] }) as unknown as AcquisitionQueue;

/** What the subtitle of each card drawn says. */
const named = (queue: AcquisitionQueue) => todoList(queue, rights, null).cards
  .map((card) => /S\d\dE?\d*(, S\d\dE?\d*)*/.exec(mediumCardMarkup(card as never).replace(/<[^>]*>/g, "|"))?.[0]);

/** The title of a journey's panel. */
const titled = (queue: AcquisitionQueue, journeyId: string) => producerFor("ladder")!(journeyId, {
  held: (key: readonly unknown[]) => (key[0] === queueKey("")[0] ? queue
    : key[0] === "/api/v1/acquisition/journeys" ? first.ladder : undefined) as never,
})?.title;

describe("two seasons stopped on one folder", () => {
  beforeEach(() => i18next.changeLanguage("fr").then(() => undefined));

  it("are one card that names both, in their order, counted once", () => {
    const queue = queueOf(second, first);
    expect(named(queue)).toEqual(["S01, S02"]);
    expect(todoCount(queue, rights, null)).toBe(1);
  });

  it("are both named by the panel that card opens, and the other's own names itself", () => {
    const queue = queueOf(first, second);
    expect(titled(queue, "j-1")).toBe("Owl · S01, S02");
    expect(titled(queue, "j-2")).toBe("Owl · S02");
  });

  it("are named by what the folder holds where the season of one is not known", () => {
    const unnumbered = { folderJourneys: both(null) };
    expect(named(queueOf({ ...first, ...unnumbered } as QueueCard, stopped("j-2", { season: null, ...unnumbered })))).toEqual([HOLDS.join(", ")]);
  });

  it.each([["the first", second, "S02"], ["the second", first, "S01"]])("leave the other under its own name once %s is settled", (_gone, left, name) => {
    const queue = queueOf({ ...left, folderHolds: undefined, folderJourneys: undefined } as QueueCard);
    expect(named(queue)).toEqual([name]);
    expect(titled(queue, left.journeyId ?? "")).toBe(`Owl · ${name}`);
    expect(todoCount(queue, rights, null)).toBe(1);
  });
});

describe("two seasons of one folder set aside", () => {
  const aside = { ladder: [{ rung: "identified", state: "aside", at: 1 }] };

  it("are both named by the latest one's card and by its panel", () => {
    const queue = queueOf(stopped("j-2", { season: 2, ...aside }));
    const [card, ...others] = setAsideCards(queue);
    expect(others).toEqual([]);
    expect(mediumCardMarkup(card as never)).toContain("S01, S02");
    expect(titled(queue, "j-2")).toBe("Owl · S01, S02");
  });

  it("are one card from the tap on, before the server answers", () => {
    const queue = queueOf(stopped("j-1", { season: 1, ...aside }), stopped("j-2", { season: 2, ...aside }));
    expect(setAsideCards(queue).map((card) => card.journeyId)).toEqual(["j-2"]);
  });
});
