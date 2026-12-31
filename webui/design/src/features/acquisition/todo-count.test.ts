// « À traiter » says one number: its filter's panel counts the cards its list draws, as its badge does.
//
// WHAT MAKES THIS NON-VACUOUS. Two accounts asked for one film, each with its own journey stopped, for two causes. One
// card stands for the medium, the reader's own; the panel took the other's, so the cause it counted was one the list
// did not show.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { TodoItem } from "./todo-order";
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
const { asksOf, todoCount, todoList } = await import("./todo-list");
const { orderTodoItems, todoCounts } = await import("./todo-order");
const { todoFeet } = await import("./todo-feet");
const { todoFilterInForce } = await import("./todo-pills");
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

  it("leaves out the closure of a title another account asked for, which this one may not mark seen", () => {
    expect(todoCount({ ...queue, arrivals: [mine] }, { ...rights, holdsAny: () => true }, null)).toBe(1);
    expect(todoCount({ ...queue, arrivals: [theirs] }, rights, null)).toBe(0);
  });
});

// THE BADGE IS WHAT THE ACCOUNT CAN DO (the operator, 2026-12-31), whoever asked for the title.
//
// WHAT MAKES THIS NON-VACUOUS. Each account reads the same list but the last, and its figure is written from the
// contract's rights: who may relaunch a step (`requeueJourney`), settle an identity (`resolveDecision`), turn the
// trigger on, take a torrent out, write the settings a silent tracker is repaired by.
const account = (id: string, ...held: string[]) => ({
  known: true, id, forbidden: [], holds: (right: string) => held.includes("*") || held.includes(right),
  holdsAny: (asked: readonly string[]) => held.includes("*") || asked.some((right) => held.includes(right)),
}) as unknown as Rights;
const MEMBER = ["acquisition.todo.view", "acquisition.pilot.own", "acquisition.quality.own", "acquisition.follow"];
const step = (id: string, asker: string) => stopped(id, asker, {
  title: `Step ${id}`, mediaId: `media-${id}`, failedStep: "scrape",
  ladder: [{ rung: "identified", state: "blocked", reason: "step_error" }],
});
const identity = (id: string, asker: string) => stopped(id, asker, { title: `Identity ${id}`, mediaId: `media-${id}` });
const disk = stopped("disk", "other", {
  title: "Disk", mediaId: "media-disk", ladder: [{ rung: "shelved", state: "blocked", reason: "library_full", resumes: "auto" }],
});
const complete = {
  title: "Complete", kind: "movie", mediaId: null, journeyId: null, requesters: [{ id: "other" }],
  ladder: [{ rung: "downloading", state: "done" }, { rung: "arrived", state: "pending" }],
};
const everything = {
  arrivals: [step("mine", "reader"), step("theirs", "other"), identity("unnamed", "other"), disk], blocked: [], takeable: [],
  inFlight: [complete], outages: [{ tracker: "c411", since: 1, waiting: 1 }],
  lostSeeds: [{ infoHash: "a".repeat(40), tracker: "c411", title: "Ronin", since: 1, filesBack: false }],
} as unknown as AcquisitionQueue;
const alone = { ...everything, arrivals: [step("mine", "reader")], inFlight: [], outages: [], lostSeeds: [] } as unknown as AcquisitionQueue;

describe("the badge, the first view and the filter's figures, by account", () => {
  it.each([
    ["the Admin, who may settle everything", account("reader", "*"), everything, "person", 7, 7],
    ["the Admin, the trigger turned off by the configuration", account("reader", "*"), everything, "configuration", 7, 7],
    ["a member who reads others' without piloting", account("reader", ...MEMBER, "acquisition.see.others"), everything, "person", 1, 7],
    ["the same, who opens Trackers and Système to read",
      account("reader", ...MEMBER, "acquisition.see.others", "trackers.view", "system.view"), everything, "person", 1, 7],
    ["one who pilots any acquisition", account("reader", ...MEMBER, "acquisition.see.others", "acquisition.pilot.any"), everything, "person", 2, 7],
    ["one who sees only their own", account("reader", ...MEMBER), alone, "person", 1, 1],
  ] as const)("%s", (_name, who, served, off, count, total) => {
    const { cards, outages, holds, lost } = todoList(served, who, off);
    const isYours = (item: TodoItem) => asksOf(item, who);
    const figures = todoCounts(cards, "", outages, holds, lost, isYours);

    expect(todoCount(served, who, off)).toBe(count);
    expect(orderTodoItems(cards, outages, "yours", "urgency", "", holds, lost, isYours)).toHaveLength(count);
    expect([figures.yours, figures.all]).toEqual([count, total]);
  });

  it("counts each card that offers an act, and no card that offers none", () => {
    const reader = account("reader", ...MEMBER, "acquisition.see.others");
    for (const card of todoList(everything, reader, null).cards) {
      expect(asksOf({ card }, reader)).toBe(todoFeet(card, reader) !== undefined && [todoFeet(card, reader)].flat().length > 0);
    }
  });

  it("opens the list on what the account can do", () => {
    expect(todoFilterInForce({})).toBe("yours");
  });
});

// A RELAUNCH THAT CAN ONLY FAIL AGAIN IS NO ACT TO COUNT: the file too short is refused as it is, and another version is
// looked for in its place where its reason names the release, as the server then takes that answer.
//
// WHAT MAKES THIS NON-VACUOUS. The same account, the same card, and only the reason changes: any other failed step keeps
// its relaunch, a part among them, which goes once its other parts are there.
describe("a file refused as too short", () => {
  const held = (code: string, cause: string, more: object = {}) => stopped("j-3", "reader", {
    failedStep: "scrape", failedReason: { code, params: { ...more, name: "Glass Harbour", file: "glass.mkv", cause, minutes: 1, expected: 139 } },
    ladder: [{ rung: "identified", state: "blocked", reason: "step_error" }],
  });
  const member = account("reader", ...MEMBER);
  const admin = account("admin", "*");
  const other = account("other", ...MEMBER, "acquisition.see.others");
  const piece = "step.scrape.piece_held";
  const another = { release: "Glass.Harbour.2021.FRENCH.1080p.WEB-GRP" };
  it.each([
    ["the member who asked for it", member, held(piece, "short", another), ["data-audio-replace"]],
    ["the Admin", admin, held(piece, "short", another), ["data-audio-replace", "data-journey-abandon"]],
    ["another member who sees it", other, held(piece, "short", another), []],
    ["the member, no other to look for", member, held(piece, "short"), []],
    ["the Admin, no other to look for", admin, held(piece, "short"), ["data-journey-abandon"]],
    ["the member, a part whose others may come", member, held(piece, "part"), ["data-journey-requeue"]],
    ["the member, another failure", member, held("step.scrape.failed", "short"), ["data-journey-requeue"]],
    ["the Admin, another failure", admin, held("step.scrape.failed", "short"), ["data-journey-requeue", "data-journey-abandon"]],
  ])("offers %s the acts that change something, and counts it by them", (_, who, card, verbs) => {
    const feet = [todoFeet(card, who) ?? []].flat();
    expect(feet.map((foot) => Object.keys(foot.attributes ?? {})[0])).toEqual(verbs);
    expect(todoCount({ ...queue, arrivals: [card] }, who, null)).toBe(verbs.length > 0 ? 1 : 0);
  });
});
