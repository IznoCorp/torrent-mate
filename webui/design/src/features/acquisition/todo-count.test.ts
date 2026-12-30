// « À traiter » says one number: its filter's panel counts the cards its list draws, as its badge does.
//
// WHAT MAKES THIS NON-VACUOUS. Two accounts asked for one film, each with its own journey stopped, for two causes. One
// card stands for the medium, the reader's own; the panel took the other's, so the cause it counted was one the list
// did not show.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { QueueCard } from "../../lib/engine-queue";
import type { Rights } from "../../lib/rights";
import { queueKey, type AcquisitionQueue } from "../../lib/queue";

const rights = { id: "reader", holds: (right: string) => right === "acquisition.todo.view", holdsAny: () => false } as unknown as Rights;
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()), heldRights: () => rights,
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }), touch: () => undefined } }));

await import("./todo-pill-verbs");
const { producerFor } = await import("../../ui/panel/contract");
const { todoCount, todoList } = await import("./todo-list");
await i18next.changeLanguage("fr");

const stopped = (id: string, asker: string, extra: object): QueueCard => ({
  title: "Glass Harbour", kind: "movie", mediaId: "0123456789abcdef", journeyId: id, requesters: [{ id: asker }],
  ladder: [{ rung: "identified", state: "blocked", reason: "identity" }], ...extra,
}) as unknown as QueueCard;
const theirs = stopped("j-1", "other", { closure: { reason: "abandoned", at: 1 } });
const mine = stopped("j-2", "reader", {});
const queue = { arrivals: [theirs, mine], blocked: [], inFlight: [], takeable: [], outages: [], lostSeeds: [] } as unknown as AcquisitionQueue;

describe("the count of « À traiter »", () => {
  it("is the reader's own card's cause in the filter's panel, as in the list", () => {
    const held = (key: readonly unknown[]) => (key[0] === queueKey("")[0] ? queue : undefined);
    const panel = producerFor("todo-filter")!("", { held } as never);
    const said = JSON.stringify(panel);
    const row = (filter: string, count: number) =>
      `"text":${JSON.stringify(i18next.t(`screens.acquisition.todoFilter.${filter}`))},"hint":${
        JSON.stringify(i18next.t("screens.acquisition.todoFilterCount", { count }))}`;

    expect(todoList(queue, rights, null).cards).toEqual([mine]);
    expect(said).toContain(row("resolve", 1));
    expect(said).toContain(row("closed", 0));
  });

  it("leaves out of the badge a card another account asked for", () => {
    expect(todoCount(queue, rights, null)).toBe(1);
    expect(todoCount({ ...queue, arrivals: [theirs] }, rights, null)).toBe(0);
  });
});
