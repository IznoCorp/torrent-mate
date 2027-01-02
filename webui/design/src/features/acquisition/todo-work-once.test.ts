// The badge, the order, the filter's figure and two draws in a row ask the same questions of the same cards: each is
// answered once. A long list held the page for seconds on a modest phone while it asked them five times over.
//
// COUNTED BY THE WORDS LOOKED UP, which is where the time went: never by a clock.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { QueueCard } from "../../lib/engine-queue";
import type { AcquisitionQueue } from "../../lib/queue";
import { rightsOf } from "../../lib/rights";

vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()), icons: new Proxy({}, { get: () => "" }),
}));

const { asksOf, todoCount, todoList } = await import("./todo-list");
const { stoppedCardMarkup } = await import("./stopped-card");

const account = (rights: string[]) =>
  ({ id: "ada", remoteOn: false, forbiddenWrites: [], role: { id: "household", kind: "ordinary", rights } }) as never;
const card = (number: number) => ({
  title: `Owl ${number}`, kind: "show", ids: { tvdb: 910000 + number }, poster: null, mediaId: `m-${number}`,
  journeyId: `j-${number}`, acquisitionId: null, requesters: [{ id: "ada", name: "Ada", via: "follow" }], season: 1,
  episode: null, ladder: [{ rung: "identified", state: "blocked", reason: "identity" }],
}) as unknown as QueueCard;
const queueOf = (...arrivals: QueueCard[]) =>
  ({ arrivals, blocked: [], inFlight: [], takeable: [], outages: [], lostSeeds: [], closed: [] }) as unknown as AcquisitionQueue;

/** How many words a piece of work looks up. */
function wordsOf(work: () => unknown): number {
  const spy = vi.spyOn(i18next, "t");
  work();
  const asked = spy.mock.calls.length;
  spy.mockRestore();
  return asked;
}

describe("the cards of « À traiter »", () => {
  beforeEach(() => i18next.changeLanguage("fr").then(() => undefined));

  it("are judged once for the badge, the order and the figure", () => {
    const [queue, mine] = [queueOf(card(1), card(2)), account(["pipeline.control"])];
    expect(wordsOf(() => todoCount(queue, rightsOf(mine), null))).toBeGreaterThan(0);
    expect(wordsOf(() => {
      todoCount(queue, rightsOf(mine), null);
      for (const one of todoList(queue, rightsOf(mine), null).cards) asksOf({ card: one }, rightsOf(mine));
    })).toBe(0);
  });

  it("are judged again for other rights, and for another answer", () => {
    const queue = queueOf(card(3));
    expect(todoCount(queue, rightsOf(account(["pipeline.control"])), null)).toBe(1);
    expect(todoCount(queue, rightsOf(account([])), null)).toBe(0);
    expect(todoCount(queueOf(card(3), card(4)), rightsOf(account(["pipeline.control"])), null)).toBe(2);
  });

  it("are drawn once while nothing they say moved", async () => {
    const one = card(5);
    const drawn = stoppedCardMarkup(one, undefined);
    expect(drawn).toContain("Owl 5");
    expect(wordsOf(() => expect(stoppedCardMarkup(one, undefined)).toBe(drawn))).toBe(0);
    expect(wordsOf(() => stoppedCardMarkup(one, null))).toBeGreaterThan(0);
    await i18next.changeLanguage("en");
    expect(wordsOf(() => stoppedCardMarkup(one, null))).toBeGreaterThan(0);
  });

  it("are drawn again when the minute turns: a card says how long ago", () => {
    vi.useFakeTimers({ now: 1_000_000 });
    const one = card(6);
    stoppedCardMarkup(one, undefined);
    vi.setSystemTime(1_000_000 + 60_000);
    expect(wordsOf(() => stoppedCardMarkup(one, undefined))).toBeGreaterThan(0);
    vi.useRealTimers();
  });
});
