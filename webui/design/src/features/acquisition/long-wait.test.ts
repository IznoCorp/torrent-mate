// A show nothing has come of for two years, in « À traiter » (the operator, 2027-01-02): one card with no act, its panel
// offering « Garder » and « Ne plus suivre », and the count that asks the account about it.
//
// WHAT MAKES THIS NON-VACUOUS. The panel is produced and its verb run as a tap runs it, over a cache holding the queue:
// the card must leave at once, and come back where the server refuses.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { Rights } from "../../lib/rights";
import type { AcquisitionQueue } from "../../lib/queue";
import { queueKey } from "../../lib/queue";

const held = vi.hoisted(() => ({
  queue: undefined as unknown, rights: ["acquisition.follow"], said: [] as string[], sent: [] as string[],
  answer: {} as unknown, refused: false, verbs: new Map<string, (value: string, element?: unknown) => unknown>(),
  duringSend: undefined as unknown,
}));
const accountOf = (names: string[]) => ({
  id: "reader", holds: (right: string) => names.includes(right), holdsAny: (some: string[]) => some.some((one) => names.includes(one)),
}) as unknown as Rights;
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()), heldRights: () => accountOf(held.rights),
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (method: string, path: string) => {
    held.sent.push(`${method} ${path}`);
    held.duringSend = held.queue;
    if (held.refused) throw new Error("refused");
    return held.answer;
  },
  sharedQueryClient: {
    getQueriesData: () => [[["queue"], held.queue]],
    setQueryData: (_key: unknown, queue: unknown) => void (held.queue = queue),
    invalidateQueries: async () => undefined,
  },
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => held.said.push(message) }, panel: { close: () => undefined },
}));
vi.mock("../../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/verbs")>()),
  registerVerb: (name: string, run: (value: string, element?: unknown) => unknown) => void held.verbs.set(name, run),
}));

await import("./panel-long-wait");
const { longWaitCardMarkup } = await import("./long-wait");
const { asksOf, todoCount, todoList } = await import("./todo-list");
const { orderTodoItems, todoCounts } = await import("./todo-order");
const { producerFor } = await import("../../ui/panel/contract");
await i18next.changeLanguage("fr");

const WAIT = { key: "tvdb:42", title: "Glass Harbour", year: 2014, poster: null, lastAired: "2022-03-12" };
const QUEUE = { arrivals: [], blocked: [], inFlight: [], takeable: [], closed: [], outages: [], lostSeeds: [], longWaits: [WAIT] };
const produced = (): any => producerFor("long-wait")!(WAIT.key,
  { held: (key: readonly unknown[]) => (key[0] === queueKey("")[0] ? held.queue : undefined) } as never);
const actsOf = (panel: any): any[] => panel.blocs.flatMap((bloc: any) => (bloc.type === "actions" ? bloc.actions : [])).filter(Boolean);
const waits = () => (held.queue as AcquisitionQueue).longWaits;

beforeEach(() => {
  Object.assign(held, { queue: QUEUE, rights: ["acquisition.follow"], answer: {}, refused: false, duringSend: undefined });
  held.said.length = 0;
  held.sent.length = 0;
});

describe("the card of a show proposed to leave", () => {
  it("says since when nothing has come, and opens its sheet and its panel, with no act", () => {
    const card = longWaitCardMarkup(WAIT);
    expect(card.replace(/<[^>]*>/g, " ")).toContain("12 mars 2022");
    expect(card).toMatch(/data-mediasheet="Glass Harbour"[^>]*data-provider-id="42"/);
    expect(card).toContain('data-panel="long-wait:tvdb:42"');
    expect(card).not.toMatch(/data-follow-keep|data-remove/);
  });
});

describe("its panel", () => {
  it("offers to keep it and to leave it, both by its key, then its sheet", () => {
    const acts = actsOf(produced());
    expect(acts.map((act) => act.text)).toEqual(["Garder", "Ne plus suivre", "Voir la fiche"]); // french-ok: the UI's words
    expect(acts[0].target).toEqual({ "follow-keep": WAIT.title, "follow-key": WAIT.key });
    expect(acts[1].target).toEqual({ remove: WAIT.title, "follow-key": WAIT.key });
  });

  it("holds nothing once the show is answered", () => {
    held.queue = { ...QUEUE, longWaits: [] };
    expect(produced()).toBeNull();
  });
});

describe("« Garder »", () => {
  const keep = () => held.verbs.get("follow-keep")!(WAIT.title, { dataset: { followKey: WAIT.key } });

  it("takes the card out at once, sends the key, and says it stays followed", async () => {
    await keep();
    expect(held.sent).toEqual(["POST /api/v1/acquisition/followed/tvdb%3A42/keep"]);
    expect((held.duringSend as AcquisitionQueue).longWaits).toEqual([]);
    expect(held.said).toEqual([i18next.t("screens.acquisition.longWait.kept", { title: WAIT.title })]);
  });

  it("puts the card back where the server refuses, and says so", async () => {
    held.refused = true;
    await keep();
    expect((held.duringSend as AcquisitionQueue).longWaits).toEqual([]);
    expect(waits()).toEqual([WAIT]);
    expect(held.said).toEqual([i18next.t("screens.acquisition.longWait.refused", { title: WAIT.title })]);
  });
});

describe("the count of « À traiter »", () => {
  const queue = QUEUE as unknown as AcquisitionQueue;

  it.each([[["acquisition.follow"], 1], [[], 0]] as const)("with %j, asks about %i", (names, count) => {
    const rights = accountOf([...names]);
    const { cards, outages, holds, lost, waits: shows } = todoList(queue, rights, null);
    const figures = todoCounts(cards, "glass", outages, holds, lost, (item) => asksOf(item, rights), shows);
    expect(todoCount(queue, rights, null)).toBe(count);
    expect([figures.yours, figures.all, figures.resolve]).toEqual([count, 1, 0]);
  });

  it("comes after everything that stops something, a closure with no time included", () => {
    const closed = { title: "Closed", closure: { reason: "abandoned", at: null } } as never;
    const drawn = orderTodoItems([closed], [], "all", "urgency", "", [], [], undefined, [WAIT]);
    expect(drawn.map((item) => item.wait?.key)).toEqual([undefined, "tvdb:42"]);
  });

  it("orders it by its last aired episode", () => {
    const [older, newer] = [WAIT, { ...WAIT, key: "tvdb:43", lastAired: "2023-01-01" }];
    const keys = (sort: "newest" | "oldest") => orderTodoItems([], [], "all", sort, "", [], [], undefined, [older, newer]).map((item) => item.wait?.key);
    expect(keys("newest")).toEqual(["tvdb:43", "tvdb:42"]);
    expect(keys("oldest")).toEqual(["tvdb:42", "tvdb:43"]);
  });
});
